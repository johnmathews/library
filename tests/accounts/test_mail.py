"""The mail transports and the account mails' text (no database, no network)."""

import asyncio
import logging
import smtplib
import traceback
from datetime import timedelta
from email.message import EmailMessage
from typing import Any, ClassVar

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from library.accounts import mail, templates
from library.accounts.models import TokenPurpose
from library.accounts.tasks import MAIL_RETRY, deliver_account_mail
from library.config import Settings, get_settings
from tests.accounts.conftest import token_in
from tests.accounts.test_account_email import give_email
from tests.conftest import OpenClient, create_user

MESSAGE = mail.MailMessage(
    to="someone@example.com", subject="Subject", body="Body text", kind="test mail"
)


async def test_the_memory_transport_keeps_the_message(outbox: list[mail.MailMessage]) -> None:
    await mail.send(MESSAGE)
    assert outbox == [MESSAGE]


async def test_the_disabled_transport_sends_nothing_and_says_so(
    monkeypatch: pytest.MonkeyPatch, outbox: list[mail.MailMessage]
) -> None:
    monkeypatch.setenv("LIBRARY_MAIL_TRANSPORT", "disabled")
    get_settings.cache_clear()
    with pytest.raises(mail.MailDisabledError):
        await mail.send(MESSAGE)
    assert outbox == []


def test_mail_is_disabled_unless_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIBRARY_MAIL_TRANSPORT", raising=False)
    assert Settings().mail_transport == "disabled"


@pytest.mark.parametrize(
    ("unset", "named"),
    [
        ("LIBRARY_MAIL_SMTP_HOST", "LIBRARY_MAIL_SMTP_HOST"),
        ("LIBRARY_MAIL_FROM", "LIBRARY_MAIL_FROM"),
        ("LIBRARY_PUBLIC_BASE_URL", "LIBRARY_PUBLIC_BASE_URL"),
    ],
)
def test_smtp_refuses_to_start_without_its_settings(
    monkeypatch: pytest.MonkeyPatch, unset: str, named: str
) -> None:
    monkeypatch.setenv("LIBRARY_MAIL_TRANSPORT", "smtp")
    monkeypatch.setenv("LIBRARY_MAIL_SMTP_HOST", "smtp.example.com")
    monkeypatch.delenv(unset)
    with pytest.raises(ValidationError, match=named):
        Settings()


class FakeSMTP:
    """Records what the transport does with an SMTP connection."""

    instances: ClassVar[list["FakeSMTP"]] = []
    refuse_with: ClassVar[BaseException | None] = None

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.host, self.port, self.kwargs = host, port, kwargs
        self.calls: list[str] = []
        self.sent: list[EmailMessage] = []
        FakeSMTP.instances.append(self)

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *_: object) -> None:
        self.calls.append("quit")

    def starttls(self, **_: object) -> None:
        self.calls.append("starttls")

    def login(self, username: str, password: str) -> None:
        self.calls.append(f"login {username} {password}")

    def send_message(self, message: EmailMessage) -> None:
        if FakeSMTP.refuse_with is not None:
            raise FakeSMTP.refuse_with
        self.calls.append("send")
        self.sent.append(message)


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    FakeSMTP.instances = []
    FakeSMTP.refuse_with = None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setenv("LIBRARY_MAIL_TRANSPORT", "smtp")
    monkeypatch.setenv("LIBRARY_MAIL_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("LIBRARY_MAIL_SMTP_USERNAME", "relay-user")
    monkeypatch.setenv("LIBRARY_MAIL_SMTP_PASSWORD", "relay-secret")
    get_settings.cache_clear()
    return FakeSMTP


async def test_smtp_sends_over_starttls_after_logging_in(smtp: type[FakeSMTP]) -> None:
    await mail.send(MESSAGE)

    [connection] = smtp.instances
    assert (connection.host, connection.port) == ("smtp.example.com", 587)
    assert connection.calls == ["starttls", "login relay-user relay-secret", "send", "quit"]
    [sent] = connection.sent
    assert sent["To"] == "someone@example.com"
    assert sent["From"] == "Library <library@example.com>"
    assert sent["Subject"] == "Subject"
    assert sent["Auto-Submitted"] == "auto-generated"
    assert sent.get_content().strip() == "Body text"


async def test_smtp_over_tls_does_no_starttls(
    smtp: type[FakeSMTP], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARY_MAIL_SMTP_SECURITY", "tls")
    monkeypatch.setenv("LIBRARY_MAIL_SMTP_PORT", "465")
    get_settings.cache_clear()

    await mail.send(MESSAGE)

    [connection] = smtp.instances
    assert connection.port == 465
    assert "starttls" not in connection.calls
    assert "context" in connection.kwargs


async def test_a_4xx_reply_is_transient_and_a_5xx_is_not(smtp: type[FakeSMTP]) -> None:
    smtp.refuse_with = smtplib.SMTPDataError(451, b"try later")
    with pytest.raises(mail.TransientMailError):
        await mail.send(MESSAGE)

    smtp.refuse_with = smtplib.SMTPDataError(554, b"no")
    with pytest.raises(mail.MailRefusedError):
        await mail.send(MESSAGE)


async def test_a_temporarily_refused_recipient_is_transient(smtp: type[FakeSMTP]) -> None:
    smtp.refuse_with = smtplib.SMTPRecipientsRefused({"someone@example.com": (450, b"busy")})
    with pytest.raises(mail.TransientMailError):
        await mail.send(MESSAGE)


def _quoting(to: str) -> list[BaseException]:
    """SMTP failures whose text quotes the recipient, as real servers' replies do."""
    reply = f"5.1.1 <{to}>: no such mailbox".encode()
    return [
        smtplib.SMTPRecipientsRefused({to: (550, reply)}),
        smtplib.SMTPDataError(554, reply),
        smtplib.SMTPSenderRefused(553, reply, to),
        smtplib.SMTPNotSupportedError(f"cannot send to {to}"),
    ]


@pytest.mark.parametrize("index", range(4))
async def test_a_permanent_refusal_names_no_recipient(smtp: type[FakeSMTP], index: int) -> None:
    """The error that leaves the sender, traceback and all, holds no address."""
    smtp.refuse_with = _quoting(MESSAGE.to)[index]

    with pytest.raises(mail.MailRefusedError) as raised:
        await mail.send(MESSAGE)

    printed = "".join(traceback.format_exception(raised.value))
    assert MESSAGE.to not in printed
    assert MESSAGE.to.split("@")[0] not in printed
    assert type(smtp.refuse_with).__name__ in str(raised.value)


@pytest.mark.parametrize("field", ["to", "subject"])
def test_a_line_break_in_a_header_is_refused(field: str) -> None:
    """No header injection: ``email`` refuses CR or LF in a header value."""
    values = {"to": MESSAGE.to, "subject": MESSAGE.subject}
    values[field] += "\r\nBcc: other@example.com"
    message = mail.MailMessage(body="Body", kind="test mail", **values)
    with pytest.raises(ValueError, match="linefeed or carriage return"):
        mail.build_email(message, "Library <library@example.com>")


@pytest.mark.integration
def test_a_failed_send_logs_no_address_and_no_token(
    smtp: type[FakeSMTP],
    client_for: OpenClient,
    api_database_url: str,
    system_database_url: str,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A worker runs the mail job, the server refuses for good, and the job fails. What
    the worker logs, tracebacks included (``caplog.text``), names neither the address
    nor the token."""
    user = create_user(api_database_url)
    email = f"refused-{user.id}@example.com"
    give_email(api_database_url, user, email)
    minted: list[str] = []

    def refuse(self: FakeSMTP, message: EmailMessage) -> None:
        minted.append(str(message.get_content()))
        raise smtplib.SMTPRecipientsRefused({email: (550, f"5.1.1 <{email}> unknown".encode())})

    monkeypatch.setattr(FakeSMTP, "send_message", refuse)
    caplog.set_level(logging.DEBUG)

    async def work() -> None:
        engine = create_async_engine(system_database_url, poolclass=NullPool)
        factory = async_sessionmaker(engine, expire_on_commit=False, info={"system": True})
        worker_app = App(connector=InMemoryConnector())

        @worker_app.task(name="mail_probe", queue="mail_probe", retry=MAIL_RETRY)
        async def probe(user_id: int, purpose: str) -> None:
            await deliver_account_mail(user_id, TokenPurpose(purpose), sessionmaker=factory)

        try:
            async with worker_app.open_async():
                await probe.defer_async(user_id=user.id, purpose="reset_password")
                await worker_app.run_worker_async(
                    queues=["mail_probe"], wait=False, install_signal_handlers=False
                )
        finally:
            await engine.dispose()

    asyncio.run(work())

    [body] = minted
    token = token_in(mail.MailMessage(to=email, subject="", body=body, kind=""))
    assert "MailRefusedError" in caplog.text  # the failure was logged, with its traceback
    assert "Traceback" in caplog.text
    assert email not in caplog.text
    assert email.split("@")[0] not in caplog.text
    assert token not in caplog.text


# ------------------------------------------------------------------- templates

URL = "https://library.example.com/reset-password#token=abc"


def test_links_carry_the_token_in_the_fragment() -> None:
    assert (
        templates.link("https://library.example.com/", "/reset-password", "abc")
        == "https://library.example.com/reset-password#token=abc"
    )
    assert templates.link(None, "/verify-email", "abc") == "/verify-email#token=abc"


@pytest.mark.parametrize(
    "message",
    [
        templates.verify_email("a@example.com", URL, timedelta(hours=24)),
        templates.reset_password("a@example.com", URL, timedelta(hours=1)),
        templates.invite("a@example.com", URL, "The Smiths", timedelta(days=7)),
    ],
    ids=["verify", "reset", "invite"],
)
def test_each_mail_holds_its_link_in_librarys_voice(message: mail.MailMessage) -> None:
    words = message.body.replace("\n", " ").split(" ")
    assert URL in message.body
    assert message.to == "a@example.com"
    for banned in ("we", "We", "I", "our", "Our", "sorry", "Sorry", "please", "Please"):
        assert banned not in words, banned
    assert "!" not in message.body
    assert ";" not in message.body


def test_the_ttl_is_written_in_hours_or_days() -> None:
    assert "for 1 hour." in templates.reset_password("a@example.com", URL, timedelta(hours=1)).body
    assert "for 24 hours." in templates.verify_email("a@example.com", URL, timedelta(hours=24)).body
    assert "7 days" in templates.invite("a@example.com", URL, "Home", timedelta(days=7)).body
