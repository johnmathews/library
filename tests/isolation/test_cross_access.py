"""Routes that take an id, or create a row, keep each household to its own.

The ``CROSS_ACCESS`` recipes (``recipes_documents.py``, ``recipes_activity.py``,
``recipes_taxonomy.py``, ``recipes_money.py``, ``recipes_admin.py``), as A and
as M bound to A:

- **Reads by id.** A's own row is the control (``200`` with A's marker). B's
  twin and the decoy's row must read exactly like an id no row has: the same
  status and body, so neither a ``403`` nor a different message tells the
  caller the row exists.
- **Writes.** A write on A's own throwaway row succeeds (the control). On B's
  or the decoy's it is refused exactly like an unknown id, and the row, read
  back as the owner, is unchanged, with no job queued for it.
- **Creates** land in A: never in B, never in the decoy household 1.

Judged against the active pass's ledger (``verdicts.py``): a ledgered route
must still leak, any other must not.
"""

import pytest

from tests.isolation.passes import active_pass
from tests.isolation.recipes import ProbeContext, RecipeKind
from tests.isolation.verdicts import assert_isolated, assert_still_leaks, isolated, still_leaking

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

_LEDGER = active_pass().ledger
_KIND = RecipeKind.CROSS_ACCESS


@pytest.mark.parametrize("surface", still_leaking(_KIND, _LEDGER))
def test_still_leaks(surface: str, probe: ProbeContext) -> None:
    assert_still_leaks(surface, _KIND, probe, _LEDGER)


@pytest.mark.parametrize("surface", isolated(_KIND, _LEDGER))
def test_isolated(surface: str, probe: ProbeContext) -> None:
    assert_isolated(surface, _KIND, probe, _LEDGER)
