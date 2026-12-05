"""The public demo's throwaway accounts: find the demo household, count and make accounts.

"Try the demo" (``POST /api/auth/demo``, ``library.api.demo``) makes one
account per visit: a viewer of the demo household (``households.is_demo``,
at most one), marked ``users.is_demo`` so the route gate refuses it what a
visitor must not have (``auth.route_policy.DEMO_DENIED``) and the nightly
reset deletes it. The account has no email and no ``signed_up_at``, so
signup, verification, the signup purge and invites never meet it, and
public signup can be turned on without touching the demo. It has no
password either: its hash is of a random secret nobody keeps, so the session
made with it is the only way in.

Two limits keep the route from being an account factory (evaluation F4):
a per-client bucket (:func:`login_wait`), and a ceiling on live demo
accounts that :func:`mint_demo_account` checks under a lock, so two visitors
at once cannot both slip under it. No FastAPI here; ``library.api.demo``
turns these into the two routes.
"""

import secrets

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from library.auth.passwords import hash_password
from library.auth.ratelimit import limiter
from library.households.service import add_member
from library.models import Household, HouseholdRole, User

#: What every demo account is called in the app.
DEMO_DISPLAY_NAME: str = "Demo visitor"
#: Every demo account's username starts with this, then random hex.
USERNAME_PREFIX: str = "demo-"
#: Random bytes in a username: 16 hex characters, so two never meet.
_USERNAME_BYTES: int = 8

#: The limiter bucket demo logins are counted in, per client, over an hour.
LOGIN_BUCKET: str = "demo-login"
LOGIN_WINDOW_SECONDS: float = 60 * 60

#: The transaction-scoped advisory lock every mint takes, so the count and
#: the new account happen as one.
MINT_LOCK_KEY: int = 0x4C49_4244  # "LIBD"


class DemoFullError(Exception):
    """The demo has as many live accounts as it may hold."""


async def demo_household_id(session: AsyncSession) -> int | None:
    """The demo household's id; ``None`` when there is none, or it is being erased."""
    return (
        await session.execute(
            select(Household.id).where(Household.is_demo, Household.erasing_at.is_(None))
        )
    ).scalar_one_or_none()


async def demo_account_count(session: AsyncSession) -> int:
    """How many demo accounts exist (``users.is_demo``), whoever made them."""
    return int((await session.execute(select(func.count()).where(User.is_demo))).scalar_one())


def login_wait(client: str, per_hour: int) -> int:
    """Count a demo login from ``client``; seconds to wait, 0 when it may go ahead.

    A refused login is not counted, so retrying does not stretch the wait.
    """
    return limiter.hit(LOGIN_BUCKET, client, per_hour, LOGIN_WINDOW_SECONDS)


async def mint_demo_account(session: AsyncSession, household_id: int, *, max_accounts: int) -> User:
    """Make a demo account, a viewer of ``household_id``, and commit it.

    Raises :class:`DemoFullError`, with nothing written and the transaction
    rolled back, when ``max_accounts`` demo accounts exist already; and
    :class:`~library.tenancy.HouseholdErasingError` (from ``add_member``)
    when the household began erasing since it was found. The account gets no
    recipient in the household (``add_member`` skips one for a demo account).
    """
    # Hashed before the lock is taken: Argon2 is the slow part, and the
    # secret is thrown away, so no password opens this account.
    password_hash = hash_password(secrets.token_urlsafe(32))
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": MINT_LOCK_KEY})
    if await demo_account_count(session) >= max_accounts:
        await session.rollback()
        raise DemoFullError
    user = User(
        username=f"{USERNAME_PREFIX}{secrets.token_hex(_USERNAME_BYTES)}",
        password_hash=password_hash,
        display_name=DEMO_DISPLAY_NAME,
        is_active=True,
        is_demo=True,
    )
    session.add(user)
    await session.flush()
    await add_member(session, household_id, user, HouseholdRole.VIEWER)
    await session.commit()
    return user
