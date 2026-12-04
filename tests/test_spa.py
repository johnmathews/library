"""Tests for production SPA serving (W17): static files + index.html fallback."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector

from library.app import (
    create_app,
    warn_if_no_public_base_url,
    warn_if_oauth_without_client_ip_header,
)
from library.config import get_settings
from library.jobs import job_app

INDEX_HTML = '<!DOCTYPE html><html><body><div id="app"></div></body></html>'


@pytest.fixture
def spa_dist(tmp_path: Path) -> Path:
    """A minimal Vite-build-shaped dist directory."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX_HTML)
    (dist / "assets" / "index-abc123.js").write_text("console.log('library')")
    (dist / "manifest.webmanifest").write_text('{"name": "Library"}')
    return dist


def _client_with_dist(dist: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("LIBRARY_FRONTEND_DIST", str(dist))
    # No database here: let the lifespan start without the role check's
    # refusal (docs/deployment.md §1.1.3), as the `app` fixture does.
    monkeypatch.setenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", "true")
    get_settings.cache_clear()
    try:
        with (
            job_app.replace_connector(InMemoryConnector()),
            TestClient(create_app()) as client,
        ):
            yield client
    finally:
        get_settings.cache_clear()


@pytest.fixture
def spa_client(spa_dist: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """A client against an app that found a built frontend."""
    yield from _client_with_dist(spa_dist, monkeypatch)


@pytest.fixture
def no_dist_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """A client against an app whose frontend_dist does not exist (dev mode)."""
    yield from _client_with_dist(tmp_path / "missing", monkeypatch)


def test_root_serves_spa_shell(spa_client: TestClient) -> None:
    response = spa_client.get("/")
    assert response.status_code == 200
    assert '<div id="app">' in response.text
    assert response.headers["content-type"].startswith("text/html")
    # index.html must revalidate so deploys take effect immediately.
    assert response.headers["cache-control"] == "no-cache"


def test_client_side_route_serves_spa_shell(spa_client: TestClient) -> None:
    response = spa_client.get("/documents/42")
    assert response.status_code == 200
    assert '<div id="app">' in response.text
    assert response.headers["cache-control"] == "no-cache"


def test_oauth_consent_page_serves_spa_shell(spa_client: TestClient) -> None:
    """/mcp/authorize redirects the browser here; the SPA, not a JSON 404, must answer."""
    response = spa_client.get("/oauth/consent?request=abc")
    assert response.status_code == 200
    assert '<div id="app">' in response.text


def test_hashed_assets_are_cached_forever(spa_client: TestClient) -> None:
    response = spa_client.get("/assets/index-abc123.js")
    assert response.status_code == 200
    assert response.text == "console.log('library')"
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_real_static_file_is_served_not_index(spa_client: TestClient) -> None:
    response = spa_client.get("/manifest.webmanifest")
    assert response.status_code == 200
    assert response.json() == {"name": "Library"}


def test_unknown_api_path_is_json_404_not_index(spa_client: TestClient) -> None:
    response = spa_client.get("/api/definitely-not-a-route")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"detail": "Not Found"}


def test_unknown_mcp_and_docs_paths_are_not_index(spa_client: TestClient) -> None:
    for path in ("/healthz/nope", "/redoc/nope", "/.well-known/nope"):
        response = spa_client.get(path)
        assert response.status_code == 404, path
        assert '<div id="app">' not in response.text, path


def test_well_known_is_json_404_not_index(spa_client: TestClient) -> None:
    """OAuth discovery probes ``/.well-known/*``. Answering with a 200 HTML
    page makes a client try to parse the SPA shell as metadata; a JSON 404 is
    the answer that means "no such document"."""
    for path in (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-authorization-server",
        "/.well-known/openid-configuration",
    ):
        response = spa_client.get(path)
        assert response.status_code == 404, path
        assert response.headers["content-type"] == "application/json", path
        assert response.json() == {"detail": "Not Found"}, path


def test_slashless_mcp_reaches_mcp_not_spa(spa_client: TestClient) -> None:
    """With the SPA mounted, ``POST /mcp`` used to hit the GET-only catch-all
    and answer 405. It must reach the MCP app, which 401s without a token."""
    response = spa_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"Accept": "application/json, text/event-stream"},
        follow_redirects=False,
    )
    assert response.status_code == 401
    assert "Bearer" in response.headers["WWW-Authenticate"]


def test_healthz_unaffected(spa_client: TestClient) -> None:
    response = spa_client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_openapi_docs_are_not_shadowed_by_the_spa(spa_client: TestClient) -> None:
    """Signed out, the operator's docs are a JSON 404, never the SPA shell."""
    for path in ("/docs", "/redoc", "/openapi.json"):
        response = spa_client.get(path)
        assert response.status_code == 404, path
        assert response.headers["content-type"] == "application/json", path


def test_no_dist_means_no_spa(no_dist_client: TestClient) -> None:
    response = no_dist_client.get("/")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/json"


@pytest.mark.parametrize("unset_value", [None, ""])
def test_warns_when_public_base_url_unset(
    unset_value: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    """An unset base URL means linkless pushes: say so loudly, once, at startup."""
    with caplog.at_level("WARNING", logger="library.app"):
        warn_if_no_public_base_url(unset_value)
    assert any(
        "LIBRARY_PUBLIC_BASE_URL is unset" in record.message and record.levelname == "WARNING"
        for record in caplog.records
    )


def test_warns_when_oauth_on_without_trusted_client_ip_header(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Behind a proxy every client then shares one rate-limit bucket: say so."""
    with caplog.at_level("WARNING", logger="library.app"):
        warn_if_oauth_without_client_ip_header(oauth_on=True, trusted_header=None)
    assert any(
        "LIBRARY_TRUSTED_CLIENT_IP_HEADER" in record.message and record.levelname == "WARNING"
        for record in caplog.records
    )


@pytest.mark.parametrize(("oauth_on", "header"), [(False, None), (True, "CF-Connecting-IP")])
def test_no_client_ip_header_warning_when_not_needed(
    oauth_on: bool, header: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("WARNING", logger="library.app"):
        warn_if_oauth_without_client_ip_header(oauth_on=oauth_on, trusted_header=header)
    assert not [r for r in caplog.records if "LIBRARY_TRUSTED_CLIENT_IP_HEADER" in r.message]


def test_no_warning_when_public_base_url_set(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING", logger="library.app"):
        warn_if_no_public_base_url("https://library.example.com")
    assert not [r for r in caplog.records if "LIBRARY_PUBLIC_BASE_URL" in r.message]
