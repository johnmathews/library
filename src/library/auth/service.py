"""Session and API-token lifecycle: create, validate, revoke.

Tokens are opaque secrets held only by the client; the database stores
their SHA-256 hex digest (``token_hash``), so a database leak does not
leak credentials. Validation refreshes sliding expiry / last-used
timestamps, write-throttled to roughly once per ``TOUCH_INTERVAL`` so
every request does not become an UPDATE.

An API token, like an OAuth grant, is tied to one household
(``household_id``), named when it is created. One made before tokens named a
household is tied at its first validation to its user's household, when the
user has exactly one (:func:`only_household_of`), and keeps it from then on:
a token never moves to another household on its own.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from library.auth.passwords import hash_password, verify_password
from library.config import get_settings
from library.models import (
    ApiToken,
    HouseholdMembership,
    OAuthAuthorizationCode,
    OAuthGrant,
    OAuthToken,
    User,
    UserDevice,
)
from library.models import Session as SessionModel

API_TOKEN_PREFIX: str = "library_"
_TOKEN_BYTES: int = 32  # 256-bit secrets
TOUCH_INTERVAL: timedelta = timedelta(minutes=5)

#: The known-device cookie (see ``UserDevice`` and ``library.auth.ratelimit``).
DEVICE_COOKIE: str = "library_device"
#: A device stays known this long after its last successful login.
DEVICE_TTL: timedelta = timedelta(days=365)
#: Devices remembered per user; signing in on a new one past this forgets the
#: least recently used. Bounds the table for scripts that log in cookieless.
MAX_DEVICES_PER_USER: int = 20


def sha256_hex(value: str) -> str:
    """SHA-256 hex digest of a token string (the stored form)."""
    return hashlib.sha256(value.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


_dummy_hash: str | None = None


def dummy_password_hash() -> str:
    """An Argon2 hash of a random secret, built on first use and then kept.

    Built lazily, so it carries the parameters of whichever hasher is active
    when the first login runs (the test suite swaps in cheap ones), and costs
    nothing for processes that never log anyone in.
    """
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password(secrets.token_urlsafe(_TOKEN_BYTES))
    return _dummy_hash


async def user_for_login(db: AsyncSession, identifier: str) -> User | None:
    """The account ``identifier`` names: its username, or else its verified email.

    The username is compared exactly. An email is compared without case, and
    only a verified one signs anyone in (docs/accounts.md §1.1). An account
    from signup is found by its email before it is verified too, so that the
    login route can refuse it with its own answer once the password is right
    (docs/accounts.md §1.7); every caller has to check
    ``accounts.service.is_pending_signup``.
    """
    user = (await db.execute(select(User).where(User.username == identifier))).scalar_one_or_none()
    if user is not None or "@" not in identifier:
        return user
    return (
        await db.execute(
            select(User).where(
                func.lower(User.email) == identifier.strip().lower(),
                or_(User.email_verified_at.is_not(None), User.signed_up_at.is_not(None)),
            )
        )
    ).scalar_one_or_none()


async def authenticate_user(db: AsyncSession, username: str, password: str) -> User | None:
    """The user, iff ``username`` names one (:func:`user_for_login`), it is active,
    the password matches (:func:`check_login`), and it is not a signup still
    waiting for its email to be confirmed (docs/accounts.md §1.7)."""
    user = check_login(await user_for_login(db, username), password)
    if user is not None and user.signed_up_at is not None and user.email_verified_at is None:
        return None
    return user


def login_name(user: User | None, typed: str) -> str:
    """The name a login attempt is counted under: the account's username when
    what was typed names one, else what was typed.

    So an account has one lockout budget whether it is signed in to by its
    username or by its email (docs/accounts.md §1.5).
    """
    return user.username if user is not None else typed


def check_login(user: User | None, password: str) -> User | None:
    """``user``, iff it is active and ``password`` is its password.

    No account or a disabled one still runs one verification, against
    ``dummy_password_hash()``, so every failure costs the same Argon2 work
    and the response time does not reveal which usernames or emails exist or
    are active.
    """
    if user is None or not user.is_active:
        verify_password(password, dummy_password_hash())
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


# -------------------------------------------------------------------- sessions


async def create_session(db: AsyncSession, user: User) -> str:
    """Create a session row for the user; returns the raw cookie token."""
    raw = secrets.token_urlsafe(_TOKEN_BYTES)
    now = _now()
    db.add(
        SessionModel(
            token_hash=sha256_hex(raw),
            user_id=user.id,
            expires_at=now + timedelta(days=get_settings().session_ttl_days),
            last_seen_at=now,
        )
    )
    await db.commit()
    return raw


async def validate_session(db: AsyncSession, raw: str) -> User | None:
    """The session's active user, refreshing sliding expiry; None if invalid.

    Invalid means unknown, idle past its sliding expiry, older than
    ``session_absolute_days`` however active, or its user disabled.
    """
    record = await validate_session_record(db, raw)
    return None if record is None else record.user


async def validate_session_record(db: AsyncSession, raw: str) -> SessionModel | None:
    """As :func:`validate_session`, but the session row, with its ``user`` loaded."""
    record = (
        await db.execute(
            select(SessionModel)
            .options(joinedload(SessionModel.user))
            .where(SessionModel.token_hash == sha256_hex(raw))
        )
    ).scalar_one_or_none()
    now = _now()
    if record is None or record.expires_at <= now or not record.user.is_active:
        return None
    if now - record.created_at > timedelta(days=get_settings().session_absolute_days):
        return None
    if record.last_seen_at is None or now - record.last_seen_at >= TOUCH_INTERVAL:
        record.last_seen_at = now
        record.expires_at = now + timedelta(days=get_settings().session_ttl_days)
        await db.commit()
    return record


async def revoke_session(db: AsyncSession, raw: str) -> None:
    """Delete the session row; the cookie is dead server-side immediately."""
    await db.execute(delete(SessionModel).where(SessionModel.token_hash == sha256_hex(raw)))
    await db.commit()


# --------------------------------------------------------------- known devices


async def find_known_device(db: AsyncSession, raw: str, username: str) -> UserDevice | None:
    """The device row for a ``library_device`` cookie, iff it was issued to the
    user called ``username`` and that user signed in on it within ``DEVICE_TTL``.

    The username is compared exactly, as ``authenticate_user`` does, so a
    browser shared by two people is a known device only for whoever it was
    last issued to.
    """
    return (
        await db.execute(
            select(UserDevice)
            .join(User, User.id == UserDevice.user_id)
            .where(
                UserDevice.token_hash == sha256_hex(raw),
                User.username == username,
                UserDevice.last_seen_at > _now() - DEVICE_TTL,
            )
        )
    ).scalar_one_or_none()


async def remember_device(
    db: AsyncSession, user: User, device: UserDevice | None, raw: str | None
) -> str:
    """Record a successful login on this browser; returns the cookie value.

    ``device`` and ``raw`` are the known device and its cookie from
    ``find_known_device``, when the browser presented one: its
    ``last_seen_at`` moves to now and the same token is returned, so the
    cookie is only renewed. Otherwise a new device is created for ``user``,
    and the user's expired devices, and any beyond ``MAX_DEVICES_PER_USER``
    (least recently seen first), are forgotten.
    """
    now = _now()
    if device is not None and raw is not None:
        device.last_seen_at = now
        await db.commit()
        return raw
    token = secrets.token_urlsafe(_TOKEN_BYTES)
    db.add(UserDevice(user_id=user.id, token_hash=sha256_hex(token), last_seen_at=now))
    await db.flush()
    await db.execute(
        delete(UserDevice).where(
            UserDevice.user_id == user.id, UserDevice.last_seen_at <= now - DEVICE_TTL
        )
    )
    keep = (
        select(UserDevice.id)
        .where(UserDevice.user_id == user.id)
        .order_by(UserDevice.last_seen_at.desc(), UserDevice.id.desc())
        .limit(MAX_DEVICES_PER_USER)
    )
    await db.execute(
        delete(UserDevice).where(UserDevice.user_id == user.id, UserDevice.id.not_in(keep))
    )
    await db.commit()
    return token


# ------------------------------------------------------------------ households


async def only_household_of(db: AsyncSession, user_id: int) -> int | None:
    """The household ``user_id`` is a member of when there is exactly one; else None.

    What a token or grant made before they named a household is tied to at
    its first use: with one household there is no doubt which was meant, and
    with none or several Library does not guess.
    """
    households = (
        (
            await db.execute(
                select(HouseholdMembership.household_id)
                .where(HouseholdMembership.user_id == user_id)
                .limit(2)
            )
        )
        .scalars()
        .all()
    )
    return households[0] if len(households) == 1 else None


# ------------------------------------------------------------------ API tokens


async def create_api_token(
    db: AsyncSession, user: User, name: str, *, household_id: int
) -> tuple[str, ApiToken]:
    """Create a named API token tied to ``household_id``; returns (one-time secret, token row).

    The caller has checked that ``user`` is a member of the household: the
    route passes the household its request works in.
    """
    raw = API_TOKEN_PREFIX + secrets.token_urlsafe(_TOKEN_BYTES)
    token = ApiToken(
        user_id=user.id, name=name, token_hash=sha256_hex(raw), household_id=household_id
    )
    db.add(token)
    await db.commit()
    return raw, token


async def validate_api_token(db: AsyncSession, raw: str) -> User | None:
    """The token's active user, touching last_used_at; None if invalid/revoked."""
    token = await validate_api_token_record(db, raw)
    return None if token is None else token.user


async def validate_api_token_record(db: AsyncSession, raw: str) -> ApiToken | None:
    """As :func:`validate_api_token`, but the token row, with its ``user`` loaded.

    A token with no household is tied here to its user's only household
    (:func:`only_household_of`); with none or several it stays untied, and
    the caller refuses it when it needs a household.
    """
    token = (
        await db.execute(
            select(ApiToken)
            .options(joinedload(ApiToken.user))
            .where(ApiToken.token_hash == sha256_hex(raw))
        )
    ).scalar_one_or_none()
    if token is None or token.revoked_at is not None or not token.user.is_active:
        return None
    changed = False
    if token.household_id is None:
        household_id = await only_household_of(db, token.user_id)
        if household_id is not None:
            token.household_id = household_id
            changed = True
    now = _now()
    if token.last_used_at is None or now - token.last_used_at >= TOUCH_INTERVAL:
        token.last_used_at = now
        changed = True
    if changed:
        await db.commit()
    return token


async def revoke_api_token(db: AsyncSession, user: User, token_id: int) -> bool:
    """Revoke the user's token by id; False if it isn't theirs (or unknown)."""
    token = (
        await db.execute(
            select(ApiToken).where(ApiToken.id == token_id, ApiToken.user_id == user.id)
        )
    ).scalar_one_or_none()
    if token is None:
        return False
    if token.revoked_at is None:
        token.revoked_at = _now()
        await db.commit()
    return True


async def revoke_household_credentials(db: AsyncSession, user_id: int, household_id: int) -> None:
    """Take a user's credentials out of a household they are leaving, or are removed from.

    - API tokens and OAuth grants bound to ``household_id`` get ``revoked_at``,
      and so do the OAuth access and refresh tokens under those grants; their
      unredeemed authorization codes are deleted.
    - So are the user's tokens and grants bound to no household. Each was
      made before tokens named a household, and would be tied at its next use
      to the user's only household, which may now be another one: a credential
      never moves to another household on its own (:func:`only_household_of`).
    - Browser sessions working in ``household_id`` are kept, and their choice
      cleared (``active_household_id`` set to ``NULL``): the user is still
      signed in, and works next in their only household, or chooses again.

    Flushes and does not commit: the caller removes the membership in the
    same transaction, so the two happen together or not at all.
    """
    moment = _now()
    bound_here = (ApiToken.household_id == household_id) | ApiToken.household_id.is_(None)
    await db.execute(
        update(ApiToken)
        .where(ApiToken.user_id == user_id, ApiToken.revoked_at.is_(None), bound_here)
        .values(revoked_at=moment)
    )
    grants = select(OAuthGrant.id).where(
        OAuthGrant.user_id == user_id,
        (OAuthGrant.household_id == household_id) | OAuthGrant.household_id.is_(None),
    )
    await db.execute(
        update(OAuthToken)
        .where(OAuthToken.grant_id.in_(grants), OAuthToken.revoked_at.is_(None))
        .values(revoked_at=moment)
    )
    await db.execute(
        delete(OAuthAuthorizationCode).where(OAuthAuthorizationCode.grant_id.in_(grants))
    )
    await db.execute(
        update(OAuthGrant)
        .where(OAuthGrant.id.in_(grants), OAuthGrant.revoked_at.is_(None))
        .values(revoked_at=moment)
    )
    await db.execute(
        update(SessionModel)
        .where(SessionModel.user_id == user_id, SessionModel.active_household_id == household_id)
        .values(active_household_id=None)
    )
    await db.flush()


async def revoke_all_credentials(
    db: AsyncSession, user_id: int, *, keep_session_id: int | None = None
) -> None:
    """Kill every credential of a user (used by `user disable`, `user passwd`,
    a password reset and, keeping the session that asked, a password change).

    Sessions are deleted; API tokens, OAuth grants and the OAuth access and
    refresh tokens under those grants get ``revoked_at``; unredeemed OAuth
    authorization codes are deleted. Re-enabling the user therefore brings
    none of them back: every connected app has to be approved again. Known
    devices are forgotten too: they sign no one in, but a browser that was
    trusted before the account was shut down should not keep its own lockout
    bucket afterwards. Open verification and reset links are deleted, so none
    minted before survives (docs/accounts.md §1.6). ``keep_session_id`` spares
    one session: the one that changed the password.
    """
    from library.accounts.models import AccountToken

    moment = _now()
    await db.execute(
        delete(AccountToken).where(AccountToken.user_id == user_id, AccountToken.used_at.is_(None))
    )
    sessions = delete(SessionModel).where(SessionModel.user_id == user_id)
    if keep_session_id is not None:
        sessions = sessions.where(SessionModel.id != keep_session_id)
    await db.execute(sessions)
    await db.execute(delete(UserDevice).where(UserDevice.user_id == user_id))
    await db.execute(
        update(ApiToken)
        .where(ApiToken.user_id == user_id, ApiToken.revoked_at.is_(None))
        .values(revoked_at=moment)
    )
    users_grants = select(OAuthGrant.id).where(OAuthGrant.user_id == user_id)
    await db.execute(
        update(OAuthToken)
        .where(OAuthToken.grant_id.in_(users_grants), OAuthToken.revoked_at.is_(None))
        .values(revoked_at=moment)
    )
    await db.execute(
        delete(OAuthAuthorizationCode).where(OAuthAuthorizationCode.grant_id.in_(users_grants))
    )
    await db.execute(
        update(OAuthGrant)
        .where(OAuthGrant.user_id == user_id, OAuthGrant.revoked_at.is_(None))
        .values(revoked_at=moment)
    )
    await db.commit()
