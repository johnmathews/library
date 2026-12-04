"""Fair job scheduling across households (W28).

Procrastinate's fetch, ``procrastinate_fetch_job_v2``, takes the highest
priority first and the oldest job first within one priority. A household's job
is queued at minus the number of its jobs already waiting, so one household's
backlog cannot hold up another household's work. The periodic tasks run ahead
of every backlog, the erasure runs ahead of every household's work, and a
household task's follow-ups keep its job's priority (docs/jobs-and-notifications.md
§1.2.4).

The ordering tests queue through the real connector into the test database and
fetch with the real fetch function, as a worker does.
"""

from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from procrastinate import JobContext, PsycopgConnector
from procrastinate.jobs import Job
from procrastinate.periodic import PeriodicDeferrer
from procrastinate.testing import InMemoryConnector
from psycopg.types.json import Jsonb

from library import jobs
from library.jobs import job_app, procrastinate_conninfo
from library.tenancy import household_context
from tests.conftest import TEST_HOUSEHOLD_ID

pytestmark = [pytest.mark.integration, pytest.mark.no_test_household]


@pytest.fixture
async def real_jobs(worker_database: None, app_database_url: str) -> AsyncIterator[str]:
    """Jobs queued into the test database's ``procrastinate_jobs`` as the app role.

    Yields the owner-free conninfo a test fetches with, the app role's, as the
    worker's own.
    """
    conninfo = procrastinate_conninfo(app_database_url)
    with job_app.replace_connector(PsycopgConnector(conninfo=conninfo)):
        async with job_app.open_async():
            yield conninfo


def _fetch_order(conninfo: str, count: int) -> list[tuple[str, int | None, int]]:
    """Fetch ``count`` jobs with Procrastinate's own fetch function, as one worker.

    Each is ``(task name, household, priority)``, in the order fetched.
    """
    fetched: list[tuple[str, int | None, int]] = []
    with psycopg.connect(conninfo, autocommit=True) as connection:
        row = connection.execute(
            "INSERT INTO procrastinate_workers DEFAULT VALUES RETURNING id"
        ).fetchone()
        assert row is not None
        worker_id = row[0]
        for _ in range(count):
            job = connection.execute(
                "SELECT task_name, (args ->> 'household_id')::bigint, priority "
                "FROM procrastinate_fetch_job_v2(NULL, %s) WHERE id IS NOT NULL",
                (worker_id,),
            ).fetchone()
            if job is None:
                break
            fetched.append((job[0], job[1], job[2]))
    return fetched


async def _queue_backlog(household_id: int, count: int) -> None:
    for document_id in range(1, count + 1):
        await jobs.defer_in_household(
            jobs.process_document, household_id=household_id, document_id=document_id
        )


# ---------------------------------------------------------------- acceptance


async def test_one_households_backlog_does_not_hold_up_another_households_job(
    real_jobs: str, second_household: int
) -> None:
    """A queues 50 jobs, then B queues 1: B's job is among the first two fetched.

    Without the ranking every job has priority 0 and B's runs 51st.
    """
    await _queue_backlog(1, 50)
    await jobs.defer_in_household(
        jobs.process_document, household_id=second_household, document_id=1
    )

    first_two = _fetch_order(real_jobs, 2)

    assert ("library.jobs.process_document", second_household, 0) in first_two


async def test_a_backlog_is_ranked_by_how_much_was_already_waiting(
    real_jobs: str, second_household: int
) -> None:
    """Each job of A's gets minus the jobs A already had waiting; B's first gets 0."""
    await _queue_backlog(1, 5)
    await jobs.defer_in_household(
        jobs.process_document, household_id=second_household, document_id=1
    )
    await jobs.defer_in_household(
        jobs.process_document, household_id=second_household, document_id=2
    )

    order = _fetch_order(real_jobs, 10)

    assert [(household, priority) for _, household, priority in order] == [
        (1, 0),
        (second_household, 0),
        (1, -1),
        (second_household, -1),
        (1, -2),
        (1, -3),
        (1, -4),
    ]


async def test_the_email_poll_runs_ahead_of_a_backlog(real_jobs: str) -> None:
    """Queued by Procrastinate's own periodic deferrer, the poll is fetched first."""
    await _queue_backlog(1, 20)
    [poll] = [
        periodic
        for periodic in job_app.periodic_registry.periodic_tasks.values()
        if periodic.task.name == "library.jobs.poll_email_inbox"
    ]
    await PeriodicDeferrer(registry=job_app.periodic_registry).defer_jobs([(poll, 1_700_000_000)])

    [first] = _fetch_order(real_jobs, 1)

    assert first == ("library.jobs.poll_email_inbox", None, jobs.PERIODIC_PRIORITY)


async def test_an_erasure_runs_ahead_of_every_households_work(
    real_jobs: str, second_household: int
) -> None:
    """Its fixed priority, not its household's backlog, decides its place."""
    await _queue_backlog(second_household, 10)
    await _queue_backlog(1, 3)
    assert await jobs.defer_erasure(second_household)

    [first] = _fetch_order(real_jobs, 1)

    assert first == ("library.jobs.erase_household", second_household, jobs.ERASURE_PRIORITY)


async def test_the_backlog_counts_only_waiting_jobs_of_the_household(
    real_jobs: str, second_household: int
) -> None:
    """Another household's jobs, and jobs no longer waiting, do not count."""
    await _queue_backlog(1, 4)
    await _queue_backlog(second_household, 2)
    _fetch_order(real_jobs, 1)  # one of household 1's is now running

    assert await jobs.household_backlog(1) == 3
    assert await jobs.household_backlog(second_household) == 2


# --------------------------------------------------------- the priority rules


def test_every_periodic_task_runs_at_the_periodic_priority() -> None:
    """Every periodic task, in every module, so a new one cannot be forgotten."""
    periodic = {
        entry.task.name: entry.task.priority
        for entry in job_app.periodic_registry.periodic_tasks.values()
    }
    assert len(periodic) >= 8
    assert periodic == dict.fromkeys(periodic, jobs.PERIODIC_PRIORITY)
    assert jobs.ERASURE_PRIORITY < jobs.PERIODIC_PRIORITY


async def test_an_explicit_priority_and_a_tasks_own_priority_are_kept() -> None:
    """Neither reads the backlog: the household is never looked at."""
    assert (
        await jobs.job_priority(jobs.process_document, household_id=1, options={"priority": 7})
        is None
    )
    assert await jobs.job_priority(jobs.erase_household, household_id=1) is None
    assert await jobs.job_priority(jobs.process_document, household_id=None) is None


async def test_a_backlog_that_cannot_be_read_still_queues_the_job(
    job_connector: InMemoryConnector,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ranking is best-effort: the job is queued at the default priority, and logged."""

    async def broken_backlog(household_id: int, session: Any = None) -> int:
        raise OSError("database unreachable")

    monkeypatch.setattr(jobs, "household_backlog", broken_backlog)

    job_id = await jobs.defer_in_household(jobs.process_document, household_id=1, document_id=5)

    assert job_connector.jobs[job_id]["priority"] == 0
    assert "could not read household 1's job backlog (OSError)" in caplog.text


async def test_a_failed_count_on_the_callers_session_leaves_its_transaction_usable(
    worker_database: None,
    job_connector: InMemoryConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The count runs in a savepoint: the caller (a CLI command) keeps working."""
    from sqlalchemy import text

    from library.tenancy import system_session

    monkeypatch.setattr(jobs, "_HOUSEHOLD_BACKLOG", text("SELECT 1 / 0"))
    async with system_session() as session:
        job_id = await jobs.defer_for_document(
            jobs.embed_document, document_id=5, household_id=1, session=session
        )
        assert (await session.execute(text("SELECT 2"))).scalar_one() == 2

    assert job_connector.jobs[job_id]["priority"] == 0


# ------------------------------------------------------------- follow-ups


def _context(priority: int) -> JobContext:
    """The context the worker hands a task registered with ``pass_context``."""
    return JobContext(
        app=job_app,
        job=Job(
            id=1,
            queue="default",
            priority=priority,
            lock=None,
            queueing_lock=None,
            task_name="library.jobs.process_document",
        ),
        start_timestamp=0.0,
        abort_reason=lambda: None,
    )


def test_every_household_task_is_handed_its_job() -> None:
    """Each task acting on a household's data gets the worker's context, so its
    follow-ups can inherit; the erasure and the periodic tasks do not need it."""
    passed = {name for name, task in job_app.tasks.items() if task.pass_context}
    assert {name for name in passed if name.startswith("library.")} == {
        f"library.jobs.{name}"
        for name in (
            "process_document",
            "generate_thumbnail",
            "extract_document",
            "classify_document_matters",
            "embed_document",
            "markdown_document",
            "ingest_held_email",
            "export_household",
        )
    }


async def test_a_follow_up_inherits_the_running_jobs_priority(
    worker_database: None, job_connector: InMemoryConnector, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Queued from inside a running job, in its household, with no backlog read."""

    async def no_backlog(household_id: int, session: Any = None) -> int:
        raise AssertionError("a follow-up must not read the backlog")

    monkeypatch.setattr(jobs, "household_backlog", no_backlog)
    queued: list[int] = []

    async def body(document_id: int, *, household_id: int | None = None) -> None:
        with household_context(household_id):
            queued.append(
                await jobs.defer_in_household(
                    jobs.generate_thumbnail, household_id=household_id, document_id=document_id
                )
            )

    run = jobs._household_task(name="tests.job_fairness.inherits")(body)
    try:
        await run(_context(-7), document_id=3, household_id=1)
    finally:
        job_app.tasks.pop("tests.job_fairness.inherits", None)

    assert [job_connector.jobs[job_id]["priority"] for job_id in queued] == [-7]
    # Outside the job, nothing is inherited any more.
    assert jobs._running_job_priority.get() is None


async def test_a_follow_up_in_another_household_does_not_inherit(
    worker_database: None, job_connector: InMemoryConnector, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The inherited priority is the running household's alone."""

    async def backlog_of_four(household_id: int, session: Any = None) -> int:
        return 4

    monkeypatch.setattr(jobs, "household_backlog", backlog_of_four)
    token = jobs._running_job_priority.set(-7)
    try:
        with household_context(1):
            assert await jobs.job_priority(jobs.generate_thumbnail, household_id=2) == -4
            assert await jobs.job_priority(jobs.generate_thumbnail, household_id=1) == -7
    finally:
        jobs._running_job_priority.reset(token)


# ------------------------------------------------- the api counts on its app role


def test_an_uploads_job_is_ranked_on_the_app_role_without_the_system_role(
    api_client: TestClient, api_database_url: str
) -> None:
    """An upload queues ``process_document`` at minus the household's waiting jobs.

    The api counts that backlog on its app role (``procrastinate_jobs`` has no
    row-level security). On the system role, which the api refuses
    (docs/adr/0002), the count fails, ``job_priority`` swallows the refusal,
    and the job keeps priority 0; the recorded refusal then fails the test
    too (``tests/conftest.py``).
    """
    conninfo = procrastinate_conninfo(api_database_url)
    with psycopg.connect(conninfo, autocommit=True) as connection:
        for waiting in (1, 2, 3):
            connection.execute(
                "INSERT INTO procrastinate_jobs (queue_name, task_name, args) "
                "VALUES ('default', 'library.jobs.process_document', %s)",
                (Jsonb({"household_id": TEST_HOUSEHOLD_ID, "document_id": 900_000 + waiting}),),
            )

    response = api_client.post(
        "/api/documents",
        files={"file": ("fair.txt", b"a fair upload, ranked behind three", "text/plain")},
    )

    assert response.status_code == 201, response.text
    with psycopg.connect(conninfo, autocommit=True) as connection:
        queued = connection.execute(
            "SELECT priority FROM procrastinate_jobs "
            "WHERE task_name = 'library.jobs.process_document' "
            "AND CAST(args ->> 'document_id' AS bigint) = %s",
            (response.json()["id"],),
        ).fetchall()
    assert queued == [(-3,)]
