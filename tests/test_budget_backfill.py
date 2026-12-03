"""Tests for budget-skip visibility + the daily auto-backfill task (W5)."""

import hashlib
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from library import budget_backfill, jobs
from library.budget_backfill import budget_skipped_count, budget_skipped_documents
from library.config import get_settings
from library.jobs import backfill_budget_skipped, job_app
from library.llm.metering import cap_usd
from library.models import Document, DocumentSource, IngestionEvent, LlmSpend

pytestmark = pytest.mark.integration


@pytest.fixture
async def engine(api_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(api_database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        # Isolation comes from conftest's autouse truncation (see W20).
        yield session


async def _seed(session: AsyncSession, marker: str, events: list[tuple[str, dict]]) -> int:
    document = Document(
        sha256=hashlib.sha256(marker.encode()).hexdigest(),
        mime_type="application/pdf",
        source=DocumentSource.UPLOAD,
    )
    session.add(document)
    await session.commit()
    for event, detail in events:
        session.add(IngestionEvent(document_id=document.id, event=event, detail=detail))
        await session.commit()  # sequential commits keep id order = chronological
    return document.id


async def test_budget_skipped_detects_latest_extraction_and_markdown(
    session: AsyncSession,
) -> None:
    ext = await _seed(session, "ext-budget", [("extraction_skipped", {"reason": "budget"})])
    md = await _seed(session, "md-budget", [("markdown_skipped", {"reason": "budget"})])
    # A later success clears the skip → not reported.
    recovered = await _seed(
        session,
        "recovered",
        [("extraction_skipped", {"reason": "budget"}), ("extraction_completed", {})],
    )
    # A non-budget skip (disabled) is not a budget skip.
    disabled = await _seed(session, "disabled", [("extraction_skipped", {"reason": "disabled"})])

    documents = await budget_skipped_documents(session)
    ids = [document_id for document_id, _ in documents]

    assert set(documents) == {(ext, 1), (md, 1)}
    assert recovered not in ids
    assert disabled not in ids
    assert await budget_skipped_count(session) == 2


async def test_a_household_cap_skip_is_rerun_only_once_the_household_is_under_its_cap(
    session: AsyncSession,
) -> None:
    capped = await _seed(
        session,
        "household-budget",
        [("markdown_skipped", {"reason": "household_budget", "spent_usd": 5.1, "cap_usd": 5.0})],
    )
    daily = await _seed(session, "daily-budget", [("extraction_skipped", {"reason": "budget"})])

    # Household 1 has spent nothing this month: under its cap, so both re-run.
    assert {document_id for document_id, _ in await budget_skipped_documents(session)} == {
        capped,
        daily,
    }

    session.add(
        LlmSpend(
            household_id=1,
            surface="markdown",
            model="claude-sonnet-4-6",
            backend="api",
            status="settled",
            cost_usd=Decimal(str((await cap_usd(session, 1))[0])),  # its own cap (0060)
        )
    )
    await session.commit()

    # At its cap: the daily-budget skip still re-runs, the cap skip waits.
    assert [document_id for document_id, _ in await budget_skipped_documents(session)] == [daily]
    # The admin count shows both: each is still missing its metadata.
    assert await budget_skipped_count(session) == 2


@pytest.mark.usefixtures("runtime_engines")
async def test_a_matter_classification_the_cap_skipped_is_requeued_once_under_the_cap(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    capped = {"reason": "household_budget", "spent_usd": 5.1, "cap_usd": 5.0}
    waiting = await _seed(session, "matters-capped", [("matter_classification_skipped", capped)])
    done = await _seed(
        session,
        "matters-done",
        [("matter_classification_skipped", capped), ("matter_classification_completed", {})],
    )

    # Household 1 has spent nothing this month: under its cap.
    under = await budget_backfill.cap_skipped_matter_documents(session)
    assert (waiting, 1) in under
    assert done not in {document_id for document_id, _ in under}

    monkeypatch.setenv("LIBRARY_BUDGET_BACKFILL_ENABLED", "true")
    get_settings.cache_clear()
    deferred: list[tuple[str, int, dict]] = []

    async def record(task: object, *, document_id: int, household_id: int, **kwargs: object) -> int:
        deferred.append((getattr(task, "name", ""), document_id, kwargs))
        return 0

    monkeypatch.setattr(jobs, "defer_for_document", record)
    await backfill_budget_skipped(timestamp=0)
    get_settings.cache_clear()
    assert (
        "library.jobs.classify_document_matters",
        waiting,
        {"skip_if_classified": True},
    ) in deferred

    session.add(
        LlmSpend(
            household_id=1,
            surface="matter_classifier",
            model="claude-haiku-4-5",
            backend="api",
            status="settled",
            cost_usd=Decimal(str((await cap_usd(session, 1))[0])),  # its own cap (0060)
        )
    )
    await session.commit()
    # At its cap again: not yet.
    assert waiting not in {
        document_id
        for document_id, _ in await budget_backfill.cap_skipped_matter_documents(session)
    }


async def test_backfill_task_registered_daily() -> None:
    assert backfill_budget_skipped.name == "library.jobs.backfill_budget_skipped"
    periodic = job_app.periodic_registry.periodic_tasks[
        ("library.jobs.backfill_budget_skipped", "")
    ]
    assert periodic.cron == "17 3 * * *"


async def test_backfill_reenqueues_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """When enabled, each budget-skipped doc is re-enqueued for extract + markdown,
    in its own household."""
    monkeypatch.setenv("LIBRARY_BUDGET_BACKFILL_ENABLED", "true")
    get_settings.cache_clear()

    async def fake_documents(_session: object) -> list[tuple[int, int]]:
        return [(11, 1), (22, 2)]

    async def no_documents(_session: object) -> list[tuple[int, int]]:
        return []

    class _DummySession:
        async def __aenter__(self) -> "_DummySession":
            return self

        async def __aexit__(self, *args: object) -> bool:
            return False

    extracted: list[tuple[int, int]] = []
    marked: list[tuple[int, int]] = []

    async def fake_extract(*, document_id: int, household_id: int) -> None:
        extracted.append((document_id, household_id))

    async def fake_markdown(*, document_id: int, household_id: int) -> None:
        marked.append((document_id, household_id))

    monkeypatch.setattr(budget_backfill, "budget_skipped_documents", fake_documents)
    monkeypatch.setattr(budget_backfill, "cap_skipped_matter_documents", no_documents)
    monkeypatch.setattr(jobs, "system_session", lambda: _DummySession())
    monkeypatch.setattr(jobs.extract_document, "defer_async", fake_extract)
    monkeypatch.setattr(jobs.markdown_document, "defer_async", fake_markdown)

    try:
        await backfill_budget_skipped(timestamp=0)
    finally:
        get_settings.cache_clear()

    assert extracted == [(11, 1), (22, 2)]
    assert marked == [(11, 1), (22, 2)]


async def test_backfill_noop_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default (disabled) never queries or spends."""
    monkeypatch.delenv("LIBRARY_BUDGET_BACKFILL_ENABLED", raising=False)
    get_settings.cache_clear()
    called = False

    async def fake_documents(_session: object) -> list[tuple[int, int]]:
        nonlocal called
        called = True
        return [(1, 1)]

    monkeypatch.setattr(budget_backfill, "budget_skipped_documents", fake_documents)
    try:
        await backfill_budget_skipped(timestamp=0)
    finally:
        get_settings.cache_clear()

    assert called is False
