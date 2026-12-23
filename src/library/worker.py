"""Procrastinate worker entrypoint: ``python -m library.worker``.

Runs the worker programmatically against the job app defined in
``library.jobs`` (this is the command of the ``worker`` service in
docker-compose). When ``LIBRARY_INBOX_DIR`` is set, the inbox
folder watcher (``library.inbox``) runs as a sibling asyncio task in
the same process; unset, behavior is unchanged.
"""

import asyncio
import contextlib
import logging

from library.config import Settings, get_settings, renamed_settings_in_use
from library.db import DatabaseRoleError, check_database_roles, get_sessionmaker
from library.inbox import InboxHouseholdError, InboxWatcher
from library.jobs import job_app
from library.storage import LegacyStorageError, refuse_legacy_storage
from library.telemetry import configure_logging

logger = logging.getLogger(__name__)


def _log_watcher_exit(task: asyncio.Task[None]) -> None:
    """Surface a watcher exit immediately (the worker itself keeps running).

    The watcher retries its own sweep and watch failures, so it ends early
    only when it cannot start or on an error it does not catch.

    A watcher that refused to start for want of its household says why in
    one line: that is configuration to fix, not a crash to debug.
    """
    if task.cancelled() or task.exception() is None:
        return
    exception = task.exception()
    if isinstance(exception, InboxHouseholdError):
        logger.error("%s", exception)
        return
    logger.error("inbox watcher crashed", exc_info=exception)


async def run_worker_with_inbox(settings: Settings) -> None:
    """Run the Procrastinate worker and the inbox watcher together.

    The watcher catches per-file errors and retries a failed watch (a stale
    NFS handle after a NAS reboot) by itself. If it still ends, the reason is
    logged and the worker keeps consuming jobs.
    When the worker stops (signal/cancellation), the watcher is asked to
    stop via its stop event and awaited for a clean shutdown.
    """
    watcher = InboxWatcher.from_settings(settings, get_sessionmaker())
    stop_event = asyncio.Event()
    async with job_app.open_async():
        watcher_task = asyncio.create_task(watcher.run(stop_event))
        watcher_task.add_done_callback(_log_watcher_exit)
        try:
            await job_app.run_worker_async(
                concurrency=settings.worker_concurrency,
                stalled_worker_timeout=settings.stalled_worker_prune_seconds,
            )
        finally:
            stop_event.set()
            # A watcher crash was already logged by the done callback.
            with contextlib.suppress(Exception):
                await watcher_task


def main() -> None:
    """Open the job app and run the worker (plus watcher) until interrupted.

    First the database role check (docs/deployment.md §1.1.3): a worker whose
    app role bypasses row-level security, or whose system role does not, exits
    with status 1 before taking a job. So does one whose data directory still
    holds files in the legacy layout (docs/deployment.md §1.7.4), which
    nothing reads any more.
    """
    configure_logging(logging.INFO)
    settings = get_settings()
    for old, new in renamed_settings_in_use():
        logger.warning("%s is now called %s; the old name still works, for now", old, new)
    try:
        asyncio.run(check_database_roles(settings))
    except DatabaseRoleError as error:
        logger.critical("%s", error)
        raise SystemExit(1) from None
    try:
        refuse_legacy_storage()
    except LegacyStorageError:
        raise SystemExit(1) from None
    if settings.inbox_dir is None:
        with job_app.open():
            job_app.run_worker(
                concurrency=settings.worker_concurrency,
                stalled_worker_timeout=settings.stalled_worker_prune_seconds,
            )
        return
    asyncio.run(run_worker_with_inbox(settings))


if __name__ == "__main__":
    main()
