"""Every route of the live app, and every surface outside HTTP, in one class.

A route's class says whose data it serves, and so what isolation means for it:

- ``PUBLIC``: reachable without signing in. Holds no household's data.
- ``SELF``: the signed-in user's own account (who am I, sign out, tokens,
  OAuth consent, display preferences). Per user, not per household.
- ``HOUSEHOLD``: one household's data, for any member.
- ``HOUSEHOLD_ADMIN``: one household's data, for its admins only (rename,
  merge, delete of shared taxonomy, permanent delete, currencies), or for
  its owners only (export and erasure).
- ``OPERATOR``: the instance itself (system pages, user accounts, LLM
  backends, FX rates). For the operator, never a household member as such.

``ROUTE_CLASSES`` is keyed by ``"<METHOD> <path>"``, exactly as
:func:`live_route_keys` reads the app, plus ``"MOUNT <path>"`` for a mounted
sub-app. It is not a list of its own: it is the app's route policy
(``library.auth.route_policy``), each access mapped to its class
(:data:`CLASS_OF_ACCESS`). ``test_route_classification.py`` checks it against
the live app in both directions, so a new route without an entry goes red.

The MCP mount is one route here and one ``HOUSEHOLD`` class, but its tools
are what touch data, so the isolation ledger tracks them one by one, as
``mcp.<tool>`` ids (:data:`MCP_TOOL_IDS`).
"""

import asyncio
import enum

from fastapi import FastAPI
from fastapi.routing import APIRoute
from starlette.routing import Mount, Route

from library.auth.route_policy import ROUTE_POLICY, Access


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

#: Each access the route policy names, as an isolation class.
CLASS_OF_ACCESS: dict[Access, RouteClass] = {
    Access.PUBLIC: P,
    Access.SELF: S,
    Access.VIEWER: H,
    Access.MEMBER: H,
    Access.HOUSEHOLD_ADMIN: HA,
    Access.HOUSEHOLD_OWNER: HA,
    Access.OPERATOR: OP,
}

#: Every route's class, read from the app's own policy table, so the two
#: cannot drift (``library.auth.route_policy.ROUTE_POLICY``).
ROUTE_CLASSES: dict[str, RouteClass] = {
    f"{method} {path}": CLASS_OF_ACCESS[access] for (method, path), access in ROUTE_POLICY.items()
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
    "household.export": "the export job reading a household's rows and files into one zip",
    "household.erasure": "the erasure job deleting one household's rows, files and members",
    "llm.cap": "the AI spend cap: one household's month and ledger lock, never another's",
}

#: The MCP server's tools, each a surface of its own. Checked against the
#: live tool list by ``test_route_classification.py``.
MCP_TOOL_IDS: frozenset[str] = frozenset(
    f"mcp.{tool}"
    for tool in (
        "add_comment",
        "create_note",
        "documents_over_time",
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
