"""Tests for the /healthz container healthcheck endpoint."""

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector

import library
from library.config import get_settings
from library.jobs import job_app


def test_healthz_returns_200(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200


def test_healthz_body_shape(client: TestClient) -> None:
    body: dict[str, str] = client.get("/healthz").json()
    assert set(body.keys()) == {"status", "version", "git_sha", "db_role", "ocr_models"}
    assert body["status"] == "ok"
    # This app's database host does not resolve, and the `app` fixture turns
    # the role check's refusal off, so the check could not ask and says so
    # rather than guessing.
    assert body["db_role"] is None
    # Reported unconditionally, not only when broken: "ok" is what lets a
    # deploy check distinguish a healthy image from an older one that predates
    # the key entirely. `claude_credentials` can be absent because it is
    # conditional on credentials existing; the OCR weights always apply.
    assert body["ocr_models"] == "ok"


def test_healthz_version_matches_package(client: TestClient) -> None:
    body: dict[str, str] = client.get("/healthz").json()
    assert body["version"] == library.__version__


def test_healthz_reports_git_sha(client: TestClient, monkeypatch) -> None:
    """git_sha reflects the image's baked-in build commit (settings.git_sha)."""
    import library.app as app_module
    from library.config import get_settings

    pinned = get_settings().model_copy(update={"git_sha": "deadbee"})
    monkeypatch.setattr(app_module, "get_settings", lambda: pinned)

    body: dict[str, str] = client.get("/healthz").json()
    assert body["git_sha"] == "deadbee"


def test_healthz_git_sha_is_none_when_unset(client: TestClient) -> None:
    """Unbuilt/dev contexts (no GIT_SHA build-arg) report a null git_sha, not a crash."""
    body: dict[str, str] = client.get("/healthz").json()
    assert body["git_sha"] is None


def test_main_module_exposes_app() -> None:
    from fastapi import FastAPI

    from library.main import app

    assert isinstance(app, FastAPI)


def test_healthz_degrades_when_the_ocr_weights_are_absent(
    app: FastAPI, monkeypatch, tmp_path
) -> None:
    """A deploy whose image lost `COPY models/` says so, at deploy time.

    This is the whole point of the key (GH #109). `photo.get_engine()` is lazy
    and `lru_cache`d, so without this the first symptom of a weightless image
    is one failed photo ingest, hours later — every healthcheck green until
    then. Degraded, not a 500: the API is genuinely serving, and only the photo
    OCR path is affected.
    """
    from library.ocr import weights

    monkeypatch.setattr(weights, "MODEL_DIR", tmp_path)
    weights.pinned_models.cache_clear()
    try:
        # From this machine: the detail is for local callers only.
        with TestClient(app, client=("127.0.0.1", 50000)) as local:
            response = local.get("/healthz")
    finally:
        weights.pinned_models.cache_clear()

    assert response.status_code == 200
    body: dict[str, str] = response.json()
    assert body["status"] == "degraded"
    assert body["ocr_models"] == "missing"
    # Names the paths, so the fix is obvious from the healthcheck alone.
    assert str(tmp_path) in body["ocr_models_detail"]


def test_healthz_is_ok_again_after_the_degraded_test(client: TestClient) -> None:
    """No pollution: the test above monkeypatches a module global and a cache.

    Deliberately last in the file and deliberately order-dependent — that is
    what it checks. `weights.pinned_models` is `lru_cache`d and keyed on
    nothing, so a missed `cache_clear()` in the degraded test would leave every
    later test in the session reading `/healthz` as degraded.
    """
    body: dict[str, str] = client.get("/healthz").json()
    assert body["ocr_models"] == "ok"
    assert body["status"] == "ok"


def _healthz_after_startup(app: FastAPI) -> dict[str, object]:
    """Run the app's lifespan, which is where the role probe runs, and ask."""
    with job_app.replace_connector(InMemoryConnector()), TestClient(app) as test_client:
        body: dict[str, object] = test_client.get("/healthz").json()
    return body


def test_healthz_reports_the_app_role_is_neither_super_nor_bypassrls(api_app: FastAPI) -> None:
    """`api_app` connects as library_app, as a compose deployment's api does.

    The field a deploy is checked against once the live services move off the
    owner role (docs/deployment.md §1.7.2 point 6).
    """
    body = _healthz_after_startup(api_app)
    assert body["db_role"] == {"super": False, "bypassrls": False}
    assert body["status"] == "ok"


def test_the_api_serves_no_healthz_on_an_owner_connection(
    api_app: FastAPI,
    api_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An api connecting as the superuser owner does not start, so it reports nothing.

    Row-level security does not bind a superuser, so the startup check refuses
    it (docs/deployment.md §1.1.3) and logs why before the lifespan fails.
    """
    from library.db import DatabaseRoleError

    monkeypatch.setenv("LIBRARY_DATABASE_URL", api_database_url)
    get_settings.cache_clear()
    with (
        caplog.at_level(logging.CRITICAL, logger="library.app"),
        pytest.raises(DatabaseRoleError),
    ):
        _healthz_after_startup(api_app)
    assert any(
        record.getMessage().startswith(
            "Library cannot start: LIBRARY_DATABASE_URL connects as a superuser"
        )
        and record.levelno == logging.CRITICAL
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]
