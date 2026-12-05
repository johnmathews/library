"""The nightly reset of the public demo (docs/admin.md §1.1.8).

:func:`reset_demo` puts the demo household back to the seeded archive and
removes every visitor. The periodic task ``library.jobs.demo_reset`` runs it
at 04:07 UTC while ``LIBRARY_DEMO_ENABLED`` is on; ``library demo reset``
runs it by hand. In order:

1. **Every demo account goes** (``users.is_demo``), through
   ``households.erase.delete_account``, so its sessions, API tokens, OAuth
   grants, memberships, saved views and Ask threads go with it. An account
   ``delete_account`` refuses, or whose deletion would erase the demo
   household, is kept, logged and counted: with the lockdown no demo
   account can own a household, so a refusal is a bug to look into.
2. **It waits for the demo household's running jobs**, up to
   :data:`JOB_WAIT`, looking every :data:`JOB_POLL_SECONDS`:
   ``reset_household`` refuses while one runs, and a periodic task does not
   retry, so giving up at once would leave the demo dirty for a day.
3. **The household is reset** (``households.erase.reset_household``), and
4. **its mail-in tokens and allowed senders are deleted**, which a reset
   keeps (``RESET_KEEPS``), so an address a visitor saw stops working. Both
   in one transaction under the demo login's lock
   (``demo.accounts.MINT_LOCK_KEY``), which first deletes any demo account
   made during the wait: ``reset_household`` gives every member a recipient
   again, and a visitor's must not join the shared vocabulary.
5. **The archive is seeded again** (``demo.seed.seed_demo_documents``),
   dated from today, and its thumbnail and embedding jobs queued.
6. **One log line** with the counts, ids only.

Kept: the household, its owner, its caps and settings, and the AI spend
ledger, so the day's spend still counts against the daily cap. With no demo
household (or one being erased) it does nothing and logs that.
"""

import asyncio
import enum
import logging
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from library.demo.accounts import MINT_LOCK_KEY
from library.demo.seed import SeedReport, seed_demo_documents
from library.demo.setup import DemoSessions, find_demo_household
from library.households.erase import (
    _RUNNING_JOBS,
    AccountDeletionRefused,
    ErasureRefused,
    _job_params,
    delete_account,
    reset_household,
)
from library.jobs import defer_erasure
from library.models import HouseholdEmailSender, HouseholdEmailToken, User

logger = logging.getLogger(__name__)

#: How long the reset waits for the demo household's running jobs. Read at
#: call time, so a test can shorten it for the periodic task.
JOB_WAIT: timedelta = timedelta(minutes=10)
#: How often it looks again while it waits, in seconds.
JOB_POLL_SECONDS: float = 5.0


class DemoResetRefusedError(RuntimeError):
    """The reset did not run (a job outlasted the wait); the message says why.

    Raised by the periodic task, so the job is ``failed`` on the Jobs page
    rather than a quiet log line.
    """


class DemoResetOutcome(enum.StrEnum):
    """What one :func:`reset_demo` call did."""

    RESET = "reset"
    #: No demo household, or one being erased: nothing done.
    NO_DEMO = "no demo household"
    #: The reset refused (a job still running): the accounts are gone, the content is not reset.
    REFUSED = "refused"


@dataclass(frozen=True, slots=True)
class DemoResetReport:
    """What one :func:`reset_demo` call did: ids and counts only."""

    outcome: DemoResetOutcome
    household_id: int | None = None
    demo_accounts_deleted: int = 0
    #: Demo accounts kept because their deletion was refused (logged).
    demo_accounts_refused: int = 0
    #: How long it waited for running jobs.
    waited_seconds: float = 0.0
    documents_deleted: int = 0
    #: Mail-in tokens and allowed senders deleted.
    mail_in_rows_deleted: int = 0
    seed: SeedReport | None = None
    #: Why the reset refused, for :attr:`DemoResetOutcome.REFUSED`.
    refusal: str | None = None


class _WouldEraseTheDemo(Exception):
    """Deleting the account would leave the demo household empty, and so erase it."""


@dataclass(slots=True)
class _Deleted:
    accounts: int = 0
    refused: int = 0


async def _delete_demo_accounts(
    session: AsyncSession, household_id: int, tally: _Deleted, *, data_dir: Path | None
) -> list[int]:
    """Delete every demo account, each in a savepoint; households their deletion marked.

    Takes the demo login's lock first, so no account is made meanwhile; it
    is held until the caller's transaction ends. Flushes; does not commit.
    """
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": MINT_LOCK_KEY})
    accounts = (
        await session.execute(select(User.id, User.is_admin).where(User.is_demo).order_by(User.id))
    ).all()
    erased: list[int] = []
    for user_id, is_admin in accounts:
        try:
            if is_admin:
                # Deleting an operator is the operator's own call (the last
                # operator rule), never a nightly job's.
                raise AccountDeletionRefused("a demo account that is the operator")
            async with session.begin_nested():
                marked = await delete_account(session, user_id, data_dir=data_dir)
                if household_id in marked:
                    raise _WouldEraseTheDemo
        except (AccountDeletionRefused, ErasureRefused, _WouldEraseTheDemo) as error:
            tally.refused += 1
            # The type only: a refusal's text names households.
            logger.warning(
                "demo reset: kept demo account user_id=%s (%s)", user_id, type(error).__name__
            )
            continue
        tally.accounts += 1
        erased.extend(marked)
    return erased


async def _running_jobs(session: AsyncSession, household_id: int) -> int:
    count = int((await session.execute(_RUNNING_JOBS, _job_params(household_id))).scalar_one())
    await session.rollback()
    return count


async def _wait_for_jobs(
    sessions: DemoSessions, household_id: int, *, wait: timedelta, poll_seconds: float
) -> float:
    """Wait until the household runs no job, or ``wait`` is up; seconds waited."""
    started = time.monotonic()
    async with sessions.system() as session:
        while await _running_jobs(session, household_id):
            if time.monotonic() - started >= wait.total_seconds():
                break
            await asyncio.sleep(poll_seconds)
    return time.monotonic() - started


async def reset_demo(
    sessions: DemoSessions | None = None,
    *,
    today: date | None = None,
    job_wait: timedelta | None = None,
    poll_seconds: float | None = None,
    data_dir: Path | None = None,
) -> DemoResetReport:
    """Reset the demo household and delete every demo account; see the module docstring.

    ``today`` dates the new seed (default: today in Amsterdam). ``job_wait``
    and ``poll_seconds`` default to :data:`JOB_WAIT` and
    :data:`JOB_POLL_SECONDS`. The job queue must be open. Returns
    :attr:`DemoResetOutcome.REFUSED` when a job of the household still runs
    after the wait; the demo accounts are deleted by then.
    """
    sessions = sessions or DemoSessions()
    wait = job_wait if job_wait is not None else JOB_WAIT
    poll = poll_seconds if poll_seconds is not None else JOB_POLL_SECONDS
    tally = _Deleted()

    async with sessions.system() as session:
        household = await find_demo_household(session)
        if household is None or household.erasing_at is not None:
            logger.info("demo reset: no demo household, nothing to do")
            return DemoResetReport(DemoResetOutcome.NO_DEMO)
        household_id, name = household.id, household.name
        # 1. The visitors go first, so none is left working in it while it waits.
        erased = await _delete_demo_accounts(session, household_id, tally, data_dir=data_dir)
        await session.commit()

    # 2.
    waited = await _wait_for_jobs(sessions, household_id, wait=wait, poll_seconds=poll)

    # 3. and 4., in one transaction: reset_household commits it.
    async with sessions.system() as session:
        before_second_round = (tally.accounts, tally.refused, len(erased))
        erased += await _delete_demo_accounts(session, household_id, tally, data_dir=data_dir)
        mail_in = 0
        for model in (HouseholdEmailToken, HouseholdEmailSender):
            result = await session.execute(delete(model).where(model.household_id == household_id))
            mail_in += int(result.rowcount or 0)  # type: ignore[attr-defined]
        try:
            reset = await reset_household(session, household_id, confirm=name, data_dir=data_dir)
        except ErasureRefused as error:
            await session.rollback()
            # The rollback undid the second round of deletions with the reset, so
            # visitors who arrived during the wait would live another day. Delete
            # them again, on their own, and count only what is committed.
            tally.accounts, tally.refused, kept = before_second_round
            del erased[kept:]
            erased += await _delete_demo_accounts(session, household_id, tally, data_dir=data_dir)
            await session.commit()
            logger.error(
                "demo reset: refused for household_id=%s after waiting %.0f s for its "
                "running jobs; the demo accounts are deleted, the content is not reset",
                household_id,
                waited,
            )
            for marked_id in erased:
                await defer_erasure(marked_id)
            return DemoResetReport(
                DemoResetOutcome.REFUSED,
                household_id,
                demo_accounts_deleted=tally.accounts,
                demo_accounts_refused=tally.refused,
                waited_seconds=waited,
                refusal=str(error),
            )
    for marked_id in erased:
        await defer_erasure(marked_id)

    # 5.
    async with sessions.household(household_id) as session:
        seed = await seed_demo_documents(session, household_id, today=today)

    report = DemoResetReport(
        DemoResetOutcome.RESET,
        household_id,
        demo_accounts_deleted=tally.accounts,
        demo_accounts_refused=tally.refused,
        waited_seconds=waited,
        documents_deleted=reset.documents,
        mail_in_rows_deleted=mail_in,
        seed=seed,
    )
    # 6. The one record of the reset: ids and counts, never a name or a title.
    logger.info(
        "demo reset: household_id=%s demo_accounts_deleted=%s demo_accounts_refused=%s "
        "waited_seconds=%.0f documents_deleted=%s mail_in_rows_deleted=%s seeded_documents=%s "
        "seeded_notes=%s seeded_charts=%s jobs_queued=%s",
        household_id,
        report.demo_accounts_deleted,
        report.demo_accounts_refused,
        waited,
        report.documents_deleted,
        report.mail_in_rows_deleted,
        seed.documents,
        seed.notes,
        seed.charts,
        seed.jobs_queued,
    )
    return report
