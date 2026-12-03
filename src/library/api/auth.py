"""Auth endpoints: login/logout, current user, deleting your account, API-token management.

Two routers: ``login_router`` is mounted without the auth gate (it IS the
way in); ``router`` carries everything else and is included in the
protected ``/api`` router in app.py. See docs/api.md §1.9.
"""

import math
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from library.api.admin._base import _ADMIN_MUTATION_LOCK_KEY
from library.auth.deps import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    choose_household,
    current_household,
    current_user,
    memberships_of,
)
from library.auth.passwords import verify_password
from library.auth.ratelimit import begin_login_attempt, client_key, forget_login_attempt
from library.auth.service import (
    DEVICE_COOKIE,
    DEVICE_TTL,
    authenticate_user,
    create_api_token,
    create_session,
    find_known_device,
    remember_device,
    revoke_api_token,
    revoke_session,
)
from library.config import get_settings
from library.db import get_session
from library.households import erase as erase_service
from library.jobs import defer_erasure
from library.models import ApiToken, Household, User
from library.models import Session as SessionModel
from library.schemas import (
    ActiveHouseholdIn,
    ActiveHouseholdOut,
    LoginRequest,
    TokenCreatedResponse,
    TokenCreateRequest,
    TokenInfo,
    UserOut,
    resolve_preferences,
)

login_router: APIRouter = APIRouter(tags=["auth"])
router: APIRouter = APIRouter(tags=["auth"])

#: The known-device cookie is only ever read by the auth routes.
DEVICE_COOKIE_PATH: str = "/api/auth"


async def _active_household(
    db: AsyncSession, user: User, credential: object
) -> ActiveHouseholdOut | None:
    """The household ``credential``'s requests work in, and the user's role there.

    The same choice the household routes make (``choose_household``); ``None``
    where they would refuse, so ``/api/auth/me`` still answers a user with no
    household, or with several and none chosen.
    """
    members = await memberships_of(db, user.id)
    try:
        household_id = choose_household(members, credential)
    except HTTPException:
        return None
    household = await db.get(Household, household_id)
    if household is None:
        return None
    return ActiveHouseholdOut(id=household.id, name=household.name, role=members[household_id])


async def user_out(db: AsyncSession, user: User, credential: object) -> UserOut:
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_operator=user.is_operator,
        is_admin=user.is_operator,
        active_household=await _active_household(db, user, credential),
        preferences=resolve_preferences(user.preferences),
    )


def _set_cookie(response: Response, name: str, value: str, *, httponly: bool) -> None:
    settings = get_settings()
    response.set_cookie(
        name,
        value,
        max_age=settings.session_ttl_days * 24 * 60 * 60,
        path="/",
        httponly=httponly,
        secure=settings.cookie_secure,
        samesite="lax",
    )


@login_router.post(
    "/auth/login",
    response_model=UserOut,
    summary="Log in",
    responses={
        401: {"description": "Invalid credentials (generic; no enumeration)"},
        429: {"description": "Too many failed attempts; see Retry-After"},
    },
)
async def login(
    request: Request,
    payload: LoginRequest,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> UserOut:
    """Verify credentials; set the session, CSRF and known-device cookies.

    Unknown username, wrong password, and disabled account all return the
    same generic 401. Failed attempts are throttled (``library.auth.ratelimit``):
    from a known device of this username in that device's own bucket,
    otherwise per username and per client. Over the limit every request gets
    the same 429 whatever the username, before any credential is checked.
    Successful logins are neither counted nor do they reset a counter.
    """
    settings = get_settings()
    client = client_key(request, settings.trusted_client_ip_header, settings.trusted_proxy_cidrs)
    device_raw = request.cookies.get(DEVICE_COOKIE)
    device = await find_known_device(db, device_raw, payload.username) if device_raw else None
    device_key = str(device.id) if device is not None else None
    # Counted before the password check awaits, so simultaneous attempts
    # cannot all read the old count; a success is uncounted afterwards.
    wait, stamp = begin_login_attempt(payload.username, client, device_key)
    if wait:
        minutes = math.ceil(wait / 60)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "Too many failed sign-in attempts. Try again in "
                f"{minutes} minute{'' if minutes == 1 else 's'}, or sign in from a device "
                "you have signed in on before."
            ),
            headers={"Retry-After": str(wait)},
        )
    user = await authenticate_user(db, payload.username, payload.password)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
    forget_login_attempt(payload.username, client, device_key, stamp)
    raw = await create_session(db, user)
    device_token = await remember_device(db, user, device, device_raw)
    _set_cookie(response, SESSION_COOKIE, raw, httponly=True)
    _set_cookie(response, CSRF_COOKIE, secrets.token_urlsafe(32), httponly=False)
    response.set_cookie(
        DEVICE_COOKIE,
        device_token,
        max_age=int(DEVICE_TTL.total_seconds()),
        path=DEVICE_COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    # A new session has chosen no household yet: the user's only one, if any.
    return await user_out(db, user, None)


@router.post(
    "/auth/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Log out",
)
async def logout(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_session)],
    _user: Annotated[User, Depends(current_user)],
) -> None:
    """Delete the session row (immediate server-side death) and clear cookies."""
    raw = request.cookies.get(SESSION_COOKIE)
    if raw:
        await revoke_session(db, raw)
    _clear_cookies(response)


@router.get("/auth/me", response_model=UserOut, summary="The authenticated user")
async def me(
    request: Request,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> UserOut:
    """Works with either credential: session cookie or bearer token.

    Also with no household to work in: ``active_household`` is then null.
    """
    return await user_out(db, user, getattr(request.state, "credential", None))


class AccountDeleteIn(BaseModel):
    """Body of DELETE /api/auth/me: your password again, so a browser left open cannot do it."""

    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=1024)


def _clear_cookies(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        SESSION_COOKIE, path="/", httponly=True, secure=settings.cookie_secure, samesite="lax"
    )
    response.delete_cookie(CSRF_COOKIE, path="/", secure=settings.cookie_secure, samesite="lax")


@router.delete(
    "/auth/me",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete your account",
    responses={
        403: {"description": "The password is wrong"},
        409: {
            "description": "You are the only owner of a household with other members, or "
            "the last active operator"
        },
    },
)
async def delete_me(
    payload: AccountDeleteIn,
    response: Response,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Delete your account for good (docs/api.md §1.9.7, docs/admin.md §1.1.5).

    Each household you are the only member of is erased; your Ask
    conversations, saved views, exports, sessions, tokens, MCP connections and
    memberships go everywhere; in the households that remain, what you filed
    stays, with no author.
    """
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="That is not your password, so your account was not deleted.",
        )
    if user.is_admin and user.is_active:
        # The operator's mutations take this lock (api/admin/users.py), so two
        # operators cannot both step down at once.
        await db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ADMIN_MUTATION_LOCK_KEY}
        )
        if await erase_service.active_operator_count(db) <= 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You are the only operator of this Library, so your account was not "
                "deleted. Make someone else the operator first.",
            )
    try:
        erased = await erase_service.delete_account(db, user.id)
    except erase_service.AccountDeletionRefused as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    except erase_service.ErasureRefused as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    await db.commit()
    for household_id in erased:
        await defer_erasure(household_id)
    _clear_cookies(response)


@router.post(
    "/auth/active-household",
    response_model=UserOut,
    summary="Choose the household this browser session works in",
    responses={
        403: {"description": "You are not a member of that household"},
        409: {"description": "An API token is bound to its household and cannot switch"},
    },
)
async def choose_active_household(
    request: Request,
    payload: ActiveHouseholdIn,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> UserOut:
    """Switch this browser session to another of your households; returns ``/auth/me``.

    Only a member switches to a household, and only a browser session
    switches: an API token works in the one household it was issued for, so
    it gets a ``409``. The web app reloads after switching (docs/frontend.md).
    """
    credential = getattr(request.state, "credential", None)
    if not isinstance(credential, SessionModel):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An API token works in the one household it was issued for and cannot "
            "switch. Create a token while working in the household you want.",
        )
    members = await memberships_of(db, user.id)
    if payload.household_id not in members:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of that household, so you cannot work in it. "
            "Ask one of its owners or admins for an invite.",
        )
    credential.active_household_id = payload.household_id
    await db.commit()
    return await user_out(db, user, credential)


@router.get(
    "/auth/tokens",
    response_model=list[TokenInfo],
    summary="List your API tokens",
)
async def list_tokens(
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(current_user)],
) -> list[TokenInfo]:
    """Your tokens, newest first — names and timestamps only, never secrets."""
    tokens = (
        (
            await db.execute(
                select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        TokenInfo(
            id=token.id,
            name=token.name,
            created_at=token.created_at,
            last_used_at=token.last_used_at,
            revoked_at=token.revoked_at,
            household_id=token.household_id,
        )
        for token in tokens
    ]


@router.post(
    "/auth/tokens",
    response_model=TokenCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an API token",
    responses={
        403: {"description": "The user belongs to no household"},
        409: {"description": "The user belongs to several and this session chose none"},
    },
)
async def create_token(
    payload: TokenCreateRequest,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(current_user)],
    household_id: Annotated[int, Depends(current_household)],
) -> TokenCreatedResponse:
    """Returns the bearer secret — the only time it is ever shown.

    The token is tied to the household this request works in
    (``current_household``: the session's chosen household or the user's only
    one), and reads and writes only that household. With none to use, the
    dependency answers 403 or 409 and nothing is created.
    """
    raw, token = await create_api_token(db, user, payload.name, household_id=household_id)
    return TokenCreatedResponse(
        id=token.id,
        name=token.name,
        token=raw,
        created_at=token.created_at,
        household_id=household_id,
    )


@router.delete(
    "/auth/tokens/{token_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an API token",
    responses={404: {"description": "No such token of yours"}},
)
async def delete_token(
    token_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(current_user)],
) -> None:
    """Sets revoked_at; takes effect immediately. Other users' tokens 404."""
    if not await revoke_api_token(db, user, token_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="token not found")
