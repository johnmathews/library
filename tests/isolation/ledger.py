"""The isolation ledger of the default (``rls``) pass: what still leaks across households.

Every id here is a surface that is known, or assumed, to let one household
reach another's data: a ``"<METHOD> <path>"`` route key from
``route_classes.ROUTE_CLASSES``, an MCP tool (``mcp.<tool>``) or a surface no
HTTP route reaches on its own (``route_classes.NON_HTTP_SURFACES``).

**It can only shrink.** ``test_route_classification.py`` checks that
``UNSCOPED`` is a subset of ``INITIAL_SNAPSHOT`` (nothing new can be ledgered:
a surface added later must be isolated from the start), that
``INITIAL_SNAPSHOT`` still has the digest it was frozen with, and that
``len(UNSCOPED) == LEDGER_BASELINE`` in both directions, so an entry is taken
out only together with the baseline. ``test_ledger.py`` runs each entry's
recipe and asserts the leak is **still there** (``test_still_leaks``): once a
fix closes it, that test goes red until the entry is removed, and the surface
is then probed as isolated on every run (``test_isolated``).

**Every entry has a recipe or a pending mark.** ``RECIPE`` means
``recipes.RECIPES`` holds a probe for it; ``PENDING`` means none is written
yet. ``RECIPES_PENDING`` has its own baseline and only shrinks the same way.
Nothing is skipped or marked expected-to-fail.

``test_ledger_is_empty`` is red until the ledger is empty. It runs only with
``pytest --ledger-gate`` (docs/testing.md §1.4).

``money.pairing`` and ``worker.context`` were never ledgered: their probes
passed from the start (docs/testing.md §1.4). Row-level security took out
``rls.catalog`` and the document list and detail routes, whose probes pass in
this pass; ``ledger_bypass.RLS_ONLY`` keeps the two routes ledgered in the
pass that judges the app's own filters alone.
"""

import enum


class Mark(enum.StrEnum):
    """Whether a ledgered id has a probe yet."""

    RECIPE = "recipe"
    PENDING = "recipe pending"


RECIPE = Mark.RECIPE
PENDING = Mark.PENDING

_ENTRIES: dict[str, Mark] = {
    "DELETE /api/admin/kinds/{slug}": PENDING,
    "DELETE /api/admin/recipients/{recipient_id}": PENDING,
    "DELETE /api/admin/senders/{sender_id}": PENDING,
    "DELETE /api/ask/threads/{thread_id}": PENDING,
    "DELETE /api/documents/{document_id}": PENDING,
    "DELETE /api/documents/{document_id}/comments/{comment_id}": PENDING,
    "DELETE /api/documents/{document_id}/permanent": PENDING,
    "DELETE /api/documents/{document_id}/spend-lines": PENDING,
    "DELETE /api/facets/{facet_key}/values/{value_key}": PENDING,
    "DELETE /api/matters/{slug}": PENDING,
    "DELETE /api/projects/{slug}": PENDING,
    "DELETE /api/saved-views/{view_id}": PENDING,
    "DELETE /api/spending/{chart_id}": PENDING,
    "GET /api/admin/currencies": PENDING,
    "GET /api/admin/fx-rates": PENDING,
    "GET /api/ask/threads": PENDING,
    "GET /api/ask/threads/{thread_id}": PENDING,
    "GET /api/documents/deleted": PENDING,
    "GET /api/documents/{document_id}/comments": PENDING,
    "GET /api/documents/{document_id}/labels": PENDING,
    "GET /api/documents/{document_id}/markdown": PENDING,
    "GET /api/documents/{document_id}/original": PENDING,
    "GET /api/documents/{document_id}/payment": PENDING,
    "GET /api/documents/{document_id}/searchable.pdf": PENDING,
    "GET /api/documents/{document_id}/spend-lines": PENDING,
    "GET /api/documents/{document_id}/thumbnail": PENDING,
    "GET /api/events": PENDING,
    "GET /api/facet-suggestions": PENDING,
    "GET /api/facets": PENDING,
    "GET /api/facets/counts": PENDING,
    "GET /api/facets/label-counts": PENDING,
    "GET /api/held-emails": PENDING,
    "GET /api/held-emails/{held_email_id}": PENDING,
    "GET /api/jobs": PENDING,
    "GET /api/jobs/task-names": PENDING,
    "GET /api/kinds": PENDING,
    "GET /api/matters": PENDING,
    "GET /api/matters/{slug}": PENDING,
    "GET /api/notes/{document_id}/versions": PENDING,
    "GET /api/payments/duplicates": PENDING,
    "GET /api/projects": PENDING,
    "GET /api/projects/{slug}": PENDING,
    "GET /api/recipients": PENDING,
    "GET /api/saved-views": PENDING,
    "GET /api/senders": PENDING,
    "GET /api/settings/email-triage": PENDING,
    "GET /api/settings/email-triage/recent-skips": PENDING,
    "GET /api/settings/llm-backends": PENDING,
    "GET /api/spending": PENDING,
    "GET /api/spending/{chart_id}": PENDING,
    "GET /api/spending/{chart_id}/cell": PENDING,
    "GET /api/spending/{chart_id}/data": PENDING,
    "GET /api/spending/{chart_id}/footer/{bucket}": PENDING,
    "GET /api/tags": PENDING,
    "PATCH /api/admin/kinds/{slug}": PENDING,
    "PATCH /api/admin/recipients/{recipient_id}": PENDING,
    "PATCH /api/admin/senders/{sender_id}": PENDING,
    "PATCH /api/ask/threads/{thread_id}": PENDING,
    "PATCH /api/documents/{document_id}": PENDING,
    "PATCH /api/documents/{document_id}/comments/{comment_id}": PENDING,
    "PATCH /api/facets/{facet_key}/values/{value_key}": PENDING,
    "PATCH /api/matters/{slug}": PENDING,
    "PATCH /api/notes/{document_id}": PENDING,
    "PATCH /api/projects/{slug}": PENDING,
    "PATCH /api/saved-views/{view_id}": PENDING,
    "PATCH /api/senders/{sender_id}": PENDING,
    "PATCH /api/spending/{chart_id}": PENDING,
    "POST /api/admin/currencies/normalize": PENDING,
    "POST /api/admin/recipients": PENDING,
    "POST /api/admin/senders": PENDING,
    "POST /api/ask": PENDING,
    "POST /api/documents": PENDING,
    "POST /api/documents/{document_id}/comments": PENDING,
    "POST /api/documents/{document_id}/extract": PENDING,
    "POST /api/documents/{document_id}/restore": PENDING,
    "POST /api/documents/{document_id}/verify": PENDING,
    "POST /api/facet-suggestions/{suggestion_id}/accept": PENDING,
    "POST /api/facet-suggestions/{suggestion_id}/dismiss": PENDING,
    "POST /api/facets": PENDING,
    "POST /api/facets/{facet_key}/values": PENDING,
    "POST /api/facets/{facet_key}/values/{value_key}/aliases": PENDING,
    "POST /api/facets/{facet_key}/values/{value_key}/merge": PENDING,
    "POST /api/held-emails/{held_email_id}/dismiss": PENDING,
    "POST /api/held-emails/{held_email_id}/ingest": PENDING,
    "POST /api/kinds": PENDING,
    "POST /api/matters": PENDING,
    "POST /api/notes": PENDING,
    "POST /api/notes/{document_id}/versions/{version_no}/restore": PENDING,
    "POST /api/payments/merge": PENDING,
    "POST /api/payments/split": PENDING,
    "POST /api/projects": PENDING,
    "POST /api/saved-views": PENDING,
    "POST /api/saved-views/reorder": PENDING,
    "POST /api/spending": PENDING,
    "POST /api/spending/draft": PENDING,
    "POST /api/spending/preview": PENDING,
    "PUT /api/documents/{document_id}/labels": PENDING,
    "PUT /api/documents/{document_id}/spend-lines": PENDING,
    "dedup.sha256": PENDING,
    "email.routing": PENDING,
    "matching.recipient": PENDING,
    "matching.user": PENDING,
    "mcp.add_comment": PENDING,
    "mcp.create_note": PENDING,
    "mcp.get_document": PENDING,
    "mcp.get_document_file": PENDING,
    "mcp.get_library_context": PENDING,
    "mcp.ingest_document": PENDING,
    "mcp.library_stats": PENDING,
    "mcp.list_kinds": PENDING,
    "mcp.list_matters": PENDING,
    "mcp.list_projects": PENDING,
    "mcp.list_recipients": PENDING,
    "mcp.list_senders": PENDING,
    "mcp.list_tags": PENDING,
    "mcp.money_query": PENDING,
    "mcp.search_documents": PENDING,
    "mcp.semantic_search": PENDING,
    "mcp.update_document_metadata": PENDING,
    "sse": PENDING,
    "storage.purge": PENDING,
}

INITIAL_SNAPSHOT: frozenset[str] = frozenset(
    {
        "DELETE /api/admin/kinds/{slug}",
        "DELETE /api/admin/recipients/{recipient_id}",
        "DELETE /api/admin/senders/{sender_id}",
        "DELETE /api/ask/threads/{thread_id}",
        "DELETE /api/documents/{document_id}",
        "DELETE /api/documents/{document_id}/comments/{comment_id}",
        "DELETE /api/documents/{document_id}/permanent",
        "DELETE /api/documents/{document_id}/spend-lines",
        "DELETE /api/facets/{facet_key}/values/{value_key}",
        "DELETE /api/matters/{slug}",
        "DELETE /api/projects/{slug}",
        "DELETE /api/saved-views/{view_id}",
        "DELETE /api/spending/{chart_id}",
        "GET /api/admin/currencies",
        "GET /api/admin/fx-rates",
        "GET /api/ask/threads",
        "GET /api/ask/threads/{thread_id}",
        "GET /api/documents",
        "GET /api/documents/deleted",
        "GET /api/documents/{document_id}",
        "GET /api/documents/{document_id}/comments",
        "GET /api/documents/{document_id}/labels",
        "GET /api/documents/{document_id}/markdown",
        "GET /api/documents/{document_id}/original",
        "GET /api/documents/{document_id}/payment",
        "GET /api/documents/{document_id}/searchable.pdf",
        "GET /api/documents/{document_id}/spend-lines",
        "GET /api/documents/{document_id}/thumbnail",
        "GET /api/events",
        "GET /api/facet-suggestions",
        "GET /api/facets",
        "GET /api/facets/counts",
        "GET /api/facets/label-counts",
        "GET /api/held-emails",
        "GET /api/held-emails/{held_email_id}",
        "GET /api/jobs",
        "GET /api/jobs/task-names",
        "GET /api/kinds",
        "GET /api/matters",
        "GET /api/matters/{slug}",
        "GET /api/notes/{document_id}/versions",
        "GET /api/payments/duplicates",
        "GET /api/projects",
        "GET /api/projects/{slug}",
        "GET /api/recipients",
        "GET /api/saved-views",
        "GET /api/senders",
        "GET /api/settings/email-triage",
        "GET /api/settings/email-triage/recent-skips",
        "GET /api/settings/llm-backends",
        "GET /api/spending",
        "GET /api/spending/{chart_id}",
        "GET /api/spending/{chart_id}/cell",
        "GET /api/spending/{chart_id}/data",
        "GET /api/spending/{chart_id}/footer/{bucket}",
        "GET /api/tags",
        "PATCH /api/admin/kinds/{slug}",
        "PATCH /api/admin/recipients/{recipient_id}",
        "PATCH /api/admin/senders/{sender_id}",
        "PATCH /api/ask/threads/{thread_id}",
        "PATCH /api/documents/{document_id}",
        "PATCH /api/documents/{document_id}/comments/{comment_id}",
        "PATCH /api/facets/{facet_key}/values/{value_key}",
        "PATCH /api/matters/{slug}",
        "PATCH /api/notes/{document_id}",
        "PATCH /api/projects/{slug}",
        "PATCH /api/saved-views/{view_id}",
        "PATCH /api/senders/{sender_id}",
        "PATCH /api/spending/{chart_id}",
        "POST /api/admin/currencies/normalize",
        "POST /api/admin/recipients",
        "POST /api/admin/senders",
        "POST /api/ask",
        "POST /api/documents",
        "POST /api/documents/{document_id}/comments",
        "POST /api/documents/{document_id}/extract",
        "POST /api/documents/{document_id}/restore",
        "POST /api/documents/{document_id}/verify",
        "POST /api/facet-suggestions/{suggestion_id}/accept",
        "POST /api/facet-suggestions/{suggestion_id}/dismiss",
        "POST /api/facets",
        "POST /api/facets/{facet_key}/values",
        "POST /api/facets/{facet_key}/values/{value_key}/aliases",
        "POST /api/facets/{facet_key}/values/{value_key}/merge",
        "POST /api/held-emails/{held_email_id}/dismiss",
        "POST /api/held-emails/{held_email_id}/ingest",
        "POST /api/kinds",
        "POST /api/matters",
        "POST /api/notes",
        "POST /api/notes/{document_id}/versions/{version_no}/restore",
        "POST /api/payments/merge",
        "POST /api/payments/split",
        "POST /api/projects",
        "POST /api/saved-views",
        "POST /api/saved-views/reorder",
        "POST /api/spending",
        "POST /api/spending/draft",
        "POST /api/spending/preview",
        "PUT /api/documents/{document_id}/labels",
        "PUT /api/documents/{document_id}/spend-lines",
        "dedup.sha256",
        "email.routing",
        "matching.recipient",
        "matching.user",
        "mcp.add_comment",
        "mcp.create_note",
        "mcp.get_document",
        "mcp.get_document_file",
        "mcp.get_library_context",
        "mcp.ingest_document",
        "mcp.library_stats",
        "mcp.list_kinds",
        "mcp.list_matters",
        "mcp.list_projects",
        "mcp.list_recipients",
        "mcp.list_senders",
        "mcp.list_tags",
        "mcp.money_query",
        "mcp.search_documents",
        "mcp.semantic_search",
        "mcp.update_document_metadata",
        "rls.catalog",
        "sse",
        "storage.purge",
    }
)

#: What this pass still expects to leak.
UNSCOPED: frozenset[str] = frozenset(_ENTRIES)

#: ``len(UNSCOPED)``, written out: lower it in the same change that removes an entry.
LEDGER_BASELINE: int = 121

#: ``sha256`` of ``INITIAL_SNAPSHOT``'s ids, sorted and joined by newlines.
#: The snapshot is frozen: this pins it against an edit.
INITIAL_SNAPSHOT_SHA256: str = "8b78db70e9431cf0dd10cf4752aa6dd5bb6facad4fb030bbb5a6be07d597121d"

#: Ledgered ids with no probe yet.
RECIPES_PENDING: frozenset[str] = frozenset(k for k, mark in _ENTRIES.items() if mark is PENDING)

#: ``len(RECIPES_PENDING)``, written out: lower it when a recipe is written.
RECIPES_PENDING_BASELINE: int = 121
