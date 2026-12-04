"""The isolation ledger of the ``bypass`` pass, where the app connects as ``library_system``.

That role has ``BYPASSRLS``, so row-level security filters nothing and only
the app's own filters isolate. Everything the default pass still ledgers
leaks here too, and so does every surface that only row-level security
closes: those go in :data:`RLS_ONLY`, so this pass judges the app's filters on
their own (docs/testing.md §1.5).

The same rules hold as in ``ledger.py``: ``UNSCOPED`` is a subset of the
frozen snapshot, its size equals ``LEDGER_BASELINE`` both ways, and every entry
has a recipe or a pending mark.
"""

from tests.isolation import ledger

#: Ids the default pass no longer ledgers because row-level security closes
#: them, while the app's own filters do not yet. Each has a recipe: it left
#: the default ledger only by passing its probe there. An id leaves this set
#: when the app filters it itself, and its probe then passes here too:
#: ``matching.recipient`` left when a member's own recipient was looked up in
#: the household worked in, not by user alone. The last to leave were the four
#: held-mail routes and the email-triage recent skips, once they loaded and
#: listed by household (``tenancy.get_in_household``, ``household_of``). Every
#: route and tool now has filters of its own, so it is empty: a surface added
#: later must be isolated by the app from the start.
RLS_ONLY: frozenset[str] = frozenset()

#: What this pass still expects to leak.
UNSCOPED: frozenset[str] = ledger.UNSCOPED | RLS_ONLY

#: The snapshot both ledgers started from.
INITIAL_SNAPSHOT: frozenset[str] = ledger.INITIAL_SNAPSHOT

#: ``len(UNSCOPED)``, written out: lower it in the same change that removes an entry.
LEDGER_BASELINE: int = 0

#: Ledgered ids with no probe yet; recipes serve both passes.
RECIPES_PENDING: frozenset[str] = ledger.RECIPES_PENDING

#: ``len(RECIPES_PENDING)``, written out.
RECIPES_PENDING_BASELINE: int = 0
