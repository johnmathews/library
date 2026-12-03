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
#: when the app filters it itself, and its probe then passes here too.
RLS_ONLY: frozenset[str] = frozenset(
    {
        # The documents, notes and comments routes load their rows through
        # tenancy.get_in_household and filter their lists by household; the
        # taxonomy, projects, matters, facets and admin taxonomy routes filter
        # every select by household as well, and so do the MCP list tools,
        # which share their services.
        # held mail: no filter at all.
        "GET /api/held-emails",
        "GET /api/held-emails/{held_email_id}",
        "POST /api/held-emails/{held_email_id}/ingest",
        "POST /api/held-emails/{held_email_id}/dismiss",
        # Ask threads and saved views: filtered by user, not household, so M
        # reaches its own rows in B while working in A.
        "POST /api/ask",
        "GET /api/ask/threads",
        "GET /api/ask/threads/{thread_id}",
        "PATCH /api/ask/threads/{thread_id}",
        "DELETE /api/ask/threads/{thread_id}",
        "GET /api/saved-views",
        "POST /api/saved-views",
        "PATCH /api/saved-views/{view_id}",
        "DELETE /api/saved-views/{view_id}",
        "POST /api/saved-views/reorder",
        # settings: the recent skips select every trace.
        "GET /api/settings/email-triage/recent-skips",
        # MCP: these tools read with no household predicate of their own: the
        # documents by id with session.get, the searches, statistics, library
        # context and money_query over every row the role can see.
        # create_note stamps the call's household and is isolated here too, and
        # add_comment goes through comments_service, which loads the document
        # with tenancy.get_in_household.
        "mcp.get_document",
        "mcp.get_document_file",
        "mcp.update_document_metadata",
        "mcp.search_documents",
        "mcp.semantic_search",
        "mcp.library_stats",
        "mcp.get_library_context",
        "mcp.money_query",
        # matching: a member's own recipient is found by user alone
        # (get_or_create_user_recipient), so M's recipient in B is M's in A.
        # The names it files are unique per household, so it no longer
        # collides in the default pass.
        "matching.recipient",
    }
)

#: What this pass still expects to leak.
UNSCOPED: frozenset[str] = ledger.UNSCOPED | RLS_ONLY

#: The snapshot both ledgers started from.
INITIAL_SNAPSHOT: frozenset[str] = ledger.INITIAL_SNAPSHOT

#: ``len(UNSCOPED)``, written out: lower it in the same change that removes an entry.
LEDGER_BASELINE: int = 30

#: Ledgered ids with no probe yet; recipes serve both passes.
RECIPES_PENDING: frozenset[str] = ledger.RECIPES_PENDING

#: ``len(RECIPES_PENDING)``, written out.
RECIPES_PENDING_BASELINE: int = 0
