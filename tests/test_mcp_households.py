"""Every MCP tool call runs in one household, or fails saying why.

A middleware next to ``ToolCallMetrics`` picks the household once per tool
call: a static token bound to a household uses it while the user is still a
member, any other token the user's only household. With none to use, the call
is a tool error whose text says what failed and why, and nothing runs
(docs/mcp.md §1.4, "Household").

Household 2 is inserted directly as the owner. Nothing filters by household
yet, so the tests read every row back from the owner's connection.
"""

import base64
import secrets
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import pytest
from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from procrastinate import PsycopgConnector

from library import mcp_server, tenancy
from library.auth.service import API_TOKEN_PREFIX, sha256_hex
from library.jobs import job_app, procrastinate_conninfo
from library.tenancy import NoHouseholdError
from tests.conftest import AuthUser, _fetch_all
from tests.test_auth import _execute_sql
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


async def test_a_write_tool_runs_with_strict_on(
    connect: Connector,
    api_database_url: str,
    auth_user: AuthUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With ``STRICT``, a row written with no household raises; none is written so."""
    monkeypatch.setattr(tenancy, "STRICT", True)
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
