"""A browser write meant for another household is refused on every household route.

One browser session works in one household. A page that loaded before another
tab switched it names the household it shows in ``X-Library-Expected-Household``
on each write (docs/api.md §1.9.5). Every state-changing ``HOUSEHOLD`` and
``HOUSEHOLD_ADMIN`` route, as the live app's route policy lists them, must
answer such a write with ``409 household_changed`` before any work: the
database reads the same afterwards, row for row, and no job is queued.

A signs in with a browser session, which works in A, and names B. Path ids
name nothing; no body is sent. Either would be refused later anyway, so a
route that does any work before the check shows as a status other than the
``409``, or as a changed row.

Runs in both passes: the check is the app's, and comes before any query.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector

from library.auth.deps import (
    CSRF_COOKIE,
    CSRF_HEADER,
    EXPECTED_HOUSEHOLD_HEADER,
    HOUSEHOLD_CHANGED_CODE,
    HOUSEHOLD_HEADER,
)
from library.jobs import job_app
from tests.isolation.corpus import ACTOR_PASSWORD
from tests.isolation.recipes import UNKNOWN_ID, World
from tests.isolation.route_classes import MCP_MOUNT, TENANT_CLASSES, keys_of_class

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

#: Methods that change state; the check leaves every other alone.
WRITE_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def state_changing_household_routes() -> list[str]:
    """Every state-changing household route, as ``"<METHOD> <path>"``, sorted."""
    return sorted(
        key
        for key in keys_of_class(*TENANT_CLASSES) - {MCP_MOUNT}
        if key.split(" ", 1)[0] in WRITE_METHODS
    )


def _concrete(path: str) -> str:
    """``path`` with each ``{param}`` (or ``{param:path}``) as an id no row has."""
    parts = []
    for part in path.split("/"):
        parts.append(str(UNKNOWN_ID) if part.startswith("{") and part.endswith("}") else part)
    return "/".join(parts)


def _fingerprint(world: World) -> dict[str, str]:
    """Each public table's rows as one hash, read as the owner (who sees every row).

    Every table, sessions included. That holds here because A signed in moments
    ago: sign-in moves a session's ``last_seen_at`` at most once per
    ``TOUCH_INTERVAL`` (``auth/service.py``), before the check, so on a session
    older than that a refused write still leaves that one stamp. The write
    itself changes nothing.
    """
    tables = [
        str(row[0])
        for row in world.owner_rows(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name",
            {},
        )
    ]
    digest: dict[str, str] = {}
    for table in tables:
        # Identifiers from the catalog, not input.
        [(value,)] = world.owner_rows(
            f"SELECT md5(coalesce(string_agg(t::text, chr(10) ORDER BY t::text), '')) "
            f'FROM "{table}" t',
            {},
        )
        digest[table] = str(value)
    return digest


def _queued_jobs() -> int:
    connector = job_app.connector
    assert isinstance(connector, InMemoryConnector)
    return len(connector.jobs)


@pytest.fixture
def browser_a(isolation_world: World) -> Iterator[TestClient]:
    """The isolation app's client, signed in as A with a browser session; signed out after."""
    client = isolation_world.client
    assert client is not None
    client.cookies.clear()
    signed_in = client.post(
        "/api/auth/login",
        json={"username": isolation_world.corpus.actor_a.username, "password": ACTOR_PASSWORD},
    )
    assert signed_in.status_code == 200, signed_in.text
    try:
        yield client
    finally:
        client.cookies.clear()


def test_the_sweep_covers_the_household_writes() -> None:
    """The sweep reads the route policy, so a new household write is in it at once."""
    routes = state_changing_household_routes()
    assert "POST /api/documents" in routes
    assert "POST /api/notes" in routes
    assert "DELETE /api/household" in routes
    assert not [key for key in routes if key.split(" ", 1)[0] not in WRITE_METHODS]


def test_every_household_write_from_a_page_showing_another_household_is_refused(
    isolation_world: World, browser_a: TestClient
) -> None:
    corpus = isolation_world.corpus
    csrf = {CSRF_HEADER: browser_a.cookies[CSRF_COOKIE]}
    stale = {**csrf, EXPECTED_HOUSEHOLD_HEADER: str(corpus.b.household_id)}

    # The control: the session works in A, and a read says so.
    read = browser_a.get("/api/documents", headers=stale)
    assert read.status_code == 200, read.text
    assert read.headers[HOUSEHOLD_HEADER] == str(corpus.a.household_id)

    before, jobs_before = _fingerprint(isolation_world), _queued_jobs()
    wrong: dict[str, str] = {}
    for key in state_changing_household_routes():
        method, path = key.split(" ", 1)
        response = browser_a.request(method, _concrete(path), headers=stale)
        body = (
            response.json()
            if response.headers.get("content-type", "").startswith("application/json")
            else {}
        )
        if response.status_code != 409 or body.get("code") != HOUSEHOLD_CHANGED_CODE:
            wrong[key] = f"{response.status_code} {response.text[:160]}"
        elif response.headers.get(HOUSEHOLD_HEADER) != str(corpus.a.household_id):
            wrong[key] = f"409 without {HOUSEHOLD_HEADER}: A's id"
    after = _fingerprint(isolation_world)

    assert wrong == {}, "not refused before any work:\n" + "\n".join(
        f"  {key}: {reply}" for key, reply in sorted(wrong.items())
    )
    assert [table for table in before if before[table] != after.get(table)] == []
    assert _queued_jobs() == jobs_before
