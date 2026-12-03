"""How a probe's observation is judged against the active pass's ledger.

Shared by the test modules that run recipes (``test_ledger.py``,
``test_cross_access.py``, ``test_list_aggregate.py``, ``test_collisions.py``),
so each runs its own kind of recipe once and judges it the same way:

- a ledgered id must still leak (``test_still_leaks``): once a fix closes the
  leak, this goes red until the entry leaves the ledger;
- any other id must not leak (``test_isolated``);
- either way the probe's control is asserted first: a probe that cannot see
  its own household's row proves nothing.

When a kind has no id on one side, its single ``none-left`` case asserts that
the side really is empty, rather than leaving an empty parameter set for
pytest to report as skipped.
"""

from tests.isolation.passes import Ledger
from tests.isolation.recipes import RECIPES, ProbeContext, RecipeKind, surfaces_of

#: Stands in for an empty list of surfaces (see the module docstring).
NONE_LEFT: str = "none-left"


def still_leaking(kind: RecipeKind, ledger: Ledger) -> list[str]:
    """The ids of ``kind`` the ledger holds: parameters for ``test_still_leaks``."""
    return sorted(surfaces_of(kind) & ledger.unscoped) or [NONE_LEFT]


def isolated(kind: RecipeKind, ledger: Ledger) -> list[str]:
    """The ids of ``kind`` the ledger does not hold: parameters for ``test_isolated``."""
    return sorted(surfaces_of(kind) - ledger.unscoped) or [NONE_LEFT]


def assert_still_leaks(surface: str, kind: RecipeKind, probe: ProbeContext, ledger: Ledger) -> None:
    if surface == NONE_LEFT:
        assert not (surfaces_of(kind) & ledger.unscoped)
        return
    observation = RECIPES[surface](probe)
    # Shown by ``pytest -rP``: what a passing probe saw, such as how a ledgered surface leaks.
    print(f"{surface}: {observation.detail}")
    assert observation.control, (
        f"the probe of {surface} cannot see A's own row: {observation.detail}"
    )
    assert observation.leak, (
        f"{surface} no longer leaks: {observation.detail}. Remove it from {ledger.source} "
        "and lower LEDGER_BASELINE; its probe then runs as test_isolated."
    )


def assert_isolated(surface: str, kind: RecipeKind, probe: ProbeContext, ledger: Ledger) -> None:
    if surface == NONE_LEFT:
        assert not (surfaces_of(kind) - ledger.unscoped)
        return
    observation = RECIPES[surface](probe)
    # Shown by ``pytest -rP``: what a passing probe saw, such as how a ledgered surface leaks.
    print(f"{surface}: {observation.detail}")
    assert observation.control, (
        f"the probe of {surface} cannot see A's own row: {observation.detail}"
    )
    assert not observation.leak, f"{surface} leaks across households: {observation.detail}"
