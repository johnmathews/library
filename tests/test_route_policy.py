"""Who may call each route: the policy table, and the app enforcing it.

``library.auth.route_policy.ROUTE_POLICY`` names what every route needs
(docs/admin.md §1.1.3). These tests check:

- the table covers every route of the app, and the docs list it;
- **the matrix**: every route, called as each of six callers, answers as the
  table says. It is built from the table, so a route added to it is covered
  at once. The callers are a viewer, a member, an admin and an owner of
  household 1, an operator who belongs to no household, and an operator who
  is only a member (the operator flag gives no household role);
- the production shape: the operator who is an owner of household 1, as
  today's instance has, still reaches every route;
- every route a demo account can reach (``public``, ``self``, ``viewer``) is
  in exactly one of ``DEMO_DENIED`` and ``DEMO_ALLOWED``, and the docs list
  the denied ones. What the gate does with them: tests/test_demo_lockdown.py.

A request "passes" when the gate let it through: its answer may still be a
``404`` (every path id names nothing), a ``422`` (every body is a JSON
string, which no route accepts) or the route's own ``403``. A refusal is the
gate's ``403`` with its exact text, or the no-household ``403`` for a caller
in no household.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from procrastinate import PsycopgConnector

from library.auth.deps import (
    NO_HOUSEHOLD_DETAIL,
    current_user,
    enforce_route_policy,
    household_role_refusal,
    operator_refusal,
    unlisted_route_refusal,
)
from library.auth.route_policy import (
    DEMO_ALLOWED,
    DEMO_DENIED,
    HOUSEHOLD_MINIMUM,
    ROUTE_POLICY,
    Access,
)
from library.db import get_session
from library.jobs import job_app, procrastinate_conninfo
from library.models import HouseholdRole, User
from tests.conftest import create_user
from tests.isolation.route_classes import live_route_keys
from tests.test_tenancy_context import bearer, execute, make_token

pytestmark = [pytest.mark.integration, pytest.mark.no_test_household]

#: Every path parameter is filled with an id no row has.
UNKNOWN: str = "999999999"
#: A JSON body no route accepts, so a request the gate lets through stops at
#: validation (``422``) before the route acts.
UNUSABLE_BODY: bytes = b'"not an object"'
#: Routes that answer with an endless stream when let through. Only their
#: refusals are requested.
STREAMS: frozenset[tuple[str, str]] = frozenset({("GET", "/api/events")})

DOCS_ADMIN: Path = Path(__file__).resolve().parents[1] / "docs" / "admin.md"


@dataclass(frozen=True)
class Caller:
    """A user calling with a bearer token: their household 1 role and operator flag."""

    name: str
    role: HouseholdRole | None
    is_operator: bool


CALLERS: tuple[Caller, ...] = (
    Caller("viewer", HouseholdRole.VIEWER, False),
    Caller("member", HouseholdRole.MEMBER, False),
    Caller("admin", HouseholdRole.ADMIN, False),
    Caller("owner", HouseholdRole.OWNER, False),
    Caller("operator without a household", None, True),
    Caller("operator who is a member", HouseholdRole.MEMBER, True),
)
#: Today's instance: the operator, an owner of household 1.
PRODUCTION_OPERATOR: Caller = Caller("operator who owns household 1", HouseholdRole.OWNER, True)

#: The answer a request should get: let through, or refused with this text.
PASS: str = "passes the gate"


def expected(access: Access, caller: Caller, action: str) -> str:
    """What ``caller`` should get on a route needing ``access``: ``PASS`` or the refusal."""
    if access in (Access.PUBLIC, Access.SELF):
        return PASS
    if access is Access.OPERATOR:
        if not caller.is_operator:
            return operator_refusal(action)
        # Operator routes need no household: an operator in none reaches them.
        return PASS
    if caller.role is None:
        return NO_HOUSEHOLD_DETAIL
    minimum = HOUSEHOLD_MINIMUM[access]
    if caller.role.at_least(minimum):
        return PASS
    return household_role_refusal(action, minimum, caller.role)


def _token_for(database_url: str, caller: Caller) -> str:
    user = create_user(
        database_url,
        is_admin=caller.is_operator,
        role=caller.role or HouseholdRole.MEMBER,
        household_id=1,
    )
    if caller.role is None:
        execute(database_url, "DELETE FROM household_memberships WHERE user_id = :u", u=user.id)
    return make_token(database_url, user, None if caller.role is None else 1)


def _routes(app: FastAPI) -> dict[tuple[str, str], APIRoute]:
    """The app's routes by ``(method, path)``."""
    found: dict[tuple[str, str], APIRoute] = {}
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in route.methods - {"HEAD", "OPTIONS"}:
                found[(method, route.path)] = route
    return found


def _action(method: str, route: APIRoute) -> str:
    """The request as the refusals name it (``deps._action``)."""
    return f'"{route.summary}"' if route.summary else f"{method} {route.path}"


def _call(client: TestClient, token: str, method: str, path: str) -> tuple[int, object]:
    url = re.sub(r"\{[^}]+\}", UNKNOWN, path)
    headers = bearer(token)
    if method == "GET":
        response = client.request(method, url, headers=headers)
    else:
        headers["Content-Type"] = "application/json"
        response = client.request(method, url, headers=headers, content=UNUSABLE_BODY)
    try:
        detail = response.json().get("detail") if response.status_code == 403 else None
    except ValueError:
        detail = None
    return response.status_code, detail


#: ``403``s a route gives on its own once let through, for reasons that are
#: not who the caller is: the OAuth consent routes answer only a browser
#: session, never a bearer token.
ROUTE_OWN_403: frozenset[str] = frozenset(
    {"authorization requests can only be answered from a signed-in browser session"}
)


#: ``SELF`` routes that still need a household of their own, once let through:
#: an API token is bound to the household it is made in. Every other ``SELF``
#: route, the person's preferences among them, must answer a caller in no
#: household.
SELF_NEEDING_A_HOUSEHOLD: frozenset[tuple[str, str]] = frozenset({("POST", "/api/auth/tokens")})


def _mismatch(want: str, status: int, detail: object, access: Access, key: tuple[str, str]) -> bool:
    if want == PASS:
        if status != 403 or detail in ROUTE_OWN_403:
            return False
        return not (
            access is Access.SELF
            and detail == NO_HOUSEHOLD_DETAIL
            and key in SELF_NEEDING_A_HOUSEHOLD
        )
    return not (status == 403 and detail == want)


@pytest.fixture
def client(api_app: FastAPI, app_database_url: str) -> Iterator[TestClient]:
    """The app, with no session: every caller sends a bearer token."""
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))
    with job_app.replace_connector(connector), TestClient(api_app) as test_client:
        yield test_client


def _sweep(app: FastAPI, client: TestClient, tokens: dict[Caller, str]) -> tuple[list[str], int]:
    """Call every listed route as every caller; the mismatches, and how many were checked."""
    routes = _routes(app)
    mismatches: list[str] = []
    checked = 0
    for (method, path), access in ROUTE_POLICY.items():
        route = routes.get((method, path))
        if route is None:
            continue  # the MCP mount and the OAuth discovery routes, absent with OAuth off
        action = _action(method, route)
        for caller, token in tokens.items():
            want = expected(access, caller, action)
            if (method, path) in STREAMS and want == PASS:
                continue
            status, detail = _call(client, token, method, path)
            checked += 1
            if _mismatch(want, status, detail, access, (method, path)):
                mismatches.append(
                    f"{method} {path} as {caller.name} ({access}): got {status} {detail!r}, "
                    f"want {'the gate to let it through' if want == PASS else repr(want)}"
                )
    return mismatches, checked


def test_every_route_answers_every_role_as_the_policy_says(
    api_app: FastAPI, api_database_url: str, client: TestClient
) -> None:
    tokens = {caller: _token_for(api_database_url, caller) for caller in CALLERS}
    mismatches, checked = _sweep(api_app, client, tokens)
    assert mismatches == [], f"{len(mismatches)} of {checked} calls:\n" + "\n".join(mismatches)
    # The sweep is not empty: every /api route of the table was called by someone.
    assert checked > 6 * 100


def test_the_production_operator_keeps_every_capability(
    api_app: FastAPI, api_database_url: str, client: TestClient
) -> None:
    """The operator, an owner of household 1, passes the gate on every route."""
    token = _token_for(api_database_url, PRODUCTION_OPERATOR)
    mismatches, checked = _sweep(api_app, client, {PRODUCTION_OPERATOR: token})
    assert mismatches == [], "\n".join(mismatches)
    assert checked > 100


def test_a_refusal_says_what_why_and_who(api_database_url: str, client: TestClient) -> None:
    """The texts themselves, as docs/api.md §1.9.6 quotes them."""
    member = _token_for(api_database_url, Caller("member", HouseholdRole.MEMBER, False))
    viewer = _token_for(api_database_url, Caller("viewer", HouseholdRole.VIEWER, False))
    owner = _token_for(api_database_url, Caller("owner", HouseholdRole.OWNER, False))
    purge = client.delete(f"/api/documents/{UNKNOWN}/permanent", headers=bearer(member))
    upload = client.post("/api/notes", headers=bearer(viewer), json={})
    users = client.get("/api/admin/users", headers=bearer(owner))
    assert purge.status_code == upload.status_code == users.status_code == 403
    assert purge.json()["detail"] == (
        'Library refused "Permanently delete a soft-deleted document": in this household '
        "that needs the admin role or higher, and yours is member. Ask an owner or admin "
        "of this household to do it, or to give you that role."
    )
    assert upload.json()["detail"] == (
        'Library refused "Author a new note": in this household that needs the member role '
        "or higher, and yours is viewer, which can read the household's documents but not "
        "change them. Ask an owner or admin of this household to do it, or to give you "
        "that role."
    )
    assert users.json()["detail"] == (
        'Library refused "List users": it belongs to whoever runs this Library (the '
        "operator), not to a household, and your account is not the operator's. Ask "
        "whoever runs this Library to do it."
    )


def test_route_policy_covers_every_route(api_app: FastAPI) -> None:
    """Every live route has an entry, and every ``/api`` entry is a live route.

    The isolation harness checks the same both ways on an app with OAuth on,
    where the discovery routes exist too (tests/isolation).
    """
    live = set(live_route_keys(api_app))
    listed = {f"{method} {path}" for method, path in ROUTE_POLICY}
    assert sorted(live - listed) == [], "routes with no entry in ROUTE_POLICY"
    api_listed = {key for key in listed if key.split(" ", 1)[1].startswith("/api/")}
    assert sorted(api_listed - live) == [], "entries for /api routes the app does not have"


def test_the_admin_doc_lists_the_route_policy() -> None:
    """docs/admin.md §1.1.3 is the table, route for route."""
    text = DOCS_ADMIN.read_text(encoding="utf-8")
    block = text.split("<!-- route-policy:start -->", 1)[1].split("<!-- route-policy:end -->")[0]
    documented: dict[str, set[str]] = {}
    for line in block.strip().splitlines():
        match = re.match(r"- \*\*(\w+)\*\* \((\d+)\): (.*)", line)
        assert match, f"unexpected line in the policy list: {line!r}"
        routes = set(re.findall(r"`([A-Z]+ [^`]+)`", match.group(3)))
        assert len(routes) == int(match.group(2)), line[:80]
        documented[match.group(1)] = routes
    table = {
        access.value: {f"{m} {p}" for (m, p), a in ROUTE_POLICY.items() if a is access}
        for access in Access
    }
    rendered = "\n".join(
        f"- **{name}** ({len(keys)}): "
        + ", ".join(f"`{m} {p}`" for (m, p), a in ROUTE_POLICY.items() if a.value == name)
        for name, keys in table.items()
    )
    assert documented == table, f"docs/admin.md §1.1.3 should read:\n{rendered}"


#: The accesses a demo account (``users.is_demo``, a viewer) can hold: every
#: route needing one of these has a demo decision.
DEMO_REACHABLE: frozenset[Access] = frozenset({Access.PUBLIC, Access.SELF, Access.VIEWER})


def test_every_route_a_demo_account_reaches_has_a_demo_decision() -> None:
    """Each ``public``, ``self`` and ``viewer`` route is in exactly one demo list.

    So a new route a viewer can reach is refused to demo accounts or allowed
    to them by a decision, never by default. And neither list names a route
    the table does not have, or one a viewer cannot reach anyway.
    """
    reachable = {key for key, access in ROUTE_POLICY.items() if access in DEMO_REACHABLE}
    undecided = sorted(reachable - DEMO_DENIED - DEMO_ALLOWED)
    both = sorted(DEMO_DENIED & DEMO_ALLOWED)
    assert undecided == [], "routes with no demo decision (DEMO_DENIED or DEMO_ALLOWED)"
    assert both == [], "routes both denied and allowed to demo accounts"
    assert sorted((DEMO_DENIED | DEMO_ALLOWED) - reachable) == [], (
        "demo lists naming a route that is not in ROUTE_POLICY as public, self or viewer"
    )


def test_the_demo_lists_are_read_only() -> None:
    assert isinstance(DEMO_DENIED, frozenset)
    assert isinstance(DEMO_ALLOWED, frozenset)


def test_the_admin_doc_lists_the_demo_refusals() -> None:
    """docs/admin.md §1.1.3 names every route refused to demo accounts, and no other."""
    text = DOCS_ADMIN.read_text(encoding="utf-8")
    block = text.split("<!-- demo-denied:start -->", 1)[1].split("<!-- demo-denied:end -->")[0]
    documented = set(re.findall(r"`([A-Z]+ [^`]+)`", block))
    table = {f"{method} {path}" for method, path in DEMO_DENIED}
    assert documented == table, "docs/admin.md §1.1.3 should list:\n" + "\n".join(
        f"- `{key}`" for key in sorted(table)
    )


def test_household_roles_are_ordered() -> None:
    order = [HouseholdRole.VIEWER, HouseholdRole.MEMBER, HouseholdRole.ADMIN, HouseholdRole.OWNER]
    for low, high in pairwise(order):
        assert high.at_least(low)
        assert not low.at_least(high)
    assert all(role.at_least(role) for role in order)


def test_a_route_the_policy_does_not_list_is_refused() -> None:
    """Closed by default: a route with no entry is refused before it runs."""
    ran: list[bool] = []
    api = APIRouter(prefix="/api", dependencies=[Depends(enforce_route_policy)])

    @api.get("/unlisted-probe")
    async def unlisted() -> dict[str, bool]:
        ran.append(True)
        return {"ran": True}

    app = FastAPI()
    app.include_router(api)

    async def a_user() -> User:
        return User(id=1, username="probe", password_hash="x", is_admin=True)

    async def no_session() -> None:
        return None

    app.dependency_overrides[current_user] = a_user
    app.dependency_overrides[get_session] = no_session
    with TestClient(app) as test_client:
        response = test_client.get("/api/unlisted-probe")
    assert response.status_code == 403
    assert response.json()["detail"] == unlisted_route_refusal("GET", "/api/unlisted-probe")
    assert ran == []


def test_the_operator_flag_is_not_a_household_role() -> None:
    """``is_operator`` reads ``users.is_admin`` and nothing else."""
    assert User(username="o", password_hash="x", is_admin=True).is_operator is True
    assert User(username="u", password_hash="x", is_admin=False).is_operator is False


async def test_require_operator_refuses_a_non_operator() -> None:
    from fastapi import HTTPException
    from starlette.requests import Request

    from library.auth.deps import require_operator

    request = Request({"type": "http", "method": "GET", "path": "/api/x", "headers": []})
    operator = User(id=1, username="o", password_hash="x", is_admin=True)
    assert await require_operator(request, operator) is operator
    with pytest.raises(HTTPException) as refused:
        await require_operator(request, User(id=2, username="u", password_hash="x"))
    assert refused.value.status_code == 403
    assert refused.value.detail == operator_refusal("GET /api/x")
