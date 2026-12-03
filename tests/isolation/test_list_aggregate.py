"""Lists and aggregates show one household's data and move with nothing else.

The ``LIST_AGGREGATE`` recipes, as A and as M bound to A, take a
**differential snapshot** (``recipes.probe_differential``): each list is read,
hostile rows are written into B and the decoy household (carrying A's own
marker, so they would pass for A's data), and the list is read again. The two
replies must be byte-identical, and neither may show B's or the decoy's
marker. A leak that a marker grep would miss, such as a count, a task name or
a row that looks like A's, still moves the snapshot. Where B's twin data is
there from the start (money, currencies), the recipe also checks A's answer
equals A's own, counted as the owner.

Judged against the active pass's ledger (``verdicts.py``).
"""

import pytest

from tests.isolation.passes import active_pass
from tests.isolation.recipes import ProbeContext, RecipeKind
from tests.isolation.verdicts import assert_isolated, assert_still_leaks, isolated, still_leaking

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

_LEDGER = active_pass().ledger
_KIND = RecipeKind.LIST_AGGREGATE


@pytest.mark.parametrize("surface", still_leaking(_KIND, _LEDGER))
def test_still_leaks(surface: str, probe: ProbeContext) -> None:
    assert_still_leaks(surface, _KIND, probe, _LEDGER)


@pytest.mark.parametrize("surface", isolated(_KIND, _LEDGER))
def test_isolated(surface: str, probe: ProbeContext) -> None:
    assert_isolated(surface, _KIND, probe, _LEDGER)
