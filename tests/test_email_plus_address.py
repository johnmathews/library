"""Mail is filed in the household whose plus-address it was delivered to (plan W27).

With ``LIBRARY_EMAIL_ADDRESS`` set, the token in the address the receiving
server delivered to picks the household, before the allowlist and before any
model call. ``From:`` picks nothing. An unknown, expired or ambiguous token,
the bare dropbox, and a household being erased all send the message to the
Rejected folder: never to another household, never dropped.
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from procrastinate.testing import InMemoryConnector
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from library import email_ingest
from library.config import Settings, get_settings
from library.email_ingest import EmailPollSummary, ingest_held_email_async, poll_mailbox_async
from library.email_routing import token_hash
from library.households import email_in
from library.tenancy import household_context
from tests.test_email_ingest import FakeMailBox, mail_message

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("created_households")]

DROPBOX: str = "dropbox@example.com"
REJECTED: str = "Library/Rejected"
HELD: str = "Library/Held"
PROCESSED: str = "Library/Processed"
TOKEN_A: str = "a" * 26
TOKEN_B: str = "b" * 26
TOKEN_C: str = "c" * 26
SENDER_A: str = "member-a@example.org"
SENDER_B: str = "member-b@example.org"
SECRET_KEY: str = Fernet.generate_key().decode()


def _address(token: str) -> str:
    return f"dropbox+{token}@example.com"


def _pdf() -> bytes:
    return b"%PDF-1.4\n% " + uuid.uuid4().hex.encode() + b"\n%%EOF\n"


def _mail(
    *,
    sender: str,
    to: str,
    delivered_to: str | None = None,
    message_id: str | None = None,
    subject: str = "Secret subject line",
) -> tuple[bytes, str]:
    """A mail with one PDF attachment; the raw bytes and the attachment's name."""
    name = f"probe-{uuid.uuid4().hex[:10]}.pdf"
    message = EmailMessage()
    if delivered_to is not None:
        message["Delivered-To"] = delivered_to
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = message_id or f"<{uuid.uuid4().hex}@example.org>"
    message.set_content("see attached")
    message.add_attachment(_pdf(), maintype="application", subtype="pdf", filename=name)
    return message.as_bytes(), name


def _box(*raws: bytes) -> FakeMailBox:
    return FakeMailBox([mail_message(raw, uid=str(i)) for i, raw in enumerate(raws, 1)])


def _uids(mailbox: FakeMailBox, folder: str) -> list[str]:
    return sorted(str(message.uid) for message in mailbox.folders.get(folder, []))


@pytest.fixture
def mail_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    yield tmp_path / "data"
    get_settings.cache_clear()


@pytest.fixture
async def system_factory(
    system_database_url: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(system_database_url)
    yield async_sessionmaker(engine, expire_on_commit=False, info={"system": True})
    await engine.dispose()


@pytest.fixture
async def connector() -> AsyncIterator[InMemoryConnector]:
    from library.jobs import job_app

    memory = InMemoryConnector()
    with job_app.replace_connector(memory):
        async with job_app.open_async():
            yield memory


async def _owner(database_url: str, statement: str, **params: Any) -> list[Any]:
    """One statement as the owner (no row-level security), committed."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(statement), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


async def _new_household(database_url: str) -> int:
    [(household_id,)] = await _owner(
        database_url,
        "INSERT INTO households (name) VALUES (:n) RETURNING id",
        n=f"Mail {uuid.uuid4().hex[:8]}",
    )
    return int(household_id)


def _settings(operator_household: int, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "email_host": "imap.example.test",
        "email_address": DROPBOX,
        "secret_key": SECRET_KEY,
        "email_household_id": operator_household,
        "email_allowed_senders": [],
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


async def _set_up(
    database_url: str,
    household_id: int,
    *,
    token: str,
    senders: list[str],
    settings: Settings,
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            await email_in.rotate_token(session, household_id, settings, adopt=token)
            await email_in.replace_senders(session, household_id, senders)
            await session.commit()
    finally:
        await engine.dispose()


@pytest.fixture
async def two(
    api_database_url: str,
) -> tuple[int, int, Settings]:
    """Households A and B, each with its token and one allowed sender; A is the operator's."""
    a = await _new_household(api_database_url)
    b = await _new_household(api_database_url)
    settings = _settings(a)
    await _set_up(api_database_url, a, token=TOKEN_A, senders=[SENDER_A], settings=settings)
    await _set_up(api_database_url, b, token=TOKEN_B, senders=[SENDER_B], settings=settings)
    return a, b, settings


async def _filed_in(database_url: str, name: str) -> list[int]:
    rows = await _owner(
        database_url, "SELECT household_id FROM documents WHERE original_filename = :n", n=name
    )
    return sorted(int(row[0]) for row in rows)


async def _held_in(database_url: str, message_id: str) -> list[tuple[int, str]]:
    rows = await _owner(
        database_url,
        "SELECT household_id, verdict FROM held_emails WHERE message_id = :m",
        m=message_id,
    )
    return sorted((int(row[0]), str(row[1])) for row in rows)


async def _poll(
    settings: Settings, factory: async_sessionmaker[AsyncSession], mailbox: FakeMailBox
) -> EmailPollSummary:
    return await poll_mailbox_async(settings, factory, mailbox_factory=lambda: mailbox)


# ----------------------------------------------------------------- routing


async def test_mail_to_each_address_is_filed_in_its_own_household(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
) -> None:
    a, b, settings = two
    to_a, name_a = _mail(sender=SENDER_A, to=_address(TOKEN_A), delivered_to=_address(TOKEN_A))
    to_b, name_b = _mail(sender=SENDER_B, to=_address(TOKEN_B), delivered_to=_address(TOKEN_B))
    mailbox = _box(to_a, to_b)

    summary = await _poll(settings, system_factory, mailbox)

    assert summary.attachments_ingested == 2, summary
    assert await _filed_in(api_database_url, name_a) == [a]
    assert await _filed_in(api_database_url, name_b) == [b]
    assert sorted(job["args"]["household_id"] for job in connector.jobs.values()) == sorted([a, b])
    assert _uids(mailbox, PROCESSED) == ["1", "2"]


async def test_the_routing_log_names_the_token_row_never_its_hash(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An adopted tag is chosen by a person: a hash of it in the log could be guessed back."""
    a, _, settings = two
    [(row,)] = await _owner(
        api_database_url,
        "SELECT id FROM household_email_tokens WHERE household_id = :h AND state = 'active'",
        h=a,
    )
    raw, _ = _mail(sender=SENDER_A, to=_address(TOKEN_A), delivered_to=_address(TOKEN_A))
    unknown, _ = _mail(sender=SENDER_A, to=_address(TOKEN_C), delivered_to=_address(TOKEN_C))

    with caplog.at_level(logging.INFO, logger="library.email_ingest"):
        await _poll(settings, system_factory, _box(raw, unknown))

    assert f"routed to household {a} (by Delivered-To, token {row})" in caplog.text
    assert "routes to no household (unknown_token, by Delivered-To)" in caplog.text
    for tag in (TOKEN_A, TOKEN_C):
        assert token_hash(tag)[:8] not in caplog.text


async def test_delivered_to_wins_over_to(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
) -> None:
    """Delivered to A, naming B in To:: it is A's."""
    a, _, settings = two
    raw, name = _mail(sender=SENDER_A, to=_address(TOKEN_B), delivered_to=_address(TOKEN_A))

    await _poll(settings, system_factory, _box(raw))

    assert await _filed_in(api_database_url, name) == [a]


async def test_a_spoofed_from_picks_no_household(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """B's sender on A's address stays in A, held; no token at all goes nowhere."""
    a, b, settings = two
    to_a_from_b, name_ab = _mail(
        sender=SENDER_B, to=_address(TOKEN_A), delivered_to=_address(TOKEN_A)
    )
    bare_from_b, name_bare = _mail(sender=SENDER_B, to=DROPBOX, delivered_to=DROPBOX)
    mailbox = _box(to_a_from_b, bare_from_b)

    with caplog.at_level(logging.DEBUG, logger="library"):
        await _poll(settings, system_factory, mailbox)

    assert await _filed_in(api_database_url, name_ab) == []
    assert await _filed_in(api_database_url, name_bare) == []
    held = await _owner(api_database_url, "SELECT household_id, verdict FROM held_emails")
    assert [(int(h), str(v)) for h, v in held] == [(a, "sender_unknown")]
    assert _uids(mailbox, HELD) == ["1"]
    assert _uids(mailbox, REJECTED) == ["2"]
    assert b not in {int(row[0]) for row in held}
    # The hold names no sender in its reason, which goes into the logged trace.
    assert SENDER_B not in caplog.text


@pytest.mark.parametrize(
    "delivered_to",
    [
        _address("c" * 26),  # unknown token
        DROPBOX,  # the bare dropbox
        f"{_address(TOKEN_A)}, {_address(TOKEN_B)}",  # ambiguous
        "someone@example.net",  # not addressed to the dropbox at all
    ],
)
async def test_mail_that_names_no_one_household_is_rejected_before_any_model_call(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    delivered_to: str,
) -> None:
    _, _, settings = two
    settings = settings.model_copy(
        update={"email_label_enabled": True, "anthropic_api_key": SecretStr("sk-test")}
    )
    labelled: list[object] = []

    async def label(*args: object) -> object:
        labelled.append(args)
        raise AssertionError("the label pass ran for a rejected message")

    monkeypatch.setattr(email_ingest, "_label_email_on_loop", label)
    raw, name = _mail(sender=SENDER_A, to=delivered_to, delivered_to=delivered_to)
    mailbox = _box(raw)

    with caplog.at_level(logging.DEBUG, logger="library"):
        summary = await _poll(settings, system_factory, mailbox)

    assert labelled == []
    assert summary.messages_rejected == 1, summary
    assert _uids(mailbox, REJECTED) == ["1"]
    assert await _filed_in(api_database_url, name) == []
    assert await _owner(api_database_url, "SELECT 1 FROM held_emails") == []
    for secret in ("Secret subject line", SENDER_A, TOKEN_A, TOKEN_B, "c" * 26):
        assert secret not in caplog.text


async def test_a_household_being_erased_takes_no_mail(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
) -> None:
    """Its mail goes to Rejected, not to the operator's household, and nothing is filed."""
    _, b, settings = two
    await _owner(api_database_url, "UPDATE households SET erasing_at = now() WHERE id = :b", b=b)
    raw, name = _mail(sender=SENDER_B, to=_address(TOKEN_B), delivered_to=_address(TOKEN_B))
    mailbox = _box(raw)

    await _poll(settings, system_factory, mailbox)

    assert _uids(mailbox, REJECTED) == ["1"]
    assert await _filed_in(api_database_url, name) == []


async def test_a_gone_household_s_old_address_is_rejected(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
) -> None:
    _, b, settings = two
    for table in ("household_email_senders", "household_email_tokens"):
        await _owner(api_database_url, f"DELETE FROM {table} WHERE household_id = :b", b=b)
    raw, name = _mail(sender=SENDER_B, to=_address(TOKEN_B), delivered_to=_address(TOKEN_B))
    mailbox = _box(raw)

    await _poll(settings, system_factory, mailbox)

    assert _uids(mailbox, REJECTED) == ["1"]
    assert await _filed_in(api_database_url, name) == []


async def test_the_poll_waits_until_the_operator_s_household_has_its_address(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Between setting LIBRARY_EMAIL_ADDRESS and ``--adopt``, mail to the old address waits.

    Polled then, it would be rejected: no household has that tag yet.
    """
    a, _, _ = two
    operator = await _new_household(api_database_url)
    settings = _settings(operator)
    raw, name = _mail(sender=SENDER_A, to=_address(TOKEN_A), delivered_to=_address(TOKEN_A))
    mailbox = _box(raw)

    with caplog.at_level(logging.WARNING, logger="library.email_ingest"):
        waited = await _poll(settings, system_factory, mailbox)

    assert waited == EmailPollSummary()
    assert _uids(mailbox, "INBOX") == ["1"]
    assert mailbox.moved == []
    assert f"household {operator} has no mail-in address yet" in caplog.text
    assert f"library household email-token --household {operator}" in caplog.text

    await _set_up(api_database_url, operator, token=TOKEN_C, senders=[], settings=settings)
    await _poll(settings, system_factory, mailbox)
    assert await _filed_in(api_database_url, name) == [a]


async def test_a_rotated_address_works_through_its_grace_period_and_not_after(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, _, settings = two
    engine = create_async_engine(api_database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            await email_in.rotate_token(session, a, settings)
            await session.commit()
    finally:
        await engine.dispose()

    during, name_during = _mail(
        sender=SENDER_A, to=_address(TOKEN_A), delivered_to=_address(TOKEN_A)
    )
    await _poll(settings, system_factory, _box(during))
    assert await _filed_in(api_database_url, name_during) == [a]

    later = datetime.now(UTC) + email_in.GRACE + timedelta(minutes=1)
    monkeypatch.setattr(email_in, "_now", lambda: later)
    after, name_after = _mail(sender=SENDER_A, to=_address(TOKEN_A), delivered_to=_address(TOKEN_A))
    mailbox = _box(after)
    await _poll(settings, system_factory, mailbox)
    assert await _filed_in(api_database_url, name_after) == []
    assert _uids(mailbox, REJECTED) == ["1"]


async def test_the_same_message_to_two_households_is_held_in_each(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
) -> None:
    """One Message-ID, delivered once to each address: two held rows, one per household."""
    a, b, settings = two
    message_id = f"<both-{uuid.uuid4().hex}@example.net>"
    to_a, _ = _mail(
        sender="stranger@example.net",
        to=f"{_address(TOKEN_A)}, {_address(TOKEN_B)}",
        delivered_to=_address(TOKEN_A),
        message_id=message_id,
    )
    to_b, _ = _mail(
        sender="stranger@example.net",
        to=f"{_address(TOKEN_A)}, {_address(TOKEN_B)}",
        delivered_to=_address(TOKEN_B),
        message_id=message_id,
    )

    await _poll(settings, system_factory, _box(to_a, to_b))

    assert await _held_in(api_database_url, message_id) == [
        (a, "sender_unknown"),
        (b, "sender_unknown"),
    ]


async def test_ingest_anyway_takes_only_the_copy_delivered_to_its_household(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
) -> None:
    """Both copies sit in Held; B's override files B's copy, in B, and leaves A's held."""
    _, b, settings = two
    message_id = f"<both-{uuid.uuid4().hex}@example.net>"
    copies = [
        _mail(
            sender="stranger@example.net",
            to=f"{_address(TOKEN_A)}, {_address(TOKEN_B)}",
            delivered_to=_address(token),
            message_id=message_id,
        )
        for token in (TOKEN_A, TOKEN_B)
    ]
    mailbox = _box(*(raw for raw, _ in copies))
    await _poll(settings, system_factory, mailbox)
    [(held_b,)] = await _owner(
        api_database_url,
        "SELECT id FROM held_emails WHERE household_id = :b AND message_id = :m",
        b=b,
        m=message_id,
    )

    with household_context(b):
        await ingest_held_email_async(
            settings, system_factory, int(held_b), None, mailbox_factory=lambda: mailbox
        )

    assert await _filed_in(api_database_url, copies[1][1]) == [b]
    assert await _filed_in(api_database_url, copies[0][1]) == []
    assert _uids(mailbox, HELD) == ["1"]
    assert _uids(mailbox, PROCESSED) == ["2"]


async def test_held_mail_can_be_ingested_after_its_address_is_rotated_out_twice(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
) -> None:
    """The held copy was routed by a token long gone: it is still the household's own."""
    _, b, settings = two
    message_id = f"<rotated-{uuid.uuid4().hex}@example.net>"
    raw, name = _mail(
        sender="stranger@example.net",
        to=_address(TOKEN_B),
        delivered_to=_address(TOKEN_B),
        message_id=message_id,
    )
    mailbox = _box(raw)
    await _poll(settings, system_factory, mailbox)
    [(held,)] = await _owner(
        api_database_url,
        "SELECT id FROM held_emails WHERE household_id = :b AND message_id = :m",
        b=b,
        m=message_id,
    )
    engine = create_async_engine(api_database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            await email_in.rotate_token(session, b, settings)
            await session.commit()
        past_grace = datetime.now(UTC) + email_in.GRACE + timedelta(minutes=1)
        async with AsyncSession(engine) as session:
            await email_in.rotate_token(session, b, settings, now=past_grace)
            await session.commit()
    finally:
        await engine.dispose()

    with household_context(b):
        await ingest_held_email_async(
            settings, system_factory, int(held), None, mailbox_factory=lambda: mailbox
        )

    assert await _filed_in(api_database_url, name) == [b]
    assert _uids(mailbox, PROCESSED) == ["1"]


async def test_the_default_owner_owns_unmatched_mail_in_the_operator_s_household_alone(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
) -> None:
    """A member of both households is the default owner; B's mail stays unowned."""
    from tests.conftest import create_user

    a, b, settings = two
    owner = await asyncio.to_thread(create_user, api_database_url)
    for household in (a, b):
        await _owner(
            api_database_url,
            "INSERT INTO household_memberships (household_id, user_id, role) "
            "VALUES (:h, :u, 'member')",
            h=household,
            u=owner.id,
        )
    settings = settings.model_copy(update={"email_default_owner": owner.username})
    to_a, name_a = _mail(sender=SENDER_A, to=_address(TOKEN_A), delivered_to=_address(TOKEN_A))
    to_b, name_b = _mail(sender=SENDER_B, to=_address(TOKEN_B), delivered_to=_address(TOKEN_B))

    await _poll(settings, system_factory, _box(to_a, to_b))

    owners = await _owner(
        api_database_url,
        "SELECT original_filename, uploader_id FROM documents WHERE original_filename IN (:a, :b)",
        a=name_a,
        b=name_b,
    )
    assert dict(owners) == {name_a: owner.id, name_b: None}


# --------------------------------------------------------------- allowlist


async def test_the_env_allowlist_counts_for_the_operator_s_household_alone(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
) -> None:
    a, b, settings = two
    settings = settings.model_copy(update={"email_allowed_senders": ["legacy@example.org"]})
    to_a, name_a = _mail(
        sender="legacy@example.org", to=_address(TOKEN_A), delivered_to=_address(TOKEN_A)
    )
    to_b, name_b = _mail(
        sender="legacy@example.org", to=_address(TOKEN_B), delivered_to=_address(TOKEN_B)
    )

    await _poll(settings, system_factory, _box(to_a, to_b))

    assert await _filed_in(api_database_url, name_a) == [a]
    assert await _filed_in(api_database_url, name_b) == []
    held = await _owner(api_database_url, "SELECT household_id FROM held_emails")
    assert [int(row[0]) for row in held] == [b]


async def test_a_self_declared_forwarding_address_does_not_pass_the_allowlist(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
) -> None:
    """A member can type any address into their preferences; it lets nothing in."""
    from tests.conftest import create_user

    a, _, settings = two
    member = await asyncio.to_thread(create_user, api_database_url)
    await _owner(
        api_database_url,
        "INSERT INTO household_memberships (household_id, user_id, role) VALUES (:h, :u, 'member')",
        h=a,
        u=member.id,
    )
    await _owner(
        api_database_url,
        "UPDATE users SET preferences = CAST(:p AS jsonb) WHERE id = :u",
        p='{"notifications": {"email_forward_addresses": ["declared@example.net"]}}',
        u=member.id,
    )
    raw, name = _mail(
        sender="declared@example.net", to=_address(TOKEN_A), delivered_to=_address(TOKEN_A)
    )

    await _poll(settings, system_factory, _box(raw))

    assert await _filed_in(api_database_url, name) == []
    held = await _owner(api_database_url, "SELECT household_id, verdict FROM held_emails")
    assert [(int(h), str(v)) for h, v in held] == [(a, "sender_unknown")]


async def test_only_members_verified_addresses_pass_the_allowlist(
    api_database_url: str, two: tuple[int, int, Settings]
) -> None:
    """A member's address passes once they have proved they receive mail at it.

    Not before (unverified), not another household's member's (non-member),
    not a deactivated account's, and not a viewer's: a viewer files nothing.
    """
    from tests.conftest import create_user

    a, b, settings = two

    async def account(email: str, *, verified: bool, active: bool = True) -> int:
        user = await asyncio.to_thread(create_user, api_database_url)
        await _owner(
            api_database_url,
            "UPDATE users SET email = :e, is_active = :a, "
            "email_verified_at = CASE WHEN :v THEN now() END WHERE id = :u",
            e=email,
            a=active,
            v=verified,
            u=user.id,
        )
        return int(user.id)

    async def join(household: int, user: int, role: str) -> None:
        await _owner(
            api_database_url,
            "INSERT INTO household_memberships (household_id, user_id, role) VALUES (:h, :u, :r)",
            h=household,
            u=user,
            r=role,
        )

    tag = uuid.uuid4().hex[:8]
    verified = f"verified-{tag}@example.org"
    await join(a, await account(verified.upper(), verified=True), "member")
    await join(a, await account(f"unverified-{tag}@example.org", verified=False), "admin")
    await join(a, await account(f"gone-{tag}@example.org", verified=True, active=False), "member")
    await join(a, await account(f"viewer-{tag}@example.org", verified=True), "viewer")
    await join(b, await account(f"elsewhere-{tag}@example.org", verified=True), "owner")

    engine = create_async_engine(api_database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            passing = await email_in.member_addresses(session, a)
            allowed = {
                address: await email_in.sender_allowed(session, a, address, settings)
                for address in (
                    verified,
                    f"unverified-{tag}@example.org",
                    f"gone-{tag}@example.org",
                    f"viewer-{tag}@example.org",
                    f"elsewhere-{tag}@example.org",
                )
            }
    finally:
        await engine.dispose()

    assert [address for address in passing if tag in address] == [verified]
    assert [address for address, ok in allowed.items() if ok] == [verified]


# ----------------------------------------------------------- legacy mode


async def test_without_the_dropbox_address_mail_goes_to_the_operator_s_household_as_before(
    api_database_url: str,
    two: tuple[int, int, Settings],
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    connector: InMemoryConnector,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Deprecated: LIBRARY_EMAIL_ADDRESS unset files everything in LIBRARY_EMAIL_HOUSEHOLD_ID."""
    a, _, settings = two
    settings = settings.model_copy(
        update={"email_address": None, "email_allowed_senders": [SENDER_B]}
    )
    raw, name = _mail(sender=SENDER_B, to=_address(TOKEN_B), delivered_to=_address(TOKEN_B))

    with caplog.at_level(logging.WARNING, logger="library.email_ingest"):
        await _poll(settings, system_factory, _box(raw))

    assert await _filed_in(api_database_url, name) == [a]
    assert "LIBRARY_EMAIL_ADDRESS" in caplog.text


# -------------------------------------------------------------- the token


async def test_a_token_is_stored_hashed_and_encrypted(
    api_database_url: str, two: tuple[int, int, Settings]
) -> None:
    a, _, _ = two
    rows = await _owner(
        api_database_url,
        "SELECT token_hash, ciphertext, state FROM household_email_tokens WHERE household_id = :a",
        a=a,
    )
    [(stored_hash, ciphertext, state)] = rows
    assert (stored_hash, state) == (token_hash(TOKEN_A), "active")
    assert TOKEN_A not in str(ciphertext)
