"""What the public internet sees of the app (docs/observability.md §8).

The response headers on every answer (the Content-Security-Policy, nosniff,
Referrer-Policy, Permissions-Policy, frame refusal and HSTS), the API docs for
the operator only, the ``/metrics`` bearer token and the ``/healthz`` details
for loopback callers only.
"""

import base64
import hashlib
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate import PsycopgConnector
from procrastinate.testing import InMemoryConnector
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from library import security_headers
from library.app import create_app
from library.config import get_settings
from library.jobs import job_app, procrastinate_conninfo
from tests.conftest import AuthUser, create_user, login

#: The seed script the real ``frontend/index.html`` carries, in miniature: what
#: matters is that the hash is of the exact text between the tags.
SEED_SCRIPT = "\n      document.body.classList.toggle('sidebar-expanded', true);\n    "
INDEX_HTML = (
    '<!DOCTYPE html><html><head><script type="module" src="/assets/index-abc.js"></script>'
    f'</head><body><script>{SEED_SCRIPT}</script><div id="app"></div></body></html>'
)


def _sha256_source(text: str) -> str:
    digest = base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode()
    return f"'sha256-{digest}'"


def _directives(policy: str) -> dict[str, list[str]]:
    """``"a x y; b z"`` as ``{"a": ["x", "y"], "b": ["z"]}``."""
    parsed: dict[str, list[str]] = {}
    for part in policy.split(";"):
        name, *values = part.split()
        assert name not in parsed, f"{name} twice in {policy!r}"
        parsed[name] = values
    return parsed


# ------------------------------------------------------------ the policy


def test_the_hash_is_of_each_inline_script_and_not_of_a_script_file() -> None:
    html = INDEX_HTML + "<script>\nsecond();\n</script>"
    assert security_headers.inline_script_hashes(html) == (
        _sha256_source(SEED_SCRIPT),
        _sha256_source("\nsecond();\n"),
    )


def test_the_real_index_html_seed_script_is_hashed() -> None:
    """The source ``index.html`` has exactly one inline script: the sidebar seed."""
    source = Path(__file__).resolve().parents[1] / "frontend" / "index.html"
    hashes = security_headers.inline_script_hashes(source.read_text(encoding="utf-8"))
    assert len(hashes) == 1
    seed = re.search(r"<script>(.*?)</script>", source.read_text(encoding="utf-8"), re.S)
    assert seed is not None
    assert hashes == (_sha256_source(seed.group(1)),)


def test_the_policy_allows_only_this_origin_and_the_named_inline_code() -> None:
    policy = _directives(security_headers.content_security_policy(["'sha256-seed'"]))
    assert policy["default-src"] == ["'self'"]
    assert policy["script-src"] == ["'self'", "'sha256-seed'"]
    assert policy["frame-ancestors"] == ["'none'"]
    assert policy["object-src"] == ["'none'"]
    assert policy["base-uri"] == ["'none'"]
    assert policy["form-action"] == ["'self'"]
    # Nothing that runs text as code, anywhere in the policy.
    flat = " ".join(value for values in policy.values() for value in values)
    assert "'unsafe-eval'" not in flat
    assert "'unsafe-inline'" not in policy["script-src"]


def test_the_policy_lets_the_altcha_widget_run() -> None:
    """altcha@2.3.0 starts its worker from a ``blob:`` URL, sets ``style``
    attributes, and adds one ``<style>`` element whose text is fixed."""
    policy = _directives(security_headers.content_security_policy([]))
    assert "blob:" in policy["worker-src"]
    assert "data:" not in policy["worker-src"]
    assert policy["style-src-attr"] == ["'unsafe-inline'"]
    assert security_headers.ALTCHA_STYLE_SHA256 in policy["style-src"]
    assert "'unsafe-inline'" not in policy["style-src"]


def test_the_altcha_style_hash_is_of_the_widget_stylesheet() -> None:
    """Pinned to altcha@2.3.0's injected CSS (``frontend/package.json``).

    The stylesheet itself is not in this repository's Python side; its first and
    last bytes, and its length, are, so a hash typed wrong is caught here and a
    widget upgrade is caught by the frontend's CSP e2e under the enforced policy.
    """
    assert security_headers.ALTCHA_STYLE_SHA256 == (
        "'sha256-pg+oQARqMq4wCazyrsMt8HY89BJkXkEFkwNWxg2iPdg='"
    )
    assert security_headers.ALTCHA_VERSION == "2.3.0"


def test_the_theme_toggle_style_is_allowed_by_its_hash() -> None:
    """``useDark`` adds a fixed ``<style>`` for one frame on every theme change.

    Without its hash, every page that shows the theme toggle reports a blocked
    style, and switching theme animates every element at once.
    """
    text = (
        "*,*::before,*::after{-webkit-transition:none!important;-moz-transition:none!important;"
        "-o-transition:none!important;-ms-transition:none!important;transition:none!important}"
    )
    assert _sha256_source(text) == security_headers.VUEUSE_NO_TRANSITION_STYLE_SHA256
    policy = _directives(security_headers.content_security_policy([]))
    assert security_headers.VUEUSE_NO_TRANSITION_STYLE_SHA256 in policy["style-src"]


def test_the_documented_policy_is_the_one_served() -> None:
    """docs/observability.md quotes the header; the e2e reads the same text."""
    doc = (Path(__file__).resolve().parents[1] / "docs" / "observability.md").read_text()
    expected = security_headers.content_security_policy(["'sha256-<seed script>'"])
    assert f"\n{expected}\n" in doc


# ------------------------------------------------------------ the middleware


def _tiny_app(*, own_csp: str | None = None) -> Starlette:
    def page(request: Request) -> PlainTextResponse:
        headers = {} if own_csp is None else {"Content-Security-Policy": own_csp}
        return PlainTextResponse("hello", headers=headers)

    app = Starlette(routes=[Route("/", page)])
    app.add_middleware(security_headers.SecurityHeaders, script_hashes=("'sha256-seed'",))
    return app


@pytest.fixture
def settings_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    """Env changes read per request; the settings cache cleared on both sides."""
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def test_every_answer_carries_the_headers_report_only_by_default(
    settings_env: pytest.MonkeyPatch,
) -> None:
    settings_env.setenv("LIBRARY_COOKIE_SECURE", "false")
    settings_env.delenv("LIBRARY_CSP_ENFORCE", raising=False)
    with TestClient(_tiny_app()) as client:
        response = client.get("/")
        missing = client.get("/nowhere")
    for answer in (response, missing):
        headers = answer.headers
        assert "content-security-policy" not in headers
        policy = _directives(headers["content-security-policy-report-only"])
        assert policy["script-src"] == ["'self'", "'sha256-seed'"]
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["referrer-policy"] == "same-origin"
        assert headers["x-frame-options"] == "DENY"
        assert "camera=()" in headers["permissions-policy"]
        assert "strict-transport-security" not in headers


def test_the_policy_is_enforced_behind_its_setting(settings_env: pytest.MonkeyPatch) -> None:
    settings_env.setenv("LIBRARY_CSP_ENFORCE", "true")
    with TestClient(_tiny_app()) as client:
        headers = client.get("/").headers
    assert "content-security-policy-report-only" not in headers
    assert _directives(headers["content-security-policy"])["frame-ancestors"] == ["'none'"]


@pytest.mark.parametrize(("secure", "sent"), [("true", True), ("false", False)])
def test_hsts_only_with_secure_cookies(
    settings_env: pytest.MonkeyPatch, secure: str, sent: bool
) -> None:
    settings_env.setenv("LIBRARY_COOKIE_SECURE", secure)
    with TestClient(_tiny_app()) as client:
        headers = client.get("/").headers
    assert ("strict-transport-security" in headers) is sent
    if sent:
        assert headers["strict-transport-security"] == "max-age=31536000"


@pytest.mark.parametrize("enforce", ["true", "false"])
def test_a_route_that_sets_its_own_policy_keeps_it(
    settings_env: pytest.MonkeyPatch, enforce: str
) -> None:
    """A stored file is served with ``sandbox`` (api/documents.py): never loosened."""
    settings_env.setenv("LIBRARY_CSP_ENFORCE", enforce)
    with TestClient(_tiny_app(own_csp="sandbox")) as client:
        headers = client.get("/").headers
    assert headers["content-security-policy"] == "sandbox"
    assert "content-security-policy-report-only" not in headers
    assert headers["x-content-type-options"] == "nosniff"


# ------------------------------------------------------------ the built app


@pytest.fixture
def spa_client(tmp_path: Path, settings_env: pytest.MonkeyPatch) -> Iterator[TestClient]:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX_HTML)
    (dist / "assets" / "index-abc.js").write_text("console.log('library')")
    settings_env.setenv("LIBRARY_FRONTEND_DIST", str(dist))
    settings_env.setenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", "true")
    settings_env.setenv("LIBRARY_CSP_ENFORCE", "true")
    get_settings.cache_clear()
    with job_app.replace_connector(InMemoryConnector()), TestClient(create_app()) as client:
        yield client


def test_the_spa_policy_carries_the_hash_of_the_built_seed_script(spa_client: TestClient) -> None:
    for path in ("/", "/documents/42", "/assets/index-abc.js", "/healthz"):
        policy = _directives(spa_client.get(path).headers["content-security-policy"])
        assert _sha256_source(SEED_SCRIPT) in policy["script-src"], path


def test_no_built_spa_means_no_hash(settings_env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings_env.setenv("LIBRARY_FRONTEND_DIST", str(tmp_path / "missing"))
    settings_env.setenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", "true")
    get_settings.cache_clear()
    with job_app.replace_connector(InMemoryConnector()), TestClient(create_app()) as client:
        header = client.get("/healthz").headers["content-security-policy-report-only"]
    assert _directives(header)["script-src"] == ["'self'"]


# ------------------------------------------------------------ /metrics


@pytest.fixture
def metrics_on(settings_env: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    settings_env.setenv("LIBRARY_OTEL_METRICS_ENABLED", "true")
    return settings_env


def test_metrics_needs_the_bearer_token_when_one_is_set(
    metrics_on: pytest.MonkeyPatch, client: TestClient
) -> None:
    metrics_on.setenv("LIBRARY_METRICS_TOKEN", "scrape-token-of-some-length")
    get_settings.cache_clear()
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic x"}):
        refused = client.get("/metrics", headers=headers)
        assert refused.status_code == 401, headers
        assert refused.headers["www-authenticate"] == "Bearer"
        assert "library_" not in refused.text
    allowed = client.get(
        "/metrics", headers={"Authorization": "Bearer scrape-token-of-some-length"}
    )
    assert allowed.status_code == 200
    assert allowed.headers["content-type"].startswith("text/plain")


def test_an_empty_bearer_is_refused_when_a_token_is_set(
    metrics_on: pytest.MonkeyPatch, client: TestClient
) -> None:
    metrics_on.setenv("LIBRARY_METRICS_TOKEN", "scrape-token-of-some-length")
    get_settings.cache_clear()
    for value in ("Bearer ", "Bearer", "Bearer    "):
        assert client.get("/metrics", headers={"Authorization": value}).status_code == 401


def test_metrics_is_open_when_no_token_is_set(
    metrics_on: pytest.MonkeyPatch, client: TestClient
) -> None:
    metrics_on.delenv("LIBRARY_METRICS_TOKEN", raising=False)
    get_settings.cache_clear()
    assert client.get("/metrics").status_code == 200


def test_an_empty_metrics_token_means_none(
    metrics_on: pytest.MonkeyPatch, client: TestClient
) -> None:
    """``LIBRARY_METRICS_TOKEN=`` left blank in a .env opens nothing to a bare ``Bearer``."""
    metrics_on.setenv("LIBRARY_METRICS_TOKEN", "")
    get_settings.cache_clear()
    assert client.get("/metrics").status_code == 200


# ------------------------------------------------------------ /healthz details


def _scope(client: tuple[str, int], headers: dict[str, str] | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "client": client, "headers": raw})


@pytest.mark.parametrize(
    ("peer", "headers", "loopback"),
    [
        ("127.0.0.1", {}, True),
        ("127.0.0.53", {}, True),
        ("::1", {}, True),
        # A proxy on the same host that says whom it is forwarding for.
        ("127.0.0.1", {"X-Forwarded-For": "203.0.113.9"}, False),
        ("127.0.0.1", {"Forwarded": "for=203.0.113.9"}, False),
        ("127.0.0.1", {"X-Real-IP": "203.0.113.9"}, False),
        ("127.0.0.1", {"CF-Connecting-IP": "203.0.113.9"}, False),
        ("10.0.0.7", {}, False),
        ("192.0.2.1", {}, False),
        ("testclient", {}, False),
    ],
)
def test_loopback_is_the_socket_peer_with_nobody_forwarded(
    peer: str, headers: dict[str, str], loopback: bool
) -> None:
    assert security_headers.is_loopback_caller(_scope((peer, 1), headers)) is loopback


def test_a_configured_client_header_also_marks_a_forwarded_request(
    settings_env: pytest.MonkeyPatch,
) -> None:
    settings_env.setenv("LIBRARY_TRUSTED_CLIENT_IP_HEADER", "X-Client-Address")
    request = _scope(("127.0.0.1", 1), {"X-Client-Address": "203.0.113.9"})
    assert security_headers.is_loopback_caller(request) is False


def test_a_missing_peer_is_not_loopback() -> None:
    assert security_headers.is_loopback_caller(Request({"type": "http", "headers": []})) is False


def _degraded_healthz(app: FastAPI, peer: str, monkeypatch: pytest.MonkeyPatch, tmp: Path) -> dict:
    from library.ocr import weights

    monkeypatch.setattr(weights, "MODEL_DIR", tmp)
    weights.pinned_models.cache_clear()
    try:
        with TestClient(app, client=(peer, 50000)) as client:
            body: dict = client.get("/healthz").json()
    finally:
        weights.pinned_models.cache_clear()
    return body


def test_healthz_details_go_to_loopback_only(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The status stays public: a deploy check off the box still sees "degraded"."""
    remote = _degraded_healthz(app, "203.0.113.9", monkeypatch, tmp_path)
    assert remote["status"] == "degraded"
    assert remote["ocr_models"] == "missing"
    assert not [key for key in remote if key.endswith("_detail")]
    assert str(tmp_path) not in str(remote)

    local = _degraded_healthz(app, "127.0.0.1", monkeypatch, tmp_path)
    assert str(tmp_path) in local["ocr_models_detail"]


def test_healthz_details_not_for_a_proxy_on_this_machine(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Through the whole app: a loopback peer that forwards for someone is not local."""
    from library.ocr import weights

    monkeypatch.setattr(weights, "MODEL_DIR", tmp_path)
    weights.pinned_models.cache_clear()
    try:
        with TestClient(app, client=("127.0.0.1", 50000)) as client:
            body = client.get("/healthz", headers={"X-Forwarded-For": "203.0.113.9"}).json()
    finally:
        weights.pinned_models.cache_clear()
    assert body["ocr_models"] == "missing"
    assert "ocr_models_detail" not in body


def test_the_headers_wrap_every_other_middleware(app: FastAPI) -> None:
    """Outermost of the added middleware, so a 429 from the OAuth limiter gets them too."""
    assert app.user_middleware[0].cls is security_headers.SecurityHeaders


def test_healthz_credential_detail_goes_to_loopback_only(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    import library.app as app_module

    monkeypatch.setattr(
        app_module, "claude_credential_status", lambda _settings: ("expired", "refresh failed")
    )
    for peer, shown in (("203.0.113.9", False), ("127.0.0.1", True)):
        with TestClient(app, client=(peer, 50000)) as client:
            body = client.get("/healthz").json()
        assert body["claude_credentials"] == "expired"
        assert ("claude_credentials_detail" in body) is shown, peer


# ------------------------------------------------------------ the API docs

DOC_PATHS = ("/openapi.json", "/docs", "/redoc")


@pytest.fixture
def docs_client(api_app: FastAPI, app_database_url: str) -> Iterator[TestClient]:
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))
    with job_app.replace_connector(connector), TestClient(api_app) as client:
        yield client


def test_the_api_docs_are_not_found_for_anyone_signed_out(docs_client: TestClient) -> None:
    for path in (*DOC_PATHS, "/docs/oauth2-redirect"):
        response = docs_client.get(path)
        assert response.status_code == 404, path
        assert response.headers["content-type"] == "application/json", path
        assert "openapi" not in response.text.lower(), path


def test_the_api_docs_are_refused_to_a_member(docs_client: TestClient, auth_user: AuthUser) -> None:
    login(docs_client, auth_user)
    for path in DOC_PATHS:
        response = docs_client.get(path)
        assert response.status_code == 403, path
        assert "operator" in response.json()["detail"], path


def test_a_bad_bearer_token_gets_404_not_a_hint(docs_client: TestClient) -> None:
    response = docs_client.get("/openapi.json", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 404


def test_the_operator_reads_the_api_docs(docs_client: TestClient, api_database_url: str) -> None:
    login(docs_client, create_user(api_database_url, is_admin=True))
    schema = docs_client.get("/openapi.json")
    assert schema.status_code == 200
    assert "/api/documents" in schema.json()["paths"]
    # The docs pages themselves are not in the schema they describe.
    assert not {"/docs", "/redoc", "/openapi.json"} & set(schema.json()["paths"])
    for path in ("/docs", "/redoc"):
        page = docs_client.get(path)
        assert page.status_code == 200, path
        assert page.headers["content-type"].startswith("text/html"), path
        assert "/openapi.json" in page.text, path
        assert "oauth2-redirect" not in page.text, path


def test_the_docs_pages_get_a_policy_for_their_cdn_and_their_own_inline_script(
    docs_client: TestClient, api_database_url: str, settings_env: pytest.MonkeyPatch
) -> None:
    settings_env.setenv("LIBRARY_CSP_ENFORCE", "true")
    login(docs_client, create_user(api_database_url, is_admin=True))
    swagger = docs_client.get("/docs")
    policy = _directives(swagger.headers["content-security-policy"])
    assert "https://cdn.jsdelivr.net" in policy["script-src"]
    assert "'unsafe-inline'" not in policy["script-src"]
    for source in security_headers.inline_script_hashes(swagger.text):
        assert source in policy["script-src"]
    assert policy["frame-ancestors"] == ["'none'"]
    redoc = _directives(docs_client.get("/redoc").headers["content-security-policy"])
    assert "blob:" in redoc["worker-src"]
    assert "https://fonts.googleapis.com" in redoc["style-src"]


def test_the_docs_pages_follow_report_only_too(
    docs_client: TestClient, api_database_url: str, settings_env: pytest.MonkeyPatch
) -> None:
    settings_env.setenv("LIBRARY_CSP_ENFORCE", "false")
    login(docs_client, create_user(api_database_url, is_admin=True))
    headers = docs_client.get("/docs").headers
    assert "content-security-policy" not in headers
    policy = _directives(headers["content-security-policy-report-only"])
    assert "https://cdn.jsdelivr.net" in policy["script-src"]
