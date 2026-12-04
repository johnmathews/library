"""Who may call each route: one table, read by the gate and by the tests.

Every route of the app has exactly one :class:`Access` in
:data:`ROUTE_POLICY`, keyed by ``(method, path)`` as FastAPI registers it
(``path`` is the template, such as ``/api/documents/{document_id}``). The
``/api`` routes are checked by one dependency attached where the ``/api``
router is built (``library.auth.deps.enforce_route_policy``); a route missing
from the table is refused, so a new route is closed until it gets a line here.
The routes outside ``/api`` (``/healthz``, ``/metrics``, OAuth discovery, and
the operator's API docs) are listed too, so that the table is the whole app;
the docs check the operator themselves (``library.security_headers``).
The MCP mount is one entry, ``("MOUNT", "/mcp")``: its tools check the role
themselves (``library.mcp_server.HouseholdContext``).

Two notions, kept apart:

- **The operator** runs the instance: ``users.is_admin``, called
  ``is_operator`` in the API. It is not a household role and gives none.
- **A household role** is the caller's ``household_memberships.role`` in the
  household the request works in, ordered viewer < member < admin < owner
  (``HouseholdRole.at_least``).

The rule for the shared vocabulary (kinds, senders, recipients, tags, facets,
projects, matters): members create, household admins curate. Creating one,
by naming it on a document or with a create route, is ``MEMBER``; renaming,
merging and deleting one is ``HOUSEHOLD_ADMIN``. ``VIEWER`` routes only read,
or change what belongs to the caller alone (their Ask conversations and
saved views), or compute an answer without saving it.

``tests/isolation/route_classes.py`` derives the isolation harness's classes
from this table, and docs/admin.md §1.1.3 lists it; a test checks that list
against the table.
"""

import enum
from collections import Counter
from types import MappingProxyType
from typing import Final

from library.models import HouseholdRole


class Access(enum.StrEnum):
    """What a caller needs to reach a route."""

    #: No sign-in.
    PUBLIC = "public"
    #: Any signed-in user: their own account, in no household.
    SELF = "self"
    #: Any member of the household, a viewer included.
    VIEWER = "viewer"
    #: A member, admin or owner of the household: no viewer.
    MEMBER = "member"
    #: An admin or owner of the household.
    HOUSEHOLD_ADMIN = "household_admin"
    #: An owner of the household: exporting and erasing it.
    HOUSEHOLD_OWNER = "household_owner"
    #: The operator (``users.is_admin``), whatever their household role.
    OPERATOR = "operator"


#: The least household role each household-level access needs.
HOUSEHOLD_MINIMUM: Final[MappingProxyType[Access, HouseholdRole]] = MappingProxyType(
    {
        Access.VIEWER: HouseholdRole.VIEWER,
        Access.MEMBER: HouseholdRole.MEMBER,
        Access.HOUSEHOLD_ADMIN: HouseholdRole.ADMIN,
        Access.HOUSEHOLD_OWNER: HouseholdRole.OWNER,
    }
)

P = Access.PUBLIC
S = Access.SELF
V = Access.VIEWER
M = Access.MEMBER
HA = Access.HOUSEHOLD_ADMIN
HO = Access.HOUSEHOLD_OWNER
OP = Access.OPERATOR

_POLICY: dict[tuple[str, str], Access] = {
    # ---- outside /api: no household, no sign-in
    ("GET", "/healthz"): P,
    # Takes a bearer token when LIBRARY_METRICS_TOKEN is set, not a user.
    ("GET", "/metrics"): P,
    # The API docs, for the operator only; signed out they answer 404
    # (library.security_headers.docs_router).
    ("GET", "/openapi.json"): OP,
    ("GET", "/docs"): OP,
    ("GET", "/redoc"): OP,
    # OAuth discovery (RFC 9728, RFC 8414), at the site root while OAuth is on.
    ("GET", "/.well-known/oauth-protected-resource/mcp"): P,
    ("GET", "/.well-known/oauth-protected-resource"): P,
    ("GET", "/.well-known/oauth-authorization-server/mcp"): P,
    ("GET", "/.well-known/oauth-authorization-server"): P,
    ("GET", "/.well-known/openid-configuration/mcp"): P,
    ("GET", "/.well-known/openid-configuration"): P,
    # The MCP server: read tools for any member; its write tools need a member.
    ("MOUNT", "/mcp"): V,
    # ---- auth and OAuth consent: the user's own account
    ("POST", "/api/auth/login"): P,
    # The account's email and password (docs/accounts.md): proving an address,
    # and a forgotten password, need no sign-in; changing the password does.
    ("POST", "/api/auth/verify-email"): P,
    ("POST", "/api/auth/verify-email/resend"): P,
    ("POST", "/api/auth/forgot-password"): P,
    ("POST", "/api/auth/reset-password"): P,
    ("GET", "/api/auth/signup/config"): P,
    ("GET", "/api/auth/signup/challenge"): P,
    ("POST", "/api/auth/signup"): P,
    ("GET", "/api/legal/terms"): P,
    ("GET", "/api/legal/privacy"): P,
    ("POST", "/api/auth/logout"): S,
    ("GET", "/api/auth/me"): S,
    # Deleting your own account; the route refuses the last owner of a
    # household with other members, and the last operator.
    ("DELETE", "/api/auth/me"): S,
    ("POST", "/api/auth/password"): S,
    ("GET", "/api/auth/tokens"): S,
    ("POST", "/api/auth/tokens"): S,
    ("DELETE", "/api/auth/tokens/{token_id}"): S,
    ("GET", "/api/oauth/requests/{request_id}"): S,
    ("POST", "/api/oauth/requests/{request_id}/approve"): S,
    ("POST", "/api/oauth/requests/{request_id}/deny"): S,
    ("GET", "/api/oauth/grants"): S,
    ("DELETE", "/api/oauth/grants/{grant_id}"): S,
    # ---- households: yours, switching, and invites to one you are not in yet
    ("POST", "/api/auth/active-household"): S,
    ("GET", "/api/households"): S,
    ("POST", "/api/households"): S,
    ("POST", "/api/invites/preview"): S,
    ("POST", "/api/invites/accept"): S,
    # ---- the household worked in: its name, members and invites. Any member
    # reads its name and may leave; members (not viewers) list who else is in
    # it; admins rename it, manage members (an owner for owners and admins,
    # docs/admin.md §1.1.4) and invite.
    ("GET", "/api/household"): V,
    ("PATCH", "/api/household"): HA,
    ("POST", "/api/household/leave"): V,
    ("GET", "/api/household/members"): M,
    ("PATCH", "/api/household/members/{user_id}"): HA,
    ("DELETE", "/api/household/members/{user_id}"): HA,
    ("GET", "/api/household/invites"): HA,
    ("POST", "/api/household/invites"): HA,
    ("DELETE", "/api/household/invites/{invite_id}"): HA,
    # Only an owner exports the household or erases it, and an export is only
    # its exporter's (docs/admin.md §1.1.5).
    ("POST", "/api/household/export"): HO,
    ("GET", "/api/household/exports"): HO,
    ("GET", "/api/household/exports/{export_id}"): HO,
    ("GET", "/api/household/exports/{export_id}/download"): HO,
    ("DELETE", "/api/household"): HO,
    # The household's AI spend this month: any member but a viewer reads it.
    ("GET", "/api/household/ai-usage"): M,
    # The household's storage against its quota: any member but a viewer reads it.
    ("GET", "/api/household/storage"): M,
    # The household's PDF passwords: an admin replaces them and sees how many.
    ("GET", "/api/household/pdf-passwords"): HA,
    ("PUT", "/api/household/pdf-passwords"): HA,
    # The household's mail-in address: every member sees it, to forward mail
    # to it; an admin gives it a new one and sets whose mail it takes.
    ("GET", "/api/household/email"): V,
    ("POST", "/api/household/email/rotate"): HA,
    ("PUT", "/api/household/email/senders"): HA,
    # ---- documents
    ("POST", "/api/documents"): M,
    ("GET", "/api/documents"): V,
    ("GET", "/api/documents/deleted"): V,
    ("GET", "/api/documents/{document_id}"): V,
    ("GET", "/api/documents/{document_id}/markdown"): V,
    ("PATCH", "/api/documents/{document_id}"): M,
    ("DELETE", "/api/documents/{document_id}"): M,
    ("POST", "/api/documents/{document_id}/restore"): M,
    ("DELETE", "/api/documents/{document_id}/permanent"): HA,
    ("POST", "/api/documents/{document_id}/extract"): M,
    ("POST", "/api/documents/{document_id}/verify"): M,
    ("GET", "/api/documents/{document_id}/original"): V,
    ("GET", "/api/documents/{document_id}/searchable.pdf"): V,
    ("GET", "/api/documents/{document_id}/thumbnail"): V,
    # ---- notes
    ("POST", "/api/notes"): M,
    ("PATCH", "/api/notes/{document_id}"): M,
    ("GET", "/api/notes/{document_id}/versions"): V,
    ("POST", "/api/notes/{document_id}/versions/{version_no}/restore"): M,
    # ---- payments and spending
    ("GET", "/api/documents/{document_id}/payment"): V,
    ("POST", "/api/payments/merge"): M,
    ("POST", "/api/payments/split"): M,
    ("GET", "/api/payments/duplicates"): V,
    ("GET", "/api/spending"): V,
    ("GET", "/api/spending/{chart_id}"): V,
    ("POST", "/api/spending"): M,
    ("PATCH", "/api/spending/{chart_id}"): M,
    ("DELETE", "/api/spending/{chart_id}"): M,
    ("GET", "/api/spending/{chart_id}/data"): V,
    ("GET", "/api/spending/{chart_id}/cell"): V,
    ("GET", "/api/spending/{chart_id}/footer/{bucket}"): V,
    # An answer to an unsaved question: computed, never stored.
    ("POST", "/api/spending/preview"): V,
    ("POST", "/api/spending/draft"): V,
    ("GET", "/api/documents/{document_id}/spend-lines"): V,
    ("PUT", "/api/documents/{document_id}/spend-lines"): M,
    ("DELETE", "/api/documents/{document_id}/spend-lines"): M,
    # ---- comments
    ("GET", "/api/documents/{document_id}/comments"): V,
    ("POST", "/api/documents/{document_id}/comments"): M,
    ("PATCH", "/api/documents/{document_id}/comments/{comment_id}"): M,
    ("DELETE", "/api/documents/{document_id}/comments/{comment_id}"): M,
    # ---- facets: members create facets and values, household admins curate them
    ("GET", "/api/facets"): V,
    ("GET", "/api/facets/counts"): V,
    ("GET", "/api/facets/label-counts"): V,
    ("POST", "/api/facets"): M,
    ("POST", "/api/facets/{facet_key}/values"): M,
    ("PATCH", "/api/facets/{facet_key}/values/{value_key}"): HA,
    ("POST", "/api/facets/{facet_key}/values/{value_key}/aliases"): HA,
    ("POST", "/api/facets/{facet_key}/values/{value_key}/merge"): HA,
    ("DELETE", "/api/facets/{facet_key}/values/{value_key}"): HA,
    ("GET", "/api/documents/{document_id}/labels"): V,
    ("PUT", "/api/documents/{document_id}/labels"): M,
    ("GET", "/api/facet-suggestions"): V,
    ("POST", "/api/facet-suggestions/{suggestion_id}/accept"): M,
    ("POST", "/api/facet-suggestions/{suggestion_id}/dismiss"): M,
    # ---- taxonomy
    ("GET", "/api/kinds"): V,
    ("POST", "/api/kinds"): M,
    ("GET", "/api/senders"): V,
    # A sender's chart colour, not its name.
    ("PATCH", "/api/senders/{sender_id}"): M,
    ("GET", "/api/recipients"): V,
    ("GET", "/api/tags"): V,
    ("GET", "/api/projects"): V,
    ("POST", "/api/projects"): M,
    ("GET", "/api/projects/{slug}"): V,
    ("PATCH", "/api/projects/{slug}"): HA,
    ("DELETE", "/api/projects/{slug}"): HA,
    ("GET", "/api/matters"): V,
    ("POST", "/api/matters"): M,
    ("GET", "/api/matters/{slug}"): V,
    ("PATCH", "/api/matters/{slug}"): HA,
    ("DELETE", "/api/matters/{slug}"): HA,
    # ---- saved views: each user's own, in the household
    ("GET", "/api/saved-views"): V,
    ("POST", "/api/saved-views"): V,
    ("PATCH", "/api/saved-views/{view_id}"): V,
    ("DELETE", "/api/saved-views/{view_id}"): V,
    ("POST", "/api/saved-views/reorder"): V,
    # ---- jobs, held mail, events
    ("GET", "/api/jobs"): V,
    ("GET", "/api/jobs/task-names"): V,
    ("GET", "/api/held-emails"): V,
    ("GET", "/api/held-emails/{held_email_id}"): V,
    ("POST", "/api/held-emails/{held_email_id}/ingest"): M,
    ("POST", "/api/held-emails/{held_email_id}/dismiss"): M,
    ("GET", "/api/events"): V,
    # ---- settings: the user's own preferences, then the household's and instance's
    ("GET", "/api/settings"): S,
    ("PUT", "/api/settings"): S,
    ("PUT", "/api/settings/appearance"): S,
    ("PUT", "/api/settings/ask-profile"): S,
    ("PUT", "/api/settings/kind-colors"): S,
    ("PUT", "/api/settings/notifications"): S,
    ("GET", "/api/settings/email-triage"): V,
    ("GET", "/api/settings/email-triage/recent-skips"): V,
    ("GET", "/api/settings/llm-backends"): V,
    ("PUT", "/api/settings/llm-backends/{surface}"): OP,
    ("DELETE", "/api/settings/llm-backends/{surface}"): OP,
    ("GET", "/api/admin/llm-backends"): OP,
    # ---- ask: asking only reads (a viewer's Ask has no write tool), and the
    # conversations are the user's own
    ("POST", "/api/ask"): V,
    ("GET", "/api/ask/threads"): V,
    ("GET", "/api/ask/threads/{thread_id}"): V,
    ("PATCH", "/api/ask/threads/{thread_id}"): V,
    ("DELETE", "/api/ask/threads/{thread_id}"): V,
    # ---- admin: the instance
    ("GET", "/api/admin/system"): OP,
    ("GET", "/api/admin/architecture"): OP,
    ("GET", "/api/admin/coverage"): OP,
    ("GET", "/api/admin/users"): OP,
    ("POST", "/api/admin/users"): OP,
    ("PATCH", "/api/admin/users/{user_id}"): OP,
    ("DELETE", "/api/admin/users/{user_id}"): OP,
    # Every household's AI spend, and each household's monthly AI cap.
    ("GET", "/api/admin/ai-usage"): OP,
    ("PATCH", "/api/admin/households/{household_id}/ai-cap"): OP,
    # Every household's storage, and each household's storage quota.
    ("GET", "/api/admin/storage"): OP,
    ("PATCH", "/api/admin/households/{household_id}/storage-quota"): OP,
    # ---- admin: the household's vocabulary and currencies
    ("POST", "/api/admin/recipients"): M,
    ("PATCH", "/api/admin/recipients/{recipient_id}"): HA,
    ("DELETE", "/api/admin/recipients/{recipient_id}"): HA,
    ("POST", "/api/admin/senders"): M,
    ("PATCH", "/api/admin/senders/{sender_id}"): HA,
    ("DELETE", "/api/admin/senders/{sender_id}"): HA,
    ("PATCH", "/api/admin/kinds/{slug}"): HA,
    ("DELETE", "/api/admin/kinds/{slug}"): HA,
    ("GET", "/api/admin/currencies"): HA,
    ("POST", "/api/admin/currencies/normalize"): HA,
    # FX rates are instance-wide reference data: any member reads the status
    # of their household's currencies, the operator seeds a rate.
    ("GET", "/api/admin/fx-rates"): V,
    ("POST", "/api/admin/fx-rates"): OP,
}

#: Every route's access, keyed by ``(method, path)``. Read-only.
ROUTE_POLICY: Final[MappingProxyType[tuple[str, str], Access]] = MappingProxyType(_POLICY)


def access_counts() -> Counter[Access]:
    """How many routes need each access."""
    return Counter(ROUTE_POLICY.values())
