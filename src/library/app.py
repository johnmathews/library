"""FastAPI application factory for the Library backend."""

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from ipaddress import IPv4Network, IPv6Network
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send

import library
from library import db, telemetry
from library.api import (
    admin,
    ask,
    auth,
    comments,
    documents,
    events,
    facets,
    held_emails,
    jobs,
    matters,
    notes,
    oauth,
    payments,
    projects,
    saved_views,
    settings,
    spending,
    taxonomy,
)
from library.auth.deps import csrf_protect, current_household, current_user, require_admin
from library.auth.ratelimit import OAUTH_LIMITS, client_key, limiter
from library.config import Settings, get_settings
from library.events_broker import EventsBroker
from library.jobs import job_app, procrastinate_conninfo
from library.llm import oauth as llm_oauth
from library.mcp_rejected_log import McpRejectedLog
from library.mcp_server import build_mcp_auth, create_mcp_http_app, oauth_provider_of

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


#: How long the startup role probe waits for the database before giving up.
DB_ROLE_PROBE_TIMEOUT_S: float = 5.0


async def probe_db_role() -> db.DbRole | None:
    """Read, once at startup, what kind of role the api connects as.

    ``/healthz`` reports the answer as ``db_role``. A superuser or a
    ``BYPASSRLS`` role is logged as a warning and nothing more: a deployment
    still on the owner role must keep serving until its operator gives the
    app ``library_app`` (docs/deployment.md §1.1.1). ``None`` when the
    database cannot be reached in time, also logged; the app starts anyway,
    as the events broker does.
    """
    try:
        role = await asyncio.wait_for(
            db.connected_role(db.get_engine()), timeout=DB_ROLE_PROBE_TIMEOUT_S
        )
    except Exception:
        logger.warning(
            "could not read the database role at startup; /healthz reports db_role null",
            exc_info=True,
        )
        return None
    if role.super or role.bypassrls:
        logger.warning(
            "the api connects to the database as a %s, so row-level security will not "
            "apply to it. Connect as library_app (docs/deployment.md §1.1.1).",
            "superuser" if role.super else "BYPASSRLS role",
        )
    return role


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
        app.state.db_role = await probe_db_role()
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
    )
    # The consent API (api/oauth.py) answers for this provider, so the
    # issuer it puts on the redirect is the one the metadata advertises.
    setattr(app.state, oauth.APP_STATE_KEY, oauth_provider_of(mcp_auth))

    # Auth gate + CSRF for the whole /api surface, attached at include level
    # so future routers are protected by default. current_user runs first:
    # anonymous requests get 401, not a confusing CSRF 403.
    api_router = APIRouter(
        prefix="/api", dependencies=[Depends(current_user), Depends(csrf_protect)]
    )
    # Every data route works in one household (docs/architecture.md §1.5.2):
    # current_household runs after current_user and hands the household to the
    # request's database session. A router added here gets it by default.
    # Nothing filters by household yet, so any member still sees the whole
    # library (§1.5.1).
    household_router = APIRouter(dependencies=[Depends(current_household)])
    household_router.include_router(documents.router)
    household_router.include_router(notes.router)
    household_router.include_router(payments.router)
    household_router.include_router(spending.router)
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
    # Admin surface: additionally gated by require_admin (which layers on the
    # already-attached current_user, so anon → 401, non-admin → 403).
    household_router.include_router(admin.router, dependencies=[Depends(require_admin)])
    api_router.include_router(household_router)
    # Without a household: the account itself (who am I, sign out, API
    # tokens) and OAuth consent, so a user who has no household, or has not
    # chosen one, can still see who they are and sign out.
    api_router.include_router(auth.router)
    api_router.include_router(oauth.router)
    app.include_router(api_router)
    # Login is the only unauthenticated /api route (and is CSRF-exempt: the
    # session doesn't exist yet, and the password itself proves intent).
    app.include_router(auth.login_router, prefix="/api")

    @app.get("/metrics", include_in_schema=False)
    def metrics_endpoint() -> Response:
        """Prometheus scrape target. Unauthenticated, like /healthz.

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
    def healthz() -> dict[str, str | dict[str, bool] | None]:
        """Container healthcheck: no auth, no database access.

        ``git_sha`` is the commit baked into the image at build time (CI's
        ``--build-arg GIT_SHA``); ``None`` in dev / unbuilt contexts. Exposed
        here, unauthenticated, so a deploy can be verified with a single curl:
        compare it to the commit CI promoted (see docs/deployment.md).

        ``db_role`` is what the lifespan's one startup probe read
        (:func:`probe_db_role`), so this endpoint still queries nothing.
        """
        settings = get_settings()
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
    app.mount(MCP_MOUNT_PATH, McpRejectedLog(mcp_http))
    # Added first = innermost: the slash rewrite (added next, outer) runs
    # before it, and it sees the path the mount will route on.
    app.add_middleware(OAuthRateLimit)
    app.add_middleware(SlashlessMcpPath)
    # OAuth discovery (RFC 9728 / RFC 8414) at the site root, where clients
    # look for it; none when OAuth is off, so /.well-known/* stays a JSON 404.
    # Before the SPA's catch-all below, which would otherwise shadow them.
    app.router.routes.extend(mcp_auth.get_well_known_routes())

    # Production frontend (W17): when a built SPA is present (the Docker
    # image bakes it into /app/frontend/dist), serve it from this process.
    # Registered last, so every /api, /mcp, /healthz and /docs route above
    # wins; without a build (dev: Vite proxies /api) nothing is mounted.
    dist = get_settings().frontend_dist
    if (dist / "index.html").is_file():
        _mount_spa(app, dist)

    return app
