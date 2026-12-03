"""Every route of the live app, and every surface outside HTTP, in one class.

A route's class says whose data it serves, and so what isolation means for it:

- ``PUBLIC``: reachable without signing in. Holds no household's data.
- ``SELF``: the signed-in user's own account (who am I, sign out, tokens,
  OAuth consent, display preferences). Per user, not per household.
- ``HOUSEHOLD``: one household's data, for any member.
- ``HOUSEHOLD_ADMIN``: one household's data, for its admins only (rename,
  merge, delete of shared taxonomy, permanent delete, currencies).
- ``OPERATOR``: the instance itself (system pages, user accounts, LLM
  backends, FX rates). For the operator, never a household member as such.

``ROUTE_CLASSES`` is keyed by ``"<METHOD> <path>"``, exactly as
:func:`live_route_keys` reads the app, plus ``"MOUNT <path>"`` for a mounted
sub-app. ``test_route_classification.py`` checks it against the live app in
both directions, so a new route without a class goes red.

The placement of the routes that need an admin today is provisional, marked
``# provisional`` below, until the operator and household roles split the
single admin bit (docs/testing.md §1.2).

The MCP mount is one route here and one ``HOUSEHOLD`` class, but its tools
are what touch data, so the isolation ledger tracks them one by one, as
``mcp.<tool>`` ids (:data:`MCP_TOOL_IDS`).
"""

import asyncio
import enum

from fastapi import FastAPI
from fastapi.routing import APIRoute
from starlette.routing import Mount, Route


class RouteClass(enum.StrEnum):
    PUBLIC = "public"
    SELF = "self"
    HOUSEHOLD = "household"
    HOUSEHOLD_ADMIN = "household_admin"
    OPERATOR = "operator"


P = RouteClass.PUBLIC
S = RouteClass.SELF
H = RouteClass.HOUSEHOLD
HA = RouteClass.HOUSEHOLD_ADMIN
OP = RouteClass.OPERATOR

#: The key of the MCP mount.
MCP_MOUNT: str = "MOUNT /mcp"

ROUTE_CLASSES: dict[str, RouteClass] = {
    # ---- outside /api
    "GET /openapi.json": P,
    "GET /docs": P,
    "GET /docs/oauth2-redirect": P,
    "GET /redoc": P,
    "GET /healthz": P,
    "GET /metrics": P,
    # OAuth discovery (RFC 9728, RFC 8414), at the site root while OAuth is on.
    "GET /.well-known/oauth-protected-resource/mcp": P,
    "GET /.well-known/oauth-protected-resource": P,
    "GET /.well-known/oauth-authorization-server/mcp": P,
    "GET /.well-known/oauth-authorization-server": P,
    "GET /.well-known/openid-configuration/mcp": P,
    "GET /.well-known/openid-configuration": P,
    MCP_MOUNT: H,
    # ---- auth and OAuth consent: no household
    "POST /api/auth/login": P,
    "POST /api/auth/logout": S,
    "GET /api/auth/me": S,
    "GET /api/auth/tokens": S,
    "POST /api/auth/tokens": S,
    "DELETE /api/auth/tokens/{token_id}": S,
    "GET /api/oauth/requests/{request_id}": S,
    "POST /api/oauth/requests/{request_id}/approve": S,
    "POST /api/oauth/requests/{request_id}/deny": S,
    "GET /api/oauth/grants": S,
    "DELETE /api/oauth/grants/{grant_id}": S,
    # ---- documents
    "POST /api/documents": H,
    "GET /api/documents": H,
    "GET /api/documents/deleted": H,
    "GET /api/documents/{document_id}": H,
    "GET /api/documents/{document_id}/markdown": H,
    "PATCH /api/documents/{document_id}": H,
    "DELETE /api/documents/{document_id}": H,
    "POST /api/documents/{document_id}/restore": H,
    "DELETE /api/documents/{document_id}/permanent": HA,  # provisional
    "POST /api/documents/{document_id}/extract": H,
    "POST /api/documents/{document_id}/verify": H,
    "GET /api/documents/{document_id}/original": H,
    "GET /api/documents/{document_id}/searchable.pdf": H,
    "GET /api/documents/{document_id}/thumbnail": H,
    # ---- notes
    "POST /api/notes": H,
    "PATCH /api/notes/{document_id}": H,
    "GET /api/notes/{document_id}/versions": H,
    "POST /api/notes/{document_id}/versions/{version_no}/restore": H,
    # ---- payments and spending
    "GET /api/documents/{document_id}/payment": H,
    "POST /api/payments/merge": H,
    "POST /api/payments/split": H,
    "GET /api/payments/duplicates": H,
    "GET /api/spending": H,
    "GET /api/spending/{chart_id}": H,
    "POST /api/spending": H,
    "PATCH /api/spending/{chart_id}": H,
    "DELETE /api/spending/{chart_id}": H,
    "GET /api/spending/{chart_id}/data": H,
    "GET /api/spending/{chart_id}/cell": H,
    "GET /api/spending/{chart_id}/footer/{bucket}": H,
    "POST /api/spending/preview": H,
    "POST /api/spending/draft": H,
    "GET /api/documents/{document_id}/spend-lines": H,
    "PUT /api/documents/{document_id}/spend-lines": H,
    "DELETE /api/documents/{document_id}/spend-lines": H,
    # ---- comments
    "GET /api/documents/{document_id}/comments": H,
    "POST /api/documents/{document_id}/comments": H,
    "PATCH /api/documents/{document_id}/comments/{comment_id}": H,
    "DELETE /api/documents/{document_id}/comments/{comment_id}": H,
    # ---- facets
    "GET /api/facets": H,
    "GET /api/facets/counts": H,
    "GET /api/facets/label-counts": H,
    "POST /api/facets": HA,  # provisional
    "POST /api/facets/{facet_key}/values": HA,  # provisional
    "PATCH /api/facets/{facet_key}/values/{value_key}": HA,  # provisional
    "POST /api/facets/{facet_key}/values/{value_key}/aliases": HA,  # provisional
    "POST /api/facets/{facet_key}/values/{value_key}/merge": HA,  # provisional
    "DELETE /api/facets/{facet_key}/values/{value_key}": HA,  # provisional
    "GET /api/documents/{document_id}/labels": H,
    "PUT /api/documents/{document_id}/labels": H,
    "GET /api/facet-suggestions": H,
    "POST /api/facet-suggestions/{suggestion_id}/accept": H,
    "POST /api/facet-suggestions/{suggestion_id}/dismiss": H,
    # ---- taxonomy
    "GET /api/kinds": H,
    "POST /api/kinds": H,
    "GET /api/senders": H,
    "PATCH /api/senders/{sender_id}": H,
    "GET /api/recipients": H,
    "GET /api/tags": H,
    "GET /api/projects": H,
    "POST /api/projects": H,  # provisional: admin today, member after the role split
    "GET /api/projects/{slug}": H,
    "PATCH /api/projects/{slug}": HA,  # provisional
    "DELETE /api/projects/{slug}": HA,  # provisional
    "GET /api/matters": H,
    "POST /api/matters": H,  # provisional: admin today, member after the role split
    "GET /api/matters/{slug}": H,
    "PATCH /api/matters/{slug}": HA,  # provisional
    "DELETE /api/matters/{slug}": HA,  # provisional
    # ---- saved views, jobs, held mail, events
    "GET /api/saved-views": H,
    "POST /api/saved-views": H,
    "PATCH /api/saved-views/{view_id}": H,
    "DELETE /api/saved-views/{view_id}": H,
    "POST /api/saved-views/reorder": H,
    "GET /api/jobs": H,
    "GET /api/jobs/task-names": H,
    "GET /api/held-emails": H,
    "GET /api/held-emails/{held_email_id}": H,
    "POST /api/held-emails/{held_email_id}/ingest": H,
    "POST /api/held-emails/{held_email_id}/dismiss": H,
    "GET /api/events": H,
    # ---- settings
    "GET /api/settings": S,
    "PUT /api/settings": S,
    "PUT /api/settings/appearance": S,
    "PUT /api/settings/ask-profile": S,
    "PUT /api/settings/kind-colors": S,
    "PUT /api/settings/notifications": S,
    "GET /api/settings/email-triage": H,
    "GET /api/settings/email-triage/recent-skips": H,
    "GET /api/settings/llm-backends": H,
    "PUT /api/settings/llm-backends/{surface}": OP,  # provisional
    "DELETE /api/settings/llm-backends/{surface}": OP,  # provisional
    # ---- ask
    "POST /api/ask": H,
    "GET /api/ask/threads": H,
    "GET /api/ask/threads/{thread_id}": H,
    "PATCH /api/ask/threads/{thread_id}": H,
    "DELETE /api/ask/threads/{thread_id}": H,
    # ---- admin
    "GET /api/admin/system": OP,  # provisional
    "GET /api/admin/architecture": OP,  # provisional
    "GET /api/admin/coverage": OP,  # provisional
    "GET /api/admin/users": OP,  # provisional
    "POST /api/admin/users": OP,  # provisional
    "PATCH /api/admin/users/{user_id}": OP,  # provisional
    "DELETE /api/admin/users/{user_id}": OP,  # provisional
    "PATCH /api/admin/recipients/{recipient_id}": HA,  # provisional
    "DELETE /api/admin/recipients/{recipient_id}": HA,  # provisional
    "POST /api/admin/recipients": HA,  # provisional
    "POST /api/admin/senders": HA,  # provisional
    "PATCH /api/admin/senders/{sender_id}": HA,  # provisional
    "DELETE /api/admin/senders/{sender_id}": HA,  # provisional
    "PATCH /api/admin/kinds/{slug}": HA,  # provisional
    "DELETE /api/admin/kinds/{slug}": HA,  # provisional
    "GET /api/admin/currencies": HA,  # provisional
    "POST /api/admin/currencies/normalize": HA,  # provisional
    "GET /api/admin/fx-rates": H,  # provisional: admin today, member after the role split
    "POST /api/admin/fx-rates": OP,  # provisional
}

#: Data surfaces that no HTTP route reaches on its own, each with what it is.
NON_HTTP_SURFACES: dict[str, str] = {
    "sse": "the live event stream's fan-out: one LISTEN connection, every client",
    "matching.recipient": "extraction resolving a recipient name to a recipient row",
    "matching.user": "extraction resolving a name or an email To: to a user",
    "money.pairing": "the payment views pairing documents into one payment",
    "dedup.sha256": "ingest returning the existing document for the same file bytes",
    "storage.purge": "permanent delete removing the stored original and derived files",
    "email.routing": "the email poll choosing which household a message files into",
    "worker.context": "a job working in its document's household and refusing another",
    "rls.catalog": "row-level security forced, with a policy, on every tenant table",
}

#: The MCP server's tools, each a surface of its own. Checked against the
#: live tool list by ``test_route_classification.py``.
MCP_TOOL_IDS: frozenset[str] = frozenset(
    f"mcp.{tool}"
    for tool in (
        "add_comment",
        "create_note",
        "get_document",
        "get_document_file",
        "get_library_context",
        "ingest_document",
        "library_stats",
        "list_kinds",
        "list_matters",
        "list_projects",
        "list_recipients",
        "list_senders",
        "list_tags",
        "money_query",
        "search_documents",
        "semantic_search",
        "update_document_metadata",
    )
)

#: Classes whose routes serve one household's data, and so must be isolated.
TENANT_CLASSES: frozenset[RouteClass] = frozenset({H, HA})


def keys_of_class(*classes: RouteClass) -> frozenset[str]:
    """The route keys in any of ``classes``."""
    return frozenset(key for key, cls in ROUTE_CLASSES.items() if cls in classes)


def tenant_surfaces() -> frozenset[str]:
    """Every id that must be isolated: tenant routes, MCP tools and non-HTTP surfaces.

    The MCP mount is replaced by its tools, which the ledger tracks one by one.
    """
    routes = keys_of_class(*TENANT_CLASSES) - {MCP_MOUNT}
    return routes | MCP_TOOL_IDS | frozenset(NON_HTTP_SURFACES)


def live_route_keys(app: FastAPI) -> list[str]:
    """Every route of ``app`` as a key, in route order, duplicates kept.

    ``HEAD`` and ``OPTIONS`` are left out: Starlette adds ``HEAD`` to every
    ``GET``. A route of a kind this does not know raises, so a new kind of
    route cannot pass unclassified.
    """
    keys: list[str] = []
    for route in app.routes:
        if isinstance(route, APIRoute | Route):
            methods = sorted((route.methods or set()) - {"HEAD", "OPTIONS"})
            keys.extend(f"{method} {route.path}" for method in methods)
        elif isinstance(route, Mount):
            keys.append(f"MOUNT {route.path}")
        else:
            raise TypeError(f"unclassifiable route {route!r} of type {type(route).__name__}")
    return keys


def live_mcp_tool_ids() -> frozenset[str]:
    """The MCP server's tools, as ``mcp.<tool>`` ids, read from the server itself."""
    from library.mcp_server import mcp

    tools = asyncio.run(mcp.list_tools())
    return frozenset(f"mcp.{tool.name}" for tool in tools)
