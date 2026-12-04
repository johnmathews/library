"""Finished jobs are deleted after a month; waiting and running ones never (#269).

The fixture is adversarial: each job's age is set by its events, which is how
the sweep reads it, so the cases that a careless cutoff gets wrong are here:

- **Old and still waiting or running**: queued 40 days ago, never finished.
- **Old but finished yesterday**: a job queued 40 days ago that retried and
  failed for good yesterday. Its first event is old; its last is not.
- **Finished long ago, in every final state**: succeeded, failed, cancelled,
  aborted.
- **A periodic job with its tick's record** in ``procrastinate_periodic_defers``.
  Procrastinate's trigger unlinks the record when the job goes; the sweep then
  deletes it, and keeps an unlinked record of a recent tick.

It runs as the system role, as the worker does.
"""

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from library import job_retention
from library.jobs import job_app, prune_finished_jobs

pytestmark = pytest.mark.integration

OLD = timedelta(days=40)
RECENT = timedelta(days=1)

#: ``name: (status, age of its first event, age of its last event)``.
JOBS: dict[str, tuple[str, timedelta, timedelta]] = {
    "waiting-old": ("todo", OLD, OLD),
    "running-old": ("doing", OLD, OLD),
    "failed-recent": ("failed", OLD, RECENT),
    "succeeded-recent": ("succeeded", RECENT, RECENT),
    "succeeded-old": ("succeeded", OLD, OLD),
    "failed-old": ("failed", OLD, OLD),
    "cancelled-old": ("cancelled", OLD, OLD),
    "aborted-old": ("aborted", OLD, OLD),
    "periodic-old": ("succeeded", OLD, OLD),
}

KEPT: set[str] = {"waiting-old", "running-old", "failed-recent", "succeeded-recent"}


@pytest.fixture
async def owner(api_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(api_database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
async def system_sessions(
    system_database_url: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(system_database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _insert_jobs(
    owner: AsyncEngine, jobs: dict[str, tuple[str, timedelta, timedelta]]
) -> None:
    """Each job with exactly two events, at the ages given (the triggers' own are replaced)."""
    async with owner.begin() as connection:
        for name, (status, first, last) in jobs.items():
            job_id = (
                await connection.execute(
                    text(
                        "INSERT INTO procrastinate_jobs (queue_name, task_name, status, args) "
                        "VALUES ('default', :name, CAST(:status AS procrastinate_job_status), "
                        "CAST('{}' AS jsonb)) RETURNING id"
                    ),
                    {"name": f"retention.{name}", "status": status},
                )
            ).scalar_one()
            await connection.execute(
                text("DELETE FROM procrastinate_events WHERE job_id = :id"), {"id": job_id}
            )
            await connection.execute(
                text(
                    "INSERT INTO procrastinate_events (job_id, type, at) VALUES "
                    "(:id, 'deferred', now() - CAST(:first AS interval)), "
                    "(:id, 'started', now() - CAST(:last AS interval))"
                ),
                {"id": job_id, "first": first, "last": last},
            )
            if name == "periodic-old":
                await connection.execute(
                    text(
                        "INSERT INTO procrastinate_periodic_defers "
                        "(task_name, defer_timestamp, job_id) VALUES (:name, 1, :id)"
                    ),
                    {"name": f"retention.{name}", "id": job_id},
                )


async def _remaining(owner: AsyncEngine) -> dict[str, Any]:
    async with owner.connect() as connection:
        jobs = {
            str(name).removeprefix("retention.")
            for name in (
                await connection.execute(
                    text(
                        "SELECT task_name FROM procrastinate_jobs "
                        "WHERE task_name LIKE 'retention.%'"
                    )
                )
            ).scalars()
        }
        orphan_events = (
            await connection.execute(
                text(
                    "SELECT count(*) FROM procrastinate_events e "
                    "WHERE NOT EXISTS (SELECT 1 FROM procrastinate_jobs j WHERE j.id = e.job_id)"
                )
            )
        ).scalar_one()
        defers = list(
            (
                await connection.execute(
                    text(
                        "SELECT task_name FROM procrastinate_periodic_defers "
                        "WHERE task_name LIKE 'retention.%' ORDER BY task_name"
                    )
                )
            ).scalars()
        )
    return {"jobs": jobs, "orphan_events": orphan_events, "defers": defers}


async def test_only_jobs_finished_before_the_cutoff_go(
    owner: AsyncEngine, system_sessions: async_sessionmaker[AsyncSession]
) -> None:
    await _insert_jobs(owner, JOBS)

    async with owner.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO procrastinate_periodic_defers (task_name, defer_timestamp, job_id) "
                "VALUES ('retention.recent-tick', "
                "CAST(extract(epoch FROM now() - interval '1 day') AS bigint), NULL)"
            )
        )

    deleted = await job_retention.prune_finished_jobs(system_sessions)

    remaining = await _remaining(owner)
    assert remaining["jobs"] == KEPT
    assert deleted == len(JOBS) - len(KEPT)
    assert remaining["orphan_events"] == 0
    assert remaining["defers"] == ["retention.recent-tick"]


async def test_it_works_through_batches_and_a_second_run_finds_nothing(
    owner: AsyncEngine, system_sessions: async_sessionmaker[AsyncSession]
) -> None:
    """Five doomed jobs in batches of two: three batches, the last one short."""
    doomed = {f"old-{n}": ("succeeded", OLD, OLD) for n in range(5)}
    await _insert_jobs(owner, doomed | {"waiting-old": ("todo", OLD, OLD)})

    assert await job_retention.prune_finished_jobs(system_sessions, batch=2) == 5
    assert await job_retention.prune_finished_jobs(system_sessions, batch=2) == 0
    assert (await _remaining(owner))["jobs"] == {"waiting-old"}


def test_the_sweep_runs_daily_and_keeps_a_month() -> None:
    assert prune_finished_jobs.name == "library.jobs.prune_finished_jobs"
    periodic = job_app.periodic_registry.periodic_tasks[("library.jobs.prune_finished_jobs", "")]
    assert periodic.cron == "29 4 * * *"
    assert timedelta(days=30) == job_retention.RETENTION
