"""FastAPI application factory for the Library backend."""

import asyncio
import logging
import math
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from ipaddress import IPv4Network, IPv6Network
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.requests import HTTPConnection
from starlette.requests import Request as StarletteRequest
from starlette.types import ASGIApp, Message, Receive, Scope, Send

import library
from library import db, security_headers, telemetry
from library.accounts.signup import check_signup_or_refuse
from library.api import (
    admin,
    ask,
    auth,
    comments,
    demo,
    documents,
    events,
    facets,
    held_emails,
    households,
    jobs,
    matters,
    notes,
    oauth,
    payments,
    projects,
    saved_views,
    settings,
    spending,
    stats,
    taxonomy,
)
from library.auth.deps import (
    HOUSEHOLD_HEADER,
    HouseholdChanged,
    csrf_protect,
    current_user,
    enforce_route_policy,
    household_for_route,
)
from library.auth.ratelimit import OAUTH_LIMITS, client_key, limiter
from library.config import Settings, get_settings
from library.events_broker import EventsBroker
from library.ingest import StorageFullError
from library.jobs import job_app, procrastinate_conninfo
from library.llm import oauth as llm_oauth
from library.llm.metering import HouseholdBudgetExhausted
from library.mcp_rejected_log import McpRejectedLog
from library.mcp_server import build_mcp_auth, create_mcp_http_app, oauth_provider_of
from library.notes_service import NoteTooLargeError
from library.storage import refuse_legacy_storage

logger = logging.getLogger(__name__)

API_DESCRIPTION = """\
Self-hosted document archive. Upload scans and files, let OCR and Claude
extraction make them searchable, then find them again with full-text search
(Dutch and English stemming), filters, and downloads.

The REST API is a first-class product surface — everything the web app can
do is available here. See `docs/api.md` in the repository for the narrative
documentation.

Every `/api` endpoint except `POST /api/auth/login` requires authentication:
a session cookie (browsers) or an `Authorization: Bearer library_…` API
token (scripts, MCP). Cookie-authenticated state changes also need the
`X-CSRF-Token` header. See `docs/api.md` §1.9.
"""

OPENAPI_TAGS: list[dict[str, str]] = [
    {
        "name": "auth",
        "description": (
            "Login/logout (cookie sessions), the current user, and API-token "
            "management. Accounts are created with the `library user` CLI."
        ),
    },
    {
        "name": "households",
        "description": (
            "Your households and switching between them; the household you work "
            "in, its members and their roles; invites, and accepting one."
        ),
    },
    {
        "name": "documents",
        "description": (
            "Upload, search, read, edit, and soft-delete documents; download "
            "originals, searchable PDFs, and thumbnails."
        ),
    },
    {
        "name": "notes",
        "description": (
            "Author Markdown notes inside Library, edit them in place, and "
            "browse or restore their version history."
        ),
    },
    {
        "name": "comments",
        "description": (
            "Free-text, dated comments attached to an existing document; each "
            "edit re-queues embedding so /ask can find the document through it."
        ),
    },
    {
        "name": "taxonomy",
        "description": (
            "Kinds, senders, and tags with document counts — the valid values "
            "for the document list filters and metadata edits."
        ),
    },
    {
        "name": "projects",
        "description": (
            "Projects/collections grouping documents (many-to-many, "
            "soft-archive) with document counts — the values for the "
            "document `?project=` filter and membership edits."
        ),
    },
    {
        "name": "matters",
        "description": (
            "Business-matter categories grouping documents by subject "
            "(many-to-many, soft-archive) with document counts — the values "
            "for the document `?matter=` filter and membership edits."
        ),
    },
    {
        "name": "jobs",
        "description": "Visibility into the background processing queue (OCR, "
        "extraction, thumbnails).",
    },
    {
        "name": "held-emails",
        "description": (
            "Emails the mailbox poller held for review instead of auto-filing: "
            "list them, inspect the decision trace, ingest anyway, or dismiss."
        ),
    },
    {"name": "settings", "description": "Per-user display preferences."},
    {
        "name": "oauth",
        "description": (
            "The consent page and connected apps for MCP clients that sign in "
            "with OAuth (claude.ai, ChatGPT, Claude Code). Only when "
            "`LIBRARY_PUBLIC_BASE_URL` is set; otherwise these routes 404."
        ),
    },
    {
        "name": "ask",
        "description": (
            "Natural-language question answering over the archive: semantic "
            "retrieval + structured aggregation, answered with citations."
        ),
    },
]


# Path heads that belong to the backend, never the SPA. A request for an
# unknown path under these gets the normal JSON 404, not index.html.
_BACKEND_PREFIXES = frozenset(
    # "metrics" belongs here for the same reason as "healthz": without it the
    # SPA catch-all below answers a Prometheus scrape with index.html, which
    # is a 200 — so the scrape looks healthy while collecting nothing.
    # ".well-known" likewise: OAuth/MCP clients probe it for discovery
    # metadata, and must get a JSON 404 (or the real document), never a
    # 200 HTML page they would try to parse.
    {"api", "mcp", ".well-known", "healthz", "metrics", "docs", "redoc", "openapi.json"}
)

#: Where the MCP app is mounted. Starlette's Mount only matches below it.
MCP_MOUNT_PATH: str = "/mcp"


class SlashlessMcpPath:
    """ASGI middleware: serve ``/mcp`` exactly as ``/mcp/``, for every method.

    Clients are configured with the URL users paste, and both vendors' docs
    show it without a trailing slash. Without this, ``/mcp`` misses the mount:
    the router answers a redirect (or, with the SPA's GET-only catch-all
    registered, a 405), and a redirect is no fix either, because MCP clients
    do not reliably re-send a POST body across one. Rewriting the path before
    routing makes the two spellings one endpoint.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] == MCP_MOUNT_PATH:
            scope = {
                **scope,
                "path": f"{MCP_MOUNT_PATH}/",
                "raw_path": f"{MCP_MOUNT_PATH}/".encode(),
            }
        await self.app(scope, receive, send)


class RefuseSystemRole:
    """ASGI middleware: the api never uses the system role (docs/adr/0002).

    Every request, its background tasks and the MCP mount included, and the
    lifespan run inside :func:`db.refusing_system_role`, where asking for the
    ``BYPASSRLS`` role raises :class:`db.SystemRoleRefusedError` and is
    recorded. Lookups across households go through ``SECURITY DEFINER``
    functions on the app role instead; the worker and the CLI keep the
    system role.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        with db.refusing_system_role():
            await self.app(scope, receive, send)


def warn_if_system_url_given(settings: Settings) -> None:
    """Warn that the api ignores ``LIBRARY_SYSTEM_DATABASE_URL`` when it is set.

    Not a refusal: a host that still passes it would otherwise lose its api
    on the deploy that stops using it. Take it out of the api's environment.
    """
    if settings.system_database_url != settings.database_url:
        logger.warning(
            "LIBRARY_SYSTEM_DATABASE_URL is set, and the api ignores it: only the worker and "
            "the CLI use the system role. Remove it from the api's environment "
            "(docs/deployment.md §1.1.1)."
        )


#: Routes whose ``422`` leaves out what was sent: secrets, and bodies too large to echo.
_INPUT_HIDDEN_ON_422: frozenset[str] = households.INPUT_HIDDEN_ON_422 | ask.INPUT_HIDDEN_ON_422


#: Room in an MCP request body beyond an upload's base64: the JSON-RPC envelope,
#: the filename and the source note.
MCP_BODY_HEADROOM_BYTES: int = 1024 * 1024


def mcp_body_cap(max_upload_bytes: int) -> int:
    """The largest MCP request body accepted, in bytes.

    ``ingest_document`` carries a file of up to ``max_upload_bytes`` as base64,
    which is 4/3 of its size, inside a JSON-RPC body:
    ``ceil(max_upload_bytes * 4/3)`` plus :data:`MCP_BODY_HEADROOM_BYTES`.
    """
    return math.ceil(max_upload_bytes * 4 / 3) + MCP_BODY_HEADROOM_BYTES


class BodyCap:
    """ASGI wrapper: refuse a request body over ``cap()`` bytes with ``413``.

    A declared ``Content-Length`` over the cap is refused before anything is
    read. A body without one (chunked) is counted as it arrives. It is never
    buffered here, so an unauthenticated caller cannot make the api hold a
    large body that the bearer check would have refused unread. Once the
    count passes the cap the app is told the client went away, whatever it
    answers is dropped, and the caller gets the ``413``. Without the cap a
    caller could stream a body of any size into the JSON parser.
    """

    def __init__(self, app: ASGIApp, cap: Callable[[], int]) -> None:
        self.app = app
        self.cap = cap

    @staticmethod
    def _too_large(cap: int) -> JSONResponse:
        return JSONResponse(
            {"detail": f"The request body is larger than this server accepts ({cap} bytes)."},
            status_code=413,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cap = self.cap()
        declared = StarletteRequest(scope).headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > cap:
            await self._too_large(cap)(scope, receive, send)
            return

        received = 0
        over = False
        started = False

        async def counted_receive() -> Message:
            nonlocal received, over
            if over:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > cap:
                    over = True
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if over:
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, guarded_send)
        except Exception:
            if not over:
                raise
        if over and not started:
            await self._too_large(cap)(scope, receive, send)


class McpBodyCap(BodyCap):
    """The ``/mcp`` mount's :class:`BodyCap`: :func:`mcp_body_cap` of the upload limit."""

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app, lambda: mcp_body_cap(get_settings().max_upload_bytes))


class AskBodyCap:
    """ASGI middleware: :class:`BodyCap` at ``ask.ASK_BODY_CAP_BYTES`` on ``POST /api/ask`` only.

    Every other request passes untouched. The cap is read per request, so a
    test can lower it.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.capped = BodyCap(app, lambda: ask.ASK_BODY_CAP_BYTES)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == "/api/ask":
            await self.capped(scope, receive, send)
            return
        await self.app(scope, receive, send)


class OAuthRateLimit:
    """ASGI middleware: throttle the OAuth endpoints listed in ``OAUTH_LIMITS``.

    ``/mcp/token``, ``/mcp/register`` and ``/mcp/revoke`` count ``POST``;
    ``/mcp/authorize`` counts ``GET`` and ``POST``, because each call parks a
    pending authorization-request row. All are reachable from the internet
    without a proxy login (the Access bypass in docs/mcp.md §1.6), so every
    request counts per client key (``library.auth.ratelimit.client_key``).
    Over the limit: ``429`` with ``Retry-After`` and a JSON body, before the
    request reaches the OAuth provider. Installed inside ``SlashlessMcpPath``
    and outside the mount, so it matches the full ``/mcp/...`` path; the
    limits apply even when OAuth is off (the routes then 404, and the count
    is harmless).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = OAUTH_LIMITS.get(scope["path"]) if scope["type"] == "http" else None
        if limit is not None and scope["method"] in limit.methods:
            settings = get_settings()
            key = client_key(
                HTTPConnection(scope),
                settings.trusted_client_ip_header,
                settings.trusted_proxy_cidrs,
            )
            wait = limiter.hit(f"oauth:{scope['path']}", key, limit.requests, limit.window_seconds)
            if wait:
                response = JSONResponse(
                    {
                        "error": "slow_down",
                        "error_description": "too many requests; retry later",
                    },
                    status_code=429,
                    headers={"Retry-After": str(wait), "Cache-Control": "no-store"},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def warn_if_no_public_base_url(public_base_url: str | None) -> None:
    """Log a startup warning when document deep-links are disabled.

    Pushover notifications only link back to a document when
    LIBRARY_PUBLIC_BASE_URL is set (see notifications.py). When it is unset
    the feature silently no-ops, which looks like a bug ("my notifications
    have no link") — so we say so loudly, once, at startup.
    """
    if not public_base_url:
        logger.warning(
            "LIBRARY_PUBLIC_BASE_URL is unset — Pushover notifications will not "
            "include a link to the document. Set it to the web app's public URL "
            "(e.g. https://library.example.com) to enable deep-links."
        )


def warn_if_oauth_without_client_ip_header(*, oauth_on: bool, trusted_header: str | None) -> None:
    """Log a startup warning when MCP OAuth runs without a client-IP header.

    The login and OAuth-endpoint rate limits key on the client. Behind
    cloudflared and Traefik the socket peer is the proxy for every caller, so
    without LIBRARY_TRUSTED_CLIENT_IP_HEADER all callers share one bucket and
    one stranger exhausting it blocks every connector's token refresh.
    """
    if oauth_on and not trusted_header:
        logger.warning(
            "MCP OAuth is on but LIBRARY_TRUSTED_CLIENT_IP_HEADER is unset: behind a "
            "reverse proxy every client shares one rate-limit bucket. Set it to the "
            "proxy's client-IP header (e.g. CF-Connecting-IP behind cloudflared), and "
            "LIBRARY_TRUSTED_PROXY_CIDRS to the network the proxy connects from."
        )


def warn_if_client_ip_header_without_proxies(
    trusted_header: str | None, trusted_proxies: Sequence[IPv4Network | IPv6Network]
) -> None:
    """Log a startup warning when the client-IP header is set but cannot count.

    The header is honoured only from a peer inside LIBRARY_TRUSTED_PROXY_CIDRS
    (``library.auth.ratelimit.client_key``). With the header named and no
    networks, nobody is trusted, so the header is ignored and every client
    behind the proxy shares the proxy's bucket. That is the safe reading of a
    half-done configuration, but it is a change for a deployment that set only
    the header, so say so loudly.
    """
    if trusted_header and not trusted_proxies:
        logger.warning(
            "LIBRARY_TRUSTED_CLIENT_IP_HEADER=%s is ignored because "
            "LIBRARY_TRUSTED_PROXY_CIDRS is empty: rate limits key on the socket peer, so "
            "behind a reverse proxy every client shares one bucket. Set "
            "LIBRARY_TRUSTED_PROXY_CIDRS to the network the proxy connects from "
            "(docs/deployment.md §1.5.1).",
            trusted_header,
        )


async def check_db_roles_or_refuse(settings: Settings) -> db.DbRole | None:
    """Run the database role check at startup; log its refusal before raising it.

    The api must not serve a request when row-level security would bind
    nothing (:func:`db.check_database_roles`, docs/deployment.md §1.1.3). Only
    the app role is checked: the api does not use the system role. The
    refusal is logged on its own line, so it reads plainly above the
    traceback uvicorn prints as it exits.
    """
    try:
        return await db.check_database_roles(settings, system_role=False)
    except db.DatabaseRoleError as error:
        logger.critical("%s", error)
        raise


class HashedStaticFiles(StaticFiles):
    """Vite's content-hashed bundles under /assets never change: cache forever."""

    def file_response(self, *args: object, **kwargs: object) -> Response:
        response = super().file_response(*args, **kwargs)  # type: ignore[arg-type]
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def _mount_spa(app: FastAPI, dist: Path) -> None:
    """Serve the built Vue SPA (production mode — see docs/deployment.md §1.3).

    /assets (content-hashed) is served immutable; every other non-backend
    path serves the real file when one exists (manifest, icons, favicon)
    and falls back to index.html (no-cache, so deploys take effect) for
    client-side routes like /documents/42.
    """
    dist = dist.resolve()
    index_file = dist / "index.html"
    app.mount("/assets", HashedStaticFiles(directory=dist / "assets"), name="spa-assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        head = path.split("/", 1)[0]
        if head in _BACKEND_PREFIXES:
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (dist / path).resolve() if path else None
        if (
            candidate is not None
            and candidate.is_relative_to(dist)  # no traversal out of dist
            and candidate.is_file()
        ):
            return FileResponse(candidate)
        return FileResponse(index_file, headers={"Cache-Control": "no-cache"})


def _configure_telemetry_from_settings(settings: Settings) -> None:
    """Install the OTel MeterProvider from configuration, at startup.

    Called from the lifespan rather than at import so that tests and CLI entry
    points that merely import the app do not install a global provider. It is
    idempotent, so a second app instance in the same process is harmless.
    """
    from library.telemetry import configure_telemetry

    configure_telemetry(
        service_name="library",
        service_version=library.__version__,
        prometheus_enabled=settings.otel_metrics_enabled,
        otlp_endpoint=settings.otel_exporter_otlp_endpoint,
        otlp_headers=settings.otel_exporter_otlp_headers,
        export_interval_ms=settings.otel_metric_export_interval_ms,
    )


def claude_credential_status(settings: Settings) -> tuple[str, str] | None:
    """``(status, detail)`` for the subscription credentials, or ``None`` where
    OAuth is not in play. The one check behind both /healthz and the
    ``library_claude_credentials_healthy`` gauge, so the alert and the health
    endpoint cannot disagree.

    Only meaningful where subscription credentials are actually in play. A dead
    refresh token cannot self-heal — it needs a human — and without this the
    symptom is every question failing while /healthz says "ok".

    Keyed on the credentials *existing*, not on the configured backend. The
    live backend is an instance setting resolved from the database
    (library.llm.backends), and both callers are deliberately DB-free — so
    reading `settings.ask_llm_backend` reported on the environment default
    while the toggle said otherwise, and the alarm stayed silent for exactly
    the deployments that enabled the backend through the UI. Presence is the
    right trigger anyway: credentials on disk are there to be used, and the
    write-time guard means a surface cannot be switched to `subscription`
    without them.
    """
    from library.llm.oauth import credentials_path, token_health

    if (
        credentials_path(settings.claude_config_dir).exists()
        or settings.ask_llm_backend == "subscription"
    ):
        return token_health(settings.claude_config_dir, settings.claude_host_config_dir)
    return None


def _read_credential_status() -> str | None:
    credentials = claude_credential_status(get_settings())
    return None if credentials is None else credentials[0]


def create_app() -> FastAPI:
    """Build and return the Library FastAPI application.

    Reads two settings at construction: ``frontend_dist`` (whether to serve
    the SPA) and ``public_base_url`` (whether /mcp is also an OAuth server).
    Everything else is read per request or in the lifespan.
    """
    # Built per app instance: the MCP ASGI app's session manager is created
    # and torn down by its lifespan, which we run inside our own so the
    # mounted /mcp transport shares the application's lifetime. The auth is
    # per instance too: OAuth is on only when public_base_url says where
    # this server is reachable (see library.mcp_server.build_mcp_auth).
    mcp_auth = build_mcp_auth(get_settings())
    mcp_http = create_mcp_http_app(mcp_auth)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Open the Procrastinate connection (so defer() works), start the
        process-wide SSE events broker (one shared Postgres LISTEN connection
        fanned out to all clients), and run the mounted MCP app's lifespan."""
        settings = get_settings()
        warn_if_no_public_base_url(settings.public_base_url)
        warn_if_oauth_without_client_ip_header(
            oauth_on=oauth_provider_of(mcp_auth) is not None,
            trusted_header=settings.trusted_client_ip_header,
        )
        warn_if_client_ip_header_without_proxies(
            settings.trusted_client_ip_header, settings.trusted_proxy_cidrs
        )
        _configure_telemetry_from_settings(settings)
        warn_if_system_url_given(settings)
        app.state.db_role = await check_db_roles_or_refuse(settings)
        await check_signup_or_refuse(settings)  # docs/accounts.md §1.7
        refuse_legacy_storage()  # docs/deployment.md §1.7.4
        telemetry.observe_claude_credentials(_read_credential_status)
        # In this process, not the worker: the refresh-token rejection flag that
        # turns health unhealthy is process memory (library.llm.oauth).
        credentials_check = (
            asyncio.create_task(
                llm_oauth.keep_fresh(
                    settings.claude_config_dir, settings.claude_credentials_check_interval_s
                )
            )
            if settings.claude_credentials_check_interval_s > 0
            else None
        )
        broker = EventsBroker(procrastinate_conninfo(settings.database_url))
        await broker.start()
        app.state.events_broker = broker
        try:
            async with job_app.open_async(), mcp_http.lifespan(mcp_http):
                yield
        finally:
            if credentials_check is not None:
                credentials_check.cancel()
            await broker.stop()
            # Last: the pooled connections belong to this event loop.
            await db.dispose_engine()

    app = FastAPI(
        title="Library",
        version=library.__version__,
        description=API_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        lifespan=lifespan,
        # Served by security_headers.docs_router, for the operator only.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    # The consent API (api/oauth.py) answers for this provider, so the
    # issuer it puts on the redirect is the one the metadata advertises.
    setattr(app.state, oauth.APP_STATE_KEY, oauth_provider_of(mcp_auth))

    @app.exception_handler(HouseholdBudgetExhausted)
    async def household_budget_exhausted(
        request: StarletteRequest, exc: HouseholdBudgetExhausted
    ) -> JSONResponse:
        """A household over its monthly or daily AI cap: ``429`` with a code the client can act on.

        Raised by ``library.llm.metering`` before any model call, from Ask and
        chart drafting (docs/llm-backends.md §9.3). ``detail`` is the message,
        as every other error's is.
        """
        return JSONResponse(
            {"detail": str(exc), "code": HouseholdBudgetExhausted.code}, status_code=429
        )

    @app.exception_handler(StorageFullError)
    async def household_storage_full(
        request: StarletteRequest, exc: StorageFullError
    ) -> JSONResponse:
        """A household at its storage quota: ``403`` with a code the client can act on.

        Raised by ``library.ingest.require_room`` before a new file is stored, from
        uploads and notes (docs/admin.md §1.1.7). Nothing was stored.
        """
        return JSONResponse({"detail": str(exc), "code": StorageFullError.code}, status_code=403)

    @app.exception_handler(NoteTooLargeError)
    async def note_too_large(request: StarletteRequest, exc: NoteTooLargeError) -> JSONResponse:
        """A note body over the upload limit: ``413``, as an upload over it is."""
        return JSONResponse({"detail": str(exc)}, status_code=413)

    @app.exception_handler(RequestValidationError)
    async def request_validation_failed(
        request: StarletteRequest, exc: RequestValidationError
    ) -> Response:
        """FastAPI's ``422``, without what was sent on a route whose body is a secret.

        For a route named in ``households.INPUT_HIDDEN_ON_422`` or
        ``ask.INPUT_HIDDEN_ON_422`` each error keeps its ``loc``, ``msg``,
        ``type`` and ``ctx`` but loses ``input``, so a refused PDF password list
        is never echoed back (docs/api.md §1.26.7), nor a refused Ask image.
        """
        route = request.scope.get("route")
        if getattr(route, "name", None) not in _INPUT_HIDDEN_ON_422:
            return await request_validation_exception_handler(request, exc)
        errors = [
            {key: value for key, value in error.items() if key != "input"} for error in exc.errors()
        ]
        return JSONResponse({"detail": jsonable_encoder(errors)}, status_code=422)

    @app.exception_handler(HouseholdChanged)
    async def household_changed(request: StarletteRequest, exc: HouseholdChanged) -> JSONResponse:
        """A write from a page showing another household: ``409`` before any work.

        Raised by ``auth.deps.refuse_stale_write`` (docs/api.md §1.9.5). The
        ``code`` tells the web app to reload; ``X-Library-Household`` names the
        household the session works in now.
        """
        return JSONResponse(
            {"detail": str(exc), "code": HouseholdChanged.code},
            status_code=409,
            headers={HOUSEHOLD_HEADER: str(exc.household_id)},
        )

    # Auth gate, CSRF and the route policy for the whole /api surface,
    # attached at include level so future routers are protected by default.
    # current_user runs first: anonymous requests get 401, not a confusing
    # CSRF 403. enforce_route_policy then checks what the route needs
    # (auth/route_policy.py, docs/admin.md §1.1.3), and refuses a route the
    # table does not list.
    api_router = APIRouter(
        prefix="/api",
        dependencies=[
            Depends(current_user),
            Depends(csrf_protect),
            Depends(enforce_route_policy),
        ],
    )
    # Every data route works in one household (docs/architecture.md §1.5.2):
    # household_for_route runs after current_user and hands the household to
    # the request's database session. A router added here gets it by default.
    # The operator's routes are the one exception: they need no household, so
    # an operator in none still reaches them, and sees no household's rows.
    household_router = APIRouter(dependencies=[Depends(household_for_route)])
    household_router.include_router(documents.router)
    household_router.include_router(notes.router)
    household_router.include_router(payments.router)
    household_router.include_router(spending.router)
    household_router.include_router(stats.router)
    household_router.include_router(comments.router)
    household_router.include_router(facets.router)
    household_router.include_router(taxonomy.router)
    household_router.include_router(projects.router)
    household_router.include_router(matters.router)
    household_router.include_router(saved_views.router)
    household_router.include_router(jobs.router)
    household_router.include_router(held_emails.router)
    household_router.include_router(events.router)
    household_router.include_router(settings.router)
    household_router.include_router(ask.router)
    household_router.include_router(households.router)
    # Admin surface: household-admin routes and the operator's, each as the
    # route policy says (enforce_route_policy, above).
    household_router.include_router(admin.router)
    api_router.include_router(household_router)
    # Without a household: the account itself (who am I, sign out, API
    # tokens) and OAuth consent, so a user who has no household, or has not
    # chosen one, can still see who they are and sign out.
    api_router.include_router(auth.router)
    api_router.include_router(oauth.router)
    # Also without a household: listing and creating your households, and
    # opening or accepting an invite to one you are not in yet.
    api_router.include_router(households.account_router)
    # And your own preferences, which are per person, not per household.
    api_router.include_router(settings.preferences_router)
    app.include_router(api_router)
    # Login is the only unauthenticated /api route (and is CSRF-exempt: the
    # session doesn't exist yet, and the password itself proves intent).
    app.include_router(auth.login_router, prefix="/api")
    # The demo login sits beside it, for the same reason: the visitor has no
    # session yet (api/demo.py).
    app.include_router(demo.router, prefix="/api")
    app.include_router(security_headers.docs_router)

    @app.get(
        "/metrics",
        include_in_schema=False,
        dependencies=[Depends(security_headers.require_metrics_token)],
    )
    def metrics_endpoint() -> Response:
        """Prometheus scrape target. Open unless ``LIBRARY_METRICS_TOKEN`` is set.

        Returns 404 when metrics are disabled rather than an empty 200: an
        empty exposition is indistinguishable from "the app is running and
        recording nothing", and a scrape that silently collects zero series is
        the failure this endpoint exists to make visible.

        Deliberately carries no per-user or per-document labels — see the
        cardinality and privacy notes in `library.telemetry`.
        """
        if not get_settings().otel_metrics_enabled:
            raise HTTPException(status_code=404, detail="metrics are not enabled")
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/healthz")
    def healthz(request: Request) -> dict[str, str | dict[str, bool] | None]:
        """Container healthcheck: no auth, no database access.

        ``git_sha`` is the commit baked into the image at build time (CI's
        ``--build-arg GIT_SHA``); ``None`` in dev / unbuilt contexts. Exposed
        here, unauthenticated, so a deploy can be verified with a single curl:
        compare it to the commit CI promoted (see docs/deployment.md).

        ``db_role`` is the app role the lifespan's startup check read
        (:func:`check_db_roles_or_refuse`), so this endpoint still queries
        nothing. A running api reports it as neither superuser nor
        ``BYPASSRLS``, or the check refused to start it; ``None`` only when
        ``unsafe_skip_db_role_check`` let it start without reaching the
        database.

        The ``*_detail`` fields name files and errors on this host, so only a
        caller on this machine gets them (``security_headers.is_loopback_caller``).
        """
        settings = get_settings()
        local = security_headers.is_loopback_caller(request)
        role: db.DbRole | None = getattr(app.state, "db_role", None)
        payload: dict[str, str | dict[str, bool] | None] = {
            "status": "ok",
            "version": library.__version__,
            "git_sha": settings.git_sha,
            "db_role": None if role is None else {"super": role.super, "bypassrls": role.bypassrls},
        }
        credentials = claude_credential_status(settings)
        if credentials is not None:
            status, detail = credentials
            payload["claude_credentials"] = status
            if local:
                payload["claude_credentials_detail"] = detail
            if status != "healthy":
                payload["status"] = "degraded"
        # The photo OCR weights (GH #109). They ship in the image under
        # models/ocr/, but a file read at run time from inside the image needs
        # a Dockerfile COPY to actually be there, and this is the class of
        # absence that otherwise stays invisible: photo.get_engine() is lazy
        # and lru_cached, so a deploy with no weights passes every healthcheck
        # and only fails on the first JPEG/PNG/HEIC someone uploads, hours
        # later, one document at a time. Report it at deploy time instead.
        #
        # Existence only, never checksums — ~13 MB of hashing does not belong
        # on an unauthenticated endpoint polled every 10 seconds by the
        # container healthcheck. `scripts/fetch_ocr_models.py --check` is the
        # checksum-verifying counterpart, and compose-smoke runs it.
        from library.ocr.weights import missing_models

        missing = missing_models()
        payload["ocr_models"] = "missing" if missing else "ok"
        if missing:
            if local:
                payload["ocr_models_detail"] = "not found: " + ", ".join(
                    str(model.path) for model in missing
                )
            payload["status"] = "degraded"
        return payload

    # MCP server: bearer-authenticated tools at /mcp/ — see docs/mcp.md.
    # Auth is enforced inside the mounted app (FastMCP bearer middleware
    # running our verifiers), not by the /api dependencies; with OAuth on,
    # /mcp/authorize, /mcp/token, /mcp/register and /mcp/revoke live in the
    # mount too. /mcp without the slash is rewritten onto the mount before
    # routing.
    # McpRejectedLog logs why a 4xx (not 401) was answered: the 400 a client on a
    # newer MCP revision gets on its first request (docs/mcp.md 1.2).
    # McpBodyCap answers 413 to a body over the cap (docs/mcp.md §1.4).
    app.mount(MCP_MOUNT_PATH, McpBodyCap(McpRejectedLog(mcp_http)))
    # Added first = innermost: the slash rewrite (added next, outer) runs
    # before it, and it sees the path the mount will route on.
    app.add_middleware(OAuthRateLimit)
    app.add_middleware(AskBodyCap)
    app.add_middleware(SlashlessMcpPath)
    # OAuth discovery (RFC 9728 / RFC 8414) at the site root, where clients
    # look for it; none when OAuth is off, so /.well-known/* stays a JSON 404.
    # Before the SPA's catch-all below, which would otherwise shadow them.
    app.router.routes.extend(mcp_auth.get_well_known_routes())

    # Production frontend: when a built SPA is present (the Docker
    # image bakes it into /app/frontend/dist), serve it from this process.
    # Registered last, so every /api, /mcp, /healthz and /docs route above
    # wins; without a build (dev: Vite proxies /api) nothing is mounted.
    dist = get_settings().frontend_dist
    if (dist / "index.html").is_file():
        _mount_spa(app, dist)
    # Around everything but the headers: nothing the api runs, the lifespan
    # included, may use the system role (docs/adr/0002). The headers touch no
    # database, and pass the lifespan straight through to this.
    app.add_middleware(RefuseSystemRole)
    # Outermost, so every answer gets the headers, a 429 from above included.
    app.add_middleware(
        security_headers.SecurityHeaders,
        script_hashes=security_headers.spa_script_hashes(dist),
    )

    return app
