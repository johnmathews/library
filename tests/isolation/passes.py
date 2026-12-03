"""The two passes of the isolation suite, and the ledger each is judged against.

- ``rls`` (the default): the app connects as ``library_app``, which is no
  superuser and cannot bypass row-level security, as the api and the worker
  do in a deployment. Isolation may come from row-level security, from the
  app's own filters, or from both.
- ``bypass``: the app connects as ``library_system``, which has
  ``BYPASSRLS``. Row-level security filters nothing, so only the app's own
  filters isolate. A surface that only row-level security closes still leaks
  here, so this pass keeps its own ledger.

``LIBRARY_ISOLATION_PASS`` picks the pass: ``rls`` or ``bypass``. Any other
value is an error, never a silent default.
"""

import os
from dataclasses import dataclass
from types import ModuleType

from tests.conftest import APP_ROLE, SYSTEM_ROLE
from tests.isolation import ledger, ledger_bypass

#: The environment variable that picks the pass.
PASS_ENV: str = "LIBRARY_ISOLATION_PASS"


@dataclass(frozen=True)
class Ledger:
    """What one pass expects still to leak, and the ratchets that pin it."""

    #: The module the ledger is written in, for messages.
    source: str
    unscoped: frozenset[str]
    initial_snapshot: frozenset[str]
    baseline: int
    recipes_pending: frozenset[str]
    recipes_pending_baseline: int

    @classmethod
    def of(cls, module: ModuleType) -> "Ledger":
        return cls(
            source=f"tests/isolation/{module.__name__.rsplit('.', 1)[-1]}.py",
            unscoped=module.UNSCOPED,
            initial_snapshot=module.INITIAL_SNAPSHOT,
            baseline=module.LEDGER_BASELINE,
            recipes_pending=module.RECIPES_PENDING,
            recipes_pending_baseline=module.RECIPES_PENDING_BASELINE,
        )


@dataclass(frozen=True)
class IsolationPass:
    """One way of running the isolation suite."""

    name: str
    #: The database role the isolation app connects as.
    role: str
    #: Whether that role bypasses row-level security.
    bypassrls: bool
    ledger: Ledger


PASSES: dict[str, IsolationPass] = {
    "rls": IsolationPass("rls", APP_ROLE, bypassrls=False, ledger=Ledger.of(ledger)),
    "bypass": IsolationPass("bypass", SYSTEM_ROLE, bypassrls=True, ledger=Ledger.of(ledger_bypass)),
}


def active_pass() -> IsolationPass:
    """The pass ``LIBRARY_ISOLATION_PASS`` names; ``rls`` when it is unset."""
    name = os.environ.get(PASS_ENV, "rls")
    try:
        return PASSES[name]
    except KeyError:
        raise ValueError(
            f"{PASS_ENV}={name!r} is not a pass; use one of {sorted(PASSES)}"
        ) from None
