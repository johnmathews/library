"""Every probe runs, and the ledger says which way it must come out.

- ``test_still_leaks``: a ledgered surface with a recipe must still leak. When a
  fix closes it, this goes red until the entry leaves the ledger.
- ``test_isolated``: a surface with a recipe that is not ledgered must not leak.
- Both assert the probe's control first: a probe that cannot see its own
  household's row proves nothing either way.

The parameters come from the active pass's ledger. When a list is empty, the
single ``none-left`` case asserts that it really is, rather than leaving an
empty parameter set for pytest to report as skipped.

The rest checks the bookkeeping: every ledgered surface has a recipe or a
pending mark, every tenant surface is ledgered or probed, and the number of
pending recipes only goes down.
"""

import pytest

from tests.isolation.passes import active_pass
from tests.isolation.recipes import RECIPES, ProbeContext
from tests.isolation.route_classes import tenant_surfaces
from tests.isolation.test_route_classification import ratchet_failure

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

#: Stands in for an empty list of surfaces (see the module docstring).
NONE_LEFT: str = "none-left"

_LEDGER = active_pass().ledger
_STILL_LEAKING = sorted(_LEDGER.unscoped & RECIPES.keys())
_ISOLATED = sorted(RECIPES.keys() - _LEDGER.unscoped)


@pytest.mark.parametrize("surface", _STILL_LEAKING or [NONE_LEFT])
def test_still_leaks(surface: str, probe: ProbeContext) -> None:
    if surface == NONE_LEFT:
        assert not (_LEDGER.unscoped & RECIPES.keys())
        return
    observation = RECIPES[surface](probe)
    assert observation.control, (
        f"the probe of {surface} cannot see A's own row: {observation.detail}"
    )
    assert observation.leak, (
        f"{surface} no longer leaks: {observation.detail}. Remove it from {_LEDGER.source} "
        "and lower LEDGER_BASELINE; its probe then runs as test_isolated."
    )


@pytest.mark.parametrize("surface", _ISOLATED or [NONE_LEFT])
def test_isolated(surface: str, probe: ProbeContext) -> None:
    if surface == NONE_LEFT:
        assert not (RECIPES.keys() - _LEDGER.unscoped)
        return
    observation = RECIPES[surface](probe)
    assert observation.control, (
        f"the probe of {surface} cannot see A's own row: {observation.detail}"
    )
    assert not observation.leak, f"{surface} leaks across households: {observation.detail}"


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
