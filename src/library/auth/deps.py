"""FastAPI dependencies: the auth gate, the CSRF double-submit check, the
request's household and the route policy.

All four are attached at include-router level in app.py, so every `/api`
route (except the separately-mounted login route) is protected without
per-endpoint ceremony. The household router's :func:`household_for_route`
chooses the household; it is left off the routes that must work without one
(`/api/auth/*`, `/api/oauth/*`, `/api/households`, `/api/invites/*`), and an
operator route goes on without one when there is none. ``current_user`` is
also usable inside endpoints that need the user object — FastAPI's
per-request dependency cache means it runs once.

Who may call which route is one table, ``library.auth.route_policy``,
checked by :func:`enforce_route_policy`. Two notions stay apart there
(docs/admin.md §1.1): the operator, who runs the instance
(``users.is_admin``, ``User.is_operator``), and the caller's role in the
household the request works in (``household_memberships.role``).
"""

import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from library.auth.route_policy import (
    DEMO_DENIED,
    DEMO_REFUSAL,
    HOUSEHOLD_MINIMUM,
    ROUTE_POLICY,
    Access,
)
from library.auth.service import validate_api_token_record, validate_session_record
from library.db import get_session
from library.models import ApiToken, Household, HouseholdMembership, HouseholdRole, User
from library.models import Session as SessionModel
from library.tenancy import apply_household

SESSION_COOKIE: str = "library_session"
CSRF_COOKIE: str = "library_csrftoken"
CSRF_HEADER: str = "X-CSRF-Token"
#: Carries the request's household id on JSON responses, so the web app can
#: tell when another tab switched household.
HOUSEHOLD_HEADER: str = "X-Library-Household"
#: Sent by the web app on each write: the household the page shows. When it is
#: not the household the session works in, the write is refused with
#: :class:`HouseholdChanged` before any work (docs/api.md §1.9.5).
EXPECTED_HOUSEHOLD_HEADER: str = "X-Library-Expected-Household"
#: The ``code`` of that refusal's body, which the web app reloads on.
HOUSEHOLD_CHANGED_CODE: str = "household_changed"

_CSRF_SAFE_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})

#: The 403 for a user in no household, on every household route.
NO_HOUSEHOLD_DETAIL: str = (
    "You are not a member of any household, so there is no library to show. "
    "Ask whoever runs this Library to add you to a household."
)


class HouseholdChanged(Exception):
    """A write from a page that shows another household than the session works in.

    One browser session works in one household. When another tab switches it,
    a page that loaded before still shows the old household, and its next
    write would land in the new one. The web app names the household its page
    shows in :data:`EXPECTED_HOUSEHOLD_HEADER`; this is raised when that is not
    the household the request resolved to, before any work. ``app.py`` answers
    it with a ``409`` whose ``code`` is :data:`HOUSEHOLD_CHANGED_CODE`, and the
    web app reloads.

    Not an ``HTTPException``, so :func:`household_for_route`'s fallback for
    the operator's routes does not swallow it.
    """

    code: str = HOUSEHOLD_CHANGED_CODE

    def __init__(self, household_id: int) -> None:
        super().__init__(
            "Library refused this change: it came from a page that shows another household, "
            "and this session has switched household since that page loaded. Nothing was "
            "changed. Reload the page to see the household you work in now, then try again."
        )
        #: The household the session works in now.
        self.household_id = household_id


@dataclass(frozen=True)
class HouseholdAccess:
    """The household a request works in, and the caller's role there."""

    household_id: int
    role: HouseholdRole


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


async def memberships_of(db: AsyncSession, user_id: int) -> dict[int, HouseholdRole]:
    """The households ``user_id`` belongs to, each with their role in it.

    A household being erased (``households.erasing_at`` set) is left out: from
    the moment an owner erases it, no one works in it, switches to it or
    lists it (docs/architecture.md §1.3.3).
    """
    rows = await db.execute(
        select(HouseholdMembership.household_id, HouseholdMembership.role)
        .join(Household, Household.id == HouseholdMembership.household_id)
        .where(HouseholdMembership.user_id == user_id, Household.erasing_at.is_(None))
    )
    return {household_id: HouseholdRole(role) for household_id, role in rows.all()}


def choose_household(members: dict[int, HouseholdRole], credential: object) -> int:
    """The household a request with ``credential`` works in; 403 or 409 when none.

    - A browser session uses ``sessions.active_household_id`` while the user
      is still a member of it, else the user's only household.
    - An API token bound to a household uses it, and is refused once the
      user has left it: a token issued for one household never moves to
      another. A token made before tokens named a household was tied to the
      user's only one when ``current_user`` validated it
      (``auth.service.validate_api_token_record``); one still untied belongs
      to a user in several households, or in none, and is refused.
    """
    if isinstance(credential, ApiToken) and credential.household_id is not None:
        if credential.household_id not in members:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This API token was issued for a household you are no longer a "
                "member of. Create a new token in a household you belong to.",
            )
        return credential.household_id
    if (
        isinstance(credential, SessionModel)
        and credential.active_household_id is not None
        and credential.active_household_id in members
    ):
        return credential.active_household_id
    if len(members) == 1:
        (household_id,) = members
        return household_id
    if not members:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NO_HOUSEHOLD_DETAIL)
    if isinstance(credential, ApiToken):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This API token is not tied to a household and you belong to several, "
            "so Library cannot tell which one to use. Create a new token while working in "
            "the household you want.",
        )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="You belong to several households and this session has not chosen one. "
        "Choose a household, then try again.",
    )


def refuse_stale_write(request: Request, household_id: int) -> None:
    """Raise :class:`HouseholdChanged` for a write meant for another household.

    Only a browser write is checked: a safe method changes nothing, and a
    bearer token is bound to one household, which no other tab can switch.
    Without :data:`EXPECTED_HOUSEHOLD_HEADER` nothing is checked. With it,
    any value but this household's id, as digits, is another household.
    """
    if request.method in _CSRF_SAFE_METHODS or _bearer_token(request) is not None:
        return
    expected = request.headers.get(EXPECTED_HOUSEHOLD_HEADER)
    if expected is not None and expected.strip() != str(household_id):
        raise HouseholdChanged(household_id)


async def current_household_access(
    request: Request,
    response: Response,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> HouseholdAccess:
    """The household this request works in and the caller's role there.

    Picked by :func:`choose_household`. OAuth access tokens authenticate
    only ``/mcp``, never this dependency; an MCP tool call picks its
    household by the same rules (``mcp_server.HouseholdContext``).

    Sets the household on the request's database session, in the
    transaction ``current_user`` already opened (``library.tenancy``), and
    in the ``X-Library-Household`` response header. A browser write from a
    page that shows another household is refused first
    (:func:`refuse_stale_write`). Worked out once per
    request: the route policy gate and the household router both ask, and
    the second gets the first's answer from ``request.state``. Must stay
    ``async``: a sync dependency runs in a worker thread, and the context
    variable it set would not reach the endpoint.
    """
    known = getattr(request.state, "household_access", None)
    if isinstance(known, HouseholdAccess):
        return known
    members = await memberships_of(db, user.id)
    household_id = choose_household(members, getattr(request.state, "credential", None))
    refuse_stale_write(request, household_id)
    await apply_household(db, household_id)
    response.headers[HOUSEHOLD_HEADER] = str(household_id)
    access = HouseholdAccess(household_id=household_id, role=members[household_id])
    request.state.household_access = access
    return access


async def current_household(
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
) -> int:
    """The id of the household this request works in (:func:`current_household_access`)."""
    return access.household_id


def route_access(request: Request) -> tuple[str, str, Access | None]:
    """The request's method and path as ``ROUTE_POLICY`` keys them, and its access, if listed."""
    route = request.scope.get("route")
    path = getattr(route, "path", None) or request.scope.get("path", "")
    method = "GET" if request.method == "HEAD" else request.method
    return method, path, ROUTE_POLICY.get((method, path))


async def household_for_route(
    request: Request,
    response: Response,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> int | None:
    """The household router's dependency: the household the request works in, if it needs one.

    Every household route needs one (:func:`current_household_access`, with
    its ``403`` and ``409``). An ``OPERATOR`` route does not: it is about the
    instance, so an operator who belongs to no household, or to several and
    has chosen none, still reaches it, and works in no household (``None``):
    row-level security then shows that request no household's rows. An
    operator who has a household to work in works in it, as before.
    """
    _, _, access = route_access(request)
    if access is Access.OPERATOR:
        try:
            chosen = await current_household_access(request, response, user, db)
        except HTTPException:
            return None
        return chosen.household_id
    return (await current_household_access(request, response, user, db)).household_id


# ---------------------------------------------------------------- refusals


def _action(request: Request) -> str:
    """What the request asked for, in words: the route's summary, else its method and path."""
    route = request.scope.get("route")
    summary = getattr(route, "summary", None)
    if summary:
        return f'"{summary}"'
    path = getattr(route, "path", None) or request.scope.get("path", "")
    return f"{request.method} {path}"


def household_role_refusal(action: str, minimum: HouseholdRole, role: HouseholdRole) -> str:
    """The 403 for a household role below ``minimum``: what, why, and who can."""
    why = f"in this household that needs the {minimum} role or higher, and yours is {role}"
    if role is HouseholdRole.VIEWER:
        why += ", which can read the household's documents but not change them"
    return (
        f"Library refused {action}: {why}. Ask an owner or admin of this household "
        "to do it, or to give you that role."
    )


def operator_refusal(action: str) -> str:
    """The 403 for a caller who is not the operator: what, why, and who can."""
    return (
        f"Library refused {action}: it belongs to whoever runs this Library (the "
        "operator), not to a household, and your account is not the operator's. "
        "Ask whoever runs this Library to do it."
    )


def unlisted_route_refusal(method: str, path: str) -> str:
    """The 403 for a route the policy table does not list."""
    return (
        f"Library refused {method} {path}: the route has no access rule, so it is "
        "refused until it gets one. This is a fault in Library; tell whoever runs it."
    )


# ------------------------------------------------------------- the checks


async def require_operator(request: Request, user: Annotated[User, Depends(current_user)]) -> User:
    """The authenticated user if they are the operator (``User.is_operator``); else 403.

    Layers on ``current_user``, so anonymous requests still get its 401.
    """
    if not user.is_operator:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=operator_refusal(_action(request))
        )
    return user


def require_household_role(
    minimum: HouseholdRole,
) -> Callable[[Request, Response, User, AsyncSession], Awaitable[HouseholdAccess]]:
    """A dependency: the request's household access if the role is ``minimum`` or above.

    The role is the caller's ``household_memberships.role`` in the household
    the request works in (:func:`current_household_access`), never the
    operator flag: an operator who is only a member is refused an admin's
    route. Below ``minimum``: 403.
    """

    async def dependency(
        request: Request,
        response: Response,
        user: Annotated[User, Depends(current_user)],
        db: Annotated[AsyncSession, Depends(get_session)],
    ) -> HouseholdAccess:
        access = await current_household_access(request, response, user, db)
        if not access.role.at_least(minimum):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=household_role_refusal(_action(request), minimum, access.role),
            )
        return access

    return dependency


_HOUSEHOLD_CHECKS: dict[
    Access, Callable[[Request, Response, User, AsyncSession], Awaitable[HouseholdAccess]]
] = {access: require_household_role(minimum) for access, minimum in HOUSEHOLD_MINIMUM.items()}


async def enforce_route_policy(
    request: Request,
    response: Response,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """The one gate for every ``/api`` route: what ``ROUTE_POLICY`` says it needs.

    Attached to the ``/api`` router after ``current_user`` and
    ``csrf_protect``, so anonymous requests get a 401 and a cookie request
    without its CSRF header a 403 first. A route the table does not list is
    refused. A demo account (``users.is_demo``) is refused a route in
    ``DEMO_DENIED`` with :data:`~library.auth.route_policy.DEMO_REFUSAL`,
    before its access is checked. ``PUBLIC`` and ``SELF`` routes pass;
    ``OPERATOR`` routes need the operator flag; household routes need the
    role their access names, in the household the request works in (which
    this works out, so a user in no household gets that 403 here).
    """
    method, path, access = route_access(request)
    if access is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=unlisted_route_refusal(request.method, path),
        )
    if user.is_demo and (method, path) in DEMO_DENIED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=DEMO_REFUSAL)
    if access in (Access.PUBLIC, Access.SELF):
        return
    if access is Access.OPERATOR:
        await require_operator(request, user)
        return
    await _HOUSEHOLD_CHECKS[access](request, response, user, db)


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
