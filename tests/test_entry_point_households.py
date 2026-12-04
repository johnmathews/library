"""The CLI, the consume folder and the email poll each work in a household.

Besides requests and jobs, three entry points write rows: the operator's CLI,
the consume-folder watcher and the email poll (MCP has its own file,
``tests/test_mcp_households.py``). Each must say which household it works
in: with none set, the ``household_id`` default (migration 0082) refuses a
row that does not name one. The tests here show that none of them writes
such a row (docs/architecture.md §1.5.2, "Other entry points").

Household 2 is inserted directly as the owner. Nothing filters by household
yet, so the tests read every row back from the owner's connection.
"""

import asyncio
import hashlib
import logging
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from procrastinate.testing import InMemoryConnector
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

import library.cli as cli_module
import library.facets.seed as facet_seed
from library import consume, db, email_ingest, tenancy, worker
from library.cli import app
from library.config import Settings, get_settings
from library.consume import ConsumeWatcher
from library.email_ingest import EmailPollSummary, poll_mailbox_async
from library.jobs import job_app
from library.models import Document, DocumentSource, Sender
from tests.conftest import _fetch_all, fetch_all
from tests.test_auth import _execute_sql
from tests.test_cli import _unstyled
from tests.test_email_ingest import (
    FakeMailBox,
    mail_message,
    make_raw_mail,
)

# Each entry point here must set its own household: the suite's test-side
# household 1 (tests/conftest.py) must not stand in for one it forgot.
pytestmark = [pytest.mark.integration, pytest.mark.no_test_household]

runner = CliRunner()

#: A household id no test creates: the sequence would take a long time to reach it.
MISSING_HOUSEHOLD = 987_654


def _pdf() -> bytes:
    """Unique, sniffable-as-PDF content (the API test database is shared)."""
    return b"%PDF-1.4\n% " + uuid.uuid4().hex.encode() + b"\n%%EOF\n"


async def _insert_document(database_url: str, household_id: int, **fields: Any) -> int:
    """A document in ``household_id``, inserted as the owner."""
    marker = uuid.uuid4().hex
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            values: dict[str, Any] = {
                "household_id": household_id,
                "sha256": hashlib.sha256(marker.encode()).hexdigest(),
                "mime_type": "application/pdf",
                "source": DocumentSource.UPLOAD,
                "original_filename": f"{marker}.pdf",
            }
            values.update(fields)
            document = Document(**values)
            session.add(document)
            await session.commit()
            return document.id
    finally:
        await engine.dispose()


async def _where_am_i(session: AsyncSession) -> tuple[str, str | None, bool, int | None]:
    """The role, the Postgres household setting, the system mark and the context."""
    row = (
        await session.execute(
            text("SELECT current_user, current_setting('app.household_id', true)")
        )
    ).one()
    return (
        str(row[0]),
        row[1] or None,
        bool(session.info.get("system")),
        tenancy.current_household.get(),
    )


# ----------------------------------------------------------------------- CLI


@pytest.fixture
def cli_roles(
    api_database_url: str,
    app_database_url: str,
    system_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[str]:
    """The CLI's two URLs on the two runtime roles, as in a compose deployment."""
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    get_settings.cache_clear()
    yield api_database_url
    get_settings.cache_clear()


@pytest.fixture
def no_process_wide_engines(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any use of the process-wide engines and session factories.

    Each CLI command runs in an ``asyncio.run`` loop of its own, and asyncpg
    connections belong to the loop that opened them, so a cached engine must
    never carry a connection from one command to the next. The CLI builds an
    engine for each command instead.
    """

    def refuse(*args: object, **kwargs: object) -> Any:
        raise AssertionError("the CLI used a process-wide engine")

    for module in (db, tenancy):
        for name in (
            "get_engine",
            "get_system_engine",
            "get_sessionmaker",
            "get_system_sessionmaker",
        ):
            if hasattr(module, name):
                monkeypatch.setattr(module, name, refuse)


@pytest.fixture
def seed_spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str | None, bool, int | None]]:
    """Record where ``label-archive`` seeds the vocabulary from."""
    seen: list[tuple[str, str | None, bool, int | None]] = []
    real = facet_seed.seed_vocabulary

    async def spy(session: AsyncSession) -> int:
        seen.append(await _where_am_i(session))
        return await real(session)

    monkeypatch.setattr(facet_seed, "seed_vocabulary", spy)
    return seen


def _facet_households(database_url: str) -> list[object]:
    return [row[0] for row in fetch_all(database_url, "SELECT DISTINCT household_id FROM facets")]


def test_a_household_command_works_in_the_household_it_names(
    cli_roles: str,
    second_household: int,
    seed_spy: list[tuple[str, str | None, bool, int | None]],
    no_process_wide_engines: None,
) -> None:
    """``label-archive --household 2`` seeds household 2's vocabulary, as the app role."""
    result = runner.invoke(app, ["label-archive", "--household", str(second_household)])

    assert result.exit_code == 0, result.output
    assert seed_spy == [("library_app", str(second_household), False, second_household)]
    assert _facet_households(cli_roles) == [second_household]


def test_a_household_command_refuses_a_household_that_does_not_exist(
    cli_roles: str, seed_spy: list[tuple[str, str | None, bool, int | None]]
) -> None:
    result = runner.invoke(app, ["label-archive", "--household", str(MISSING_HOUSEHOLD)])

    assert result.exit_code == 1, result.output
    assert (
        f"error: there is no household {MISSING_HOUSEHOLD}, so there is nothing to work in. "
        "Pass --household with the id of an existing household." in result.output
    )
    assert seed_spy == []
    assert _facet_households(cli_roles) == []


@pytest.mark.parametrize(
    "command",
    [
        ["import", "paperless"],
        ["label-archive"],
        ["recipients"],
        ["eval-disclosure"],
        ["eval-recall"],
    ],
    ids=lambda command: "-".join(command),
)
def test_every_household_command_offers_household_with_its_default(command: list[str]) -> None:
    result = runner.invoke(app, [*command, "--help"])

    assert result.exit_code == 0, result.output
    output = " ".join(_unstyled(result.output).replace("│", " ").split())
    assert "--household" in output
    assert "Default 1, the instance's first household" in output


def test_an_operator_command_runs_on_a_system_session_and_queues_each_documents_household(
    cli_roles: str,
    second_household: int,
    monkeypatch: pytest.MonkeyPatch,
    no_process_wide_engines: None,
) -> None:
    """``backfill-embeddings`` spans households: system role, no household, per-document jobs."""
    first = asyncio.run(_insert_document(cli_roles, 1, ocr_text="text in household one"))
    second = asyncio.run(
        _insert_document(cli_roles, second_household, ocr_text="text in household two")
    )
    seen: list[tuple[str, str | None, bool, int | None]] = []
    real = cli_module.defer_for_document

    async def spy(task: Any, *, document_id: int, session: AsyncSession, **kwargs: Any) -> int:
        seen.append(await _where_am_i(session))
        return await real(task, document_id=document_id, session=session, **kwargs)

    monkeypatch.setattr(cli_module, "defer_for_document", spy)
    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill-embeddings"])

    assert result.exit_code == 0, result.output
    assert set(seen) == {("library_system", None, True, None)}
    queued = {
        job["args"]["document_id"]: job["args"].get("household_id")
        for job in connector.jobs.values()
        if job["task_name"] == "library.jobs.embed_document"
    }
    assert queued == {first: 1, second: second_household}


def test_a_rolled_back_command_works_in_its_household_through_every_savepoint(
    cli_roles: str, second_household: int, no_process_wide_engines: None
) -> None:
    """``_run_rolled_back`` (eval-disclosure, eval-recall) keeps the household past a commit.

    The session is joined to an outer transaction with savepoints, so each
    ``commit()`` releases a savepoint and the next statement begins another:
    the ``after_begin`` listener must hand the household over each time.
    """
    name = f"rolled-back-{uuid.uuid4().hex}"

    async def operation(session: AsyncSession) -> tuple[Any, ...]:
        before = await _where_am_i(session)
        sender = Sender(name=name)
        session.add(sender)
        await session.flush()
        await session.commit()  # releases the savepoint, never the outer transaction
        after = await _where_am_i(session)
        return before, after, sender.household_id

    before, after, sender_household = cli_module._run_rolled_back(second_household, operation)

    expected = ("library_app", str(second_household), False, second_household)
    assert before == expected
    assert after == expected
    assert sender_household == second_household
    assert fetch_all(cli_roles, "SELECT id FROM senders WHERE name = :n", n=name) == []


def test_a_household_command_writes_only_rows_with_a_household(cli_roles: str) -> None:
    """A row written with no household would be refused; none is written so."""

    result = runner.invoke(app, ["label-archive"])

    assert result.exit_code == 0, result.output
    assert _facet_households(cli_roles) == [1]


def test_user_add_puts_the_member_and_their_recipient_in_the_household_named(
    cli_roles: str,
) -> None:
    """An operator command on a system session names the household of what it writes."""
    username = f"cli-{uuid.uuid4().hex[:12]}"

    result = runner.invoke(
        app,
        [
            "user",
            "add",
            username,
            "--display-name",
            f"Strict {username}",
            "--household",
            "1",
            "--password-stdin",
        ],
        input="a long enough password for the test\n",
    )

    assert result.exit_code == 0, result.output
    assert fetch_all(
        cli_roles,
        "SELECT m.household_id, r.household_id FROM users u "
        "JOIN household_memberships m ON m.user_id = u.id "
        "JOIN recipients r ON r.user_id = u.id WHERE u.username = :u",
        u=username,
    ) == [(1, 1)]


# ------------------------------------------------------------- consume folder


@pytest.fixture
async def app_engine(app_database_url: str) -> AsyncIterator[AsyncEngine]:
    """The app role, as the worker's watcher connects."""
    engine = create_async_engine(app_database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
def consume_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[int], Settings]:
    """Settings for a consume folder under ``tmp_path`` filing into a household."""
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()

    def build(household_id: int) -> Settings:
        return Settings(
            consume_dir=tmp_path / "consume",
            consume_stability_s=0.05,
            consume_household_id=household_id,
        )

    return build


@pytest.fixture
def ingest_spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str | None, bool, int | None]]:
    """Record where the consume watcher's ``ingest_file`` runs."""
    seen: list[tuple[str, str | None, bool, int | None]] = []
    real = consume.ingest_file

    async def spy(session: AsyncSession, **kwargs: Any) -> Any:
        seen.append(await _where_am_i(session))
        return await real(session, **kwargs)

    monkeypatch.setattr(consume, "ingest_file", spy)
    return seen


async def _consume_one(watcher: ConsumeWatcher, settings: Settings) -> str:
    """Drop one PDF in the folder and process it; its filename."""
    assert settings.consume_dir is not None
    settings.consume_dir.mkdir(parents=True, exist_ok=True)
    name = f"scan-{uuid.uuid4().hex[:8]}.pdf"
    (settings.consume_dir / name).write_bytes(_pdf())
    await watcher.process_path(settings.consume_dir / name)
    return name


async def _households_of_document(database_url: str, filename: str) -> dict[str, list[object]]:
    """The household of the document named ``filename`` and of its events."""
    documents = await _fetch_all(
        database_url,
        "SELECT id, household_id FROM documents WHERE original_filename = :f",
        f=filename,
    )
    assert len(documents) == 1, documents
    document_id, household_id = documents[0]
    events = await _fetch_all(
        database_url,
        "SELECT DISTINCT household_id FROM ingestion_events WHERE document_id = :id",
        id=document_id,
    )
    return {"document": [household_id], "events": [row[0] for row in events]}


async def test_the_consume_folder_files_into_its_configured_household(
    api_database_url: str,
    app_engine: AsyncEngine,
    consume_settings: Callable[[int], Settings],
    ingest_spy: list[tuple[str, str | None, bool, int | None]],
    second_household: int,
    job_connector: InMemoryConnector,
) -> None:
    settings = consume_settings(second_household)
    watcher = ConsumeWatcher.from_settings(
        settings, async_sessionmaker(app_engine, expire_on_commit=False)
    )

    name = await _consume_one(watcher, settings)

    assert ingest_spy == [("library_app", str(second_household), False, second_household)]
    assert await _households_of_document(api_database_url, name) == {
        "document": [second_household],
        "events": [second_household],
    }
    assert [job["args"]["household_id"] for job in job_connector.jobs.values()] == [
        second_household
    ]


async def test_the_consume_folder_is_not_watched_without_its_household(
    app_engine: AsyncEngine,
    consume_settings: Callable[[int], Settings],
    ingest_spy: list[tuple[str, str | None, bool, int | None]],
) -> None:
    settings = consume_settings(MISSING_HOUSEHOLD)
    assert settings.consume_dir is not None
    settings.consume_dir.mkdir(parents=True)
    dropped = settings.consume_dir / f"scan-{uuid.uuid4().hex[:8]}.pdf"
    dropped.write_bytes(_pdf())
    watcher = ConsumeWatcher.from_settings(
        settings, async_sessionmaker(app_engine, expire_on_commit=False)
    )

    with pytest.raises(consume.ConsumeHouseholdError) as raised:
        await asyncio.wait_for(watcher.run(asyncio.Event()), timeout=10)

    assert str(raised.value) == (
        f"the consume folder is not watched: LIBRARY_CONSUME_HOUSEHOLD_ID is "
        f"{MISSING_HOUSEHOLD}, and there is no household {MISSING_HOUSEHOLD}. Set it to "
        "the id of an existing household and restart the worker."
    )
    assert ingest_spy == []
    assert dropped.exists()


async def test_the_consume_folder_runs_with_strict_on(
    api_database_url: str,
    app_engine: AsyncEngine,
    consume_settings: Callable[[int], Settings],
    monkeypatch: pytest.MonkeyPatch,
    job_connector: InMemoryConnector,
) -> None:
    settings = consume_settings(1)
    watcher = ConsumeWatcher.from_settings(
        settings, async_sessionmaker(app_engine, expire_on_commit=False)
    )

    name = await _consume_one(watcher, settings)

    assert await _households_of_document(api_database_url, name) == {
        "document": [1],
        "events": [1],
    }


# ---------------------------------------------------------------- email poll


@pytest.fixture
async def system_factory(
    system_database_url: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """System sessions on the system role, as the poll task opens them."""
    engine = create_async_engine(system_database_url)
    yield async_sessionmaker(engine, expire_on_commit=False, info={"system": True})
    await engine.dispose()


@pytest.fixture
def mail_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    target = tmp_path / "data"
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(target))
    get_settings.cache_clear()
    yield target
    get_settings.cache_clear()


def _mailbox() -> tuple[FakeMailBox, str]:
    """One message from an allowed sender with a PDF, one from a stranger; the PDF's name."""
    name = f"invoice-{uuid.uuid4().hex[:8]}.pdf"
    allowed = make_raw_mail(
        from_addr="Jane Voorbeeld <jane@example.org>",
        subject="Energy invoice",
        attachments=[(name, _pdf(), "application", "pdf")],
    )
    stranger = make_raw_mail(
        from_addr="someone@example.net",
        subject="Hello",
        attachments=[(f"other-{uuid.uuid4().hex[:8]}.pdf", _pdf(), "application", "pdf")],
    )
    return FakeMailBox([mail_message(allowed, uid="1"), mail_message(stranger, uid="2")]), name


async def _poll(
    household_id: int,
    session_factory: async_sessionmaker[AsyncSession],
    mailbox: FakeMailBox,
) -> EmailPollSummary:
    settings = Settings(
        email_host="imap.example.test",
        email_allowed_senders=["jane@example.org"],
        email_household_id=household_id,
    )
    return await poll_mailbox_async(settings, session_factory, mailbox_factory=lambda: mailbox)


async def test_the_email_poll_files_each_message_in_its_configured_household(
    api_database_url: str,
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    second_household: int,
    job_connector: InMemoryConnector,
) -> None:
    """Documents, events, the held row and their jobs all land in household 2."""
    mailbox, name = _mailbox()

    summary = await _poll(second_household, system_factory, mailbox)

    assert (summary.attachments_ingested, summary.messages_held) == (1, 1)
    assert await _households_of_document(api_database_url, name) == {
        "document": [second_household],
        "events": [second_household],
    }
    assert await _fetch_all(api_database_url, "SELECT household_id FROM held_emails") == [
        (second_household,)
    ]
    assert [job["args"]["household_id"] for job in job_connector.jobs.values()] == [
        second_household
    ]


async def test_the_email_poll_writes_each_message_inside_its_household_on_system_sessions(
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    second_household: int,
    job_connector: InMemoryConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The poll stays on the system role; each message's work runs in the household.

    The system session hands that household to Postgres (migration 0082's
    release), so a row it writes without a ``household_id`` takes it through
    the column's database default, as one written by the old Python-side
    default did.
    """
    seen: list[tuple[str, str | None, bool, int | None]] = []
    real = email_ingest.ingest_file

    async def spy(session: AsyncSession, **kwargs: Any) -> Any:
        seen.append(await _where_am_i(session))
        return await real(session, **kwargs)

    monkeypatch.setattr(email_ingest, "ingest_file", spy)
    mailbox, _ = _mailbox()

    await _poll(second_household, system_factory, mailbox)

    assert seen == [("library_system", str(second_household), True, second_household)]


async def test_the_email_poll_leaves_the_mailbox_alone_without_its_household(
    api_database_url: str,
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mailbox, _ = _mailbox()

    with caplog.at_level(logging.ERROR, logger="library.email_ingest"):
        summary = await _poll(MISSING_HOUSEHOLD, system_factory, mailbox)

    assert summary == EmailPollSummary()
    assert mailbox.moved == []
    assert len(mailbox.messages) == 2
    assert await _fetch_all(api_database_url, "SELECT id FROM documents") == []
    assert (
        f"email poll skipped: LIBRARY_EMAIL_HOUSEHOLD_ID is {MISSING_HOUSEHOLD}, and there is "
        f"no household {MISSING_HOUSEHOLD}. Set it to the id of an existing household."
    ) in caplog.messages


async def test_the_email_poll_leaves_the_mailbox_alone_while_its_household_is_erased(
    api_database_url: str,
    second_household: int,
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Mail stops filing into a household from the moment it is marked for erasure."""
    await _execute_sql(
        api_database_url,
        "UPDATE households SET erasing_at = now() WHERE id = :h",
        h=second_household,
    )
    mailbox, _ = _mailbox()

    with caplog.at_level(logging.ERROR, logger="library.email_ingest"):
        summary = await _poll(second_household, system_factory, mailbox)

    assert summary == EmailPollSummary()
    assert mailbox.moved == []
    assert await _fetch_all(api_database_url, "SELECT id FROM documents") == []
    assert (
        f"email poll skipped: household {second_household}, which LIBRARY_EMAIL_HOUSEHOLD_ID "
        "names, is being erased. Point it at another household."
    ) in caplog.messages


async def test_the_email_poll_runs_with_strict_on(
    api_database_url: str,
    system_factory: async_sessionmaker[AsyncSession],
    mail_data_dir: Path,
    job_connector: InMemoryConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mailbox, name = _mailbox()

    summary = await _poll(1, system_factory, mailbox)

    assert (summary.attachments_ingested, summary.messages_held) == (1, 1)
    assert await _households_of_document(api_database_url, name) == {
        "document": [1],
        "events": [1],
    }
    assert await _fetch_all(api_database_url, "SELECT household_id FROM held_emails") == [(1,)]


async def test_the_worker_logs_a_missing_consume_household_in_one_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The refusal is configuration to fix, so it is logged without a traceback."""

    async def refuse() -> None:
        raise consume.ConsumeHouseholdError("the consume folder is not watched: because")

    task = asyncio.create_task(refuse())
    with pytest.raises(consume.ConsumeHouseholdError):
        await task
    with caplog.at_level(logging.ERROR, logger="library.worker"):
        worker._log_watcher_exit(task)

    assert [(record.getMessage(), record.exc_info) for record in caplog.records] == [
        ("the consume folder is not watched: because", None)
    ]
