"""Erasing a household, resetting one, and deleting an account (docs/architecture.md §1.3.3).

**The erasing state.** ``households.erasing_at`` is set by :func:`mark_for_erasure`
(an owner's ``DELETE /api/household``, or the last member deleting their
account). From then on the household is no one's to work in: requests, the MCP
server, jobs, invites and the email poll all refuse it (docs/admin.md §1.1.5).

**Erasure** (:func:`run_erasure`, run by the job ``erase_household``) works on
the app role in the household, so row-level security and an explicit
``household_id`` predicate both bound every statement (D1). Each step is
idempotent and commits on its own, so a run that dies is run again and
finishes:

1. delete the household's jobs that are not running;
2. while one of its jobs is running, and for at most :data:`RUNNING_JOB_GRACE`
   after the household was marked, wait (the job runs again later);
3. revoke each member's credentials for it;
4. delete each household table's rows, children first (:func:`erasure_tables`);
5. remove its storage root (``storage.remove_household_root``);
6. in one transaction holding the household's row ``FOR UPDATE``, delete what
   arrived meanwhile, the tokens and grants bound to it, the memberships and
   the household;
7. remove the storage root again, for a file a straggler wrote; then one log
   line with ids and counts and nothing else.

**Which tables** come from one place, ``models.TENANT_TABLES``, less
:data:`SURVIVES_ERASURE`; :data:`ACCOUNT_TABLES` tie a user or a credential to
the household. :func:`uncovered_household_tables` names any table with a
``household_id`` column in none of those, and a test runs it on the catalog.

**Reset** (:func:`reset_household`, ``library household reset``) deletes the
content tables, keeps the household, its members, invites and settings, and
seeds it again. **Deleting an account** is :func:`delete_account`.
"""

import enum
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from library.auth.service import revoke_household_credentials
from library.extraction.apply import get_or_create_user_recipient
from library.households.seed import seed_household
from library.households.service import MEMBERSHIP_LOCK_KEY
from library.models import (
    TENANT_TABLES,
    ApiToken,
    Base,
    Document,
    Household,
    HouseholdMembership,
    HouseholdRole,
    OAuthGrant,
    User,
)
from library.storage import LEGACY_HOUSEHOLD_ID, count_legacy, exports_dir, remove_household_root
from library.storage import remove as remove_stored_files
from library.tenancy import household_context, household_session, lock_in_household

logger = logging.getLogger(__name__)

#: The tables that tie a user or a credential to a household rather than hold
#: its data (not in ``TENANT_TABLES``, read across households). Erasure
#: deletes their rows for the household last, with the household.
ACCOUNT_TABLES: frozenset[str] = frozenset({"household_memberships", "api_tokens", "oauth_grants"})

#: Household tables whose rows outlive the household's erasure: the AI spend
#: ledger (migration 0057), whose rows hold the household's id (with no foreign
#: key), dates, surfaces, models, tokens and cost, and no content. Its user and
#: document are set NULL when those go.
SURVIVES_ERASURE: frozenset[str] = frozenset({"llm_spend"})

#: The household tables a reset keeps: who is invited and how it is set up,
#: its mail-in address and allowed senders included.
RESET_KEEPS: frozenset[str] = frozenset(
    {
        "household_invites",
        "household_settings",
        "household_pdf_passwords",
        "household_email_tokens",
        "household_email_senders",
    }
)

#: How long an erasure waits for the household's running jobs before going on.
RUNNING_JOB_GRACE: timedelta = timedelta(minutes=30)

#: The erasure job's own task, which its job deletion leaves alone.
ERASE_TASK: str = "library.jobs.erase_household"

#: The household's jobs: those naming it, and those from before jobs named
#: their household, tied to it by their document or held email. ``CAST``, not
#: ``::type``: ``text()`` leaves a ``:param::type`` unbound.
_HOUSEHOLD_JOBS: str = """
    j.task_name <> :erase_task
    AND (
      j.args ->> 'household_id' = :household_text
      OR (
        j.args ->> 'household_id' IS NULL
        AND (
          EXISTS (SELECT 1 FROM documents d
                  WHERE d.household_id = :household_id
                    AND d.id = CAST(j.args ->> 'document_id' AS bigint))
          OR EXISTS (SELECT 1 FROM held_emails e
                     WHERE e.household_id = :household_id
                       AND e.id = CAST(j.args ->> 'held_email_id' AS bigint))
        )
      )
    )
"""

_DELETE_WAITING_JOBS = text(
    f"DELETE FROM procrastinate_jobs j WHERE j.status <> 'doing' AND {_HOUSEHOLD_JOBS}"
)
_RUNNING_JOBS = text(
    f"SELECT count(*) FROM procrastinate_jobs j WHERE j.status = 'doing' AND {_HOUSEHOLD_JOBS}"
)


class ErasureRefused(Exception):
    """An erasure or reset Library will not do; the message says why and what to do."""


class AccountDeletionRefused(Exception):
    """An account Library will not delete yet; the message says why and what to do."""


class ErasureOutcome(enum.StrEnum):
    """What one :func:`run_erasure` call did."""

    ERASED = "erased"
    #: A job of the household is running: run again later.
    WAITING = "waiting"
    #: The household was gone already; its root is removed if anything was left.
    ALREADY_ERASED = "already erased"


@dataclass(frozen=True)
class ErasureReport:
    """What one :func:`run_erasure` call did: ids and counts only."""

    household_id: int
    outcome: ErasureOutcome
    #: Rows deleted, by table.
    rows: dict[str, int] = field(default_factory=dict)
    #: Members whose credentials were revoked.
    members: int = 0
    #: Files removed from the storage root.
    files: int = 0


@dataclass(frozen=True)
class ResetReport:
    """What one :func:`reset_household` did."""

    household_id: int
    rows: dict[str, int]
    members: int
    documents: int


def erasure_tables() -> list[str]:
    """The household tables erasure deletes, children first (``sorted_tables``, reversed)."""
    return [
        table.name
        for table in reversed(Base.metadata.sorted_tables)
        if table.name in TENANT_TABLES and table.name not in SURVIVES_ERASURE
    ]


def uncovered_household_tables(catalog: Iterable[str]) -> set[str]:
    """Tables of ``catalog`` (each with a ``household_id``) that no erasure set names."""
    return set(catalog) - set(erasure_tables()) - ACCOUNT_TABLES - SURVIVES_ERASURE


def legacy_refusal(household_id: int, *, data_dir: Path | None = None) -> str | None:
    """Why household 1 cannot be erased yet: files in the legacy layout. Else ``None``.

    Those files are all household 1's, but erasure removes one directory,
    ``households/<h>/``, and will not guess which files of the shared legacy
    trees to delete.
    """
    if household_id != LEGACY_HOUSEHOLD_ID:
        return None
    remaining = count_legacy(data_dir=data_dir)
    if not remaining:
        return None
    return (
        f"Household {household_id} still has {remaining} file(s) stored the way they were "
        "before households had storage roots, and erasing it would leave them behind. Ask "
        "whoever runs this Library to run `library storage adopt-legacy` on the host first "
        "(docs/deployment.md §1.7.4), then try again."
    )


def _job_params(household_id: int) -> dict[str, object]:
    return {
        "household_id": household_id,
        "household_text": str(household_id),
        "erase_task": ERASE_TASK,
    }


async def _delete_rows(session: AsyncSession, table: str, household_id: int) -> int:
    """Delete one household table's rows of ``household_id``; how many.

    The predicate is explicit, beside the row-level security of an app-role
    session. The seam a test breaks to stop an erasure halfway.
    """
    target = Base.metadata.tables[table]
    result = await session.execute(delete(target).where(target.c.household_id == household_id))
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def mark_for_erasure(
    session: AsyncSession, household_id: int, *, data_dir: Path | None = None
) -> datetime:
    """Mark ``household_id`` for erasure (once); when it was marked.

    Raises :class:`ErasureRefused` for household 1 while legacy files remain.
    Flushes; does not commit. The caller queues the erasure after committing.
    """
    refusal = legacy_refusal(household_id, data_dir=data_dir)
    if refusal is not None:
        raise ErasureRefused(refusal)
    household = (
        await session.execute(
            select(Household)
            .where(Household.id == household_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if household.erasing_at is None:
        household.erasing_at = datetime.now(UTC)
        await session.flush()
    return household.erasing_at


async def run_erasure(
    household_id: int, *, data_dir: Path | None = None, now: datetime | None = None
) -> ErasureReport:
    """Erase one household marked for erasure; what it did (module docstring).

    Raises :class:`ErasureRefused` for a household not marked, and for
    household 1 while legacy files remain.
    """
    moment = now or datetime.now(UTC)
    rows: dict[str, int] = {}
    async with household_session(household_id) as session:
        found = (
            await session.execute(
                select(Household.id, Household.erasing_at).where(Household.id == household_id)
            )
        ).one_or_none()
        if found is None:
            files = remove_household_root(household_id, data_dir=data_dir)
            return ErasureReport(household_id, ErasureOutcome.ALREADY_ERASED, files=files)
        if found.erasing_at is None:
            raise ErasureRefused(
                f"household {household_id} is not marked for erasure; an owner erases it "
                "with DELETE /api/household"
            )
        refusal = legacy_refusal(household_id, data_dir=data_dir)
        if refusal is not None:
            raise ErasureRefused(refusal)

        params = _job_params(household_id)
        await session.execute(_DELETE_WAITING_JOBS, params)
        running = int((await session.execute(_RUNNING_JOBS, params)).scalar_one())
        await session.commit()
        if running and moment - found.erasing_at < RUNNING_JOB_GRACE:
            return ErasureReport(household_id, ErasureOutcome.WAITING)

        members = list(
            (
                await session.execute(
                    select(HouseholdMembership.user_id).where(
                        HouseholdMembership.household_id == household_id
                    )
                )
            )
            .scalars()
            .all()
        )
        for user_id in members:
            await revoke_household_credentials(session, user_id, household_id)
        await session.commit()

        for table in erasure_tables():
            rows[table] = await _delete_rows(session, table, household_id)
            await session.commit()
        files = remove_household_root(household_id, data_dir=data_dir)

        # Last, in one transaction: an insert's foreign key takes FOR KEY SHARE
        # on the household's row, which this lock waits for and then blocks, so
        # a write that got in before the mark either is deleted here or fails.
        await session.execute(
            select(Household.id).where(Household.id == household_id).with_for_update()
        )
        for table in erasure_tables():
            rows[table] += await _delete_rows(session, table, household_id)
        await session.execute(delete(ApiToken).where(ApiToken.household_id == household_id))
        await session.execute(delete(OAuthGrant).where(OAuthGrant.household_id == household_id))
        await session.execute(
            delete(HouseholdMembership).where(HouseholdMembership.household_id == household_id)
        )
        await session.execute(delete(Household).where(Household.id == household_id))
        await session.commit()
    files += remove_household_root(household_id, data_dir=data_dir)
    report = ErasureReport(household_id, ErasureOutcome.ERASED, rows, len(members), files)
    # The one record of the erasure: ids and counts, never a name or a title.
    logger.info(
        "household erased: household_id=%s members=%s rows=%s documents=%s files=%s",
        household_id,
        report.members,
        sum(rows.values()),
        rows.get("documents", 0),
        files,
    )
    return report


# ------------------------------------------------------------------- reset


async def reset_household(
    session: AsyncSession, household_id: int, *, confirm: str, data_dir: Path | None = None
) -> ResetReport:
    """Delete a household's content and seed it again; keep it, its members, invites, settings.

    For the operator's CLI, on a system session (every predicate here is
    explicit). Refuses (:class:`ErasureRefused`) a name that is not the
    household's, a household being erased, and one with a running job. The
    rows go in one transaction holding the household's row ``FOR UPDATE``,
    so an upload made meanwhile waits and lands in the clean household. The
    deleted documents' stored files, and the household's exports, are
    removed after the commit, from the household's own root only
    (``storage.remove``): a household-1 file still in the legacy layout stays
    on disk until ``library storage adopt-legacy`` has moved it. Commits.
    """
    household = (
        await session.execute(
            select(Household).where(Household.id == household_id).with_for_update()
        )
    ).scalar_one_or_none()
    if household is None:
        raise ErasureRefused(f"there is no household {household_id}")
    if household.name != confirm:
        raise ErasureRefused(
            f"--confirm {confirm!r} does not match household {household_id}'s name, "
            f"{household.name!r}, so nothing was reset. Pass its name exactly."
        )
    if household.erasing_at is not None:
        raise ErasureRefused(f"household {household_id} is being erased")
    params = _job_params(household_id)
    if int((await session.execute(_RUNNING_JOBS, params)).scalar_one()):
        raise ErasureRefused(
            f"a job of household {household_id} is running. Run the reset again when the "
            "worker is idle."
        )
    await session.execute(_DELETE_WAITING_JOBS, params)
    digests = list(
        (
            await session.execute(
                select(Document.sha256).where(Document.household_id == household_id)
            )
        )
        .scalars()
        .all()
    )
    rows = {
        table: await _delete_rows(session, table, household_id)
        for table in erasure_tables()
        if table not in RESET_KEEPS
    }
    members = list(
        (
            await session.execute(
                select(User)
                .join(HouseholdMembership, HouseholdMembership.user_id == User.id)
                .where(HouseholdMembership.household_id == household_id)
                .order_by(User.id)
            )
        )
        .scalars()
        .all()
    )
    with household_context(household_id):
        await seed_household(session, household_id)
        for user in members:
            await get_or_create_user_recipient(session, user, household_id=household_id)
    await session.commit()
    for digest in digests:
        remove_stored_files(digest, household_id=household_id, data_dir=data_dir)
    exports = exports_dir(household_id, data_dir=data_dir)
    if exports.is_dir() and not exports.is_symlink():
        for path in exports.iterdir():
            path.unlink(missing_ok=True)
    return ResetReport(household_id, rows, len(members), len(digests))


# ------------------------------------------------------------- an account


async def delete_account(
    session: AsyncSession, user_id: int, *, data_dir: Path | None = None
) -> list[int]:
    """Delete user ``user_id``; the households marked for erasure because they were its alone.

    Under each household's membership lock: refuses
    (:class:`AccountDeletionRefused`) while the user is the only owner of a
    household that has other members (one being erased aside). Each household
    where the user is the only member is marked for erasure
    (:func:`mark_for_erasure`, which may refuse household 1). Then the user
    row is deleted, and its foreign keys do the rest in every household:
    sessions, tokens, grants, devices, memberships, saved views, exports and
    Ask threads go; documents, comments and held mail keep their place with
    no author. Flushes; does not commit. The caller queues the erasures after
    committing. The operator rule (the last operator) is the caller's.
    """
    household_ids = sorted(
        (
            await session.execute(
                select(HouseholdMembership.household_id).where(
                    HouseholdMembership.user_id == user_id
                )
            )
        )
        .scalars()
        .all()
    )
    for household_id in household_ids:
        await lock_in_household(session, MEMBERSHIP_LOCK_KEY, household_id=household_id)
    memberships = (
        await session.execute(
            select(
                HouseholdMembership.household_id,
                HouseholdMembership.role,
                Household.name,
                Household.erasing_at,
            )
            .join(Household, Household.id == HouseholdMembership.household_id)
            .where(HouseholdMembership.user_id == user_id)
            .order_by(HouseholdMembership.household_id)
        )
    ).all()
    alone: list[int] = []
    blocked: list[str] = []
    for household_id, role, name, erasing_at in memberships:
        if erasing_at is not None:
            continue
        others = (
            (
                await session.execute(
                    select(HouseholdMembership.role).where(
                        HouseholdMembership.household_id == household_id,
                        HouseholdMembership.user_id != user_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not others:
            alone.append(household_id)
        elif role == HouseholdRole.OWNER.value and HouseholdRole.OWNER.value not in others:
            blocked.append(name)
    if blocked:
        names = ", ".join(repr(name) for name in blocked)
        raise AccountDeletionRefused(
            f"You are the only owner of {names}, which other people still belong to, so your "
            "account was not deleted. Make one of them an owner, or remove them, first."
        )
    for household_id in alone:
        await mark_for_erasure(session, household_id, data_dir=data_dir)
    await session.execute(delete(User).where(User.id == user_id))
    await session.flush()
    return alone


async def active_operator_count(session: AsyncSession) -> int:
    """How many active users hold the operator flag."""
    return int(
        (
            await session.execute(
                select(func.count()).select_from(User).where(User.is_admin, User.is_active)
            )
        ).scalar_one()
    )
