"""Every MCP tool call runs in one household, or fails saying why.

A middleware next to ``ToolCallMetrics`` picks the household once per tool
call: a static token bound to a household uses it while the user is still a
member, any other token the user's only household. With none to use, the call
is a tool error whose text says what failed and why, and nothing runs
(docs/mcp.md §1.4, "Household"). The same middleware reads the caller's role
there: a viewer's call to a tool not marked read-only is refused the same
way (docs/mcp.md §1.4, "Viewers").

Household 2 is inserted directly as the owner. Nothing filters by household
yet, so the tests read every row back from the owner's connection.
"""

import base64
import secrets
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from procrastinate import PsycopgConnector

from library import mcp_server
from library.auth.service import API_TOKEN_PREFIX, sha256_hex
from library.jobs import job_app, procrastinate_conninfo
from library.tenancy import NoHouseholdError
from tests.conftest import AuthUser, _fetch_all
from tests.test_auth import _execute_sql
from tests.test_documents_api import _seed_document
from tests.test_mcp import MCP_URL, _asgi_client, error_text, payload

# Each entry point here must set its own household: the suite's test-side
# household 1 (tests/conftest.py) must not stand in for one it forgot.
pytestmark = [pytest.mark.integration, pytest.mark.no_test_household]

type Connector = Callable[[str], AbstractAsyncContextManager[ClientSession]]

NO_HOUSEHOLD = (
    "Library could not run this tool: your account is not a member of any household, "
    "so there is no library to work in. Ask whoever runs this Library to add you to a "
    "household."
)
#: The two refusals of a static token; OAuth connections have their own
#: (tests/test_mcp_oauth.py), which say to reconnect instead.
SEVERAL_HOUSEHOLDS = (
    "Library could not run this tool: this API token is not tied to a household and your "
    "account belongs to several, so Library cannot tell which one to work in. Create a new "
    "API token in Library while working in the household you want, and connect with it."
)
LEFT_HOUSEHOLD = (
    "Library could not run this tool: this API token was created for a household your "
    "account is no longer a member of. Create a new API token in Library while working in "
    "a household you belong to, and connect with it."
)


@pytest.fixture
def connect(api_app: FastAPI, api_database_url: str) -> Connector:
    """Factory: the app's lifespan (real Procrastinate connector, so deferred
    jobs land in ``procrastinate_jobs``) plus an MCP session as ``token``."""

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


async def _token(database_url: str, user_id: int, household_id: int | None) -> str:
    """A static token for ``user_id``, bound to ``household_id`` when given."""
    raw = API_TOKEN_PREFIX + secrets.token_urlsafe(32)
    await _execute_sql(
        database_url,
        "INSERT INTO api_tokens (user_id, name, token_hash, household_id) "
        "VALUES (:u, 'mcp-household', :h, :hh)",
        u=user_id,
        h=sha256_hex(raw),
        hh=household_id,
    )
    return raw


async def _join(database_url: str, user_id: int, household_id: int) -> None:
    await _execute_sql(
        database_url,
        "INSERT INTO household_memberships (household_id, user_id, role) VALUES (:h, :u, 'owner')",
        h=household_id,
        u=user_id,
    )


async def _leave_every_household(database_url: str, user_id: int) -> None:
    await _execute_sql(
        database_url, "DELETE FROM household_memberships WHERE user_id = :u", u=user_id
    )


async def _households(database_url: str, query: str, **params: object) -> list[object]:
    return [row[0] for row in await _fetch_all(database_url, query, **params)]


async def _document_count(database_url: str) -> int:
    rows = await _fetch_all(database_url, "SELECT count(*) FROM documents")
    return int(rows[0][0])


# ------------------------------------------------------------ writes land


async def test_a_token_bound_to_household_2_writes_in_household_2(
    connect: Connector, api_database_url: str, auth_user: AuthUser, second_household: int
) -> None:
    """A note, an ingested file, a comment and an edit all land in household 2.

    The user belongs to households 1 and 2, so only the token's binding can
    pick 2; the column default would put every row in 1.
    """
    await _join(api_database_url, auth_user.id, second_household)
    token = await _token(api_database_url, auth_user.id, second_household)
    marker = uuid.uuid4().hex[:8]
    async with connect(token) as session:
        note = payload(
            await session.call_tool(
                "create_note",
                {"title": f"Call {marker}", "body_markdown": "We agreed on a date."},
            )
        )
        ingested = payload(
            await session.call_tool(
                "ingest_document",
                {
                    "filename": f"{marker}.txt",
                    "content_base64": base64.b64encode(f"text {marker}".encode()).decode(),
                },
            )
        )
        comment = payload(
            await session.call_tool(
                "add_comment", {"document_id": note["id"], "body": "Paid in cash."}
            )
        )
        edit = {
            "document_id": note["id"],
            "sender": f"Insurer {marker}",
            "tags": [f"policy-{marker}"],
        }
        preview = payload(await session.call_tool("update_document_metadata", edit))
        payload(
            await session.call_tool(
                "update_document_metadata",
                {**edit, "apply": True, "preview_token": preview["preview_token"]},
            )
        )

    h = second_household
    for document_id in (note["id"], ingested["id"]):
        assert await _households(
            api_database_url, "SELECT household_id FROM documents WHERE id = :id", id=document_id
        ) == [h]
        assert await _households(
            api_database_url,
            "SELECT DISTINCT household_id FROM ingestion_events WHERE document_id = :id",
            id=document_id,
        ) == [h]
    assert await _households(
        api_database_url,
        "SELECT household_id FROM document_comments WHERE id = :id",
        id=comment["id"],
    ) == [h]
    assert await _households(
        api_database_url,
        "SELECT household_id FROM senders WHERE name = :n",
        n=f"Insurer {marker}",
    ) == [h]
    assert await _households(
        api_database_url,
        "SELECT household_id FROM document_tags WHERE document_id = :id",
        id=note["id"],
    ) == [h]
    jobs = await _fetch_all(
        api_database_url, "SELECT DISTINCT args->>'household_id' FROM procrastinate_jobs"
    )
    assert jobs == [(str(h),)]


async def test_documents_over_time_counts_only_the_tokens_household(
    connect: Connector, api_database_url: str, auth_user: AuthUser, second_household: int
) -> None:
    """Household 1 added one document in January and household 2 two in the same
    month; each token's series holds only its own household's."""
    await _join(api_database_url, auth_user.id, second_household)
    january = datetime(2026, 1, 15, 12, tzinfo=UTC)
    await _seed_document(api_database_url, "own-1", created_at=january)
    for marker in ("other-1", "other-2"):
        await _seed_document(
            api_database_url, marker, household_id=second_household, created_at=january
        )
    arguments = {"date_from": "2026-01-01", "date_to": "2026-01-31"}
    counts: dict[int, int] = {}
    for household_id in (1, second_household):
        token = await _token(api_database_url, auth_user.id, household_id)
        async with connect(token) as session:
            result = payload(await session.call_tool("documents_over_time", arguments))
        assert result["coverage"]["matched"] == result["rows"][0]["count"]
        counts[household_id] = result["rows"][0]["count"]
    assert counts == {1: 1, second_household: 2}


async def test_a_write_tool_writes_only_rows_with_a_household(
    connect: Connector,
    api_database_url: str,
    auth_user: AuthUser,
) -> None:
    """A row written with no household would be refused (migration 0082): none is."""
    token = await _token(api_database_url, auth_user.id, None)
    async with connect(token) as session:
        note = payload(
            await session.call_tool(
                "create_note", {"title": "Strict note", "body_markdown": "Written in a household."}
            )
        )
    assert await _households(
        api_database_url, "SELECT household_id FROM documents WHERE id = :id", id=note["id"]
    ) == [1]


# -------------------------------------------------- no household to use


@pytest.mark.parametrize("tool", ["create_note", "list_kinds"])
async def test_a_user_in_no_household_gets_a_tool_error_saying_why(
    connect: Connector, api_database_url: str, auth_user: AuthUser, tool: str
) -> None:
    token = await _token(api_database_url, auth_user.id, None)
    await _leave_every_household(api_database_url, auth_user.id)
    arguments = (
        {"title": "Lost", "body_markdown": "Nowhere to go."} if tool == "create_note" else {}
    )

    async with connect(token) as session:
        result = await session.call_tool(tool, arguments)

    assert error_text(result) == NO_HOUSEHOLD
    assert await _document_count(api_database_url) == 0


async def test_several_households_and_an_unbound_token_is_a_tool_error(
    connect: Connector, api_database_url: str, auth_user: AuthUser, second_household: int
) -> None:
    await _join(api_database_url, auth_user.id, second_household)
    token = await _token(api_database_url, auth_user.id, None)

    async with connect(token) as session:
        result = await session.call_tool(
            "create_note", {"title": "Which one", "body_markdown": "Two households."}
        )

    assert error_text(result) == SEVERAL_HOUSEHOLDS
    assert await _document_count(api_database_url) == 0


async def test_a_token_bound_to_a_household_the_user_left_is_a_tool_error(
    connect: Connector, api_database_url: str, auth_user: AuthUser, second_household: int
) -> None:
    """The binding is never swapped for the user's remaining household."""
    token = await _token(api_database_url, auth_user.id, second_household)

    async with connect(token) as session:
        result = await session.call_tool(
            "create_note", {"title": "Moved", "body_markdown": "Not a member any more."}
        )

    assert error_text(result) == LEFT_HOUSEHOLD
    assert await _document_count(api_database_url) == 0


async def test_an_mcp_call_in_a_household_being_erased_is_refused(
    connect: Connector, api_database_url: str, auth_user: AuthUser, second_household: int
) -> None:
    """From the mark on, a token bound to the household reads as one for a household left."""
    await _join(api_database_url, auth_user.id, second_household)
    token = await _token(api_database_url, auth_user.id, second_household)
    await _execute_sql(
        api_database_url,
        "UPDATE households SET erasing_at = now() WHERE id = :h",
        h=second_household,
    )

    async with connect(token) as session:
        result = await session.call_tool(
            "create_note", {"title": "Late", "body_markdown": "Filed while erasing."}
        )

    assert error_text(result) == LEFT_HOUSEHOLD
    documents = await _households(
        api_database_url,
        "SELECT count(*) FROM documents WHERE household_id = :h",
        h=second_household,
    )
    assert documents == [0]


def test_a_tool_session_outside_a_tool_call_has_no_household_to_fall_back_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_session()`` never opens a session with no household: it raises
    first, before building the process-wide engine, which would otherwise be
    left cached on whatever settings were current."""

    def no_engine() -> None:
        raise AssertionError("_session() reached the engine with no household")

    monkeypatch.setattr(mcp_server, "get_sessionmaker", no_engine)
    with pytest.raises(NoHouseholdError):
        mcp_server._session()


# ------------------------------------------------------------------ viewers


def _viewer_refusal(tool: str) -> str:
    return (
        f"Library could not run {tool}: it changes the household's documents, and your role "
        "in this household is viewer, which can only read. Ask an owner or admin of this "
        "household to make you a member."
    )


async def _set_role(database_url: str, user_id: int, household_id: int, role: str) -> None:
    await _execute_sql(
        database_url,
        "UPDATE household_memberships SET role = :r WHERE user_id = :u AND household_id = :h",
        r=role,
        u=user_id,
        h=household_id,
    )


async def test_a_viewer_reads_and_is_refused_every_write_tool(
    connect: Connector, api_database_url: str, auth_user: AuthUser
) -> None:
    """Every tool not marked read-only refuses a viewer before it runs; the reads answer.

    The four write tools are called with arguments they accept from a
    member, so the refusal is the role's and nothing else's. Nothing is
    written: no document or comment appears, and the edit's preview is
    refused too.
    """
    token = await _token(api_database_url, auth_user.id, 1)
    async with connect(token) as session:
        document_id = payload(
            await session.call_tool(
                "create_note", {"title": "Lease", "body_markdown": "Signed in May."}
            )
        )["id"]
    await _set_role(api_database_url, auth_user.id, 1, "viewer")
    before = await _document_count(api_database_url)
    calls: dict[str, dict[str, object]] = {
        "create_note": {"title": "Viewer note", "body_markdown": "Should not exist."},
        "ingest_document": {
            "filename": "viewer.txt",
            "content_base64": base64.b64encode(b"viewer text").decode(),
        },
        "add_comment": {"document_id": document_id, "body": "Should not exist."},
        "update_document_metadata": {"document_id": document_id, "sender": "Viewer Sender"},
    }

    async with connect(token) as session:
        document = payload(await session.call_tool("get_document", {"document_id": document_id}))
        refused = {name: await session.call_tool(name, args) for name, args in calls.items()}
        listed = {tool.name for tool in (await session.list_tools()).tools}

    assert document["id"] == document_id
    assert {name: error_text(result) for name, result in refused.items()} == {
        name: _viewer_refusal(name) for name in calls
    }
    assert await _document_count(api_database_url) == before
    assert await _fetch_all(api_database_url, "SELECT count(*) FROM document_comments") == [(0,)]
    # Refused, not hidden: the tools stay listed, so the model hears why.
    assert set(calls) <= listed


async def test_a_viewer_made_a_member_writes_at_the_next_call(
    connect: Connector, api_database_url: str, auth_user: AuthUser
) -> None:
    """The role is read on every call, not when the connection opened."""
    await _set_role(api_database_url, auth_user.id, 1, "viewer")
    token = await _token(api_database_url, auth_user.id, 1)
    note = {"title": "Call notes", "body_markdown": "Agreed a date."}
    async with connect(token) as session:
        refused = await session.call_tool("create_note", note)
        await _set_role(api_database_url, auth_user.id, 1, "member")
        written = payload(await session.call_tool("create_note", note))

    assert error_text(refused) == _viewer_refusal("create_note")
    assert await _households(
        api_database_url, "SELECT household_id FROM documents WHERE id = :id", id=written["id"]
    ) == [1]


async def test_the_tools_a_viewer_is_refused_are_the_ones_not_marked_read_only() -> None:
    """The refusal reads the tools' own marks; today those are the four write tools."""
    tools = await mcp_server.mcp.list_tools()
    unmarked = {
        tool.name
        for tool in tools
        if not (tool.annotations is not None and tool.annotations.readOnlyHint)
    }
    assert unmarked == {"update_document_metadata", "add_comment", "create_note", "ingest_document"}
