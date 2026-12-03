"""Every MCP tool keeps the caller to the household its token works in.

The ``MCP`` recipes (``recipes_mcp.py``), one per tool, called as A and as M
(a member of both households, with a token bound to A) through the isolation
app's ``/mcp/`` mount with bearer tokens:

- a tool given B's or the decoy's document id answers exactly as for an id
  no document has;
- searching for B's or the decoy's markers finds nothing, and no read over
  the archive (searches, lists, statistics, the library context,
  ``money_query``) moves when B and the decoy gain rows carrying A's marker;
- ``create_note`` and ``ingest_document`` make their document in A, the
  latter also for B's file bytes.

``test_every_tool_has_a_recipe`` compares the server's live ``tools/list``
with the recipes both ways, so a tool added without a probe fails here.

Judged against the active pass's ledger (``verdicts.py``).
"""

import pytest

from tests.isolation.passes import active_pass
from tests.isolation.recipes import ProbeContext, RecipeKind, World, surfaces_of
from tests.isolation.recipes_mcp import live_tool_names
from tests.isolation.verdicts import assert_isolated, assert_still_leaks, isolated, still_leaking

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

_LEDGER = active_pass().ledger
_KIND = RecipeKind.MCP

#: The tools with a recipe, as ``tools/list`` names them.
TOOL_RECIPES: frozenset[str] = frozenset(
    surface.removeprefix("mcp.") for surface in surfaces_of(_KIND)
)


def test_every_tool_has_a_recipe(isolation_world: World) -> None:
    live = live_tool_names(isolation_world, isolation_world.corpus.actor_a)
    unprobed = sorted(live - TOOL_RECIPES)
    assert unprobed == [], (
        f"MCP tools with no recipe: {unprobed}. Add one to tests/isolation/recipes_mcp.py."
    )
    gone = sorted(TOOL_RECIPES - live)
    assert gone == [], f"recipes for MCP tools the server no longer has: {gone}"


@pytest.mark.parametrize("surface", still_leaking(_KIND, _LEDGER))
def test_still_leaks(surface: str, probe: ProbeContext) -> None:
    assert_still_leaks(surface, _KIND, probe, _LEDGER)


@pytest.mark.parametrize("surface", isolated(_KIND, _LEDGER))
def test_isolated(surface: str, probe: ProbeContext) -> None:
    assert_isolated(surface, _KIND, probe, _LEDGER)
