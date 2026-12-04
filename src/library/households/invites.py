"""Invitations to join a household (docs/admin.md §1.1.4, migration 0055).

A household admin invites someone by email, with a role (``admin``, ``member``
or ``viewer``). The invite carries a 256-bit random token: the inviter gets it
once, in the create response, as a link to pass on, and the database keeps
only its SHA-256 hex digest. It is pending until it is accepted, revoked or
:data:`INVITE_TTL` has passed.

**Finding an invite by its token.** ``household_invites`` is a tenant table,
so row-level security shows a session only its own household's invites. The
person accepting is not a member yet, so their session cannot see the invite
at all. :func:`find_invite` asks the database function
``household_invite_by_token`` (migration 0055), which answers for one digest
only, with the invite's id, household, role and state, never its email or
inviter; holding the token is what it takes to know the digest. Accepting
then works in the invite's household for the rest of the transaction
(``tenancy.transaction_in_household``), so the invite row is locked, and the
membership and recipient written, under the household's own policy.

**Email.** Accepting needs a verified account email equal to the invite's
(:func:`email_refusal`). An account the operator made before accounts had an
email has none, and accepts by token alone.
"""

import enum
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from library.auth.service import sha256_hex
from library.households.service import (
    MEMBERSHIP_LOCK_KEY,
    AlreadyMemberError,
    add_member,
    membership,
)
from library.models import INVITE_ROLES, HouseholdInvite, HouseholdMembership, HouseholdRole, User
from library.tenancy import get_in_household, lock_in_household, transaction_in_household

#: How long an invite stays usable.
INVITE_TTL: timedelta = timedelta(days=7)

#: Random bytes in a token: 256 bits.
_TOKEN_BYTES: int = 32

#: The longest email an invite takes (RFC 5321's path limit).
MAX_EMAIL_LENGTH: int = 254

#: Where the web app takes an invite: the token travels in the fragment, which
#: browsers never send to a server, so it stays out of access logs.
INVITE_PATH: str = "/invite"

_LOOKUP = text(
    "SELECT id, household_id, role, expires_at, accepted_at, revoked_at "
    "FROM household_invite_by_token(:token_hash)"
)


class InviteState(enum.StrEnum):
    """Where an invite stands."""

    PENDING = "pending"
    ACCEPTED = "accepted"
    REVOKED = "revoked"
    EXPIRED = "expired"


class InviteError(Exception):
    """An invite Library refuses to use; the message says why."""


class InviteNotFoundError(InviteError):
    """No invite has this token, or this id in the household."""


class InviteUnusableError(InviteError):
    """The invite was accepted or revoked, or has expired."""

    def __init__(self, state: InviteState) -> None:
        self.state = state
        super().__init__(
            {
                InviteState.ACCEPTED: "This invite has already been used.",
                InviteState.REVOKED: "This invite was withdrawn.",
                InviteState.EXPIRED: "This invite has expired.",
            }.get(state, "This invite cannot be used.")
            + " Ask the household for a new one."
        )


class InviteEmailMismatchError(InviteError):
    """The accepting account's verified email is not the one the invite is for."""


def _now() -> datetime:
    return datetime.now(UTC)


def state_of(
    *, expires_at: datetime, accepted_at: datetime | None, revoked_at: datetime | None
) -> InviteState:
    """An invite's state: accepted or revoked first, then expired, else pending."""
    if accepted_at is not None:
        return InviteState.ACCEPTED
    if revoked_at is not None:
        return InviteState.REVOKED
    if expires_at <= _now():
        return InviteState.EXPIRED
    return InviteState.PENDING


def normalise_email(raw: str) -> str | None:
    """``raw`` trimmed and lowercased when it looks like one address; else ``None``.

    Only the shape is checked (one ``@`` with something on each side, a dot in
    the domain, no spaces): whether the address works is the invitee's to prove.
    """
    email = raw.strip().lower()
    local, at, domain = email.partition("@")
    if (
        not at
        or not local
        or "." not in domain.strip(".")
        or "@" in domain
        or any(c.isspace() for c in email)
        or len(email) > MAX_EMAIL_LENGTH
    ):
        return None
    return email


def invite_link(token: str, base_url: str | None) -> str:
    """The link an invitee opens: absolute when the public base URL is known."""
    path = f"{INVITE_PATH}#token={token}"
    return f"{base_url.rstrip('/')}{path}" if base_url else path


async def create_invite(
    session: AsyncSession,
    household_id: int,
    *,
    email: str,
    role: HouseholdRole,
    invited_by_user_id: int,
) -> tuple[str, HouseholdInvite]:
    """A new pending invite to ``household_id``; returns (the token, shown once; the row).

    ``email`` is already normalised and ``role`` one of ``INVITE_ROLES``.
    Flushes; does not commit.
    """
    if role not in INVITE_ROLES:
        raise ValueError(f"an invite cannot carry the role {role}")
    token = secrets.token_urlsafe(_TOKEN_BYTES)
    invite = HouseholdInvite(
        household_id=household_id,
        email=email,
        role=role.value,
        token_hash=sha256_hex(token),
        invited_by_user_id=invited_by_user_id,
        expires_at=_now() + INVITE_TTL,
    )
    session.add(invite)
    await session.flush()
    return token, invite


async def pending_invites(session: AsyncSession, household_id: int) -> list[HouseholdInvite]:
    """``household_id``'s pending invites, newest first."""
    rows = await session.execute(
        select(HouseholdInvite)
        .where(
            HouseholdInvite.household_id == household_id,
            HouseholdInvite.accepted_at.is_(None),
            HouseholdInvite.revoked_at.is_(None),
            HouseholdInvite.expires_at > _now(),
        )
        .order_by(HouseholdInvite.created_at.desc(), HouseholdInvite.id.desc())
    )
    return list(rows.scalars().all())


async def revoke_invite(session: AsyncSession, invite_id: int) -> HouseholdInvite:
    """Withdraw invite ``invite_id`` of the household the session works in.

    Revoking one already revoked or expired changes nothing more. Raises
    :class:`InviteNotFoundError` for an id not in the household, and
    :class:`InviteUnusableError` for one already accepted. Flushes; does not
    commit.
    """
    invite = await get_in_household(session, HouseholdInvite, invite_id, with_for_update=True)
    if invite is None:
        raise InviteNotFoundError("No such invite in this household.")
    if invite.accepted_at is not None:
        raise InviteUnusableError(InviteState.ACCEPTED)
    if invite.revoked_at is None:
        invite.revoked_at = _now()
        await session.flush()
    return invite


@dataclass(frozen=True)
class FoundInvite:
    """What :func:`find_invite` learns from a token: no email, no inviter."""

    id: int
    household_id: int
    role: HouseholdRole
    expires_at: datetime
    state: InviteState


async def find_invite(session: AsyncSession, token: str) -> FoundInvite | None:
    """The invite ``token`` opens, through ``household_invite_by_token``; else ``None``."""
    row = (await session.execute(_LOOKUP, {"token_hash": sha256_hex(token)})).one_or_none()
    if row is None:
        return None
    return FoundInvite(
        id=row.id,
        household_id=row.household_id,
        role=HouseholdRole(row.role),
        expires_at=row.expires_at,
        state=state_of(
            expires_at=row.expires_at, accepted_at=row.accepted_at, revoked_at=row.revoked_at
        ),
    )


def email_refusal(user: User, invite_email: str) -> str | None:
    """Why ``user`` may not accept an invite for ``invite_email``; ``None`` when they may.

    An account with an email accepts only an invite for that address, once
    it is verified (docs/accounts.md §1.4). An account with no email at all
    was made by the operator before accounts had one: holding the token is
    what admits it, as before.
    """
    if user.email is None:
        return None
    if user.email_verified_at is None:
        return (
            "Confirm your email address first: open the link in the mail Library sent to it, "
            "then open this invite again."
        )
    if user.email.lower() != invite_email.lower():
        return (
            "This invite is for another email address. Sign in with the account that has "
            "that address, or ask the household to invite this one."
        )
    return None


async def accept_invite(session: AsyncSession, token: str, user: User) -> HouseholdMembership:
    """``user`` joins the household ``token``'s invite is for, with its role.

    Raises :class:`InviteNotFoundError`, :class:`InviteUnusableError`,
    :class:`InviteEmailMismatchError` or ``AlreadyMemberError``. The invite
    row is locked while it is checked and marked used, so two people
    accepting one invite cannot both join. Flushes; does not commit.
    """
    found = await find_invite(session, token)
    if found is None:
        raise InviteNotFoundError("No invite has this link. Check it was copied whole.")
    if found.state is not InviteState.PENDING:
        raise InviteUnusableError(found.state)
    if await membership(session, found.household_id, user.id) is not None:
        raise AlreadyMemberError("You are already a member of this household.")
    async with transaction_in_household(session, found.household_id):
        invite = (
            await session.execute(
                select(HouseholdInvite)
                .where(
                    HouseholdInvite.id == found.id,
                    HouseholdInvite.household_id == found.household_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if invite is None:
            raise InviteNotFoundError("No invite has this link. Check it was copied whole.")
        state = state_of(
            expires_at=invite.expires_at,
            accepted_at=invite.accepted_at,
            revoked_at=invite.revoked_at,
        )
        if state is not InviteState.PENDING:
            raise InviteUnusableError(state)
        refusal = email_refusal(user, invite.email)
        if refusal is not None:
            raise InviteEmailMismatchError(refusal)
        # Two invites to one household accepted by one user at once: the lock
        # makes the second wait, and add_member's check then refuses it.
        await lock_in_household(session, MEMBERSHIP_LOCK_KEY, household_id=invite.household_id)
        member = await add_member(session, invite.household_id, user, HouseholdRole(invite.role))
        invite.accepted_at = _now()
        invite.accepted_by_user_id = user.id
    return member
