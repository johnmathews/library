"""What the public internet sees of the app (docs/observability.md §8).

Four things, kept here so ``app.py`` only wires them:

- :class:`SecurityHeaders`, an ASGI middleware that adds the response headers
  every answer carries: the Content-Security-Policy (Report-Only until
  ``LIBRARY_CSP_ENFORCE``), ``nosniff``, ``Referrer-Policy``,
  ``Permissions-Policy``, a frame refusal, and HSTS while cookies are
  ``Secure``. The policy text comes from :func:`content_security_policy`, the
  one place it is written; the frontend's CSP e2e reads the served header.
- :data:`docs_router`: ``/openapi.json``, ``/docs`` and ``/redoc`` for the
  operator only. Signed out they do not exist (404); a signed-in member is
  refused (403), as on every operator route.
- :func:`require_metrics_token`: ``/metrics`` takes a bearer token when
  ``LIBRARY_METRICS_TOKEN`` is set.
- :func:`is_loopback_caller`: ``/healthz`` gives its ``*_detail`` fields
  (file paths, the credential error) only to a caller on this machine.
"""

import base64
import hashlib
import hmac
import ipaddress
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from library.auth.deps import current_user, require_operator
from library.config import get_settings
from library.db import get_session
from library.models import User

# ---------------------------------------------------------------- the policy

#: The ``altcha`` widget the signup page uses (``frontend/package.json``).
ALTCHA_VERSION: Final[str] = "2.3.0"

#: The hash of the one ``<style>`` element that widget adds to the page: its
#: stylesheet, a fixed string in the package. A new widget version has a new
#: stylesheet, and the frontend's CSP e2e then reports the blocked style.
ALTCHA_STYLE_SHA256: Final[str] = "'sha256-pg+oQARqMq4wCazyrsMt8HY89BJkXkEFkwNWxg2iPdg='"

#: The hash of the ``<style>`` element VueUse's ``useDark`` (``@vueuse/core``
#: 12, the theme toggle) adds for one frame while the theme changes, to stop
#: transitions: a fixed string in the package.
VUEUSE_NO_TRANSITION_STYLE_SHA256: Final[str] = (
    "'sha256-skqujXORqzxt1aE0NNXxujEanPTX6raoqSscTV/Ww/Y='"
)

#: The policy for the app and the API, without the inline-script hashes,
#: which come from the built ``index.html`` (:func:`spa_script_hashes`).
#:
#: - ``style-src-attr 'unsafe-inline'``: the ALTCHA widget sets ``style``
#:   attributes. Attributes cannot run code; ``<style>`` elements stay hashed.
#: - ``worker-src blob:``: the widget starts its proof-of-work worker from a
#:   ``blob:`` URL. Its ``data:`` fallback stays blocked.
#: - ``img-src data: blob:``: form controls draw their arrows from ``data:``
#:   SVGs, and previews can come from ``blob:`` URLs.
#: - ``font-src data:``: the PDF viewer may load a document's embedded fonts
#:   that way.
CSP_DIRECTIVES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("default-src", ("'self'",)),
    ("script-src", ("'self'",)),
    ("style-src", ("'self'", ALTCHA_STYLE_SHA256, VUEUSE_NO_TRANSITION_STYLE_SHA256)),
    ("style-src-attr", ("'unsafe-inline'",)),
    ("img-src", ("'self'", "data:", "blob:")),
    ("font-src", ("'self'", "data:")),
    ("connect-src", ("'self'",)),
    ("worker-src", ("'self'", "blob:")),
    ("manifest-src", ("'self'",)),
    ("object-src", ("'none'",)),
    ("base-uri", ("'none'",)),
    ("form-action", ("'self'",)),
    ("frame-ancestors", ("'none'",)),
)

#: For the operator's ``/docs`` (Swagger UI) and ``/redoc``: both load their
#: code from a CDN and style themselves inline; ReDoc also starts a ``blob:``
#: worker and uses Google Fonts. Their inline scripts are hashed per page.
DOCS_CSP_DIRECTIVES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("default-src", ("'self'",)),
    ("script-src", ("'self'", "https://cdn.jsdelivr.net")),
    (
        "style-src",
        ("'self'", "'unsafe-inline'", "https://cdn.jsdelivr.net", "https://fonts.googleapis.com"),
    ),
    ("img-src", ("'self'", "data:", "https://fastapi.tiangolo.com", "https://cdn.redoc.ly")),
    ("font-src", ("'self'", "data:", "https://fonts.gstatic.com")),
    ("connect-src", ("'self'",)),
    ("worker-src", ("'self'", "blob:")),
    ("object-src", ("'none'",)),
    ("base-uri", ("'none'",)),
    ("form-action", ("'self'",)),
    ("frame-ancestors", ("'none'",)),
)

#: Inline ``<script>`` elements: no ``src`` attribute, the text between the tags.
_INLINE_SCRIPT = re.compile(
    r"<script\b(?![^>]*\bsrc\s*=)[^>]*>(?P<body>.*?)</script\s*>", re.IGNORECASE | re.DOTALL
)


def inline_script_hashes(html: str) -> tuple[str, ...]:
    """The ``'sha256-…'`` source for each inline script in ``html``, in order.

    A browser hashes the exact text between the tags, whitespace included, so
    the hash is taken from the file as served, never from a copy of it.
    """
    return tuple(
        "'sha256-{}'".format(
            base64.b64encode(hashlib.sha256(match["body"].encode("utf-8")).digest()).decode()
        )
        for match in _INLINE_SCRIPT.finditer(html)
    )


def spa_script_hashes(dist: Path) -> tuple[str, ...]:
    """The inline-script hashes of the built ``index.html``; none without a build."""
    index = dist / "index.html"
    return inline_script_hashes(index.read_text(encoding="utf-8")) if index.is_file() else ()


def _render(directives: Iterable[tuple[str, Iterable[str]]]) -> str:
    return "; ".join(f"{name} {' '.join(values)}" for name, values in directives)


def content_security_policy(script_hashes: Sequence[str] = ()) -> str:
    """The app's policy, with ``script_hashes`` allowed in ``script-src``."""
    return _render(
        (name, (*values, *script_hashes) if name == "script-src" else values)
        for name, values in CSP_DIRECTIVES
    )


def docs_content_security_policy(html: str) -> str:
    """The policy for one docs page, allowing that page's own inline scripts."""
    hashes = inline_script_hashes(html)
    return _render(
        (name, (*values, *hashes) if name == "script-src" else values)
        for name, values in DOCS_CSP_DIRECTIVES
    )


def csp_header_name() -> str:
    """``Content-Security-Policy`` once enforced, ``…-Report-Only`` until then."""
    if get_settings().csp_enforce:
        return "Content-Security-Policy"
    return "Content-Security-Policy-Report-Only"


#: Sent with every answer. ``X-Frame-Options`` repeats ``frame-ancestors``
#: because a Report-Only policy does not enforce it.
STATIC_HEADERS: Final[tuple[tuple[str, str], ...]] = (
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "same-origin"),
    ("X-Frame-Options", "DENY"),
    (
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    ),
)

#: One year, this host only: other services share the parent domain.
HSTS: Final[str] = "max-age=31536000"


class SecurityHeaders:
    """ASGI middleware: add the security headers to every HTTP answer.

    A header the route already set is left alone, and a route with its own
    policy (a stored file is served ``sandbox``, api/documents.py) keeps it,
    with no second policy beside it. Settings are read per answer, so
    ``LIBRARY_CSP_ENFORCE`` and ``LIBRARY_COOKIE_SECURE`` behave as everywhere
    else; the script hashes are fixed when the app is built.

    Starlette's error middleware sits outside every added middleware, so the
    plain-text ``500`` an unhandled error produces carries none of these
    headers. It has no body worth framing or sniffing.
    """

    def __init__(self, app: ASGIApp, *, script_hashes: Sequence[str] = ()) -> None:
        self.app = app
        self.policy = content_security_policy(script_hashes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in STATIC_HEADERS:
                    headers.setdefault(name, value)
                if get_settings().cookie_secure:
                    headers.setdefault("Strict-Transport-Security", HSTS)
                if not (
                    "content-security-policy" in headers
                    or "content-security-policy-report-only" in headers
                ):
                    headers[csp_header_name()] = self.policy
            await send(message)

        await self.app(scope, receive, send_with_headers)


# ---------------------------------------------------------------- /metrics


def require_metrics_token(request: Request) -> None:
    """With ``LIBRARY_METRICS_TOKEN`` set, refuse a scrape without it: ``401``.

    A blank token counts as unset, so an empty line in a ``.env`` leaves
    ``/metrics`` as it was rather than open to a bare ``Bearer``.
    """
    token = get_settings().metrics_token
    if token is None or not token.get_secret_value():
        return
    scheme, _, presented = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and hmac.compare_digest(
        presented.strip().encode(), token.get_secret_value().encode()
    ):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="metrics need the scrape token",
        headers={"WWW-Authenticate": "Bearer"},
    )


# ---------------------------------------------------------------- /healthz

#: Headers a proxy adds to say whom it forwards for. With any of them the
#: request came through a proxy, even one on this machine.
_FORWARDING_HEADERS: Final[tuple[str, ...]] = (
    "forwarded",
    "x-forwarded-for",
    "x-real-ip",
    "cf-connecting-ip",
)


def is_loopback_caller(request: Request) -> bool:
    """Whether the request comes from this machine and through no proxy.

    The socket peer must be a loopback address (the container healthcheck,
    ``scripts/deploy.sh``), and the request must carry no forwarding header,
    so that a proxy on the same host does not pass a visitor off as local.
    """
    client = request.scope.get("client")
    if not client:
        return False
    try:
        if not ipaddress.ip_address(client[0]).is_loopback:
            return False
    except ValueError:
        return False
    configured = get_settings().trusted_client_ip_header
    names = (*_FORWARDING_HEADERS, *((configured.lower(),) if configured else ()))
    return not any(name in request.headers for name in names)


# ---------------------------------------------------------------- the API docs

#: The docs pages and the schema, as the operator reaches them.
OPENAPI_PATH: Final[str] = "/openapi.json"


async def docs_operator(
    request: Request, db: Annotated[AsyncSession, Depends(get_session)]
) -> User:
    """The operator; ``404`` signed out (the pages do not exist for them); else ``403``.

    The ``403`` is every operator route's (``require_operator``), which names the request.
    """
    try:
        user = await current_user(request, db)
    except HTTPException:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found") from None
    return await require_operator(request, user)


docs_router = APIRouter(dependencies=[Depends(docs_operator)], include_in_schema=False)


@docs_router.get(OPENAPI_PATH)
async def openapi_schema(request: Request) -> JSONResponse:
    """The OpenAPI schema of the whole app."""
    return JSONResponse(request.app.openapi())


def _docs_page(page: HTMLResponse) -> HTMLResponse:
    html = bytes(page.body).decode("utf-8")
    return HTMLResponse(html, headers={csp_header_name(): docs_content_security_policy(html)})


@docs_router.get("/docs")
async def swagger_ui(request: Request) -> HTMLResponse:
    """Swagger UI. No OAuth redirect page: the API has no OAuth2 scheme to try."""
    return _docs_page(
        get_swagger_ui_html(
            openapi_url=OPENAPI_PATH,
            title=f"{request.app.title} - API docs",
            oauth2_redirect_url=None,
        )
    )


@docs_router.get("/redoc")
async def redoc(request: Request) -> HTMLResponse:
    """ReDoc."""
    return _docs_page(
        get_redoc_html(openapi_url=OPENAPI_PATH, title=f"{request.app.title} - ReDoc")
    )
