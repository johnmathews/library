"""Setting up the public demo's household, seeding it and removing it (docs/admin.md §1.1.8).

:func:`setup_demo` (``library demo setup``) makes the one demo household:

1. an account named "Demo owner" (username :data:`OWNER_USERNAME`) that
   cannot sign in: no email, a password nobody knows, and ``is_active``
   false. It is not a demo account (``users.is_demo``), so the nightly
   reset (``library.demo.reset``) keeps it, and it owns the household so
   that a visitor leaving never leaves the household empty;
2. the household "Demo library" (:data:`HOUSEHOLD_NAME`) owned by it, marked
   ``is_demo``, with no Ask on the operator's subscription and its AI caps:
   :data:`DAILY_AI_CAP_USD` a day and :data:`MONTHLY_AI_CAP_USD` a month,
   just over a 31-day month of the daily cap, so the daily cap is the one
   that binds;
3. the made-up archive, through ``library.demo.seed.seed_demo_documents``.

The operator is never made a member: every member gets a recipient in the
household's shared vocabulary, which would show the operator's real name to
strangers.

:func:`seed_demo` (``library demo seed``) seeds the demo household again
once it is empty. :func:`remove_demo` (``library demo remove``) deletes the
demo accounts and the owner, which marks the household for erasure; the
erasure job then removes it as any household's erasure does.

The work needs a session on the system role (the account and the household
are in no household yet) and one on the app role in the demo household (the
seed refuses any other). :class:`DemoSessions` hands out both: by default
the worker's process-wide ones, and the CLI's own engines in a command.
"""

import secrets
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from library.auth.passwords import hash_password
from library.demo.accounts import MINT_LOCK_KEY
from library.demo.seed import DemoSeedRefusedError, SeedReport, seed_demo_documents
from library.households.erase import delete_account, mark_for_erasure
from library.households.service import create_household
from library.models import Chart, Document, Household, HouseholdMembership, User
from library.tenancy import household_session, system_session

#: The demo household's name. ``library household reset --confirm`` takes it.
HOUSEHOLD_NAME: str = "Demo library"
#: The demo owner's username and the name the app shows for it.
OWNER_USERNAME: str = "demo-owner"
OWNER_DISPLAY_NAME: str = "Demo owner"

#: The demo household's AI caps, in USD (docs/admin.md §1.1.8). The monthly
#: one is just over 31 days of the daily one, so it never binds first; left
#: at the instance default (``household_monthly_ai_cap_usd``, $5) it would
#: stop Ask after two and a half days of visitors.
DAILY_AI_CAP_USD: Decimal = Decimal("2.00")
MONTHLY_AI_CAP_USD: Decimal = Decimal("62.00")

SystemSessions = Callable[[], AbstractAsyncContextManager[AsyncSession]]
HouseholdSessions = Callable[[int], AbstractAsyncContextManager[AsyncSession]]


@dataclass(frozen=True, slots=True)
class DemoSessions:
    """Where the demo's work gets its sessions.

    ``system()`` opens a session on the system role in no household;
    ``household(h)`` opens one on the app role working in ``h``. The
    defaults are the worker's process-wide engines (``library.tenancy``).
    """

    system: SystemSessions = system_session
    household: HouseholdSessions = household_session


class DemoSetupRefusedError(Exception):
    """The demo was not set up, seeded or removed; the message says why and what to do."""


@dataclass(frozen=True, slots=True)
class SetupReport:
    """What :func:`setup_demo` made."""

    household_id: int
    owner_id: int
    seed: SeedReport


@dataclass(frozen=True, slots=True)
class RemoveReport:
    """What :func:`remove_demo` did."""

    household_id: int
    #: Demo accounts deleted, the owner not counted.
    demo_accounts: int


async def find_demo_household(session: AsyncSession) -> Household | None:
    """The demo household (``households.is_demo``, at most one), erasing or not; else ``None``."""
    return (await session.execute(select(Household).where(Household.is_demo))).scalar_one_or_none()


def _exists_refusal(household: Household) -> str:
    if household.erasing_at is not None:
        return (
            f"the demo household (household {household.id}, {household.name!r}) is still being "
            "erased, so no new one was set up. Wait for its erasure job to finish (the Jobs "
            "page shows it), then run `library demo setup` again."
        )
    return (
        f"there is a demo household already (household {household.id}, {household.name!r}), "
        "so nothing was set up. To start it clean, run `library demo reset`."
    )


async def _make_owner(session: AsyncSession) -> User:
    taken = await session.scalar(select(User.id).where(User.username == OWNER_USERNAME))
    if taken is not None:
        raise DemoSetupRefusedError(
            f"a user named {OWNER_USERNAME!r} exists already (user {taken}), so the demo was not "
            "set up: its owner takes that name. Rename or delete that user first."
        )
    owner = User(
        username=OWNER_USERNAME,
        display_name=OWNER_DISPLAY_NAME,
        # A secret nobody keeps: no password opens the account, and it is
        # disabled besides.
        password_hash=hash_password(secrets.token_urlsafe(32)),
        is_active=False,
        is_demo=False,
    )
    session.add(owner)
    await session.flush()
    return owner


async def setup_demo(
    sessions: DemoSessions | None = None, *, today: date | None = None
) -> SetupReport:
    """Make the demo household and seed it; see the module docstring.

    Raises :class:`DemoSetupRefusedError`, with nothing written, when a demo
    household exists (being erased or not) or the owner's username is taken.
    The household and its owner are committed before the seed, so a seed
    that fails leaves an empty or half-seeded demo household, which
    ``library demo reset`` makes whole. The job queue must be open, as for
    the seed (``job_app.open_async()``).
    """
    sessions = sessions or DemoSessions()
    async with sessions.system() as session:
        existing = await find_demo_household(session)
        if existing is not None:
            raise DemoSetupRefusedError(_exists_refusal(existing))
        owner = await _make_owner(session)
        household = await create_household(session, owner.id, HOUSEHOLD_NAME)
        await session.execute(
            update(Household)
            .where(Household.id == household.id)
            .values(
                is_demo=True,
                allow_subscription=False,
                daily_ai_cap_usd=DAILY_AI_CAP_USD,
                monthly_ai_cap_usd=MONTHLY_AI_CAP_USD,
            )
        )
        try:
            await session.commit()
        except IntegrityError:
            # Another setup made a demo household meanwhile
            # (``uq_households_one_demo``).
            await session.rollback()
            existing = await find_demo_household(session)
            raise DemoSetupRefusedError(
                _exists_refusal(existing) if existing else "another setup ran at the same time"
            ) from None
        household_id, owner_id = household.id, owner.id
    async with sessions.household(household_id) as session:
        seed = await seed_demo_documents(session, household_id, today=today)
    return SetupReport(household_id=household_id, owner_id=owner_id, seed=seed)


async def seed_demo(
    sessions: DemoSessions | None = None, *, today: date | None = None
) -> SeedReport:
    """Seed the demo household, which must be empty; what was filed.

    Raises :class:`DemoSetupRefusedError` when there is no demo household,
    it is being erased, or it holds a document or a chart (the counts read
    on the app role in it, so row-level security keeps them to it). The job
    queue must be open.
    """
    sessions = sessions or DemoSessions()
    async with sessions.system() as session:
        household = await find_demo_household(session)
    if household is None:
        raise DemoSetupRefusedError(
            "there is no demo household, so nothing was seeded. Run `library demo setup` to make "
            "one; it seeds it too."
        )
    if household.erasing_at is not None:
        raise DemoSetupRefusedError(
            f"the demo household (household {household.id}) is being erased, so nothing was seeded."
        )
    async with sessions.household(household.id) as session:
        try:
            return await seed_demo_documents(session, household.id, today=today)
        except DemoSeedRefusedError:
            await session.rollback()
            documents = await session.scalar(select(func.count()).select_from(Document))
            charts = await session.scalar(select(func.count()).select_from(Chart))
            if not documents and not charts:
                raise
            raise DemoSetupRefusedError(
                f"the demo household (household {household.id}) already holds {documents} "
                f"documents and {charts} charts, so nothing was seeded. Run `library demo reset` "
                "to start it clean."
            ) from None


async def remove_demo(sessions: DemoSessions | None = None, *, confirm: str) -> RemoveReport:
    """Delete the demo accounts and the demo owner, which marks the demo household for erasure.

    ``confirm`` must be the demo household's exact name. Under the demo
    login's lock, so no visitor joins meanwhile: every demo account goes
    first, then the owner through ``delete_account``, which marks the
    household (then the owner's alone) for erasure. Commits. The caller
    queues the erasure (``jobs.defer_erasure``), which deletes the
    household's rows and files as any erasure does; the AI spend ledger's
    rows stay. Raises :class:`DemoSetupRefusedError` when there is no demo
    household, the name does not match, or it has members other than the
    owner and demo accounts (someone was added by hand: remove them first).
    """
    sessions = sessions or DemoSessions()
    async with sessions.system() as session:
        household = await find_demo_household(session)
        if household is None:
            raise DemoSetupRefusedError(
                "there is no demo household, so there is nothing to remove."
            )
        if household.name != confirm:
            raise DemoSetupRefusedError(
                f"--confirm {confirm!r} does not match the demo household's name, "
                f"{household.name!r}, so nothing was removed. Pass its name exactly."
            )
        await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": MINT_LOCK_KEY})
        members = (
            await session.execute(
                select(User.id, User.username, User.is_demo)
                .join(HouseholdMembership, HouseholdMembership.user_id == User.id)
                .where(HouseholdMembership.household_id == household.id)
                .order_by(User.is_demo.desc(), User.id)
            )
        ).all()
        others = [name for _, name, is_demo in members if not is_demo and name != OWNER_USERNAME]
        if others:
            raise DemoSetupRefusedError(
                f"the demo household has members who are not demo accounts ({', '.join(others)}), "
                "so nothing was removed. Remove them from it first."
            )
        demo = [user_id for user_id, _, is_demo in members if is_demo]
        owner = [user_id for user_id, name, is_demo in members if name == OWNER_USERNAME]
        for user_id in [*demo, *owner]:
            await delete_account(session, user_id)
        if not owner:
            # No owner left to delete: mark it directly, as its last member's
            # deletion would have.
            await mark_for_erasure(session, household.id)
        await session.commit()
        return RemoveReport(household_id=household.id, demo_accounts=len(demo))
