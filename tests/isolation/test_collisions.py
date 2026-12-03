"""B writing a value A already holds gets a row of its own, and A's is untouched.

The ``COLLISION`` recipes. Today the only one is the file hash
(``dedup.sha256``): B uploads A's exact bytes and must get a new document of
its own, exactly as for bytes no household holds, while A's letter gains
nothing. ``documents.sha256`` is unique across the whole instance until the
contract migration (``corpus.TWIN_PENDING``), so this stays ledgered and
``test_still_leaks`` shows how it leaks.

Judged against the active pass's ledger (``verdicts.py``).
"""

import pytest

from tests.isolation.passes import active_pass
from tests.isolation.recipes import ProbeContext, RecipeKind
from tests.isolation.verdicts import assert_isolated, assert_still_leaks, isolated, still_leaking

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

_LEDGER = active_pass().ledger
_KIND = RecipeKind.COLLISION


@pytest.mark.parametrize("surface", still_leaking(_KIND, _LEDGER))
def test_still_leaks(surface: str, probe: ProbeContext) -> None:
    assert_still_leaks(surface, _KIND, probe, _LEDGER)


@pytest.mark.parametrize("surface", isolated(_KIND, _LEDGER))
def test_isolated(surface: str, probe: ProbeContext) -> None:
    assert_isolated(surface, _KIND, probe, _LEDGER)
