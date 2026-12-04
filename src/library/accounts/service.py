"""Account flows: email, verification, password reset and password change (docs/accounts.md).

Every function takes the caller's session. Those that change an account say
whether they commit; the ones that revoke credentials commit, because
``revoke_all_credentials`` does.

**Which accounts get which mail.**

- A verification mail goes to an active account whose email is not yet
  verified.
- A reset mail goes to an active account whose email is verified. An
  unverified address has not shown it belongs to the account, so it cannot
  be used to take the account over.

**Signing in by email.** ``auth.service.user_for_login`` finds an account by its
username or, when the name given has an ``@``, by its verified email. An
unverified address signs no one in. It also finds an account from signup by
its unverified email, so the login route can say "confirm your email first",
but only once the password is right (docs/accounts.md §1.7).
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from library.accounts import tokens
from library.accounts.models import TokenPurpose
from library.auth.passwords import hash_password, verify_password
from library.auth.ratelimit import clear_login_lockouts
from library.auth.service import revoke_all_credentials
from library.households.invites import normalise_email
from library.models import User

#: What runs when an account's email is verified, in the verifying
#: transaction, before it commits. Signup adds one (docs/accounts.md §1.6).
VerifiedHook = Callable[[AsyncSession, User], Awaitable[None]]
_on_verified: list[VerifiedHook] = []


def on_verified(hook: VerifiedHook) -> VerifiedHook:
    """Register ``hook`` to run when an account's email is verified."""
    _on_verified.append(hook)
    return hook


class AccountError(Exception):
    """An account change Library refuses; the message says why and what to do."""


class InvalidLinkError(AccountError):
    """The link's token is unknown, used, expired, or for an account that changed since."""

    def __init__(self) -> None:
        super().__init__(
            "This link does not work any more: it was used already, it has expired, or it "
            "was copied only in part. Ask for a new one."
        )


class EmailTakenError(AccountError):
    """Another account has this email."""


class WrongPasswordError(AccountError):
    """The current password given is not the account's."""


class SignupPasswordError(AccountError):
    """Verifying an account from signup needs the password chosen at signup."""

    def __init__(self) -> None:
        super().__init__("Enter the password chosen at signup to confirm this address.")


def _now() -> datetime:
    return datetime.now(UTC)


def is_pending_signup(user: User) -> bool:
    """Whether ``user`` signed itself up and has not verified its email yet.

    Such an account cannot sign in, and the purge deletes it after 7 days.
    """
    return user.signed_up_at is not None and user.email_verified_at is None


def is_verified(user: User) -> bool:
    """Whether ``user`` has an email and has verified it."""
    return user.email is not None and user.email_verified_at is not None


async def user_by_email(session: AsyncSession, email: str) -> User | None:
    """The account with ``email`` (compared without case), or ``None``."""
    return (
        await session.execute(select(User).where(func.lower(User.email) == email.lower()))
    ).scalar_one_or_none()


def wants_mail(user: User | None, purpose: TokenPurpose) -> bool:
    """Whether ``user`` should get a mail of ``purpose`` (see the module docstring)."""
    if user is None or not user.is_active or user.email is None:
        return False
    if purpose is TokenPurpose.VERIFY_EMAIL:
        return user.email_verified_at is None
    return user.email_verified_at is not None


async def set_email(session: AsyncSession, user: User, raw: str, *, verified: bool) -> str:
    """Give ``user`` the email ``raw``; returns it normalised. Flushes; does not commit.

    ``verified`` marks it verified at once (the operator vouches for it);
    otherwise it waits for a verification mail. Open verification links for
    the old address stop working. Raises ``ValueError`` for something that is
    not an address and :class:`EmailTakenError` when another account has it.
    """
    email = normalise_email(raw)
    if email is None:
        raise ValueError("That does not look like an email address.")
    other = await user_by_email(session, email)
    if other is not None and other.id != user.id:
        raise EmailTakenError("Another account has this email address.")
    if user.email != email:
        await tokens.close_open(session, user.id, TokenPurpose.VERIFY_EMAIL)
        await tokens.close_open(session, user.id, TokenPurpose.RESET_PASSWORD)
        user.email = email
        user.email_verified_at = None
    if verified and user.email_verified_at is None:
        user.email_verified_at = _now()
    await session.flush()
    return email


async def _user_of(session: AsyncSession, token: tokens.UsableToken) -> User:
    """The token's account, when it is active and still has the address the token went to."""
    user = await session.get(User, token.user_id)
    if user is None or not user.is_active or user.email != token.email:
        raise InvalidLinkError()
    return user


async def verify_email(session: AsyncSession, raw: str, password: str | None = None) -> User:
    """Mark the email of the account ``raw`` was mailed to as verified. Commits.

    Runs the :func:`on_verified` hooks first, in the same transaction.
    Raises :class:`InvalidLinkError`, and changes nothing, for a token that
    does not work.

    An account from signup also needs the password chosen at signup, or
    :class:`SignupPasswordError` is raised and the link keeps working. The
    link proves the mailbox and the password proves the signup, so someone
    who signed up first with another person's address cannot have that
    person verify it for them (docs/accounts.md §1.7).
    """
    token = await tokens.consume(session, raw, TokenPurpose.VERIFY_EMAIL)
    if token is None:
        await session.rollback()
        raise InvalidLinkError()
    try:
        user = await _user_of(session, token)
    except InvalidLinkError:
        await session.rollback()
        raise
    if is_pending_signup(user) and (
        password is None or not verify_password(password, user.password_hash)
    ):
        # Undoes the consume: the link still works with the right password.
        await session.rollback()
        raise SignupPasswordError()
    if user.email_verified_at is None:
        user.email_verified_at = _now()
        for hook in _on_verified:
            await hook(session, user)
    await session.commit()
    return user


async def check_reset_link(session: AsyncSession, raw: str) -> None:
    """Raise :class:`InvalidLinkError` unless ``raw`` is a working reset link. Uses nothing."""
    if await tokens.peek(session, raw, TokenPurpose.RESET_PASSWORD) is None:
        raise InvalidLinkError()


async def reset_password(session: AsyncSession, raw: str, password: str) -> User:
    """Give the account ``raw`` was mailed to the password ``password``. Commits.

    The caller has checked the password against the policy. Every session,
    API token and connected app of the account is revoked, and its login
    lockouts are lifted: the link proved control of the account.
    """
    token = await tokens.consume(session, raw, TokenPurpose.RESET_PASSWORD)
    if token is None:
        await session.rollback()
        raise InvalidLinkError()
    try:
        user = await _user_of(session, token)
    except InvalidLinkError:
        await session.rollback()
        raise
    user.password_hash = hash_password(password)
    await revoke_all_credentials(session, user.id)
    # One bucket per account, under its username, however it signs in.
    clear_login_lockouts(user.username)
    return user


async def change_password(
    session: AsyncSession, user: User, current: str, new: str, *, keep_session_id: int
) -> None:
    """Change ``user``'s password from ``current`` to ``new``. Commits.

    The caller has checked ``new`` against the policy. Every other session,
    every API token, every connected app and every known device (this
    browser's too) is revoked, and the open verification and reset links are
    deleted (``revoke_all_credentials``); the session ``keep_session_id``,
    which asked for the change, stays signed in. Raises
    :class:`WrongPasswordError`, changing nothing, when ``current`` is wrong.
    """
    if not verify_password(current, user.password_hash):
        raise WrongPasswordError("That is not the current password, so it was not changed.")
    user.password_hash = hash_password(new)
    await revoke_all_credentials(session, user.id, keep_session_id=keep_session_id)
