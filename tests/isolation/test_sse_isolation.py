"""The live event stream shows each household its own documents' events only.

The ``STREAM`` recipes (``recipes_events.py``):

- ``GET /api/events``: A's stream and M's (bound to A), opened through the
  route with each one's token;
- ``sse``: the broker's fan-out, with a stream in A and one in B.

Each emits, as the pipeline does, an event for the decoy's document, one for
B's letter and one for A's letter, in that order. A stream must receive its
own household's event (the control) and, within a short quiet window after
it, nothing of another household's. Every stream is closed, and the broker
left with no queue of the probe's, however the probe ends.

Judged against the active pass's ledger (``verdicts.py``).
"""

import pytest

from tests.isolation.passes import active_pass
from tests.isolation.recipes import ProbeContext, RecipeKind
from tests.isolation.verdicts import assert_isolated, assert_still_leaks, isolated, still_leaking

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

_LEDGER = active_pass().ledger
_KIND = RecipeKind.STREAM


@pytest.mark.parametrize("surface", still_leaking(_KIND, _LEDGER))
def test_still_leaks(surface: str, probe: ProbeContext) -> None:
    assert_still_leaks(surface, _KIND, probe, _LEDGER)


@pytest.mark.parametrize("surface", isolated(_KIND, _LEDGER))
def test_isolated(surface: str, probe: ProbeContext) -> None:
    assert_isolated(surface, _KIND, probe, _LEDGER)
