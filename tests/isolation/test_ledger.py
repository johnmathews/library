"""The surface probes run, and the ledger's bookkeeping holds.

- ``test_still_leaks`` and ``test_isolated`` run the ``SURFACE`` recipes: today
  the row-level security catalog alone. The other recipes run in the module
  of their kind (``test_cross_access.py``, ``test_list_aggregate.py``,
  ``test_collisions.py``, ``test_mcp_isolation.py``, ``test_sse_isolation.py``
  and ``test_pipeline_isolation.py``), judged the same way (``verdicts.py``).

The rest checks the bookkeeping, over every recipe of every kind: every
ledgered surface has a recipe or a pending mark, every tenant surface is
ledgered or probed, and the number of pending recipes only goes down.
"""

import pytest

from tests.isolation.passes import active_pass
from tests.isolation.recipes import RECIPES, ProbeContext, RecipeKind
from tests.isolation.route_classes import tenant_surfaces
from tests.isolation.test_route_classification import ratchet_failure
from tests.isolation.verdicts import assert_isolated, assert_still_leaks, isolated, still_leaking

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

_LEDGER = active_pass().ledger
_KIND = RecipeKind.SURFACE


@pytest.mark.parametrize("surface", still_leaking(_KIND, _LEDGER))
def test_still_leaks(surface: str, probe: ProbeContext) -> None:
    assert_still_leaks(surface, _KIND, probe, _LEDGER)


@pytest.mark.parametrize("surface", isolated(_KIND, _LEDGER))
def test_isolated(surface: str, probe: ProbeContext) -> None:
    assert_isolated(surface, _KIND, probe, _LEDGER)


def test_every_ledgered_surface_has_a_recipe_or_a_pending_mark() -> None:
    without = sorted(_LEDGER.unscoped - RECIPES.keys() - _LEDGER.recipes_pending)
    assert without == [], f"ledgered with neither a recipe nor a PENDING mark: {without}"
    stale = sorted(_LEDGER.recipes_pending & RECIPES.keys())
    assert stale == [], f"marked PENDING but a recipe exists; mark them RECIPE: {stale}"
    assert _LEDGER.recipes_pending <= _LEDGER.unscoped


def test_every_tenant_surface_is_ledgered_or_probed() -> None:
    """A surface leaves the ledger only with a probe that shows it isolated."""
    unaccounted = sorted(tenant_surfaces() - _LEDGER.unscoped - RECIPES.keys())
    assert unaccounted == [], (
        f"tenant surfaces neither ledgered nor probed: {unaccounted}. Write a recipe "
        "in tests/isolation/recipes.py that shows it isolated, or keep it in the ledger."
    )
    unknown = sorted(RECIPES.keys() - tenant_surfaces())
    assert unknown == [], f"recipes for ids that are not tenant surfaces: {unknown}"


def test_the_pending_recipes_equal_their_baseline() -> None:
    failure = ratchet_failure(
        len(_LEDGER.recipes_pending),
        _LEDGER.recipes_pending_baseline,
        "RECIPES_PENDING",
        _LEDGER.source,
    )
    assert failure is None, failure
