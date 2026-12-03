"""Ask threads and saved views belong to a user *and* a household.

M is a member of household 1 and of a second household B, and owns threads
and views in both. Working in one household, M must see and reach only that
household's: the others read exactly like ids no row has. Saved-view ordering
is counted per household, so M's views in B do not push a new view in 1 down
the list, and a reorder takes exactly M's views in the household worked in.

Each test runs twice: on ``library_app``, as a deployment does, and on
``library_system``, which bypasses row-level security, so the app's own
filters are what is judged (docs/testing.md §1.5).
"""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector

from library.api import ask as ask_api
from library.ask.engine import AskResult, TitleResult
from library.config import get_settings
from library.jobs import job_app
from tests.conftest import (
    APP_ROLE,
    SYSTEM_ROLE,
    TEST_HOUSEHOLD_ID,
    AuthUser,
    build_test_app,
    create_user,
    fetch_all,
    login,
    role_url,
)
from tests.test_tenancy_context import choose, execute, join

pytestmark = pytest.mark.integration


@dataclass
class Member:
    """M, logged in, and the household ids it belongs to."""

    client: TestClient
    user: AuthUser
    #: Household 1.
    home: int
    #: The second household.
    other: int
    database_url: str

    def work_in(self, household_id: int) -> None:
        choose(self.database_url, self.user, household_id)


@pytest.fixture(params=[APP_ROLE, SYSTEM_ROLE])
def member(
    request: pytest.FixtureRequest,
    api_database_url: str,
    second_household: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Member]:
    """M, a member of household 1 and of B, logged in and working in household 1."""
    role: str = request.param
    url = role_url(api_database_url, role)
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIBRARY_DATABASE_URL", url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", role_url(api_database_url, SYSTEM_ROLE))
    monkeypatch.setenv("LIBRARY_COOKIE_SECURE", "false")
    monkeypatch.setenv("LIBRARY_FRONTEND_DIST", str(tmp_path / "no-frontend"))
    monkeypatch.delenv("LIBRARY_PUBLIC_BASE_URL", raising=False)
    if role == SYSTEM_ROLE:
        monkeypatch.setenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", "true")
    get_settings.cache_clear()
    user = create_user(api_database_url, "two-households")
    join(api_database_url, user, second_household)
    app = build_test_app(url)
    try:
        with job_app.replace_connector(InMemoryConnector()), TestClient(app) as client:
            login(client, user)
            choose(api_database_url, user, TEST_HOUSEHOLD_ID)
            yield Member(client, user, TEST_HOUSEHOLD_ID, second_household, api_database_url)
    finally:
        get_settings.cache_clear()


def _insert(database_url: str, sql: str, **params: object) -> int:
    """Insert one row as the owner, committed, and return its id."""
    rows = execute(database_url, sql + " RETURNING id", **params)
    return int(rows[0][0])


def _thread(member: Member, household_id: int, title: str) -> int:
    thread_id = _insert(
        member.database_url,
        "INSERT INTO ask_threads (household_id, user_id, title) VALUES (:h, :u, :t)",
        h=household_id,
        u=member.user.id,
        t=title,
    )
    _insert(
        member.database_url,
        "INSERT INTO ask_turns (household_id, thread_id, query, answer, model, messages, "
        "input_tokens, output_tokens, cost_usd) "
        "VALUES (:h, :thread, :q, 'answer', 'test-model', CAST(:m AS jsonb), 0, 0, 0)",
        h=household_id,
        thread=thread_id,
        q=f"question in {title}",
        m=f'[{{"role": "user", "content": "history of {title}"}}]',
    )
    return thread_id


def _turns(member: Member, thread_id: int) -> int:
    rows = fetch_all(
        member.database_url, "SELECT count(*) FROM ask_turns WHERE thread_id = :t", t=thread_id
    )
    return int(str(rows[0][0]))


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Answer Ask without a model; each call's arguments, for the history it was handed."""
    calls: list[dict[str, Any]] = []

    async def backend(*args: object, **kwargs: object) -> str:
        return "subscription"

    async def run_ask(session: object, **kwargs: Any) -> AskResult:
        calls.append(kwargs)
        return AskResult(
            answer="Test answer",
            citations=[],
            used_tools=[],
            model="test-model",
            backend="subscription",
            turn_messages=[
                {"role": "user", "content": kwargs["question"]},
                {"role": "assistant", "content": "Test answer"},
            ],
        )

    async def title(*args: object, **kwargs: object) -> TitleResult:
        return TitleResult(title="")

    monkeypatch.setattr(ask_api, "resolve_backend", backend)
    monkeypatch.setattr(ask_api, "run_ask", run_ask)
    monkeypatch.setattr(ask_api, "generate_thread_title", title)
    return calls


# --------------------------------------------------------------------- threads


def test_a_member_lists_and_reads_only_the_threads_of_the_household_worked_in(
    member: Member,
) -> None:
    home = _thread(member, member.home, "home thread")
    other = _thread(member, member.other, "other thread")

    listed = member.client.get("/api/ask/threads")
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [home]
    assert member.client.get(f"/api/ask/threads/{home}").status_code == 200
    assert member.client.get(f"/api/ask/threads/{other}").status_code == 404
    renamed = member.client.patch(f"/api/ask/threads/{other}", json={"title": "Renamed"})
    assert renamed.status_code == 404
    assert member.client.delete(f"/api/ask/threads/{other}").status_code == 404
    title = fetch_all(member.database_url, "SELECT title FROM ask_threads WHERE id = :t", t=other)
    assert title == [("other thread",)]

    member.work_in(member.other)
    listed = member.client.get("/api/ask/threads")
    assert [row["id"] for row in listed.json()] == [other]
    assert member.client.get(f"/api/ask/threads/{home}").status_code == 404


def test_a_thread_is_not_continued_in_another_household(
    member: Member, model: list[dict[str, Any]]
) -> None:
    """Continuing or retrying a thread of another household is a 404 that adds
    no turn and hands the model none of its history."""
    home = _thread(member, member.home, "home thread")
    other = _thread(member, member.other, "other thread")
    other_turn = int(
        str(
            fetch_all(
                member.database_url, "SELECT id FROM ask_turns WHERE thread_id = :t", t=other
            )[0][0]
        )
    )

    refused = member.client.post("/api/ask", json={"question": "Next?", "thread_id": other})
    assert refused.status_code == 404, refused.text
    retried = member.client.post(
        "/api/ask",
        json={"question": "Again?", "thread_id": home, "replace_from_turn_id": other_turn},
    )
    assert retried.status_code == 404, retried.text
    assert model == []
    assert _turns(member, other) == 1

    continued = member.client.post("/api/ask", json={"question": "Next?", "thread_id": home})
    assert continued.status_code == 200, continued.text
    assert "history of home thread" in str(model[-1]["history_messages"])

    # After switching to B, the household-1 thread is out of reach, and its
    # history is never replayed there.
    member.work_in(member.other)
    switched = member.client.post("/api/ask", json={"question": "Next?", "thread_id": home})
    assert switched.status_code == 404, switched.text
    assert len(model) == 1
    assert _turns(member, home) == 2


def test_a_new_thread_lands_in_the_household_worked_in(
    member: Member, model: list[dict[str, Any]]
) -> None:
    member.work_in(member.other)
    created = member.client.post("/api/ask", json={"question": "Where is it?"})
    assert created.status_code == 200, created.text
    thread_id = created.json()["thread_id"]
    rows = fetch_all(
        member.database_url,
        "SELECT t.household_id, u.household_id FROM ask_threads t "
        "JOIN ask_turns u ON u.thread_id = t.id WHERE t.id = :t",
        t=thread_id,
    )
    assert rows == [(member.other, member.other)]


# ----------------------------------------------------------------- saved views


def _view(member: Member, household_id: int, name: str, sort_order: int) -> int:
    return _insert(
        member.database_url,
        "INSERT INTO saved_views (household_id, user_id, name, filter_state, sort_order) "
        "VALUES (:h, :u, :n, '{}', :o)",
        h=household_id,
        u=member.user.id,
        n=name,
        o=sort_order,
    )


def test_a_member_lists_and_edits_only_the_views_of_the_household_worked_in(
    member: Member,
) -> None:
    home = _view(member, member.home, "home view", 0)
    other = _view(member, member.other, "other view", 0)

    listed = member.client.get("/api/saved-views")
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [home]
    assert member.client.patch(f"/api/saved-views/{other}", json={"name": "x"}).status_code == 404
    assert member.client.delete(f"/api/saved-views/{other}").status_code == 404
    assert fetch_all(
        member.database_url, "SELECT name FROM saved_views WHERE id = :v", v=other
    ) == [("other view",)]

    member.work_in(member.other)
    assert [row["id"] for row in member.client.get("/api/saved-views").json()] == [other]


def test_saved_view_ordinals_are_counted_per_household(member: Member) -> None:
    """A new view goes after M's views in the household worked in, whatever
    M has elsewhere; a reorder takes exactly those views and moves no other."""
    first = _view(member, member.home, "first", 0)
    elsewhere = _view(member, member.other, "far down elsewhere", 50)

    created = member.client.post("/api/saved-views", json={"name": "second"})
    assert created.status_code == 201, created.text
    second = created.json()["id"]
    assert created.json()["sort_order"] == 1
    rows = fetch_all(
        member.database_url, "SELECT household_id FROM saved_views WHERE id = :v", v=second
    )
    assert rows == [(member.home,)]

    reordered = member.client.post("/api/saved-views/reorder", json={"ids": [second, first]})
    assert reordered.status_code == 200, reordered.text
    assert [(row["id"], row["sort_order"]) for row in reordered.json()] == [(second, 0), (first, 1)]

    slipped = member.client.post(
        "/api/saved-views/reorder", json={"ids": [first, second, elsewhere]}
    )
    assert slipped.status_code == 400, slipped.text
    assert fetch_all(
        member.database_url, "SELECT sort_order FROM saved_views WHERE id = :v", v=elsewhere
    ) == [(50,)]
