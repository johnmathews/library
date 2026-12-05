"""A search with more terms than full-text search takes is refused with a clear message.

``documents_matching`` (migration 0054) refuses a query of more than 4,000
nodes (lexemes and operators) with ``statement_too_complex``, SQLSTATE 54001,
before it reads a row (docs/architecture.md §1.5.3). Each surface that
reaches it says what failed, why, and what to do instead of a 500 or an
opaque tool error, and the work after it still runs: the next request, the
next tool call, the rest of an Ask turn.
"""

import importlib.util
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.types import CallToolResult, TextContent
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from library.ask import engine as engine_mod
from library.ask.engine import _run_semantic_search
from library.config import get_settings
from library.models import EMBEDDING_DIM
from tests.test_mcp import payload
from tests.test_mcp_semantic import Connector, connect, embeds_to_e0, token

pytestmark = pytest.mark.integration

__all__ = ["connect", "embeds_to_e0", "token"]

#: What every surface says, word for word.
MESSAGE: str = (
    "This search has too many terms to run: the limit is 4,000 terms and operators, "
    "about 2,000 words. Use fewer words or a shorter phrase."
)


def _cap() -> int:
    path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "0054_household_full_text_search.py"
    )
    spec = importlib.util.spec_from_file_location("m0054", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return int(module.MAX_QUERY_NODES)


#: One more node than the cap: N words parse to N lexemes and N - 1 ANDs.
TOO_MANY: str = " ".join(f"w{k}" for k in range(_cap() // 2 + 1))


def test_the_message_names_the_cap_the_database_enforces() -> None:
    from library.search import MAX_QUERY_NODES, SEARCH_TOO_COMPLEX_MESSAGE

    assert _cap() == MAX_QUERY_NODES
    assert SEARCH_TOO_COMPLEX_MESSAGE == MESSAGE


# --------------------------------------------------------------------- REST


def test_rest_search_past_the_cap_is_a_422_and_the_next_search_runs(
    api_client: TestClient,
) -> None:
    refused = api_client.get("/api/documents", params={"q": TOO_MANY})
    assert refused.status_code == 422, refused.text
    assert refused.json() == {"detail": MESSAGE}

    following = api_client.get("/api/documents", params={"q": "invoice"})
    assert following.status_code == 200, following.text


# ---------------------------------------------------------------------- MCP


async def test_mcp_searches_past_the_cap_are_tool_errors_and_the_session_goes_on(
    connect: Connector, token: str, embeds_to_e0: list[str]
) -> None:
    async with connect(token) as session:
        keyword = await session.call_tool("search_documents", {"query": TOO_MANY})
        semantic = await session.call_tool("semantic_search", {"query": TOO_MANY})
        following = await session.call_tool("search_documents", {"query": "invoice"})
    # This failed once in a full run and never alone (#270), and error_text's
    # own message ("expected a tool error") hid what came back instead. So a
    # failure prints all three results, whichever assertion trips.
    report = "\n".join(
        _describe(name, result)
        for name, result in (("keyword", keyword), ("semantic", semantic), ("following", following))
    )
    assert (keyword.isError, _first_text(keyword)) == (True, MESSAGE), report
    assert (semantic.isError, _first_text(semantic)) == (True, MESSAGE), report
    assert not following.isError, report
    assert payload(following)["results"] == [], report


def _first_text(result: CallToolResult) -> str | None:
    """The first text block of a tool result, or ``None`` if it has none."""
    texts = [block.text for block in result.content if isinstance(block, TextContent)]
    return texts[0] if texts else None


def _describe(name: str, result: CallToolResult) -> str:
    """One line per tool call for a failure report: error flag, text, structure."""
    return (
        f"{name}: isError={result.isError} text={_first_text(result)!r:.400} "
        f"structured={result.structuredContent!r:.400}"
    )


# ---------------------------------------------------------------------- Ask


async def test_ask_search_past_the_cap_is_a_tool_error_and_the_turn_goes_on(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The model reads the message, and the turn's session is still usable:
    the refusal rolls back only the search, not the work before it."""

    async def embed(text_: str, *, settings: Any, client: Any = None) -> list[float]:
        return [1.0] + [0.0] * (EMBEDDING_DIM - 1)

    monkeypatch.setattr(engine_mod, "embed_query", embed)
    await session.execute(text("CREATE TEMPORARY TABLE turn_work (n int) ON COMMIT DROP"))
    await session.execute(text("INSERT INTO turn_work VALUES (1)"))

    result = await _run_semantic_search(session, get_settings(), {"query": TOO_MANY}, set(), {})
    assert result == {"error": MESSAGE}

    following = await _run_semantic_search(session, get_settings(), {"query": "invoice"}, set(), {})
    assert "results" in following
    assert (await session.execute(text("SELECT n FROM turn_work"))).scalar_one() == 1
