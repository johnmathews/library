"""Finished jobs are deleted once they are a month old (#269).

Nothing else ever deleted a row of ``procrastinate_jobs``: the periodic tasks
alone add about 430 a day, and the jobs list reads every job to collapse them
per document, so it got slower for as long as the instance ran
(docs/jobs-and-notifications.md).

:func:`prune_finished_jobs` deletes the jobs that finished (``succeeded``,
``failed``, ``cancelled`` or ``aborted``) more than :data:`RETENTION` ago. A
waiting (``todo``) or running (``doing``) job is never touched, however old.
A job finishes at its latest event (``procrastinate_events.at``), which is
what Procrastinate's own ``remove_old_jobs`` reads too; its events go with it
(``ON DELETE CASCADE``).

Deleting a job unlinks its periodic tick's record
(``procrastinate_periodic_defers.job_id`` is set to NULL by Procrastinate's
own ``BEFORE DELETE`` trigger), and Procrastinate never deletes that record,
so the sweep also deletes the unlinked records of ticks older than
:data:`RETENTION`. A record is only there so that two workers do not defer
the same tick twice, and the deferrer looks back ten minutes at most.

This is not Procrastinate's ``remove_old_jobs``: that one finds old jobs by
sorting every job's events in one statement and deletes them all at once, and
leaves the periodic records.

Batches of :data:`BATCH`, each committed, so the sweep never holds many row
locks for long; ``SKIP LOCKED`` steps over a row someone else holds.
"""

import logging
from datetime import timedelta
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = logging.getLogger(__name__)

#: How long a finished job is kept. A constant, not a setting: a month of job
#: history is what the jobs list needs, and nobody has asked to tune it.
RETENTION: Final[timedelta] = timedelta(days=30)

#: The most jobs one batch deletes.
BATCH: Final[int] = 5000

#: Procrastinate's final states. ``aborting`` is not one (the job may still run).
FINISHED: Final[tuple[str, ...]] = ("succeeded", "failed", "cancelled", "aborted")

_FINISHED_SQL = ", ".join(f"'{status}'" for status in FINISHED)

#: One batch of jobs; their events go by cascade, their periodic records are
#: unlinked by Procrastinate's trigger. ``CAST``, not ``::``, as everywhere in
#: this repo's ``text()`` SQL.
_PRUNE_JOBS = text(
    f"""
    DELETE FROM procrastinate_jobs
    WHERE id IN (
        SELECT j.id FROM procrastinate_jobs j
        WHERE j.status IN ({_FINISHED_SQL})
          AND NOT EXISTS (
              SELECT 1 FROM procrastinate_events e
              WHERE e.job_id = j.id AND e.at >= now() - CAST(:retention AS interval)
          )
        ORDER BY j.id
        LIMIT :batch
        FOR UPDATE OF j SKIP LOCKED
    )
    """
)

#: The periodic ticks' records whose job is gone and whose tick is past the retention.
_PRUNE_DEFERS = text(
    """
    DELETE FROM procrastinate_periodic_defers
    WHERE job_id IS NULL
      AND defer_timestamp < extract(epoch FROM now() - CAST(:retention AS interval))
    """
)


async def prune_finished_jobs(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    retention: timedelta = RETENTION,
    batch: int = BATCH,
) -> int:
    """Delete every job that finished more than ``retention`` ago; return how many.

    ``sessionmaker`` must open sessions that may delete from Procrastinate's
    tables, which have no row-level security: the worker passes the system
    role's. Each batch commits on its own.
    """
    parameters = {"retention": retention, "batch": batch}
    deleted = 0
    while True:
        async with sessionmaker() as session:
            result = await session.execute(_PRUNE_JOBS, parameters)
            await session.commit()
        count = int(getattr(result, "rowcount", 0) or 0)
        deleted += count
        if count < batch:
            break
    async with sessionmaker() as session:
        await session.execute(_PRUNE_DEFERS, {"retention": retention})
        await session.commit()
    if deleted:
        logger.info("deleted %s finished job(s) older than %s", deleted, retention)
    return deleted
