"""Outbound mail: one message type and three transports (docs/accounts.md §1.3).

``LIBRARY_MAIL_TRANSPORT`` picks the transport:

- ``smtp`` sends through ``LIBRARY_MAIL_SMTP_HOST`` with the standard
  library's ``smtplib``, run in a thread so the event loop never blocks.
  ``starttls`` (port 587) and ``tls`` (port 465) verify the server's
  certificate; ``none`` is for a relay on the same host.
- ``memory`` appends each message to :data:`MEMORY_OUTBOX`. The test suite
  and the e2e stack use it, so no test ever sends real mail.
- ``disabled``, the default, sends nothing and logs that it did not.

Logs name a message's kind and never its address or body: the body of an
account mail holds a token that works as a password for an hour.
"""

import asyncio
import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid

from library.config import Settings, get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MailMessage:
    """One plain-text message to one address. ``kind`` names it in logs."""

    to: str
    subject: str
    body: str
    kind: str


class MailDisabledError(RuntimeError):
    """``LIBRARY_MAIL_TRANSPORT`` is ``disabled``: the message was not sent."""


class TransientMailError(RuntimeError):
    """The mail server refused for now (a 4xx reply): sending again later may work."""


class MailRefusedError(RuntimeError):
    """The mail server refused the message for good, or the SMTP exchange failed.

    Carries only the SMTP exception's class and reply code: ``smtplib``'s own
    exceptions quote the recipient and the server's reply, which can quote it
    too, and a failed job's exception is logged with its traceback.
    """


#: Every message the ``memory`` transport has sent in this process, oldest first.
MEMORY_OUTBOX: list[MailMessage] = []


def build_email(message: MailMessage, sender: str) -> EmailMessage:
    """The RFC 5322 message for ``message`` from ``sender``."""
    email = EmailMessage()
    email["From"] = sender
    email["To"] = message.to
    email["Subject"] = message.subject
    email["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2].strip("> ") or None)
    email["Auto-Submitted"] = "auto-generated"
    email.set_content(message.body)
    return email


def _send_smtp(email: EmailMessage, settings: Settings) -> None:
    """Deliver ``email`` through the configured SMTP server (blocking).

    Every SMTP failure leaves as a :class:`TransientMailError` (retried) or a
    :class:`MailRefusedError`, with the original exception suppressed, so no
    traceback quotes the recipient. A lost or refused connection stays as
    raised: it is retried, and names only the server.
    """
    try:
        _exchange(email, settings)
    except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError):
        raise
    except smtplib.SMTPRecipientsRefused as error:
        codes = sorted({code for code, _ in error.recipients.values()})
        if codes and all(400 <= code < 500 for code in codes):
            raise TransientMailError(f"the mail server answered {codes[0]}") from None
        raise MailRefusedError(f"SMTPRecipientsRefused {codes}") from None
    except smtplib.SMTPResponseException as error:
        if 400 <= error.smtp_code < 500:
            raise TransientMailError(f"the mail server answered {error.smtp_code}") from None
        raise MailRefusedError(f"{type(error).__name__} {error.smtp_code}") from None
    except smtplib.SMTPException as error:
        raise MailRefusedError(type(error).__name__) from None


def _exchange(email: EmailMessage, settings: Settings) -> None:
    host = settings.mail_smtp_host
    assert host is not None  # Settings refuses smtp without a host
    timeout = settings.mail_smtp_timeout_seconds
    context = ssl.create_default_context()
    client: smtplib.SMTP
    if settings.mail_smtp_security == "tls":
        client = smtplib.SMTP_SSL(host, settings.mail_smtp_port, timeout=timeout, context=context)
    else:
        client = smtplib.SMTP(host, settings.mail_smtp_port, timeout=timeout)
    with client:
        if settings.mail_smtp_security == "starttls":
            client.starttls(context=context)
        if settings.mail_smtp_username is not None and settings.mail_smtp_password is not None:
            client.login(
                settings.mail_smtp_username.get_secret_value(),
                settings.mail_smtp_password.get_secret_value(),
            )
        client.send_message(email)


async def send(message: MailMessage) -> None:
    """Send ``message`` with the configured transport.

    Raises :class:`MailDisabledError` when mail is off. For SMTP, a 4xx reply
    becomes :class:`TransientMailError`, which the mail job retries, and any
    other SMTP failure :class:`MailRefusedError`; a network error is raised as
    it is (see :func:`_send_smtp`).
    """
    settings = get_settings()
    transport = settings.mail_transport
    if transport == "disabled":
        logger.warning("mail is disabled (LIBRARY_MAIL_TRANSPORT): a %s was not sent", message.kind)
        raise MailDisabledError("mail is disabled")
    if transport == "memory":
        MEMORY_OUTBOX.append(message)
        logger.info("mail: a %s was kept in memory", message.kind)
        return
    assert settings.mail_from is not None  # Settings refuses smtp without a sender
    await asyncio.to_thread(_send_smtp, build_email(message, settings.mail_from), settings)
    logger.info("mail: a %s was sent", message.kind)
