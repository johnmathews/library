"""A write from a page showing another household is refused (docs/api.md §1.9.5).

One browser session has one household. When one tab switches it, another tab
still shows the old one; that tab's next write carries the household it shows
in ``X-Library-Expected-Household`` and gets ``409 household_changed`` before
any work, instead of landing in the household the session switched to.

The acceptance criteria this proves (plan W41): a create or an upload with a
mismatched header is refused and writes nothing; a matching header and no
header behave as before; a bearer token ignores the header. The sweep over
every state-changing household route is the isolation harness's
(``tests/isolation/test_expected_household.py``).
"""

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from library.auth.deps import (
    EXPECTED_HOUSEHOLD_HEADER,
    HOUSEHOLD_CHANGED_CODE,
    HOUSEHOLD_HEADER,
)
from library.config import get_settings
from library.models import HouseholdRole
from tests.conftest import AuthUser, OpenClient, create_user, fetch_all
from tests.test_tenancy_context import bearer, execute, make_token

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("created_households")]


def _household_with(database_url: str, roles: dict[AuthUser, HouseholdRole]) -> int:
    """A bare household with these memberships, made as the owner."""
    [(household_id,)] = execute(
        database_url,
        "INSERT INTO households (name) VALUES (:n) RETURNING id",
        n=f"Expected {uuid.uuid4().hex[:8]}",
    )
    for user, role in roles.items():
        execute(
            database_url,
            "INSERT INTO household_memberships (household_id, user_id, role) VALUES (:h, :u, :r)",
            h=household_id,
            u=user.id,
            r=role.value,
        )
    return int(household_id)


def _switch(client: TestClient, household_id: int) -> None:
    switched = client.post("/api/auth/active-household", json={"household_id": household_id})
    assert switched.status_code == 200, switched.text


def _switched(client_for: OpenClient, database_url: str) -> tuple[TestClient, int]:
    """A user in household 1 and one of their own, whose session has switched to their own.

    The page that loaded before the switch still shows household 1.
    """
    user = create_user(database_url)
    mine = _household_with(database_url, {user: HouseholdRole.OWNER})
    client = client_for(user)
    _switch(client, mine)
    return client, mine


def _notes_titled(database_url: str, title: str) -> list[tuple[object, ...]]:
    return fetch_all(database_url, "SELECT household_id FROM documents WHERE title = :t", t=title)


def _jobs(database_url: str) -> int:
    return int(fetch_all(database_url, "SELECT count(*) FROM procrastinate_jobs")[0][0])


def _assert_household_changed(response: object, household_id: int) -> None:
    assert getattr(response, "status_code", None) == 409, getattr(response, "text", response)
    body = response.json()  # type: ignore[attr-defined]
    assert body["code"] == HOUSEHOLD_CHANGED_CODE
    assert "Reload" in body["detail"]
    # The household the session works in now, as on every household response.
    assert response.headers[HOUSEHOLD_HEADER] == str(household_id)  # type: ignore[attr-defined]


# ------------------------------------------------------------------ refused


def test_a_note_from_a_page_showing_another_household_is_refused_and_written_nowhere(
    client_for: OpenClient, api_database_url: str
) -> None:
    client, mine = _switched(client_for, api_database_url)
    title = f"stale tab {uuid.uuid4().hex[:8]}"
    jobs_before = _jobs(api_database_url)

    response = client.post(
        "/api/notes",
        json={"title": title, "body_markdown": "written in the old tab"},
        headers={EXPECTED_HOUSEHOLD_HEADER: "1"},
    )

    _assert_household_changed(response, mine)
    assert _notes_titled(api_database_url, title) == []
    assert _jobs(api_database_url) == jobs_before


def test_an_upload_from_a_page_showing_another_household_is_refused_and_stores_nothing(
    client_for: OpenClient, api_database_url: str
) -> None:
    client, mine = _switched(client_for, api_database_url)
    tag = uuid.uuid4().hex
    jobs_before = _jobs(api_database_url)
    root = Path(get_settings().data_dir) / "households" / str(mine)

    response = client.post(
        "/api/documents",
        files={"file": (f"{tag}.md", f"# Stale {tag}\n\nbody".encode(), "text/markdown")},
        headers={EXPECTED_HOUSEHOLD_HEADER: "1"},
    )

    _assert_household_changed(response, mine)
    assert (
        fetch_all(
            api_database_url, "SELECT id FROM documents WHERE original_filename = :f", f=f"{tag}.md"
        )
        == []
    )
    assert _jobs(api_database_url) == jobs_before
    assert not root.exists() or not any(path.is_file() for path in root.rglob("*"))


def test_a_header_that_is_not_the_household_id_counts_as_another_household(
    client_for: OpenClient, api_database_url: str
) -> None:
    client, mine = _switched(client_for, api_database_url)
    for value in ("", "abc", f"0{mine}", f"{mine},1"):
        response = client.post(
            "/api/notes",
            json={"title": "never", "body_markdown": "x"},
            headers={EXPECTED_HOUSEHOLD_HEADER: value},
        )
        _assert_household_changed(response, mine)


def test_the_stale_page_is_told_before_its_role_is_checked(
    client_for: OpenClient, api_database_url: str
) -> None:
    """A member whose page shows another household gets the reload, not a 403 for a role
    they may well have in the household the page shows."""
    user = create_user(api_database_url)
    other = _household_with(api_database_url, {user: HouseholdRole.MEMBER})
    client = client_for(user)
    _switch(client, other)

    response = client.patch(
        "/api/household", json={"name": "Renamed"}, headers={EXPECTED_HOUSEHOLD_HEADER: "1"}
    )
    _assert_household_changed(response, other)


def test_a_delete_and_a_patch_are_refused_too(
    client_for: OpenClient, api_database_url: str
) -> None:
    client, mine = _switched(client_for, api_database_url)
    created = client.post("/api/notes", json={"title": "mine", "body_markdown": "x"})
    assert created.status_code == 201, created.text
    note_id = created.json()["id"]

    patched = client.patch(
        f"/api/notes/{note_id}", json={"title": "changed"}, headers={EXPECTED_HOUSEHOLD_HEADER: "1"}
    )
    _assert_household_changed(patched, mine)
    deleted = client.delete(f"/api/documents/{note_id}", headers={EXPECTED_HOUSEHOLD_HEADER: "1"})
    _assert_household_changed(deleted, mine)
    assert fetch_all(
        api_database_url, "SELECT title, deleted_at FROM documents WHERE id = :i", i=note_id
    ) == [("mine", None)]


# ------------------------------------------------------------ as before


def test_a_matching_header_and_no_header_write_as_before(
    client_for: OpenClient, api_database_url: str
) -> None:
    client, mine = _switched(client_for, api_database_url)
    with_header = f"matching {uuid.uuid4().hex[:8]}"
    without = f"no header {uuid.uuid4().hex[:8]}"

    matched = client.post(
        "/api/notes",
        json={"title": with_header, "body_markdown": "x"},
        headers={EXPECTED_HOUSEHOLD_HEADER: f" {mine} "},
    )
    plain = client.post("/api/notes", json={"title": without, "body_markdown": "x"})

    assert matched.status_code == 201, matched.text
    assert plain.status_code == 201, plain.text
    assert _notes_titled(api_database_url, with_header) == [(mine,)]
    assert _notes_titled(api_database_url, without) == [(mine,)]


def test_a_read_with_a_stale_header_is_answered(
    client_for: OpenClient, api_database_url: str
) -> None:
    """Reads change nothing, so a stale page may still read; its response header tells it."""
    client, mine = _switched(client_for, api_database_url)
    response = client.get("/api/documents", headers={EXPECTED_HOUSEHOLD_HEADER: "1"})
    assert response.status_code == 200
    assert response.headers[HOUSEHOLD_HEADER] == str(mine)


def test_switching_household_is_not_refused(client_for: OpenClient, api_database_url: str) -> None:
    """Switching is how a stale page catches up, so it is never refused for being stale."""
    client, mine = _switched(client_for, api_database_url)
    back = client.post(
        "/api/auth/active-household",
        json={"household_id": 1},
        headers={EXPECTED_HOUSEHOLD_HEADER: str(mine)},
    )
    assert back.status_code == 200, back.text


def test_a_bearer_token_ignores_the_header(client_for: OpenClient, api_database_url: str) -> None:
    user = create_user(api_database_url)
    mine = _household_with(api_database_url, {user: HouseholdRole.OWNER})
    token = make_token(api_database_url, user, mine)
    title = f"token {uuid.uuid4().hex[:8]}"

    response = client_for(None).post(
        "/api/notes",
        json={"title": title, "body_markdown": "x"},
        headers={**bearer(token), EXPECTED_HOUSEHOLD_HEADER: "1"},
    )

    assert response.status_code == 201, response.text
    assert _notes_titled(api_database_url, title) == [(mine,)]


def test_a_token_minted_from_a_page_showing_another_household_is_refused(
    client_for: OpenClient, api_database_url: str
) -> None:
    """``POST /api/auth/tokens`` binds the token to the household the session works
    in, so a stale page must not mint one for the household it no longer shows."""
    client, _ = _switched(client_for, api_database_url)
    name = f"stale {uuid.uuid4().hex[:8]}"

    response = client.post(
        "/api/auth/tokens", json={"name": name}, headers={EXPECTED_HOUSEHOLD_HEADER: "1"}
    )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "household_changed"
    assert fetch_all(
        api_database_url, "SELECT count(*) FROM api_tokens WHERE name = :n", n=name
    ) == [(0,)]


def test_an_operator_route_is_refused_too_when_the_operator_works_in_a_household(
    client_for: OpenClient, api_database_url: str
) -> None:
    """One rule for every write that works in a household, the operator's included."""
    operator = create_user(api_database_url, is_admin=True)
    mine = _household_with(api_database_url, {operator: HouseholdRole.OWNER})
    target = create_user(api_database_url)
    client = client_for(operator)
    _switch(client, mine)

    response = client.patch(
        f"/api/admin/users/{target.id}",
        json={"is_active": False},
        headers={EXPECTED_HOUSEHOLD_HEADER: "1"},
    )
    _assert_household_changed(response, mine)
    assert fetch_all(
        api_database_url, "SELECT is_active FROM users WHERE id = :i", i=target.id
    ) == [(True,)]


def test_an_operator_in_no_household_is_not_refused(
    client_for: OpenClient, api_database_url: str
) -> None:
    """With no household to work in, no page can be showing the wrong one."""
    operator = create_user(api_database_url, is_admin=True)
    execute(api_database_url, "DELETE FROM household_memberships WHERE user_id = :u", u=operator.id)
    target = create_user(api_database_url)
    response = client_for(operator).patch(
        f"/api/admin/users/{target.id}",
        json={"is_active": False},
        headers={EXPECTED_HOUSEHOLD_HEADER: "1"},
    )
    assert response.status_code == 200, response.text
    assert fetch_all(
        api_database_url, "SELECT is_active FROM users WHERE id = :i", i=target.id
    ) == [(False,)]
