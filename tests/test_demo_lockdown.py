"""Demo accounts: the routes refused to them, and the shared rows they never make.

A demo account (``users.is_demo``) is a throwaway viewer of the demo
household (``households.is_demo``), made per visit. On top of a viewer's
role, the gate refuses it every route in ``route_policy.DEMO_DENIED`` with
one ``403`` (docs/admin.md §1.1.3, docs/api.md §1.9.6); the MCP server
refuses its bearer. And two things a member brings to a household are not
made for the demo: no mail-in address for the demo household, and no
recipient named after a demo account.

These tests check:

- every denied route answers a demo viewer the demo ``403``, and a viewer who
  is not a demo account what it answered before the demo existed;
- every allowed route still lets a demo viewer through the gate;
- the browser session path is refused the same way as a bearer;
- adding a demo account to a household makes no recipient;
- ``/mcp`` refuses a demo account's bearer on every tool call.

As in ``tests/test_route_policy.py``, a request the gate lets through may
still answer ``404`` (every path id names nothing) or ``422`` (every body is a
JSON string no route accepts), so nothing here changes a row by accident.
"""

import re
import secrets
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from procrastinate import PsycopgConnector
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.auth.route_policy import DEMO_ALLOWED, DEMO_DENIED
from library.auth.service import API_TOKEN_PREFIX, sha256_hex
from library.households.service import add_member
from library.jobs import job_app, procrastinate_conninfo
from library.models import HouseholdRole, User
from tests.conftest import AuthUser, OpenClient, _fetch_all, _insert_user, create_user, fetch_all
from tests.test_auth import _execute_sql
from tests.test_mcp import MCP_URL, _asgi_client, error_text, payload
from tests.test_tenancy_context import bearer, execute, make_token

pytestmark = [
    pytest.mark.integration,
    pytest.mark.no_test_household,
    pytest.mark.usefixtures("created_households"),
]

type Connector = Callable[[str], AbstractAsyncContextManager[ClientSession]]

#: The refusal, word for word: what the visitor reads in the web app's error.
DEMO_REFUSAL: str = "Not available in the demo."
#: Every path parameter is filled with an id no row has.
UNKNOWN: str = "999999999"
#: A JSON body no route accepts: a request the gate lets through stops at
#: validation (``422``) before the route acts.
UNUSABLE_BODY: bytes = b'"not an object"'
#: Routes that answer with an endless stream when let through.
STREAMS: frozenset[tuple[str, str]] = frozenset({("GET", "/api/events")})

#: The denied ``/api`` routes; the MCP mount is tested over MCP below.
DENIED_ROUTES: list[tuple[str, str]] = sorted(key for key in DEMO_DENIED if key[0] != "MOUNT")

#: What each denied route answers a viewer of household 1 who is not a demo
#: account, called as :func:`_call` calls it: the answer it had before the
#: demo existed. Reads answer, writes stop at validation, and the OAuth
#: approval names a request no one made.
VIEWER_BEFORE: dict[tuple[str, str], int] = {
    ("GET", "/api/household/email"): 200,
    ("GET", "/api/settings/email-triage"): 200,
    ("GET", "/api/settings/llm-backends"): 200,
    ("POST", "/api/auth/password"): 422,
    ("POST", "/api/auth/tokens"): 422,
    ("POST", "/api/households"): 422,
    ("POST", "/api/invites/accept"): 422,
    ("POST", "/api/oauth/requests/{request_id}/approve"): 404,
    ("PUT", "/api/settings/notifications"): 422,
}


def _call(client: TestClient, token: str, method: str, path: str) -> tuple[int, object]:
    """Call ``method path`` with ``token``: its status, and its ``detail`` on a ``403``."""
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


def _mark_demo(database_url: str, user: AuthUser) -> None:
    execute(database_url, "UPDATE users SET is_demo = true WHERE id = :u", u=user.id)


@pytest.fixture
def demo_household(api_database_url: str) -> int:
    """The demo household; ``created_households`` deletes it after the test."""
    [(household_id,)] = execute(
        api_database_url,
        "INSERT INTO households (name, is_demo) VALUES (:n, true) RETURNING id",
        n=f"Demo {uuid.uuid4().hex[:8]}",
    )
    return int(household_id)


@pytest.fixture
def client(api_app: FastAPI, app_database_url: str) -> Iterator[TestClient]:
    """The app, with no session: every caller sends a bearer token."""
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))
    with job_app.replace_connector(connector), TestClient(api_app) as test_client:
        yield test_client


@pytest.fixture
def demo_viewer(api_database_url: str, demo_household: int) -> AuthUser:
    """A demo account: a viewer of the demo household."""
    user = create_user(api_database_url, household_id=demo_household, role=HouseholdRole.VIEWER)
    _mark_demo(api_database_url, user)
    return user


@pytest.fixture
def demo_token(api_database_url: str, demo_viewer: AuthUser, demo_household: int) -> str:
    """A bearer for the demo viewer, inserted directly (a demo account cannot make one)."""
    return make_token(api_database_url, demo_viewer, demo_household)


# ------------------------------------------------------------- the gate


def test_every_denied_route_has_a_pinned_viewer_answer() -> None:
    """The pins below cover the whole deny list, so a new entry needs its own."""
    assert set(VIEWER_BEFORE) == set(DENIED_ROUTES)


@pytest.mark.parametrize("key", DENIED_ROUTES, ids=[f"{m} {p}" for m, p in DENIED_ROUTES])
def test_a_demo_viewer_is_refused_every_denied_route(
    key: tuple[str, str], client: TestClient, demo_token: str
) -> None:
    method, path = key
    status, detail = _call(client, demo_token, method, path)
    assert (status, detail) == (403, DEMO_REFUSAL)


@pytest.mark.parametrize("key", DENIED_ROUTES, ids=[f"{m} {p}" for m, p in DENIED_ROUTES])
def test_a_viewer_who_is_not_a_demo_account_answers_as_before(
    key: tuple[str, str], client: TestClient, api_database_url: str
) -> None:
    method, path = key
    viewer = create_user(api_database_url, household_id=1, role=HouseholdRole.VIEWER)
    token = make_token(api_database_url, viewer, 1)
    status, detail = _call(client, token, method, path)
    assert detail != DEMO_REFUSAL
    assert status == VIEWER_BEFORE[key]


def test_a_demo_viewer_passes_the_gate_on_every_allowed_route(
    api_app: FastAPI, client: TestClient, demo_token: str
) -> None:
    """The refusal is the deny list's, not every route's: allowed routes let a demo viewer in."""
    routes = {
        (method, route.path)
        for route in api_app.routes
        if isinstance(route, APIRoute)
        for method in route.methods - {"HEAD", "OPTIONS"}
    }
    refused: list[str] = []
    called: set[tuple[str, str]] = set()
    for method, path in sorted(DEMO_ALLOWED):
        if (method, path) not in routes or (method, path) in STREAMS:
            continue  # the MCP discovery routes (OAuth off here) and the event stream
        status, detail = _call(client, demo_token, method, path)
        called.add((method, path))
        if detail == DEMO_REFUSAL:
            refused.append(f"{method} {path}: {status}")
    assert refused == []
    # Not an empty sweep: every allowed /api route but the stream was called.
    api_allowed = {key for key in DEMO_ALLOWED if key[1].startswith("/api/")} - STREAMS
    assert called >= api_allowed
    assert len(api_allowed) > 70


def test_a_demo_browser_session_is_refused_like_a_bearer(
    client_for: OpenClient, api_database_url: str, demo_viewer: AuthUser
) -> None:
    """The gate reads the user, not the credential: a signed-in demo browser gets the same 403."""
    browser = client_for(demo_viewer)
    read = browser.get("/api/household/email")
    create = browser.post("/api/households", json={"name": "Mine now"})
    documents = browser.get("/api/documents")

    assert (read.status_code, read.json()["detail"]) == (403, DEMO_REFUSAL)
    assert (create.status_code, create.json()["detail"]) == (403, DEMO_REFUSAL)
    assert documents.status_code == 200, documents.text
    owned = fetch_all(
        api_database_url,
        "SELECT count(*) FROM household_memberships WHERE user_id = :u",
        u=demo_viewer.id,
    )
    assert owned == [(1,)]


# ------------------------------------------------------------- members


async def _add(database_url: str, household_id: int, user_id: int) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            user = await session.get(User, user_id)
            assert user is not None
            await add_member(session, household_id, user, HouseholdRole.VIEWER)
            await session.commit()
    finally:
        await engine.dispose()


async def _recipients_of(database_url: str, user_id: int) -> list[tuple[object, ...]]:
    return await _fetch_all(
        database_url, "SELECT household_id FROM recipients WHERE user_id = :u", u=user_id
    )


async def test_adding_a_demo_account_makes_no_recipient(
    api_database_url: str, demo_household: int
) -> None:
    """Throwaway accounts never pile up in the vocabulary every visitor sees (F14).

    The control is an ordinary account added the same way: it gets its recipient.
    """
    marker = uuid.uuid4().hex[:8]
    demo_id = await _insert_user(api_database_url, f"demo-{marker}", "x", household_id=1)
    other_id = await _insert_user(api_database_url, f"other-{marker}", "x", household_id=1)
    await _execute_sql(api_database_url, "UPDATE users SET is_demo = true WHERE id = :u", u=demo_id)

    await _add(api_database_url, demo_household, demo_id)
    await _add(api_database_url, demo_household, other_id)

    assert (demo_household,) not in await _recipients_of(api_database_url, demo_id)
    assert (demo_household,) in await _recipients_of(api_database_url, other_id)
    members = await _fetch_all(
        api_database_url,
        "SELECT user_id FROM household_memberships WHERE household_id = :h ORDER BY user_id",
        h=demo_household,
    )
    assert members == sorted([(demo_id,), (other_id,)])


# ------------------------------------------------------------------ MCP


@pytest.fixture
def connect(api_app: FastAPI, api_database_url: str) -> Connector:
    """Factory: the app's lifespan plus an MCP session as ``token``."""

    @asynccontextmanager
    async def run(token: str) -> AsyncIterator[ClientSession]:
        connector = PsycopgConnector(conninfo=procrastinate_conninfo(api_database_url))
        with job_app.replace_connector(connector):
            async with (
                api_app.router.lifespan_context(api_app),
                _asgi_client(api_app, token) as http_client,
                streamable_http_client(MCP_URL, http_client=http_client) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                yield session

    return run


async def _viewer_token(database_url: str, household_id: int, *, demo: bool) -> str:
    user_id = await _insert_user(
        database_url,
        f"mcp-{uuid.uuid4().hex[:12]}",
        "x",
        household_id=household_id,
        role=HouseholdRole.VIEWER,
    )
    if demo:
        await _execute_sql(database_url, "UPDATE users SET is_demo = true WHERE id = :u", u=user_id)
    raw = API_TOKEN_PREFIX + secrets.token_urlsafe(32)
    await _execute_sql(
        database_url,
        "INSERT INTO api_tokens (user_id, name, token_hash, household_id) "
        "VALUES (:u, 'demo-lockdown', :h, :hh)",
        u=user_id,
        h=sha256_hex(raw),
        hh=household_id,
    )
    return raw


async def test_mcp_refuses_a_demo_account_s_bearer(
    connect: Connector, api_database_url: str, demo_household: int
) -> None:
    """Defence in depth: a demo account cannot make a token, and one it somehow holds
    runs no tool. A viewer of the same household who is not a demo account reads."""
    demo = await _viewer_token(api_database_url, demo_household, demo=True)
    viewer = await _viewer_token(api_database_url, demo_household, demo=False)

    async with connect(demo) as session:
        refused = {
            name: await session.call_tool(name, {})
            for name in ("list_kinds", "library_stats", "get_library_context")
        }
    async with connect(viewer) as session:
        answered = payload(await session.call_tool("list_kinds", {}))

    assert {name: error_text(result) for name, result in refused.items()} == dict.fromkeys(
        refused, DEMO_REFUSAL
    )
    assert isinstance(answered["kinds"], list)
