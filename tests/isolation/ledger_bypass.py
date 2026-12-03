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
        # documents: each by-id route loads the row with session.get(Document, id),
        # and the lists filter on nothing but deletion.
        "GET /api/documents",
        "GET /api/documents/deleted",
        "GET /api/documents/{document_id}",
        "GET /api/documents/{document_id}/markdown",
        "GET /api/documents/{document_id}/original",
        "GET /api/documents/{document_id}/searchable.pdf",
        "GET /api/documents/{document_id}/thumbnail",
        # PATCH /api/documents/{document_id} is back in ledger.UNSCOPED: the
        # names an edit files collide with A's under the instance-wide uniques.
        "DELETE /api/documents/{document_id}",
        "POST /api/documents/{document_id}/restore",
        "DELETE /api/documents/{document_id}/permanent",
        "POST /api/documents/{document_id}/extract",
        "POST /api/documents/{document_id}/verify",
        # notes and comments: the same session.get lookups.
        "GET /api/notes/{document_id}/versions",
        "PATCH /api/notes/{document_id}",
        "POST /api/notes/{document_id}/versions/{version_no}/restore",
        "GET /api/documents/{document_id}/comments",
        "POST /api/documents/{document_id}/comments",
        "PATCH /api/documents/{document_id}/comments/{comment_id}",
        "DELETE /api/documents/{document_id}/comments/{comment_id}",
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
        # taxonomy: the lists select every row, the colour edit loads the
        # sender with session.get.
        "GET /api/kinds",
        "GET /api/senders",
        "GET /api/recipients",
        "GET /api/tags",
        "PATCH /api/senders/{sender_id}",
        # projects and matters: found by slug alone.
        "GET /api/projects",
        "GET /api/projects/{slug}",
        "PATCH /api/projects/{slug}",
        "DELETE /api/projects/{slug}",
        "GET /api/matters",
        "GET /api/matters/{slug}",
        "PATCH /api/matters/{slug}",
        "DELETE /api/matters/{slug}",
        # facets: found by key, documents and suggestions by id; the counts
        # read the money views with no household filter.
        "GET /api/facets",
        "GET /api/facets/counts",
        "GET /api/facets/label-counts",
        "POST /api/facets/{facet_key}/values",
        "PATCH /api/facets/{facet_key}/values/{value_key}",
        "POST /api/facets/{facet_key}/values/{value_key}/aliases",
        "POST /api/facets/{facet_key}/values/{value_key}/merge",
        "DELETE /api/facets/{facet_key}/values/{value_key}",
        "GET /api/documents/{document_id}/labels",
        "PUT /api/documents/{document_id}/labels",
        "GET /api/facet-suggestions",
        "POST /api/facet-suggestions/{suggestion_id}/accept",
        "POST /api/facet-suggestions/{suggestion_id}/dismiss",
        # payments and spending: the money views and charts carry no
        # household filter, documents and charts are loaded with session.get.
        "GET /api/documents/{document_id}/payment",
        "POST /api/payments/merge",
        "POST /api/payments/split",
        "GET /api/payments/duplicates",
        "GET /api/spending",
        "GET /api/spending/{chart_id}",
        "GET /api/spending/{chart_id}/data",
        "GET /api/spending/{chart_id}/cell",
        "GET /api/spending/{chart_id}/footer/{bucket}",
        "POST /api/spending/preview",
        "POST /api/spending/draft",
        "DELETE /api/spending/{chart_id}",
        "GET /api/documents/{document_id}/spend-lines",
        "PUT /api/documents/{document_id}/spend-lines",
        "DELETE /api/documents/{document_id}/spend-lines",
        # settings: the recent skips select every trace.
        "GET /api/settings/email-triage/recent-skips",
        # admin: kinds by slug, senders and recipients by id (a reassignment
        # target too), and the currency routes count and rewrite every
        # household's documents.
        "PATCH /api/admin/kinds/{slug}",
        "DELETE /api/admin/kinds/{slug}",
        "DELETE /api/admin/senders/{sender_id}",
        "DELETE /api/admin/recipients/{recipient_id}",
        "GET /api/admin/currencies",
        "GET /api/admin/fx-rates",
        "POST /api/admin/currencies/normalize",
        # MCP: every tool session reads with no household predicate of its own;
        # the documents by id with session.get, the lists, searches, statistics,
        # library context and money_query over every row the role can see.
        # create_note stamps the call's household and is isolated here too.
        "mcp.get_document",
        "mcp.get_document_file",
        "mcp.update_document_metadata",
        "mcp.add_comment",
        "mcp.search_documents",
        "mcp.semantic_search",
        "mcp.library_stats",
        "mcp.get_library_context",
        "mcp.list_kinds",
        "mcp.list_senders",
        "mcp.list_recipients",
        "mcp.list_tags",
        "mcp.list_projects",
        "mcp.list_matters",
        "mcp.money_query",
    }
)

#: What this pass still expects to leak.
UNSCOPED: frozenset[str] = ledger.UNSCOPED | RLS_ONLY

#: The snapshot both ledgers started from.
INITIAL_SNAPSHOT: frozenset[str] = ledger.INITIAL_SNAPSHOT

#: ``len(UNSCOPED)``, written out: lower it in the same change that removes an entry.
LEDGER_BASELINE: int = 117

#: Ledgered ids with no probe yet; recipes serve both passes.
RECIPES_PENDING: frozenset[str] = ledger.RECIPES_PENDING

#: ``len(RECIPES_PENDING)``, written out.
RECIPES_PENDING_BASELINE: int = 0
