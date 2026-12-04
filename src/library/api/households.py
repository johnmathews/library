"""Households: yours, the one you work in, its members, and invites (docs/api.md §1.26).

Two routers:

- ``account_router``, included without a household (like ``/api/auth``): the
  households you belong to (``GET``/``POST /api/households``), and opening and
  accepting an invite to one you are not in yet (``/api/invites/*``). Each is
  ``SELF`` in the route policy.
- ``router``, in the household router: the household the request works in
  (``/api/household``), its members and its invites. Who may call each is the
  route policy's (``auth/route_policy.py``); which member an admin may manage
  is ``households.service.management_refusal`` (docs/admin.md §1.1.4).

Switching the household a browser session works in is ``POST
/api/auth/active-household`` (``api/auth.py``).

Exporting the household and erasing it are an owner's
(``households.export``, ``households.erase``, docs/api.md §1.26.4 and §1.26.5).

The household's AI spend this month is a member's to read; every household's,
and each household's monthly AI cap, are the operator's (``llm.metering``,
docs/api.md §1.26.6).
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from library.accounts import limits as account_limits
from library.accounts.tasks import send_invite_mail
from library.auth.deps import (
    HouseholdAccess,
    choose_household,
    current_household_access,
    current_user,
    memberships_of,
)
from library.auth.usage_limits import UsageAction, limit_per_user
from library.config import get_settings
from library.db import get_session
from library.households import email_in, pdf_passwords, quota
from library.households import erase as erase_service
from library.households import export as export_service
from library.households import invites as invite_service
from library.households.service import (
    MAX_HOUSEHOLD_NAME,
    AlreadyMemberError,
    LastOwnerError,
    ManagementRefused,
    Member,
    NotAMemberError,
    create_household,
    leave_household,
    list_members,
    remove_member,
    set_role,
)
from library.jobs import defer_erasure, defer_in_household, export_household
from library.llm import metering
from library.models import (
    INVITE_ROLES,
    ExportStatus,
    Household,
    HouseholdExport,
    HouseholdInvite,
    HouseholdRole,
    User,
)
from library.secret_box import SecretKeyMissing
from library.tenancy import HouseholdErasingError

account_router: APIRouter = APIRouter(tags=["households"])
router: APIRouter = APIRouter(tags=["households"])

HouseholdName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_HOUSEHOLD_NAME)
]

#: A token as the create response gives it: 43 URL-safe characters. Bounded
#: so a request cannot make the server hash megabytes.
InviteToken = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


# ------------------------------------------------------------------ schemas


class HouseholdMembershipOut(BaseModel):
    """One of your households, your role there, and whether this credential works in it."""

    id: int
    name: str
    role: HouseholdRole
    active: bool = Field(
        description="Whether requests with this session or token work in this household now."
    )


class HouseholdCreate(BaseModel):
    """Body of POST /api/households."""

    model_config = ConfigDict(extra="forbid")

    name: HouseholdName


class HouseholdOut(BaseModel):
    """The household the request works in, and your role there."""

    id: int
    name: str
    created_at: datetime
    role: HouseholdRole


class HouseholdUpdate(BaseModel):
    """Body of PATCH /api/household."""

    model_config = ConfigDict(extra="forbid")

    name: HouseholdName


class MemberOut(BaseModel):
    """A member of the household."""

    user_id: int
    username: str
    display_name: str
    role: HouseholdRole
    joined_at: datetime


class MemberUpdate(BaseModel):
    """Body of PATCH /api/household/members/{user_id}."""

    model_config = ConfigDict(extra="forbid")

    role: HouseholdRole


class LeaveIn(BaseModel):
    """Body of POST /api/household/leave: the household you mean to leave.

    Named, not implied, so a request made while another tab switched the
    session to another household leaves neither.
    """

    model_config = ConfigDict(extra="forbid")

    household_id: int = Field(ge=1)


class InviteCreate(BaseModel):
    """Body of POST /api/household/invites."""

    model_config = ConfigDict(extra="forbid")

    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]
    role: HouseholdRole = Field(
        default=HouseholdRole.MEMBER, description="admin, member or viewer: never owner."
    )


class InviteOut(BaseModel):
    """A pending invite, as the household's admins see it. Never the token."""

    id: int
    email: str
    role: HouseholdRole
    created_at: datetime
    expires_at: datetime
    invited_by_user_id: int | None


class InviteCreatedOut(InviteOut):
    """A new invite: with its token and link, shown this once and never again."""

    token: str = Field(description="The secret: shown once. Only its hash is stored.")
    url: str = Field(
        description="The link to pass on. Absolute when LIBRARY_PUBLIC_BASE_URL is set; the "
        "token is in the fragment (#token=...), which browsers never send to a server."
    )


class InviteTokenIn(BaseModel):
    """Body of POST /api/invites/preview and /api/invites/accept."""

    model_config = ConfigDict(extra="forbid")

    token: InviteToken


class InvitePreviewOut(BaseModel):
    """What an invite offers: the household's name and the role. Nothing else of the household."""

    household_name: str
    role: HouseholdRole
    expires_at: datetime


class HouseholdEraseIn(BaseModel):
    """Body of DELETE /api/household: the household's name, typed exactly, to confirm."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(max_length=MAX_HOUSEHOLD_NAME)]


class HouseholdErasingOut(BaseModel):
    """A household whose erasure has started."""

    id: int
    erasing_at: datetime


class ExportOut(BaseModel):
    """One export of the household, as the owner who asked for it sees it."""

    id: int
    status: ExportStatus
    created_at: datetime
    finished_at: datetime | None
    expires_at: datetime = Field(description="After this it cannot be downloaded (410).")
    size_bytes: int | None
    error: str | None = Field(description="On failure, the kind of failure; never the data.")


# ------------------------------------------------------------------ helpers


def _export_out(export: HouseholdExport) -> ExportOut:
    return ExportOut(
        id=export.id,
        status=ExportStatus(export.status),
        created_at=export.created_at,
        finished_at=export.finished_at,
        expires_at=export.expires_at,
        size_bytes=export.size_bytes,
        error=export.error,
    )


_EXPORT_NOT_FOUND = "No export of yours in this household has that id."


def _member_out(member: Member) -> MemberOut:
    return MemberOut(
        user_id=member.user_id,
        username=member.username,
        display_name=member.display_name,
        role=member.role,
        joined_at=member.joined_at,
    )


def _invite_out(invite: HouseholdInvite) -> InviteOut:
    return InviteOut(
        id=invite.id,
        email=invite.email,
        role=HouseholdRole(invite.role),
        created_at=invite.created_at,
        expires_at=invite.expires_at,
        invited_by_user_id=invite.invited_by_user_id,
    )


async def _household(db: AsyncSession, household_id: int) -> Household:
    found = (
        await db.execute(select(Household).where(Household.id == household_id))
    ).scalar_one_or_none()
    if found is None:  # the membership's foreign key makes this unreachable
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="household not found")
    return found


async def _memberships_out(
    db: AsyncSession, user: User, credential: object
) -> list[HouseholdMembershipOut]:
    members = await memberships_of(db, user.id)
    if not members:
        return []
    try:
        active: int | None = choose_household(members, credential)
    except HTTPException:
        active = None
    households = (
        (
            await db.execute(
                select(Household)
                .where(Household.id.in_(members))
                .order_by(Household.name, Household.id)
            )
        )
        .scalars()
        .all()
    )
    return [
        HouseholdMembershipOut(
            id=household.id,
            name=household.name,
            role=members[household.id],
            active=household.id == active,
        )
        for household in households
    ]


def _membership_http_error(error: Exception) -> HTTPException:
    if isinstance(error, NotAMemberError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error))
    if isinstance(error, ManagementRefused):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error))
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))


# ------------------------------------------------- your households (no household)


@account_router.get(
    "/households",
    response_model=list[HouseholdMembershipOut],
    summary="List your households",
)
async def list_my_households(
    request: Request,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> list[HouseholdMembershipOut]:
    """Every household you belong to, by name, with your role and which one you work in."""
    return await _memberships_out(db, user, getattr(request.state, "credential", None))


@account_router.post(
    "/households",
    response_model=HouseholdMembershipOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a household",
    dependencies=[Depends(limit_per_user(UsageAction.HOUSEHOLD_CREATE))],
    responses={429: {"description": "Too many households made today; see Retry-After"}},
)
async def create_my_household(
    request: Request,
    payload: HouseholdCreate,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> HouseholdMembershipOut:
    """A new household with you as its owner, its default kinds and vocabulary, and your recipient.

    The session does not switch to it: switch with
    ``POST /api/auth/active-household`` (a user in no other household works in
    it at once).
    """
    household = await create_household(db, user.id, payload.name)
    await db.commit()
    created = [
        out
        for out in await _memberships_out(db, user, getattr(request.state, "credential", None))
        if out.id == household.id
    ]
    return created[0]


@account_router.post(
    "/invites/preview",
    response_model=InvitePreviewOut,
    summary="See what an invite offers",
    dependencies=[Depends(limit_per_user(UsageAction.INVITE_REDEEM))],
    responses={
        429: {"description": "Too many invite links tried; see Retry-After"},
        404: {"description": "No invite has this token"},
        410: {"description": "The invite was used or withdrawn, or has expired"},
    },
)
async def preview_invite(
    payload: InviteTokenIn,
    _user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> InvitePreviewOut:
    """The household's name, the role and the expiry; nothing else of the household.

    The token is in the body, not the path, so it stays out of access logs.
    """
    found = await invite_service.find_invite(db, payload.token)
    if found is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No invite has this link. Check it was copied whole.",
        )
    if found.state is not invite_service.InviteState.PENDING:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail=str(invite_service.InviteUnusableError(found.state)),
        )
    household = await _household(db, found.household_id)
    return InvitePreviewOut(
        household_name=household.name, role=found.role, expires_at=found.expires_at
    )


@account_router.post(
    "/invites/accept",
    response_model=HouseholdMembershipOut,
    summary="Accept an invite",
    dependencies=[Depends(limit_per_user(UsageAction.INVITE_REDEEM))],
    responses={
        429: {"description": "Too many invite links tried; see Retry-After"},
        403: {"description": "The invite is for another email address"},
        404: {"description": "No invite has this token"},
        409: {"description": "You are already a member of that household"},
        410: {
            "description": "The invite was used or withdrawn, or has expired, or its "
            "household is being erased"
        },
    },
)
async def accept_invite(
    request: Request,
    payload: InviteTokenIn,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> HouseholdMembershipOut:
    """Join the invite's household with its role. The session does not switch to it."""
    try:
        member = await invite_service.accept_invite(db, payload.token, user)
    except invite_service.InviteNotFoundError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from None
    except invite_service.InviteUnusableError as error:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(error)) from None
    except invite_service.InviteEmailMismatchError as error:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error)) from None
    except AlreadyMemberError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    except HouseholdErasingError:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="The household this invite is for is being erased, so it cannot be joined.",
        ) from None
    household_id = member.household_id
    await db.commit()
    joined = [
        out
        for out in await _memberships_out(db, user, getattr(request.state, "credential", None))
        if out.id == household_id
    ]
    return joined[0]


# -------------------------------------------------- the household worked in


@router.get("/household", response_model=HouseholdOut, summary="The household you work in")
async def get_household(
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> HouseholdOut:
    """Its name and your role there."""
    household = await _household(db, access.household_id)
    return HouseholdOut(
        id=household.id, name=household.name, created_at=household.created_at, role=access.role
    )


@router.patch("/household", response_model=HouseholdOut, summary="Rename the household")
async def rename_household(
    payload: HouseholdUpdate,
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> HouseholdOut:
    household = await _household(db, access.household_id)
    household.name = payload.name
    await db.commit()
    return HouseholdOut(
        id=household.id, name=household.name, created_at=household.created_at, role=access.role
    )


@router.get(
    "/household/members", response_model=list[MemberOut], summary="List the household's members"
)
async def get_members(
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> list[MemberOut]:
    """Every member, earliest to join first, with their role."""
    return [_member_out(member) for member in await list_members(db, access.household_id)]


@router.patch(
    "/household/members/{user_id}",
    response_model=MemberOut,
    summary="Change a member's role",
    responses={
        403: {"description": "Your role does not let you change this member's role to that"},
        404: {"description": "No such member of this household"},
        409: {"description": "They are the household's only owner"},
    },
)
async def change_member_role(
    user_id: int,
    payload: MemberUpdate,
    user: Annotated[User, Depends(current_user)],
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> MemberOut:
    """Owners change anyone's role; admins change members' and viewers' (docs/admin.md §1.1.4)."""
    try:
        await set_role(
            db, access.household_id, actor_user_id=user.id, user_id=user_id, role=payload.role
        )
    except (NotAMemberError, ManagementRefused, LastOwnerError) as error:
        raise _membership_http_error(error) from None
    await db.commit()
    changed = [m for m in await list_members(db, access.household_id) if m.user_id == user_id]
    return _member_out(changed[0])


@router.delete(
    "/household/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member",
    responses={
        400: {"description": "That is you: leave instead"},
        403: {"description": "Your role does not let you remove this member"},
        404: {"description": "No such member of this household"},
        409: {"description": "They are the household's only owner"},
    },
)
async def delete_member(
    user_id: int,
    user: Annotated[User, Depends(current_user)],
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Remove them, revoke their API tokens and connected apps for this household."""
    if user_id == user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="That is you. To leave the household, use POST /api/household/leave.",
        )
    try:
        await remove_member(db, access.household_id, actor_user_id=user.id, user_id=user_id)
    except (NotAMemberError, ManagementRefused, LastOwnerError) as error:
        raise _membership_http_error(error) from None
    await db.commit()


@router.post(
    "/household/leave",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Leave the household",
    responses={
        409: {"description": "You are its only owner, or you work in another household now"}
    },
)
async def leave(
    payload: LeaveIn,
    user: Annotated[User, Depends(current_user)],
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Leave the household you work in; your API tokens and connected apps for it are revoked.

    The body names it (``household_id``), and must name the household this
    request works in.
    """
    if payload.household_id != access.household_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You are working in household {access.household_id}, not "
            f"{payload.household_id}. Switch to the household you mean to leave first.",
        )
    try:
        await leave_household(db, access.household_id, user.id)
    except (NotAMemberError, LastOwnerError) as error:
        raise _membership_http_error(error) from None
    await db.commit()


@router.get(
    "/household/invites", response_model=list[InviteOut], summary="List the pending invites"
)
async def get_invites(
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> list[InviteOut]:
    """Invites neither accepted, withdrawn nor expired, newest first. Never their tokens."""
    return [
        _invite_out(invite)
        for invite in await invite_service.pending_invites(db, access.household_id)
    ]


@router.post(
    "/household/invites",
    response_model=InviteCreatedOut,
    status_code=status.HTTP_201_CREATED,
    summary="Invite someone to the household",
    responses={
        422: {"description": "Not an email address, or the role is owner"},
        429: {"description": "Too many invites from this household, or to this address"},
    },
)
async def create_invite(
    payload: InviteCreate,
    user: Annotated[User, Depends(current_user)],
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
    background: BackgroundTasks,
) -> InviteCreatedOut:
    """A pending invite for seven days. The token and link are in this response only.

    The link is also mailed to the invite's address, when mail is on
    (docs/accounts.md §1.3).
    """
    email = invite_service.normalise_email(payload.email)
    if email is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="That does not look like an email address.",
        )
    if payload.role not in INVITE_ROLES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="An invite can make someone an admin, member or viewer. To make someone "
            "an owner, invite them, then change their role once they have joined.",
        )
    wait = account_limits.invite_wait(access.household_id, email)
    if wait:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many invites today, from this household or to this address. "
            "Try again later.",
            headers={"Retry-After": str(wait)},
        )
    token, invite = await invite_service.create_invite(
        db, access.household_id, email=email, role=payload.role, invited_by_user_id=user.id
    )
    await db.commit()
    await db.refresh(invite)
    background.add_task(send_invite_mail, email, token, access.household_id)
    return InviteCreatedOut(
        **_invite_out(invite).model_dump(),
        token=token,
        url=invite_service.invite_link(token, get_settings().public_base_url),
    )


@router.delete(
    "/household/invites/{invite_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Withdraw an invite",
    responses={
        404: {"description": "No such invite in this household"},
        409: {"description": "It has already been accepted"},
    },
)
async def revoke_invite(
    invite_id: int,
    _access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Its link stops working at once. Withdrawing one already withdrawn or expired is a no-op."""
    try:
        await invite_service.revoke_invite(db, invite_id)
    except invite_service.InviteNotFoundError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from None
    except invite_service.InviteUnusableError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That invite has already been accepted. To undo it, remove the member.",
        ) from None
    await db.commit()


# --------------------------------------------------- export and erasure (owners)


@router.post(
    "/household/export",
    response_model=ExportOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Export the household",
    responses={409: {"description": "An export of yours is still being made"}},
)
async def create_export(
    user: Annotated[User, Depends(current_user)],
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> ExportOut:
    """Start making a zip file of the household; poll it, then download it, for seven days.

    It holds every row of the household, its stored files and its members,
    and of Ask conversations and saved views only yours (docs/api.md §1.26.4).
    """
    try:
        export = await export_service.request_export(db, access.household_id, user.id)
    except export_service.ExportInProgressError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    await db.commit()
    await defer_in_household(
        export_household, household_id=access.household_id, export_id=export.id
    )
    return _export_out(export)


@router.get("/household/exports", response_model=list[ExportOut], summary="List your exports")
async def list_exports(
    user: Annotated[User, Depends(current_user)],
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> list[ExportOut]:
    """Your exports of this household that have not expired, newest first."""
    return [
        _export_out(export)
        for export in await export_service.exports_of(db, access.household_id, user.id)
    ]


async def _own_export(db: AsyncSession, export_id: int, user: User) -> HouseholdExport:
    found = await export_service.export_of(db, export_id, user.id)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_EXPORT_NOT_FOUND)
    return found


@router.get(
    "/household/exports/{export_id}",
    response_model=ExportOut,
    summary="One of your exports",
    responses={404: {"description": "No export of yours in this household has that id"}},
)
async def get_export(
    export_id: int,
    user: Annotated[User, Depends(current_user)],
    _access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> ExportOut:
    """Its state; ``ready`` when it can be downloaded."""
    return _export_out(await _own_export(db, export_id, user))


@router.get(
    "/household/exports/{export_id}/download",
    summary="Download one of your exports",
    response_class=FileResponse,
    responses={
        200: {"content": {"application/zip": {}}, "description": "The zip file"},
        404: {"description": "No export of yours in this household has that id"},
        409: {"description": "It is not ready"},
        410: {"description": "It has expired"},
    },
)
async def download_export(
    export_id: int,
    user: Annotated[User, Depends(current_user)],
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> FileResponse:
    """The zip file, as an attachment."""
    export = await _own_export(db, export_id, user)
    gone = HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="This export has expired and its file is gone. Ask for a new one.",
    )
    if export.expires_at <= datetime.now(UTC):
        raise gone
    if export.status != ExportStatus.READY:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This export is {export.status}, not ready to download yet."
            if export.status != ExportStatus.FAILED
            else "This export failed. Ask for a new one.",
        )
    path = export_service.export_path(access.household_id, export.id)
    if not path.is_file():
        raise gone
    return FileResponse(
        path,
        media_type="application/zip",
        filename=export_service.download_name(access.household_id, export.id),
    )


@router.delete(
    "/household",
    response_model=HouseholdErasingOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Erase the household",
    responses={
        409: {"description": "Household 1 still has files in the legacy layout"},
        422: {"description": "The name typed is not the household's"},
    },
)
async def delete_household(
    payload: HouseholdEraseIn,
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> HouseholdErasingOut:
    """Erase the household for good: every row, file, membership, and the household itself.

    From this answer on no one works in it; a background job deletes it
    (docs/api.md §1.26.5). It cannot be undone.
    """
    household = await _household(db, access.household_id)
    if payload.name != household.name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The name you typed does not match this household's name, so nothing was "
            "erased. Type it exactly as it is shown.",
        )
    try:
        erasing_at = await erase_service.mark_for_erasure(db, access.household_id)
    except erase_service.ErasureRefused as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    await db.commit()
    await defer_erasure(access.household_id)
    return HouseholdErasingOut(id=access.household_id, erasing_at=erasing_at)


# ------------------------------------------------------------------ AI spend


class SurfaceUsageOut(BaseModel):
    """One surface's calls this month: settled cost and open reservations."""

    surface: str
    calls: int
    settled_usd: float
    reserved_usd: float


class HouseholdAiUsageOut(BaseModel):
    """The household's AI spend this month, against its cap (docs/api.md §1.26.6)."""

    household_id: int
    month: str
    cap_usd: float
    cap_is_default: bool
    settled_usd: float
    reserved_usd: float
    remaining_usd: float
    by_surface: list[SurfaceUsageOut]


class AdminHouseholdAiUsageOut(BaseModel):
    """One household's month, in the operator's list; ``name`` is ``null`` once erased."""

    household_id: int
    name: str | None
    cap_usd: float
    cap_is_default: bool
    settled_usd: float
    reserved_usd: float
    remaining_usd: float


class AdminAiUsageOut(BaseModel):
    """Every household's AI spend this month, and the evaluation commands'."""

    month: str
    default_cap_usd: float
    households: list[AdminHouseholdAiUsageOut]
    eval_usd: float


#: One PDF password: as typed (spaces count), never blank.
PdfPassword = Annotated[
    str,
    StringConstraints(min_length=1, max_length=pdf_passwords.MAX_LENGTH, pattern=r"\S"),
]


# Routes whose 422 must not repeat the request body, because the body is a
# secret: app.py's RequestValidationError handler drops each error's ``input``
# for these route names and keeps FastAPI's shape for every other route.
INPUT_HIDDEN_ON_422: frozenset[str] = frozenset({"put_pdf_passwords"})


class PdfPasswordsIn(BaseModel):
    """The household's whole list of PDF passwords, in the order to try them."""

    model_config = ConfigDict(extra="forbid")

    passwords: list[PdfPassword] = Field(max_length=pdf_passwords.MAX_PASSWORDS)


class PdfPasswordsOut(BaseModel):
    """How many PDF passwords the household has. The passwords are never read back."""

    count: int


@router.get(
    "/household/pdf-passwords",
    response_model=PdfPasswordsOut,
    summary="How many PDF passwords the household has",
)
async def get_pdf_passwords(
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> PdfPasswordsOut:
    """The count only: a password, once stored, is never shown again."""
    return PdfPasswordsOut(count=await pdf_passwords.count_passwords(db, access.household_id))


@router.put(
    "/household/pdf-passwords",
    response_model=PdfPasswordsOut,
    summary="Replace the household's PDF passwords",
    responses={503: {"description": "LIBRARY_SECRET_KEY is not set, so none can be stored"}},
)
async def put_pdf_passwords(
    payload: PdfPasswordsIn,
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> PdfPasswordsOut:
    """Make these the household's whole list; ``[]`` clears it.

    Ingest tries them, in this order, on the household's encrypted PDFs, and
    no other household's. A password given twice is stored once.
    """
    try:
        count = await pdf_passwords.replace_passwords(
            db, access.household_id, payload.passwords, get_settings()
        )
    except SecretKeyMissing as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None
    await db.commit()
    return PdfPasswordsOut(count=count)


#: One allowed sender: a plain email address, as RFC 5321 bounds it.
EmailSender = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, max_length=254, pattern=r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$"
    ),
]


class EmailSendersIn(BaseModel):
    """The household's whole list of allowed senders."""

    model_config = ConfigDict(extra="forbid")

    senders: list[EmailSender] = Field(max_length=email_in.MAX_SENDERS)


class MailInOut(BaseModel):
    """The household's mail-in address and its allowed senders (contract C6)."""

    enabled: bool
    address: str | None
    previous_address_until: datetime | None
    senders: list[str]


def _mail_in_out(mail_in: email_in.MailIn) -> MailInOut:
    return MailInOut(
        enabled=mail_in.enabled,
        address=mail_in.address,
        previous_address_until=mail_in.previous_address_until,
        senders=mail_in.senders,
    )


@router.get(
    "/household/email",
    response_model=MailInOut,
    summary="The household's mail-in address and allowed senders",
)
async def get_household_email(
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> MailInOut:
    """Where the household's members forward mail to, and whose mail it takes.

    A household with no address yet gets one here, when mail-in is set up on
    this instance (``enabled``); otherwise ``address`` is null.
    """
    settings = get_settings()
    if email_in.enabled(settings):
        await email_in.ensure_token(db, access.household_id, settings)
        await db.commit()
    return _mail_in_out(await email_in.mail_in(db, access.household_id, settings))


@router.post(
    "/household/email/rotate",
    response_model=MailInOut,
    summary="Give the household a new mail-in address",
    responses={503: {"description": "Mail-in is not set up on this instance"}},
)
async def rotate_household_email(
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> MailInOut:
    """A new address; the old one keeps routing mail for seven more days."""
    settings = get_settings()
    if not email_in.enabled(settings):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Mail-in is not set up: LIBRARY_EMAIL_HOST, LIBRARY_EMAIL_ADDRESS and "
            "LIBRARY_SECRET_KEY must all be set.",
        )
    await email_in.rotate_token(db, access.household_id, settings)
    await db.commit()
    return _mail_in_out(await email_in.mail_in(db, access.household_id, settings))


@router.put(
    "/household/email/senders",
    response_model=MailInOut,
    summary="Replace the household's allowed senders",
)
async def put_household_email_senders(
    payload: EmailSendersIn,
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> MailInOut:
    """Make these the whole list; ``[]`` clears it. Case and duplicates are folded.

    Mail from anyone else is held for review in the household as
    ``sender_unknown``.
    """
    await email_in.replace_senders(db, access.household_id, payload.senders)
    await db.commit()
    return _mail_in_out(await email_in.mail_in(db, access.household_id, get_settings()))


class AiCapIn(BaseModel):
    """The household's monthly AI cap in USD; ``null`` puts it back on the default."""

    model_config = ConfigDict(extra="forbid")

    monthly_ai_cap_usd: float | None = Field(ge=0, le=1_000_000)


def _month() -> str:
    return metering.month_start().strftime("%Y-%m")


def _usd(value: float) -> float:
    """Rounded to a hundredth of a cent, as the ledger's sums need no more."""
    return round(value, 4)


def _admin_entry(spend: metering.HouseholdSpend, name: str | None) -> AdminHouseholdAiUsageOut:
    return AdminHouseholdAiUsageOut(
        household_id=spend.household_id,
        name=name,
        cap_usd=spend.cap_usd,
        cap_is_default=spend.cap_is_default,
        settled_usd=_usd(spend.settled_usd),
        reserved_usd=_usd(spend.reserved_usd),
        remaining_usd=_usd(spend.remaining_usd),
    )


#: Every household's AI spend since ``:since``, by surface, through the
#: function migration 0083 adds: the app role sees only its own household's
#: ledger rows.
_SPEND_BY_HOUSEHOLD = text(
    "SELECT household_id, surface, settled_usd, reserved_usd "
    "FROM public.llm_spend_by_household(:since)"
)


async def _operator_spend(
    db: AsyncSession, household_id: int | None = None
) -> tuple[dict[int, tuple[Decimal, Decimal]], Decimal]:
    """Each household's settled and reserved spend this month, and the evaluation commands'.

    For the operator's routes only (``auth/route_policy.py``):
    ``llm_spend_by_household`` returns totals, never a ledger row. With
    ``household_id``, only that household's totals are kept.
    """
    spent: dict[int, tuple[Decimal, Decimal]] = {}
    eval_usd = Decimal(0)
    rows = await db.execute(_SPEND_BY_HOUSEHOLD, {"since": metering.month_start()})
    for owner, surface, settled, reserved in rows.all():
        if surface == metering.Surface.EVAL.value:
            eval_usd += settled
        if owner is None or (household_id is not None and owner != household_id):
            continue
        paid, held = spent.get(int(owner), (Decimal(0), Decimal(0)))
        spent[int(owner)] = (paid + settled, held + reserved)
    return spent, eval_usd


@router.get(
    "/household/ai-usage",
    response_model=HouseholdAiUsageOut,
    summary="The household's AI spend this month",
)
async def get_household_ai_usage(
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> HouseholdAiUsageOut:
    """Settled and reserved spend this month (UTC), by surface, against the household's cap."""
    spend = await metering.household_spend(db, access.household_id)
    return HouseholdAiUsageOut(
        household_id=spend.household_id,
        month=_month(),
        cap_usd=spend.cap_usd,
        cap_is_default=spend.cap_is_default,
        settled_usd=_usd(spend.settled_usd),
        reserved_usd=_usd(spend.reserved_usd),
        remaining_usd=_usd(spend.remaining_usd),
        by_surface=[
            SurfaceUsageOut(
                surface=item.surface,
                calls=item.calls,
                settled_usd=_usd(item.settled_usd),
                reserved_usd=_usd(item.reserved_usd),
            )
            for item in spend.by_surface
        ],
    )


@router.get(
    "/admin/ai-usage",
    response_model=AdminAiUsageOut,
    summary="Every household's AI spend this month",
)
async def get_admin_ai_usage(
    db: Annotated[AsyncSession, Depends(get_session)],
) -> AdminAiUsageOut:
    """Each household's month, erased ones whose spend remains included, for the operator.

    The operator's request works in one household, and this is every
    household's, read through ``llm_spend_by_household`` (:func:`_operator_spend`).
    """
    spent, eval_usd = await _operator_spend(db)
    households = {
        int(row.id): (row.name, row.monthly_ai_cap_usd)
        for row in (
            await db.execute(select(Household.id, Household.name, Household.monthly_ai_cap_usd))
        ).all()
    }
    default = get_settings().household_monthly_ai_cap_usd
    entries = []
    for household_id in sorted(set(households) | set(spent)):
        name, own = households.get(household_id, (None, None))
        paid, held = spent.get(household_id, (Decimal(0), Decimal(0)))
        entry = metering.HouseholdSpend(
            household_id=household_id,
            cap_usd=default if own is None else float(own),
            cap_is_default=own is None,
            settled_usd=float(paid),
            reserved_usd=float(held),
        )
        entries.append(_admin_entry(entry, name))
    return AdminAiUsageOut(
        month=_month(),
        default_cap_usd=default,
        households=entries,
        eval_usd=_usd(float(eval_usd)),
    )


@router.patch(
    "/admin/households/{household_id}/ai-cap",
    response_model=AdminHouseholdAiUsageOut,
    summary="Set a household's monthly AI cap",
    responses={404: {"description": "No such household"}},
)
async def set_household_ai_cap(
    household_id: int,
    payload: AiCapIn,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> AdminHouseholdAiUsageOut:
    """Set the household's cap, or put it back on the default with ``null``.

    The household is usually not the one the operator works in: ``households``
    has no row-level security, and its spend is read as the list's is.
    """
    household = await db.get(Household, household_id)
    if household is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="household not found")
    name = household.name
    cap = payload.monthly_ai_cap_usd
    household.monthly_ai_cap_usd = None if cap is None else Decimal(str(cap))
    await db.commit()
    spent, _ = await _operator_spend(db, household_id)
    paid, held = spent.get(household_id, (Decimal(0), Decimal(0)))
    cap_usd, cap_is_default = await metering.cap_usd(db, household_id)
    spend = metering.HouseholdSpend(
        household_id=household_id,
        cap_usd=cap_usd,
        cap_is_default=cap_is_default,
        settled_usd=float(paid),
        reserved_usd=float(held),
    )
    return _admin_entry(spend, name)


class StorageOut(BaseModel):
    """A household's storage against its quota; a limit of ``0`` is none."""

    household_id: int
    name: str | None = None
    used_bytes: int
    documents: int
    max_bytes: int
    max_documents: int
    bytes_is_default: bool
    documents_is_default: bool


class StorageQuotaIn(BaseModel):
    """The household's limits; ``null`` puts one back on the default, ``0`` is none."""

    model_config = ConfigDict(extra="forbid")

    storage_quota_bytes: int | None = Field(ge=0, le=2**62)
    document_quota: int | None = Field(ge=0, le=2**31 - 1)


class AdminStorageOut(BaseModel):
    """Every household's storage, for the operator."""

    default_max_bytes: int
    default_max_documents: int
    households: list[StorageOut]


def _storage_out(
    household_id: int, use: quota.StorageUse, limits: quota.StorageQuota, name: str | None = None
) -> StorageOut:
    return StorageOut(
        household_id=household_id,
        name=name,
        used_bytes=use.bytes,
        documents=use.documents,
        max_bytes=limits.max_bytes,
        max_documents=limits.max_documents,
        bytes_is_default=limits.bytes_is_default,
        documents_is_default=limits.documents_is_default,
    )


@router.get(
    "/household/storage",
    response_model=StorageOut,
    summary="The household's storage against its quota",
)
async def get_household_storage(
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> StorageOut:
    """Bytes of originals and documents held, the trash included, and the limits."""
    settings = get_settings()
    use = await quota.storage_use(db, access.household_id)
    limits = await quota.household_quota(db, access.household_id, settings)
    return _storage_out(access.household_id, use, limits)


@router.get(
    "/admin/storage",
    response_model=AdminStorageOut,
    summary="Every household's storage",
)
async def get_admin_storage(
    db: Annotated[AsyncSession, Depends(get_session)],
) -> AdminStorageOut:
    """Each household's storage and limits, for the operator (``quota.instance_storage``)."""
    settings = get_settings()
    rows = await quota.instance_storage(db, settings)
    return AdminStorageOut(
        default_max_bytes=settings.household_storage_quota_bytes,
        default_max_documents=settings.household_document_quota,
        households=[_storage_out(h, use, limits, name) for h, name, use, limits in rows],
    )


@router.patch(
    "/admin/households/{household_id}/storage-quota",
    response_model=StorageOut,
    summary="Set a household's storage quota",
    responses={404: {"description": "No such household"}},
)
async def set_household_storage_quota(
    household_id: int,
    payload: StorageQuotaIn,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> StorageOut:
    """Set the household's limits, ``null`` for the default and ``0`` for none.

    Lowering a limit below what the household holds removes nothing: its next
    new file is refused until it is back under. The household is usually not
    the one the operator works in, so its use is read as the list's is.
    """
    settings = get_settings()
    household = await db.get(Household, household_id)
    if household is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="household not found")
    household.storage_quota_bytes = payload.storage_quota_bytes
    household.document_quota = payload.document_quota
    await db.commit()
    use = await quota.operator_storage_use(db, household_id)
    limits = await quota.household_quota(db, household_id, settings)
    return _storage_out(household_id, use, limits, household.name)
