"""Background jobs carry their household and run in it.

Every job that acts on one household's data names the household in its
arguments (``household_id`` beside ``document_id`` or ``held_email_id``) and
runs its whole body in that household, so the rows it writes take it and each
transaction hands it to Postgres. A job that names no household, or one that
is not its document's, fails closed. The periodic tasks work across households on system
sessions (docs/ingestion.md, "Households in jobs"; docs/jobs-and-notifications.md
§1.2.3).

Household 2 is inserted directly as the owner. Nothing filters by household
yet, so the tests read every row back from the owner's connection.
"""

import hashlib
import inspect
import re
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from library import email_ingest, jobs, tenancy
from library.config import get_settings
from library.models import (
    EMBEDDING_DIM,
    Document,
    DocumentSource,
    DocumentStatus,
    IngestionEvent,
)
from library.ocr import router as ocr_router
from library.ocr.base import OcrResult
from tests.conftest import PROJECT_ROOT, _fetch_all, fetch_all
from tests.test_held_emails_api import _seed_held, seed_held

# Each entry point here must set its own household: the suite's test-side
# household 1 (tests/conftest.py) must not stand in for one it forgot.
pytestmark = [pytest.mark.integration, pytest.mark.no_test_household]

#: The body every household-2 test document carries, and its fake OCR result.
_BODY = "# Heading\n\nA paragraph about the boiler service contract."

#: Every task that acts on one document, and the module function each calls
#: to do its work: the seam the context tests stub to read the household.
_DOCUMENT_TASKS: dict[str, tuple[str, ...]] = {
    "process_document": ("advance_pipeline",),
    "generate_thumbnail": ("run_generate_thumbnail",),
    "extract_document": ("apply_extraction",),
    "classify_document_matters": ("apply_matter_classification",),
    "embed_document": ("run_embed",),
    "markdown_document": ("apply_markdown", "maybe_repair_extraction", "run_embed"),
}


# ------------------------------------------------------------------- helpers


async def _insert_document(database_url: str, household_id: int, **fields: Any) -> int:
    """A ``received`` text/markdown document in ``household_id``, as the owner."""
    marker = uuid.uuid4().hex
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            values: dict[str, Any] = {
                "household_id": household_id,
                "sha256": hashlib.sha256(marker.encode()).hexdigest(),
                "mime_type": "text/markdown",
                "source": DocumentSource.UPLOAD,
                "original_filename": f"{marker}.md",
            }
            values.update(fields)
            document = Document(**values)
            session.add(document)
            await session.commit()
            return document.id
    finally:
        await engine.dispose()


async def _households_of(database_url: str, table: str, document_id: int) -> list[object]:
    rows = await _fetch_all(
        database_url,
        f"SELECT DISTINCT household_id FROM {table} WHERE document_id = :id",
        id=document_id,
    )
    return [row[0] for row in rows]


@pytest.fixture
def pipeline_stubs(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Fake OCR and embedder, embedding on. Returns the documents OCR ran for."""
    ocr_runs: list[int] = []

    def fake_run_ocr(document: Document, original_path: Path, derived: Path) -> OcrResult:
        ocr_runs.append(document.id)
        return OcrResult(
            text=_BODY, confidence=None, searchable_pdf=None, engine="text", pages=None
        )

    async def fake_embed_texts(
        texts: list[str], *, settings: object, client: object | None = None
    ) -> list[list[float]]:
        return [[1.0] + [0.0] * (EMBEDDING_DIM - 1) for _ in texts]

    monkeypatch.setattr(ocr_router, "run_ocr", fake_run_ocr)
    monkeypatch.setattr(jobs, "embed_texts", fake_embed_texts)
    monkeypatch.setenv("LIBRARY_EMBEDDING_ENABLED", "true")
    get_settings.cache_clear()
    return ocr_runs


async def _run_queued(connector: InMemoryConnector, job_id: int) -> None:
    """Run one queued job the way the worker does: the task, called with its args."""
    job = connector.jobs[job_id]
    await jobs.job_app.tasks[job["task_name"]](**job["args"])


# ------------------------------------------- every deferred job carries a household


def test_every_job_the_api_defers_carries_the_household(
    api_client: TestClient, api_database_url: str
) -> None:
    """Upload, comment, note, metadata edit, reprocess and held-mail ingest.

    Each route queues its jobs in the real ``procrastinate_jobs`` table; every
    one acting on a document or a held email names household 1, the user's.
    """
    tag = uuid.uuid4().hex[:8]
    upload = api_client.post(
        "/api/documents",
        files={"file": (f"{tag}.md", f"# Upload {tag}\n\nbody".encode(), "text/markdown")},
    )
    assert upload.status_code == 201, upload.text
    document_id = upload.json()["id"]

    comment = api_client.post(f"/api/documents/{document_id}/comments", json={"body": "first"})
    assert comment.status_code == 201, comment.text
    comment_id = comment.json()["id"]
    edited = api_client.patch(
        f"/api/documents/{document_id}/comments/{comment_id}", json={"body": "second"}
    )
    assert edited.status_code == 200, edited.text
    deleted = api_client.delete(f"/api/documents/{document_id}/comments/{comment_id}")
    assert deleted.status_code == 204, deleted.text

    note = api_client.post("/api/notes", json={"title": f"Note {tag}", "body_markdown": "hello"})
    assert note.status_code == 201, note.text
    note_edit = api_client.patch(
        f"/api/notes/{note.json()['id']}", json={"body_markdown": "hello again"}
    )
    assert note_edit.status_code == 200, note_edit.text

    metadata = api_client.patch(f"/api/documents/{document_id}", json={"title": f"Title {tag}"})
    assert metadata.status_code == 200, metadata.text
    reprocess = api_client.post(f"/api/documents/{document_id}/extract")
    assert reprocess.status_code == 202, reprocess.text

    held_id = seed_held(api_database_url, subject=f"held {tag}", household_id=1)
    held = api_client.post(f"/api/held-emails/{held_id}/ingest")
    assert held.status_code == 202, held.text

    rows = fetch_all(api_database_url, "SELECT task_name, args FROM procrastinate_jobs")
    household_jobs = [
        (name, args)
        for name, args in rows
        if isinstance(args, dict) and ({"document_id", "held_email_id"} & args.keys())
    ]
    # Not vacuous: every route above queued at least one job of these kinds.
    assert {name for name, _ in household_jobs} >= {
        "library.jobs.process_document",
        "library.jobs.embed_document",
        "library.jobs.extract_document",
        "library.jobs.ingest_held_email",
    }
    missing = [(name, args) for name, args in household_jobs if args.get("household_id") != 1]
    assert missing == []


def test_every_task_on_one_households_data_takes_a_household() -> None:
    """A new task taking a document or held email must take ``household_id`` too.

    Keyword-only and required: migration 0082 gave every waiting job its
    household, and a call without one is refused before the body runs
    (``JobHouseholdMissingError``).
    """
    checked = []
    for name, task in jobs.job_app.tasks.items():
        if not name.startswith("library.jobs."):
            continue
        parameters = inspect.signature(task.func).parameters
        if not {"document_id", "held_email_id"} & parameters.keys():
            continue
        checked.append(name)
        household = parameters.get("household_id")
        assert household is not None, f"{name} takes no household_id"
        assert household.kind is inspect.Parameter.KEYWORD_ONLY, name
        assert household.default is inspect.Parameter.empty, f"{name}: household_id is required"
    assert len(checked) == len(_DOCUMENT_TASKS) + 1


def test_jobs_are_deferred_only_through_the_household_helper() -> None:
    """One place queues jobs, so each carries its household (and, later, its priority)."""
    sites = []
    for path in sorted((PROJECT_ROOT / "src" / "library").rglob("*.py")):
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if re.search(r"\.defer(_async)?\(", line):
                sites.append(f"{path.relative_to(PROJECT_ROOT)}:{number}")
    assert len(sites) == 1, sites
    assert sites[0].startswith("src/library/jobs.py:")


# --------------------------------------------------------- the defer helper


async def test_defer_for_document_takes_the_household_it_is_given(
    worker_database: None,
    job_connector: InMemoryConnector,
    api_database_url: str,
    second_household: int,
) -> None:
    document_id = await _insert_document(api_database_url, second_household)
    token = tenancy.current_household.set(1)
    try:
        job_id = await jobs.defer_for_document(
            jobs.embed_document, document_id=document_id, household_id=second_household
        )
    finally:
        tenancy.current_household.reset(token)
    assert job_connector.jobs[job_id]["args"] == {
        "document_id": document_id,
        "household_id": second_household,
    }


async def test_defer_for_document_defaults_to_the_current_household(
    worker_database: None, job_connector: InMemoryConnector
) -> None:
    token = tenancy.current_household.set(7)
    try:
        job_id = await jobs.defer_for_document(
            jobs.classify_document_matters, document_id=11, replace=True
        )
    finally:
        tenancy.current_household.reset(token)
    assert job_connector.jobs[job_id]["args"] == {
        "document_id": 11,
        "replace": True,
        "household_id": 7,
    }


@pytest.mark.parametrize("through_session", [True, False], ids=["caller-session", "system"])
async def test_defer_for_document_reads_the_documents_household_when_none_is_set(
    worker_database: None,
    job_connector: InMemoryConnector,
    api_database_url: str,
    second_household: int,
    through_session: bool,
) -> None:
    document_id = await _insert_document(api_database_url, second_household)
    if through_session:
        # As the CLI's backfills call it: on a system session, which row-level
        # security does not filter, and with no household set.
        async with tenancy.system_sessionmaker()() as session:
            job_id = await jobs.defer_for_document(
                jobs.extract_document, document_id=document_id, session=session
            )
    else:
        job_id = await jobs.defer_for_document(jobs.extract_document, document_id=document_id)
    assert job_connector.jobs[job_id]["args"] == {
        "document_id": document_id,
        "household_id": second_household,
    }


async def test_defer_for_a_missing_document_queues_the_old_shape(
    worker_database: None, job_connector: InMemoryConnector
) -> None:
    """The job then fails as a job for a missing document always has."""
    job_id = await jobs.defer_for_document(jobs.embed_document, document_id=999_999_999)
    assert job_connector.jobs[job_id]["args"] == {"document_id": 999_999_999}


# ------------------------------------------------- running in the household


async def test_a_household_2_job_writes_its_rows_in_household_2(
    worker_database: None,
    job_connector: InMemoryConnector,
    pipeline_stubs: list[int],
    api_database_url: str,
    second_household: int,
) -> None:
    """Pages, chunks and events all land in the document's household.

    The observable proof that the worker applies the household: written with
    none, each row would fall back to household 1, and the composite key to a
    household-2 document would refuse it.
    """
    document_id = await _insert_document(api_database_url, second_household)

    await jobs.process_document(document_id=document_id, household_id=second_household)

    assert await _fetch_all(
        api_database_url, "SELECT status FROM documents WHERE id = :id", id=document_id
    ) == [("indexed",)]
    for table in ("ingestion_events", "document_pages", "document_chunks"):
        assert await _households_of(api_database_url, table, document_id) == [second_household], (
            table
        )
    # The follow-up jobs it queued carry the same household.
    follow_ups = sorted(
        (job["task_name"], job["args"].get("household_id")) for job in job_connector.jobs.values()
    )
    assert follow_ups == [
        ("library.jobs.classify_document_matters", second_household),
        ("library.jobs.generate_thumbnail", second_household),
    ]


async def test_a_documents_follow_ups_keep_its_jobs_priority(
    worker_database: None,
    job_connector: InMemoryConnector,
    pipeline_stubs: list[int],
    api_database_url: str,
    second_household: int,
) -> None:
    """Called as the worker calls it, with its job: the follow-ups inherit (W28)."""
    from procrastinate import JobContext
    from procrastinate.jobs import Job

    document_id = await _insert_document(api_database_url, second_household)
    context = JobContext(
        app=jobs.job_app,
        job=Job(
            id=1,
            queue="default",
            priority=-12,
            lock=None,
            queueing_lock=None,
            task_name="library.jobs.process_document",
        ),
        start_timestamp=0.0,
        abort_reason=lambda: None,
    )

    await jobs.process_document(context, document_id=document_id, household_id=second_household)

    assert sorted((job["task_name"], job["priority"]) for job in job_connector.jobs.values()) == [
        ("library.jobs.classify_document_matters", -12),
        ("library.jobs.generate_thumbnail", -12),
    ]


async def test_the_worker_fails_a_job_that_names_no_household_and_runs_the_next(
    worker_database: None,
    job_connector: InMemoryConnector,
    pipeline_stubs: list[int],
    api_database_url: str,
    second_household: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The rollout window of migration 0082: the image before it may still queue
    a job with no household. The worker fails that job at once, untried and
    with one ERROR line, and goes on to the next job, which runs."""
    old_document = await _insert_document(api_database_url, second_household)
    new_document = await _insert_document(api_database_url, second_household)
    queue = "household-probe"
    # Queued as the image before 0082 queued it, and as this one does.
    old_job = await jobs.process_document.configure(queue=queue).defer_async(
        document_id=old_document
    )
    new_job = await jobs.process_document.configure(queue=queue).defer_async(
        document_id=new_document, household_id=second_household
    )

    await jobs.job_app.run_worker_async(queues=[queue], wait=False, install_signal_handlers=False)

    statuses = {job_id: job_connector.jobs[job_id]["status"] for job_id in (old_job, new_job)}
    assert statuses == {old_job: "failed", new_job: "succeeded"}
    assert job_connector.jobs[old_job]["attempts"] == 1  # not retried
    assert await _fetch_all(
        api_database_url,
        "SELECT id, status FROM documents WHERE id IN (:a, :b) ORDER BY id",
        a=old_document,
        b=new_document,
    ) == [(old_document, "received"), (new_document, "indexed")]
    assert await _households_of(api_database_url, "ingestion_events", old_document) == []
    assert [
        record.getMessage()
        for record in caplog.records
        if record.levelname == "ERROR" and record.name == "library.jobs"
    ] == [
        f"library.jobs.process_document: job document_id={old_document} names no household; "
        "not processing"
    ]


@pytest.mark.parametrize("task_name", sorted(_DOCUMENT_TASKS))
async def test_each_document_task_runs_in_its_documents_household(
    worker_database: None,
    api_database_url: str,
    second_household: int,
    monkeypatch: pytest.MonkeyPatch,
    task_name: str,
) -> None:
    seen: list[int | None] = []

    async def record(*args: object, **kwargs: object) -> None:
        seen.append(tenancy.current_household.get())

    for seam in _DOCUMENT_TASKS[task_name]:
        monkeypatch.setattr(jobs, seam, record)
    document_id = await _insert_document(api_database_url, second_household)
    task = getattr(jobs, task_name)
    with pytest.raises(jobs.JobHouseholdMissingError, match=f"document_id={document_id}"):
        await task(document_id=document_id)
    assert seen == []

    await task(document_id=document_id, household_id=second_household)

    assert seen and set(seen) == {second_household}
    # The context ends with the job.
    assert tenancy.current_household.get() is None


@pytest.mark.parametrize("task_name", sorted(_DOCUMENT_TASKS))
async def test_a_job_naming_another_household_fails_closed(
    worker_database: None,
    pipeline_stubs: list[int],
    api_database_url: str,
    second_household: int,
    caplog: pytest.LogCaptureFixture,
    task_name: str,
) -> None:
    """It raises before any work and writes nothing to the document."""
    document_id = await _insert_document(api_database_url, second_household)
    task = getattr(jobs, task_name)

    with pytest.raises(jobs.HouseholdMismatchError, match=str(document_id)):
        await task(document_id=document_id, household_id=1)

    assert pipeline_stubs == []  # OCR never ran
    assert await _fetch_all(
        api_database_url, "SELECT status FROM documents WHERE id = :id", id=document_id
    ) == [("received",)]
    assert await _households_of(api_database_url, "ingestion_events", document_id) == []
    assert any(
        record.levelname == "ERROR" and "household" in record.getMessage()
        for record in caplog.records
    )
    # Not on the transient allowlist: the job is not retried.
    assert not issubclass(jobs.HouseholdMismatchError, jobs.TRANSIENT_EXCEPTIONS)


async def test_a_job_for_a_missing_document_still_fails_as_not_found(
    worker_database: None,
) -> None:
    """Pin: a job naming its household, for a document that is gone, fails as it did."""
    with pytest.raises(ValueError, match="document 999999999 not found"):
        await jobs.process_document(document_id=999_999_999, household_id=1)


async def test_the_pipeline_writes_only_rows_with_a_household(
    worker_database: None,
    job_connector: InMemoryConnector,
    pipeline_stubs: list[int],
    api_database_url: str,
) -> None:
    """A row written with no household would be refused (migration 0082): none is."""
    document_id = await _insert_document(api_database_url, 1)

    await jobs.process_document(document_id=document_id, household_id=1)

    assert await _fetch_all(
        api_database_url, "SELECT status FROM documents WHERE id = :id", id=document_id
    ) == [("indexed",)]
    assert await _households_of(api_database_url, "document_chunks", document_id) == [1]
    assert {job["args"]["household_id"] for job in job_connector.jobs.values()} == {1}


# ------------------------------------------------------------- held email


async def test_held_email_ingest_runs_in_the_held_emails_household(
    worker_database: None,
    api_database_url: str,
    second_household: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[int | None] = []

    async def record(*args: object, **kwargs: object) -> None:
        seen.append(tenancy.current_household.get())

    monkeypatch.setattr(email_ingest, "ingest_held_email_async", record)
    held_id = await _seed_held(api_database_url, household_id=second_household)
    with pytest.raises(jobs.JobHouseholdMissingError, match=f"held_email_id={held_id}"):
        await jobs.ingest_held_email(held_email_id=held_id, resolved_by_id=None)
    assert seen == []

    await jobs.ingest_held_email(held_email_id=held_id, household_id=second_household)
    assert seen == [second_household]


async def test_held_email_ingest_naming_another_household_fails_closed(
    worker_database: None,
    api_database_url: str,
    second_household: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    async def record(*args: object, **kwargs: object) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(email_ingest, "ingest_held_email_async", record)
    held_id = await _seed_held(api_database_url, household_id=second_household)
    with pytest.raises(jobs.HouseholdMismatchError):
        await jobs.ingest_held_email(held_email_id=held_id, household_id=1)
    assert called is False
    rows = await _fetch_all(
        api_database_url, "SELECT status, last_error FROM held_emails WHERE id = :id", id=held_id
    )
    assert rows == [("held", None)]


# ------------------------------------------------------- periodic tasks


def _no_app_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any use of the app-role session factory from the jobs module."""

    def forbidden() -> async_sessionmaker[AsyncSession]:
        raise AssertionError("a periodic task opened an app-role session")

    monkeypatch.setattr(jobs, "get_sessionmaker", forbidden)


def _spy_system_sessions(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    """Record the role and the ``system`` mark of each system session a task opens."""
    seen: list[tuple[str, bool]] = []
    real = tenancy.system_session

    @asynccontextmanager
    async def spy() -> AsyncIterator[AsyncSession]:
        async with real() as session:
            role = (await session.execute(text("SELECT current_user"))).scalar_one()
            seen.append((str(role), bool(session.info.get("system"))))
            yield session

    monkeypatch.setattr(jobs, "system_session", spy)
    return seen


async def test_purge_runs_on_a_system_session(
    worker_database: None,
    api_database_url: str,
    second_household: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It deletes expired documents in every household, as the system role."""
    expired = datetime.now(UTC) - timedelta(days=365)
    ours = await _insert_document(api_database_url, 1, deleted_at=expired)
    theirs = await _insert_document(api_database_url, second_household, deleted_at=expired)
    _no_app_sessions(monkeypatch)
    seen = _spy_system_sessions(monkeypatch)

    await jobs.purge_deleted_documents(timestamp=0)

    assert seen == [("library_system", True)]
    assert (
        await _fetch_all(
            api_database_url,
            "SELECT id FROM documents WHERE id IN (:a, :b)",
            a=ours,
            b=theirs,
        )
        == []
    )


async def test_budget_backfill_runs_on_a_system_session_and_queues_each_documents_household(
    worker_database: None,
    job_connector: InMemoryConnector,
    api_database_url: str,
    second_household: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIBRARY_BUDGET_BACKFILL_ENABLED", "true")
    get_settings.cache_clear()
    document_ids = {}
    for household_id in (1, second_household):
        document_id = await _insert_document(
            api_database_url, household_id, status=DocumentStatus.INDEXED
        )
        engine = create_async_engine(api_database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine) as session:
                session.add(
                    IngestionEvent(
                        household_id=household_id,
                        document_id=document_id,
                        event="extraction_skipped",
                        detail={"reason": "budget"},
                    )
                )
                await session.commit()
        finally:
            await engine.dispose()
        document_ids[document_id] = household_id
    _no_app_sessions(monkeypatch)
    seen = _spy_system_sessions(monkeypatch)
    # Each job's backlog count (W28) runs on the app role in no household,
    # never the system role (docs/adr/0002): record the role it ran as.
    backlog_roles: list[str] = []
    real_no_household_session = jobs.no_household_session

    @asynccontextmanager
    async def spy_no_household_session() -> AsyncIterator[AsyncSession]:
        async with real_no_household_session() as session:
            role = (await session.execute(text("SELECT current_user"))).scalar_one()
            backlog_roles.append(str(role))
            yield session

    monkeypatch.setattr(jobs, "no_household_session", spy_no_household_session)

    await jobs.backfill_budget_skipped(timestamp=0)

    # One read across households on the system role; each backlog count on the app role.
    assert seen == [("library_system", True)]
    assert backlog_roles == ["library_app"] * (2 * len(document_ids))
    queued = sorted(
        (job["task_name"], job["args"]["document_id"], job["args"]["household_id"])
        for job in job_connector.jobs.values()
    )
    assert queued == sorted(
        (f"library.jobs.{task}", document_id, household_id)
        for document_id, household_id in document_ids.items()
        for task in ("extract_document", "markdown_document")
    )


async def test_email_poll_runs_on_system_sessions(
    worker_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARY_EMAIL_HOST", "imap.example.invalid")
    get_settings.cache_clear()
    seen: list[tuple[str, bool, int | None]] = []

    async def fake_poll(
        settings: object, session_factory: Callable[[], AsyncSession]
    ) -> dict[str, int]:
        async with session_factory() as session:
            role = (await session.execute(text("SELECT current_user"))).scalar_one()
            seen.append(
                (str(role), bool(session.info.get("system")), tenancy.current_household.get())
            )
        return {}

    monkeypatch.setattr(email_ingest, "poll_mailbox_async", fake_poll)
    _no_app_sessions(monkeypatch)

    await jobs.poll_email_inbox(timestamp=0)

    assert seen == [("library_system", True, None)]


async def test_the_stalled_job_sweep_opens_no_database_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pin: the sweep works only through Procrastinate's own connection.

    It reads and retries rows of ``procrastinate_jobs``, which belong to no
    household, and a retried job keeps its arguments, household included. So
    there is no session to move to the system role; this pins that it opens
    none of either kind.
    """
    get_settings.cache_clear()
    _no_app_sessions(monkeypatch)

    @asynccontextmanager
    async def no_system_session() -> AsyncIterator[AsyncSession]:
        raise AssertionError("the sweep opened a system session")
        yield  # pragma: no cover

    monkeypatch.setattr(jobs, "system_session", no_system_session)
    retried: list[object] = []

    async def fake_get_stalled(**kwargs: object) -> list[object]:
        return [object()]

    async def fake_retry(job: object, **kwargs: object) -> None:
        retried.append(job)

    monkeypatch.setattr(jobs.job_app.job_manager, "get_stalled_jobs", fake_get_stalled)
    monkeypatch.setattr(jobs.job_app.job_manager, "retry_job", fake_retry)

    await jobs.sweep_stalled_jobs(timestamp=0)

    assert len(retried) == 1
