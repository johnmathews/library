"""Households and their members: create one, add, change, remove and leave (docs/admin.md §1.1.4).

Every function here takes the caller's session and flushes without
committing, so a route, a CLI command or a test decides the transaction, and
a household is created, or a member added, together with everything that
goes with it or not at all.

**Writing in another household.** Creating a household seeds it, and adding
a member makes their recipient there. Those rows belong to a household the
request is not working in, so on the app role row-level security would
refuse them. Both run inside :func:`~library.tenancy.transaction_in_household`,
which makes the request's own transaction work in that household for the
block and then puts it back. On the system role (the CLI) it changes nothing
but the context variable, and every row names its household anyway.

**Who may manage whom.** Roles are ordered owner > admin > member > viewer
(``HouseholdRole``). The route policy lets household admins and owners reach
the member routes at all; :func:`management_refusal` decides each change:

- an owner may change anyone's role to any role, and remove anyone;
- an admin may change the role of a member or a viewer to admin, member or
  viewer, and remove a member or a viewer. Only an owner changes or removes
  an admin or an owner, or makes anyone an owner.

**The last owner.** A household always keeps one owner: its last owner cannot
leave, be removed or be given another role (:class:`LastOwnerError`). Two
requests that each see two owners could otherwise both step down, so every
change that can take an owner away first takes the transaction-scoped
advisory lock ``(MEMBERSHIP_LOCK_KEY, household)`` and counts the owners
under it. The lock is per household and held to commit.

**Leaving and removal** also take the user's credentials out of the household
(``auth.service.revoke_household_credentials``): API tokens and OAuth grants
bound to it are revoked, and browser sessions working in it forget their choice.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from library.auth.service import revoke_household_credentials
from library.extraction.apply import get_or_create_user_recipient
from library.households.seed import seed_household
from library.models import Household, HouseholdMembership, HouseholdRole, User
from library.tenancy import HouseholdErasingError, lock_in_household, transaction_in_household

#: The advisory-lock key every change of a household's owners takes, with the
#: household: ``pg_advisory_xact_lock(MEMBERSHIP_LOCK_KEY, household_id)``.
MEMBERSHIP_LOCK_KEY: int = 0x4C49_424D  # "LIBM"

#: The longest household name.
MAX_HOUSEHOLD_NAME: int = 120


class MembershipError(Exception):
    """A membership change Library refuses; the message says why and what to do."""


class NotAMemberError(MembershipError):
    """The user is not a member of the household."""


class AlreadyMemberError(MembershipError):
    """The user is already a member of the household."""


class LastOwnerError(MembershipError):
    """The change would leave the household with no owner."""


class ManagementRefused(MembershipError):
    """The caller's role does not allow this change to this member."""


@dataclass(frozen=True)
class Member:
    """One member of a household, as the member list shows them."""

    user_id: int
    username: str
    display_name: str
    role: HouseholdRole
    joined_at: datetime


def management_refusal(
    actor: HouseholdRole, target: HouseholdRole, new_role: HouseholdRole | None
) -> str | None:
    """Why ``actor`` may not give a member of role ``target`` the role ``new_role``; else None.

    ``new_role`` is ``None`` for removing the member. The last-owner rule is
    separate (:class:`LastOwnerError`): it binds owners too.
    """
    if actor is HouseholdRole.OWNER:
        return None
    if not actor.at_least(HouseholdRole.ADMIN):
        return "only an owner or an admin of this household manages its members"
    if target.at_least(HouseholdRole.ADMIN):
        return f"only an owner changes or removes an {target}"
    if new_role is HouseholdRole.OWNER:
        return "only an owner makes someone an owner"
    return None


async def create_household(session: AsyncSession, owner_user_id: int, name: str) -> Household:
    """Create a household with ``owner_user_id`` as its owner and its starting set.

    The household, the owner's membership, the default kinds and facet
    vocabulary, and the owner's recipient in it
    (``seed_household(..., founder_user_id=...)``), all in the caller's
    transaction. Flushes; does not commit.
    """
    household = Household(name=name)
    session.add(household)
    await session.flush()
    session.add(
        HouseholdMembership(
            household_id=household.id, user_id=owner_user_id, role=HouseholdRole.OWNER
        )
    )
    await session.flush()
    async with transaction_in_household(session, household.id):
        await seed_household(session, household.id, founder_user_id=owner_user_id)
    return household


async def membership(
    session: AsyncSession, household_id: int, user_id: int
) -> HouseholdMembership | None:
    """``user_id``'s membership of ``household_id``, or ``None``."""
    return (
        await session.execute(
            select(HouseholdMembership)
            .where(
                HouseholdMembership.household_id == household_id,
                HouseholdMembership.user_id == user_id,
            )
            # Under the membership lock the row must be read as committed now,
            # not as an earlier load in this session left it.
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def add_member(
    session: AsyncSession, household_id: int, user: User, role: HouseholdRole
) -> HouseholdMembership:
    """Make ``user`` a member of ``household_id`` with ``role``, and their recipient there.

    A demo account (``users.is_demo``) gets no recipient: throwaway accounts
    would pile up in the vocabulary every visitor of the demo sees.

    Raises :class:`AlreadyMemberError` when they are one already, and
    :class:`~library.tenancy.HouseholdErasingError` when the household is
    being erased: no one joins it, by invite, by the operator or otherwise.
    Flushes; does not commit.
    """
    erasing_at = (
        await session.execute(select(Household.erasing_at).where(Household.id == household_id))
    ).scalar_one_or_none()
    if erasing_at is not None:
        raise HouseholdErasingError(household_id)
    if await membership(session, household_id, user.id) is not None:
        raise AlreadyMemberError(f"{user.username} is already a member of this household.")
    member = HouseholdMembership(household_id=household_id, user_id=user.id, role=role)
    session.add(member)
    await session.flush()
    if user.is_demo:
        return member
    async with transaction_in_household(session, household_id):
        await get_or_create_user_recipient(session, user, household_id=household_id)
    return member


async def list_members(session: AsyncSession, household_id: int) -> list[Member]:
    """Every member of ``household_id``, earliest to join first."""
    rows = await session.execute(
        select(
            User.id,
            User.username,
            User.display_name,
            HouseholdMembership.role,
            HouseholdMembership.created_at,
        )
        .join(HouseholdMembership, HouseholdMembership.user_id == User.id)
        .where(HouseholdMembership.household_id == household_id)
        .order_by(HouseholdMembership.created_at, User.id)
    )
    return [
        Member(
            user_id=user_id,
            username=username,
            display_name=display_name,
            role=HouseholdRole(role),
            joined_at=joined_at,
        )
        for user_id, username, display_name, role, joined_at in rows.all()
    ]


async def _owner_count(session: AsyncSession, household_id: int) -> int:
    return (
        await session.execute(
            select(func.count())
            .select_from(HouseholdMembership)
            .where(
                HouseholdMembership.household_id == household_id,
                HouseholdMembership.role == HouseholdRole.OWNER.value,
            )
        )
    ).scalar_one()


async def _locked_membership(
    session: AsyncSession, household_id: int, user_id: int
) -> HouseholdMembership:
    """The membership, read under the household's membership lock; else :class:`NotAMemberError`."""
    await lock_in_household(session, MEMBERSHIP_LOCK_KEY, household_id=household_id)
    found = await membership(session, household_id, user_id)
    if found is None:
        raise NotAMemberError("That user is not a member of this household.")
    return found


async def _actor_role(
    session: AsyncSession, household_id: int, actor_user_id: int
) -> HouseholdRole:
    """The acting member's role, read under the membership lock.

    The role the request started with may be stale: another owner may have
    demoted or removed the actor while this request waited for the lock.
    Raises :class:`ManagementRefused` when they are no longer a member.
    """
    actor = await membership(session, household_id, actor_user_id)
    if actor is None:
        raise ManagementRefused("Library refused: you are no longer a member of this household.")
    return HouseholdRole(actor.role)


async def _refuse_last_owner(
    session: AsyncSession, household_id: int, member: HouseholdMembership, what: str
) -> None:
    """Raise :class:`LastOwnerError` when ``member`` is the household's only owner.

    Call under the membership lock (:func:`_locked_membership`), so the count
    cannot change before the caller's change commits.
    """
    if member.role == HouseholdRole.OWNER.value and await _owner_count(session, household_id) <= 1:
        raise LastOwnerError(
            f"Library refused to {what}: this is the household's only owner, and a "
            "household always keeps one. Make another member an owner first."
        )


async def set_role(
    session: AsyncSession,
    household_id: int,
    *,
    actor_user_id: int,
    user_id: int,
    role: HouseholdRole,
) -> HouseholdMembership:
    """Give member ``user_id`` the role ``role``, as member ``actor_user_id`` asks.

    Raises :class:`NotAMemberError`, :class:`ManagementRefused` or
    :class:`LastOwnerError`. Flushes; does not commit.
    """
    member = await _locked_membership(session, household_id, user_id)
    actor_role = await _actor_role(session, household_id, actor_user_id)
    refusal = management_refusal(actor_role, HouseholdRole(member.role), role)
    if refusal is not None:
        raise ManagementRefused(f"Library refused to change that member's role: {refusal}.")
    if role is not HouseholdRole.OWNER:
        await _refuse_last_owner(session, household_id, member, f"make them {role}")
    member.role = role.value
    await session.flush()
    return member


async def _remove(session: AsyncSession, member: HouseholdMembership) -> None:
    await revoke_household_credentials(session, member.user_id, member.household_id)
    await session.delete(member)
    await session.flush()


async def remove_member(
    session: AsyncSession, household_id: int, *, actor_user_id: int, user_id: int
) -> None:
    """Remove member ``user_id``, as member ``actor_user_id`` asks, and revoke their credentials.

    Raises :class:`NotAMemberError`, :class:`ManagementRefused` or
    :class:`LastOwnerError`. Flushes; does not commit.
    """
    member = await _locked_membership(session, household_id, user_id)
    actor_role = await _actor_role(session, household_id, actor_user_id)
    refusal = management_refusal(actor_role, HouseholdRole(member.role), None)
    if refusal is not None:
        raise ManagementRefused(f"Library refused to remove that member: {refusal}.")
    await _refuse_last_owner(session, household_id, member, "remove them")
    await _remove(session, member)


async def leave_household(session: AsyncSession, household_id: int, user_id: int) -> None:
    """``user_id`` leaves ``household_id``; their credentials there are revoked.

    Raises :class:`NotAMemberError` or :class:`LastOwnerError`. Flushes; does
    not commit.
    """
    member = await _locked_membership(session, household_id, user_id)
    await _refuse_last_owner(session, household_id, member, "let you leave")
    await _remove(session, member)
