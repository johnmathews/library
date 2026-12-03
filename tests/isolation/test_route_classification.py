"""Every live route has exactly one class, and the ledger can only shrink.

The class map (``route_classes.py``) is compared with the app the isolation
harness serves, both ways, so a route added without a class fails here, and
so does a class left for a route that is gone. The ledger's ratchets fail in
both directions, the pattern of ``scripts/check_docs.py``'s
``ratchet_verdict``: growth is a regression, and an unlowered baseline after
a fix is slack the next regression would hide in.

``test_ledger_is_empty`` is the gate: red until the ledger is empty, so it
runs only with ``pytest --ledger-gate`` (docs/testing.md §1.4).
"""

import hashlib
from collections import Counter

import pytest

from tests.isolation.passes import IsolationPass
from tests.isolation.recipes import World
from tests.isolation.route_classes import (
    MCP_TOOL_IDS,
    ROUTE_CLASSES,
    RouteClass,
    live_mcp_tool_ids,
    live_route_keys,
    tenant_surfaces,
)

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

#: How many routes each class holds. A new route changes one of these on purpose.
CLASS_COUNTS: dict[RouteClass, int] = {
    RouteClass.PUBLIC: 13,
    RouteClass.SELF: 16,
    RouteClass.HOUSEHOLD: 80,
    RouteClass.HOUSEHOLD_ADMIN: 21,
    RouteClass.OPERATOR: 10,
}

#: The ``/api`` method and path pairs, as the evaluation counted them.
API_ROUTE_PAIRS: int = 127


def ratchet_failure(count: int, baseline: int, what: str, where: str) -> str | None:
    """Why ``count`` against ``baseline`` fails, or ``None`` when they are equal."""
    if count > baseline:
        return (
            f"{what} has {count} entries, above its baseline of {baseline}. It can only "
            f"shrink: a new surface must be isolated, not added to {where}."
        )
    if count < baseline:
        return (
            f"{what} has {count} entries, below its baseline of {baseline}. Lower the "
            f"baseline in {where} to {count} in the same change, to lock the gain in."
        )
    return None


def test_the_ratchet_fails_both_ways() -> None:
    assert ratchet_failure(5, 5, "UNSCOPED", "ledger.py") is None
    assert "above its baseline" in str(ratchet_failure(6, 5, "UNSCOPED", "ledger.py"))
    assert "below its baseline" in str(ratchet_failure(4, 5, "UNSCOPED", "ledger.py"))


def test_every_live_route_has_exactly_one_class(isolation_world: World) -> None:
    assert isolation_world.app is not None
    live = live_route_keys(isolation_world.app)
    repeated = sorted(key for key, n in Counter(live).items() if n > 1)
    assert repeated == [], f"routes registered twice: {repeated}"
    unclassified = sorted(set(live) - set(ROUTE_CLASSES))
    assert unclassified == [], (
        f"routes with no class: {unclassified}. Add each to ROUTE_CLASSES in "
        "tests/isolation/route_classes.py (docs/testing.md §1.3)."
    )
    gone = sorted(set(ROUTE_CLASSES) - set(live))
    assert gone == [], f"classes for routes the app no longer has: {gone}"


def test_the_number_of_routes_in_each_class() -> None:
    assert Counter(ROUTE_CLASSES.values()) == CLASS_COUNTS
    api = [key for key in ROUTE_CLASSES if key.split(" ", 1)[1].startswith("/api/")]
    assert len(api) == API_ROUTE_PAIRS


def test_every_mcp_tool_is_a_surface() -> None:
    assert live_mcp_tool_ids() == MCP_TOOL_IDS


def test_the_ledger_names_only_tenant_surfaces(isolation_pass: IsolationPass) -> None:
    unknown = sorted(isolation_pass.ledger.unscoped - tenant_surfaces())
    assert unknown == [], f"ledgered ids that are not tenant surfaces: {unknown}"


def test_the_ledger_only_holds_what_it_started_with(isolation_pass: IsolationPass) -> None:
    """``UNSCOPED ⊆ INITIAL_SNAPSHOT``: nothing can be ledgered after the start."""
    ledger = isolation_pass.ledger
    added = sorted(ledger.unscoped - ledger.initial_snapshot)
    assert added == [], (
        f"{ledger.source} ledgers ids its initial snapshot does not: {added}. A surface "
        "added after the snapshot must be isolated from the start, with a passing probe."
    )


def test_the_initial_snapshot_is_frozen() -> None:
    from tests.isolation import ledger

    digest = hashlib.sha256("\n".join(sorted(ledger.INITIAL_SNAPSHOT)).encode()).hexdigest()
    assert digest == ledger.INITIAL_SNAPSHOT_SHA256, (
        "INITIAL_SNAPSHOT changed. It is frozen: shrink UNSCOPED instead."
    )
    assert len(ledger.INITIAL_SNAPSHOT) >= ledger.LEDGER_BASELINE


def test_the_ledger_size_equals_its_baseline(isolation_pass: IsolationPass) -> None:
    ledger = isolation_pass.ledger
    failure = ratchet_failure(
        len(ledger.unscoped),
        ledger.baseline,
        f"UNSCOPED ({isolation_pass.name} pass)",
        ledger.source,
    )
    assert failure is None, failure


@pytest.mark.ledger_gate
def test_ledger_is_empty(isolation_pass: IsolationPass) -> None:
    """The gate before signup opens: no surface may still leak."""
    remaining = sorted(isolation_pass.ledger.unscoped)
    assert remaining == [], (
        f"{len(remaining)} surfaces still leak in the {isolation_pass.name} pass: {remaining}"
    )
