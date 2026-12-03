"""FastAPI dependencies: the auth gate, the CSRF double-submit check and the
request's household.

All three are attached at include-router level in app.py, so every `/api`
route (except the separately-mounted login route) is protected without
per-endpoint ceremony; ``current_household`` is left off the routes that must
work without a household (`/api/auth/*`, `/api/oauth/*`). ``current_user`` is
also usable inside endpoints that need the user object — FastAPI's
per-request dependency cache means it runs once.
"""

import secrets
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from library.auth.service import validate_api_token_record, validate_session_record
from library.db import get_session
from library.models import ApiToken, HouseholdMembership, User
from library.models import Session as SessionModel
from library.tenancy import apply_household

SESSION_COOKIE: str = "library_session"
CSRF_COOKIE: str = "library_csrftoken"
CSRF_HEADER: str = "X-CSRF-Token"
#: Carries the request's household id on JSON responses, so the web app can
#: tell when another tab switched household.
HOUSEHOLD_HEADER: str = "X-Library-Household"

_CSRF_SAFE_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})


def _unauthenticated() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("Authorization", "")
    scheme, _, credentials = authorization.partition(" ")
    if scheme.lower() == "bearer" and credentials.strip():
        return credentials.strip()
    return None


async def current_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> User:
    """The authenticated user, via bearer API token or session cookie; else 401.

    A presented ``Authorization: Bearer`` header is authoritative: when it
    is invalid the request fails even if a valid session cookie rides along.

    The token or session row that authenticated the request is kept on
    ``request.state.credential`` for ``current_household``.
    """
    bearer = _bearer_token(request)
    if bearer is not None:
        token = await validate_api_token_record(db, bearer)
        if token is not None:
            request.state.credential = token
            return token.user
        raise _unauthenticated()
    raw = request.cookies.get(SESSION_COOKIE)
    if raw:
        session = await validate_session_record(db, raw)
        if session is not None:
            request.state.credential = session
            return session.user
    raise _unauthenticated()


async def current_household(
    request: Request,
    response: Response,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> int:
    """The household this request works in; 403 or 409 when there is none.

    - A browser session uses ``sessions.active_household_id`` while the user
      is still a member of it, else the user's only household.
    - An API token bound to a household uses it, and is refused once the
      user has left it: a token issued for one household never moves to
      another. A token made before tokens named a household was tied to the
      user's only one when ``current_user`` validated it
      (``auth.service.validate_api_token_record``); one still untied belongs
      to a user in several households, or in none, and is refused.
    - OAuth access tokens authenticate only ``/mcp``, never this dependency.
      An MCP tool call picks its household by the same rules
      (``mcp_server.HouseholdContext``).

    Sets the household on the request's database session, in the
    transaction ``current_user`` already opened (``library.tenancy``), and
    in the ``X-Library-Household`` response header. Must stay ``async``: a
    sync dependency runs in a worker thread, and the context variable it
    set would not reach the endpoint.
    """
    members = set(
        (
            await db.execute(
                select(HouseholdMembership.household_id).where(
                    HouseholdMembership.user_id == user.id
                )
            )
        ).scalars()
    )
    credential = getattr(request.state, "credential", None)
    if isinstance(credential, ApiToken) and credential.household_id is not None:
        if credential.household_id not in members:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This API token was issued for a household you are no longer a "
                "member of. Create a new token in a household you belong to.",
            )
        household_id = credential.household_id
    elif (
        isinstance(credential, SessionModel)
        and credential.active_household_id is not None
        and credential.active_household_id in members
    ):
        household_id = credential.active_household_id
    elif len(members) == 1:
        (household_id,) = members
    elif not members:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of any household, so there is no library to show. "
            "Ask whoever runs this Library to add you to a household.",
        )
    elif isinstance(credential, ApiToken):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This API token is not tied to a household and you belong to several, "
            "so Library cannot tell which one to use. Create a new token while working in "
            "the household you want.",
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You belong to several households and this session has not chosen one. "
            "Choose a household, then try again.",
        )
    await apply_household(db, household_id)
    response.headers[HOUSEHOLD_HEADER] = str(household_id)
    return household_id


async def require_admin(user: Annotated[User, Depends(current_user)]) -> User:
    """The authenticated user, but only if they are an admin; else 403.

    Layers on top of ``current_user`` so anonymous requests still get a 401
    (from ``current_user``) and merely non-admin requests get a 403.
    """
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin privileges required",
        )
    return user


async def csrf_protect(request: Request) -> None:
    """Double-submit CSRF check for cookie-authenticated state changes.

    Exempt: safe methods, and requests carrying an ``Authorization: Bearer``
    header (cross-site pages cannot set custom headers; the bearer secret
    itself proves intent).
    """
    if request.method in _CSRF_SAFE_METHODS or _bearer_token(request) is not None:
        return
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get(CSRF_HEADER)
    if not cookie or not header or not secrets.compare_digest(cookie, header):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"missing or invalid {CSRF_HEADER} header",
        )
