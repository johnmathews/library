"""Per-account limits on the routes and MCP tools that cost work (W29).

Each action counts per signed-in user, and the household actions per household
too; over either the route answers ``429`` with ``Retry-After`` before it does
anything (``library.auth.usage_limits``, docs/api.md §1.2.1).
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from procrastinate import PsycopgConnector

from library.auth.ratelimit import limiter
from library.auth.usage_limits import UsageAction, usage_wait
from library.config import get_settings
from library.jobs import job_app, procrastinate_conninfo
from tests.conftest import AuthUser, OpenClient, create_user
from tests.test_mcp import MCP_URL, _asgi_client, _insert_token, error_text

#: One small limit at a time; every other bucket stays far out of reach.
_GENEROUS: dict[str, str] = {
    "LIBRARY_INGEST_PER_USER_PER_HOUR": "1000",
    "LIBRARY_INGEST_PER_HOUSEHOLD_PER_HOUR": "1000",
    "LIBRARY_AI_REQUESTS_PER_USER_PER_HOUR": "1000",
    "LIBRARY_AI_REQUESTS_PER_HOUSEHOLD_PER_HOUR": "1000",
    "LIBRARY_HOUSEHOLDS_CREATED_PER_USER_PER_DAY": "1000",
    "LIBRARY_INVITE_REDEMPTIONS_PER_USER_PER_HOUR": "1000",
}


@pytest.fixture
def limits(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Generous limits; a test lowers the one it is about with ``_limit``."""
    for name, value in _GENEROUS.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _limit(monkeypatch: pytest.MonkeyPatch, **values: int) -> None:
    for name, value in values.items():
        monkeypatch.setenv(f"LIBRARY_{name.upper()}", str(value))
    get_settings.cache_clear()


def _refused(response: object) -> bool:
    status = getattr(response, "status_code")  # noqa: B009
    if status != 429:
        return False
    headers = getattr(response, "headers")  # noqa: B009
    assert int(headers["Retry-After"]) > 0
    return True


def _ask(client: TestClient) -> object:
    return client.post("/api/ask", json={"question": "What is due this month?"})


# ------------------------------------------------------------------ the counter


def test_a_refused_request_is_not_counted(limits: None, monkeypatch: pytest.MonkeyPatch) -> None:
    _limit(monkeypatch, ai_requests_per_user_per_hour=2)
    assert usage_wait(UsageAction.AI, user_id=7, household_id=1) == 0
    assert usage_wait(UsageAction.AI, user_id=7, household_id=1) == 0
    assert usage_wait(UsageAction.AI, user_id=7, household_id=1) > 0
    assert limiter.keys("usage-ai-user") == ["7"]
    assert len(limiter._hits["usage-ai-user"]["7"]) == 2
    # Refused: nothing is added to the household's count either.
    assert len(limiter._hits["usage-ai-household"]["1"]) == 2


def test_a_limit_of_zero_turns_its_bucket_off(
    limits: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _limit(monkeypatch, ingest_per_user_per_hour=0, ingest_per_household_per_hour=0)
    for _ in range(50):
        assert usage_wait(UsageAction.INGEST, user_id=7, household_id=1) == 0
    assert limiter.keys("usage-ingest-user") == []


def test_the_window_frees_a_slot(limits: None, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    limiter.set_clock(lambda: now[0])
    _limit(monkeypatch, households_created_per_user_per_day=1)
    assert usage_wait(UsageAction.HOUSEHOLD_CREATE, user_id=7, household_id=None) == 0
    assert usage_wait(UsageAction.HOUSEHOLD_CREATE, user_id=7, household_id=None) == 86_400
    now[0] += 86_400
    assert usage_wait(UsageAction.HOUSEHOLD_CREATE, user_id=7, household_id=None) == 0


# ------------------------------------------------------------------ the routes


def test_ask_is_limited_per_user(
    limits: None,
    monkeypatch: pytest.MonkeyPatch,
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    """One member over the limit; another member of the same household is not."""
    _limit(monkeypatch, ai_requests_per_user_per_hour=2)
    first = client_for(create_user(api_database_url))
    second = client_for(create_user(api_database_url))

    assert not _refused(_ask(first))
    assert not _refused(_ask(first))
    refused = _ask(first)
    assert _refused(refused)
    assert refused.json()["detail"] == "Too many questions in the last hour. Try again later."  # type: ignore[attr-defined]
    assert not _refused(_ask(second))


def test_the_household_count_covers_every_member(
    limits: None,
    monkeypatch: pytest.MonkeyPatch,
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    _limit(monkeypatch, ai_requests_per_household_per_hour=2)
    first = client_for(create_user(api_database_url))
    second = client_for(create_user(api_database_url))

    assert not _refused(_ask(first))
    assert not _refused(_ask(second))
    assert _refused(_ask(second))
    assert _refused(_ask(first))


def test_the_chart_draft_counts_with_ask(
    limits: None,
    monkeypatch: pytest.MonkeyPatch,
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    _limit(monkeypatch, ai_requests_per_user_per_hour=1)
    client = client_for(create_user(api_database_url))

    assert not _refused(_ask(client))
    draft = client.post(
        "/api/spending/draft", json={"question": "Groceries per month", "display_currency": "EUR"}
    )
    assert _refused(draft)


def test_uploads_and_notes_share_one_count(
    limits: None,
    monkeypatch: pytest.MonkeyPatch,
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    _limit(monkeypatch, ingest_per_user_per_hour=2)
    client = client_for(create_user(api_database_url))

    note = client.post("/api/notes", json={"title": "Call", "body_markdown": "Agreed a date."})
    assert note.status_code == 201, note.text
    upload = client.post(
        "/api/documents", files={"file": ("a.txt", b"usage limit upload", "text/plain")}
    )
    assert upload.status_code == 201, upload.text
    refused = client.post(
        "/api/documents", files={"file": ("b.txt", b"another upload", "text/plain")}
    )
    assert _refused(refused)
    assert _refused(client.post("/api/notes", json={"title": "Again", "body_markdown": "More."}))


def test_households_made_are_limited_per_day(
    limits: None,
    monkeypatch: pytest.MonkeyPatch,
    client_for: OpenClient,
    api_database_url: str,
    created_households: None,
) -> None:
    _limit(monkeypatch, households_created_per_user_per_day=1)
    client = client_for(create_user(api_database_url))

    made = client.post("/api/households", json={"name": "Holiday house"})
    assert made.status_code == 201, made.text
    refused = client.post("/api/households", json={"name": "Second home"})
    assert _refused(refused)
    assert refused.json()["detail"] == "Too many households made today. Try again tomorrow."


def test_invite_preview_and_accept_share_one_count(
    limits: None,
    monkeypatch: pytest.MonkeyPatch,
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    _limit(monkeypatch, invite_redemptions_per_user_per_hour=2)
    client = client_for(create_user(api_database_url))
    body = {"token": "not-a-real-invite-token"}

    assert client.post("/api/invites/preview", json=body).status_code == 404
    assert client.post("/api/invites/accept", json=body).status_code == 404
    assert _refused(client.post("/api/invites/preview", json=body))
    assert _refused(client.post("/api/invites/accept", json=body))


# ------------------------------------------------------------------ MCP


@pytest.fixture
def mcp_session(
    api_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> AbstractAsyncContextManager[ClientSession]:
    """The app's lifespan and an MCP session as ``auth_user``."""

    @asynccontextmanager
    async def run() -> AsyncIterator[ClientSession]:
        raw, _ = await _insert_token(api_database_url, auth_user.id, "usage-limits")
        connector = PsycopgConnector(conninfo=procrastinate_conninfo(api_database_url))
        with job_app.replace_connector(connector):
            async with (
                api_app.router.lifespan_context(api_app),
                _asgi_client(api_app, raw) as http_client,
                streamable_http_client(MCP_URL, http_client=http_client) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                yield session

    return run()


async def test_mcp_writes_count_with_the_web_uploads(
    limits: None,
    monkeypatch: pytest.MonkeyPatch,
    mcp_session: AbstractAsyncContextManager[ClientSession],
) -> None:
    """``create_note`` and ``ingest_document`` count in the web's per-user bucket."""
    _limit(monkeypatch, ingest_per_user_per_hour=1)
    async with mcp_session as session:
        first = await session.call_tool(
            "create_note", {"title": "Call", "body_markdown": "Agreed a date."}
        )
        assert not first.isError, error_text(first)
        second = await session.call_tool(
            "ingest_document", {"filename": "a.txt", "content_base64": "aGVsbG8="}
        )
    assert second.isError
    assert "Too many uploads and notes in the last hour" in error_text(second)
    assert "Retry after" in error_text(second)
