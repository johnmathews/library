"""The worker's own work keeps each household to its own rows and files.

The ``PIPELINE`` recipes (``recipes_pipeline.py``, and two in ``recipes.py``):

- ``matching.user``: in A, a name or forwarding address only B's user holds
  resolves to no one, and a display name B's user and A's share resolves to
  A's;
- ``matching.recipient``: in A, B's recipients are never found, reused or
  collided with, and M's recipient in A is a row in A;
- ``money.pairing``: each household's twin payment due and payment made pair
  into one canonical payment of that household;
- ``storage.purge``: B permanently deleting its document, by the route and
  by the daily job, leaves A's original and derived files;
- ``email.routing``: a message to B's address never files into A, whatever
  its ``From:`` claims;
- ``worker.context``: a document job named for A refuses B's document.

``test_held_mail_dedup`` probes the held-mail duplicate check, which has no
surface id of its own: the same Message-ID held in A and then polled in B.

Judged against the active pass's ledger (``verdicts.py``).
"""

import pytest

from tests.isolation.corpus import TWIN_PENDING
from tests.isolation.passes import active_pass
from tests.isolation.recipes import ProbeContext, RecipeKind
from tests.isolation.recipes_pipeline import held_twice
from tests.isolation.verdicts import assert_isolated, assert_still_leaks, isolated, still_leaking

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

_LEDGER = active_pass().ledger
_KIND = RecipeKind.PIPELINE


@pytest.mark.parametrize("surface", still_leaking(_KIND, _LEDGER))
def test_still_leaks(surface: str, probe: ProbeContext) -> None:
    assert_still_leaks(surface, _KIND, probe, _LEDGER)


@pytest.mark.parametrize("surface", isolated(_KIND, _LEDGER))
def test_isolated(surface: str, probe: ProbeContext) -> None:
    assert_isolated(surface, _KIND, probe, _LEDGER)


def test_held_mail_dedup(probe: ProbeContext) -> None:
    """A message held in A, then polled in B: held in both, as a message no one holds is.

    While held mail is deduplicated by Message-ID across the instance it is
    not. The poll runs on the system role, so its "already held?" check finds
    A's open row and B's message is filed as held with no row of B's: B never
    sees it, and A's held row is the only one. An instance-wide unique index
    on open holds' Message-IDs stands behind that check. The test pins the
    leak while the field is twin pending, and asserts the isolated answer
    once ``held_email.message_id`` leaves ``corpus.TWIN_PENDING``.
    """
    world = probe.world
    corpus = world.corpus
    holders, summary = held_twice(world)
    a, b = corpus.a.household_id, corpus.b.household_id
    assert holders["fresh"] == [b], f"the control failed: {holders}; poll: {summary}"
    leaks = holders["held by A"] != [a, b]
    if "held_email.message_id" in TWIN_PENDING:
        assert leaks, (
            f"no longer leaks: {holders}. Take held_email.message_id off corpus.TWIN_PENDING."
        )
    else:
        assert not leaks, f"B's copy of a message A holds: {holders}; poll: {summary}"
