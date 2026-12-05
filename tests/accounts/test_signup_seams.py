"""W32 where it meets the rest: the startup refusal, invite mail caps and migration 0081."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from ipaddress import IPv4Network
from pathlib import Path

import pytest
from alembic import command
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from procrastinate import PsycopgConnector
from pydantic import SecretStr

from library import legal
from library.accounts import mail, signup, templates
from library.config import Settings, get_settings
from library.jobs import job_app, procrastinate_conninfo
from library.models import HouseholdRole
from tests.accounts.conftest import system_factory
from tests.conftest import (
    OpenClient,
    alembic_config,
    create_database,
    create_user,
    fetch_all,
)
from tests.test_auth import execute_sql
from tests.test_household_invites import _household, _working_in

pytestmark = pytest.mark.integration

#: Settings with which every precondition that settings can meet is met.
_READY: dict[str, object] = {
    "signup_enabled": True,
    "mail_transport": "memory",
    "altcha_hmac_secret": SecretStr("s" * 40),
    "signup_terms_version": "2026-12",
    "trusted_client_ip_header": "CF-Connecting-IP",
    "trusted_proxy_cidrs": [IPv4Network("10.0.0.0/8")],
    "cookie_secure": True,
    "signup_allow_insecure_cookies": False,
}


@pytest.fixture
def legal_files(tmp_path: Path) -> dict[str, Path]:
    terms, privacy = tmp_path / "terms.md", tmp_path / "privacy.md"
    terms.write_text("# Terms\n\nUse it kindly.\n", encoding="utf-8")
    privacy.write_text("# Privacy\n\nWhat is kept, and why.\n", encoding="utf-8")
    return {"terms_path": terms, "privacy_path": privacy}


@contextmanager
def _client(app: FastAPI, database_url: str) -> Iterator[TestClient]:
    """The app, started, with its job connector on the test database."""
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(database_url))
    with job_app.replace_connector(connector), TestClient(app) as client:
        yield client


def _settings(**changes: object) -> Settings:
    return get_settings().model_copy(update={**_READY, **changes})


# ---------------------------------------------------------------- startup


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"mail_transport": "disabled"}, "mail is disabled"),
        ({"altcha_hmac_secret": None}, "LIBRARY_ALTCHA_HMAC_SECRET"),
        ({"altcha_hmac_secret": SecretStr("short")}, "LIBRARY_ALTCHA_HMAC_SECRET"),
        ({"signup_terms_version": None}, "LIBRARY_SIGNUP_TERMS_VERSION"),
        ({"trusted_client_ip_header": None}, "LIBRARY_TRUSTED_CLIENT_IP_HEADER"),
        ({"trusted_proxy_cidrs": []}, "LIBRARY_TRUSTED_PROXY_CIDRS"),
        ({"terms_path": None}, "LIBRARY_TERMS_PATH is not set"),
        ({"privacy_path": Path("/nonexistent/privacy.md")}, "(LIBRARY_PRIVACY_PATH)"),
        ({"cookie_secure": False}, "LIBRARY_COOKIE_SECURE is off"),
    ],
)
def test_each_missing_precondition_is_a_reason_to_refuse(
    changes: dict[str, object], reason: str, legal_files: dict[str, Path]
) -> None:
    refusals = signup.static_refusals(_settings(**{**legal_files, **changes}))
    assert any(reason in refusal for refusal in refusals), refusals


def test_settings_that_meet_every_precondition_raise_no_refusal(
    legal_files: dict[str, Path],
) -> None:
    assert signup.static_refusals(_settings(**legal_files)) == []


#: None of the three legal settings: signup may open without terms (the owner's
#: decision, 2026-12-05, ADR 0001).
_NO_LEGAL: dict[str, object] = {
    "signup_terms_version": None,
    "terms_path": None,
    "privacy_path": None,
}


def test_with_no_legal_settings_signup_needs_no_terms() -> None:
    settings = _settings(**_NO_LEGAL)
    assert signup.terms_apply(settings) is False
    assert signup.static_refusals(settings) == []


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        (
            {"signup_terms_version": "2026-12"},
            "LIBRARY_TERMS_PATH and LIBRARY_PRIVACY_PATH are not set",
        ),
        ({"terms_path": "terms"}, "LIBRARY_SIGNUP_TERMS_VERSION is not set, but a legal page is"),
        (
            {"privacy_path": "privacy"},
            "LIBRARY_SIGNUP_TERMS_VERSION is not set, but a legal page is",
        ),
        (
            {"terms_path": "terms", "privacy_path": "privacy"},
            "LIBRARY_SIGNUP_TERMS_VERSION is not set, but a legal page is",
        ),
        (
            {"signup_terms_version": "2026-12", "terms_path": "terms"},
            "LIBRARY_PRIVACY_PATH is not set, but LIBRARY_SIGNUP_TERMS_VERSION is",
        ),
    ],
)
def test_half_set_legal_settings_refuse_and_say_what_is_missing(
    changes: dict[str, object], reason: str, legal_files: dict[str, Path]
) -> None:
    """A typo or a forgotten line cannot quietly open signup without the terms meant."""
    resolved = {
        key: legal_files[f"{value}_path"] if key.endswith("_path") else value
        for key, value in changes.items()
    }
    settings = _settings(**{**_NO_LEGAL, **resolved})
    assert signup.terms_apply(settings) is True
    refusals = signup.static_refusals(settings)
    assert len(refusals) == 1, refusals
    assert reason in refusals[0]
    assert "(set all three legal settings, or none)" in refusals[0]


@pytest.mark.parametrize(
    "base_url", ["http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000"]
)
def test_the_test_stack_flag_lifts_the_cookie_refusal_on_a_loopback_origin(
    legal_files: dict[str, Path], base_url: str
) -> None:
    settings = _settings(
        **legal_files,
        cookie_secure=False,
        signup_allow_insecure_cookies=True,
        public_base_url=base_url,
    )
    assert signup.static_refusals(settings) == []


@pytest.mark.parametrize(
    "base_url",
    [
        "https://library.example.com",
        "http://localhost.example.com",
        "http://127.0.0.1.nip.io:8000",
        None,
    ],
)
def test_the_test_stack_flag_is_refused_anywhere_else(
    legal_files: dict[str, Path], base_url: str | None
) -> None:
    settings = _settings(
        **legal_files,
        cookie_secure=False,
        signup_allow_insecure_cookies=True,
        public_base_url=base_url,
    )
    refusals = signup.static_refusals(settings)
    assert len(refusals) == 1, refusals
    assert "LIBRARY_SIGNUP_ALLOW_INSECURE_COOKIES is for local test stacks only" in refusals[0]


def test_the_test_stack_flag_changes_nothing_with_secure_cookies(
    legal_files: dict[str, Path],
) -> None:
    settings = _settings(
        **legal_files, signup_allow_insecure_cookies=True, public_base_url="https://x.example.com"
    )
    assert signup.static_refusals(settings) == []


def test_the_app_starts_on_a_local_test_stack_and_warns(
    api_app: FastAPI,
    api_database_url: str,
    legal_files: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """``api_app`` runs with ``LIBRARY_COOKIE_SECURE=false``, as the e2e stack does."""
    env = {
        "LIBRARY_SIGNUP_ENABLED": "true",
        "LIBRARY_MAIL_TRANSPORT": "memory",
        "LIBRARY_ALTCHA_HMAC_SECRET": "s" * 40,
        "LIBRARY_SIGNUP_TERMS_VERSION": "2026-12",
        "LIBRARY_TRUSTED_CLIENT_IP_HEADER": "CF-Connecting-IP",
        "LIBRARY_TRUSTED_PROXY_CIDRS": "10.0.0.0/8",
        "LIBRARY_TERMS_PATH": str(legal_files["terms_path"]),
        "LIBRARY_PRIVACY_PATH": str(legal_files["privacy_path"]),
        "LIBRARY_PUBLIC_BASE_URL": "http://localhost:8000",
        "LIBRARY_SIGNUP_ALLOW_INSECURE_COOKIES": "true",
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    try:
        with caplog.at_level("WARNING"), _client(api_app, api_database_url) as client:
            assert client.get("/api/auth/signup/config").status_code == 200
    finally:
        get_settings.cache_clear()
    assert get_settings().cookie_secure is False
    assert "LIBRARY_SIGNUP_ALLOW_INSECURE_COOKIES" in caplog.text
    assert "test" in caplog.text


@pytest.fixture
def stray_global_unique(api_database_url: str) -> Iterator[str]:
    """A global unique the contract migration drops, put back for the test."""
    name = "uq_tags_slug"
    execute_sql(api_database_url, f"CREATE UNIQUE INDEX {name} ON tags (slug, household_id, id)")
    yield name
    execute_sql(api_database_url, f"DROP INDEX IF EXISTS {name}")


def _catalog(system_database_url: str) -> list[str]:
    async def run() -> list[str]:
        engine, factory = system_factory(system_database_url)
        try:
            async with factory() as session:
                return await signup.catalog_refusals(session)
        finally:
            await engine.dispose()  # type: ignore[attr-defined]

    return asyncio.run(run())


def test_the_catalog_is_clean_at_head(system_database_url: str) -> None:
    assert _catalog(system_database_url) == []


def test_a_global_unique_still_in_the_catalog_is_a_reason_to_refuse(
    system_database_url: str, stray_global_unique: str
) -> None:
    assert _catalog(system_database_url) == [
        f"the instance-wide unique {stray_global_unique} is still in the database"
    ]


def test_signup_refusals_include_the_catalogs(
    system_database_url: str, stray_global_unique: str, legal_files: dict[str, Path]
) -> None:
    async def run() -> list[str]:
        engine, factory = system_factory(system_database_url)
        try:
            async with factory() as session:
                return await signup.signup_refusals(_settings(**legal_files), session)
        finally:
            await engine.dispose()  # type: ignore[attr-defined]

    assert asyncio.run(run()) == [
        f"the instance-wide unique {stray_global_unique} is still in the database"
    ]


def test_the_app_refuses_to_start_with_signup_on_and_a_precondition_missing(
    api_app: FastAPI, api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARY_SIGNUP_ENABLED", "true")
    monkeypatch.setenv("LIBRARY_MAIL_TRANSPORT", "memory")
    get_settings.cache_clear()
    with (
        pytest.raises(signup.SignupRefusedError, match="LIBRARY_ALTCHA_HMAC_SECRET"),
        _client(api_app, api_database_url),
    ):
        pass
    get_settings.cache_clear()


def test_the_app_starts_with_signup_off(api_app: FastAPI, api_database_url: str) -> None:
    get_settings.cache_clear()
    assert get_settings().signup_enabled is False
    with _client(api_app, api_database_url) as client:
        assert client.get("/api/auth/signup/config").status_code == 404


# ------------------------------------------------------------------ invites


def _invite(client: TestClient, email: str) -> Response:
    return client.post("/api/household/invites", json={"email": email, "role": "member"})


def _invites_to(database_url: str, email: str) -> int:
    [(count,)] = fetch_all(
        database_url, "SELECT count(*) FROM household_invites WHERE email = :e", e=email
    )
    return int(count)  # type: ignore[call-overload]


@pytest.mark.usefixtures("created_households")
def test_a_household_makes_at_most_20_invites_a_day(
    client_for: OpenClient, api_database_url: str, outbox: list[mail.MailMessage]
) -> None:
    owner = create_user(api_database_url)
    first, second = (_household(api_database_url, {owner: HouseholdRole.OWNER}) for _ in range(2))
    client = _working_in(client_for(owner), first)

    made = [_invite(client, f"many-{n}@example.com").status_code for n in range(20)]
    over = _invite(client, "one-more@example.com")

    assert made == [201] * 20
    assert over.status_code == 429
    assert 0 < int(over.headers["Retry-After"]) <= 86400
    assert "Too many invites today" in over.json()["detail"]
    assert _invites_to(api_database_url, "one-more@example.com") == 0
    assert len(outbox) == 20
    # Another household's budget is its own.
    assert _invite(_working_in(client, second), "one-more@example.com").status_code == 201


@pytest.mark.usefixtures("created_households")
def test_one_address_gets_at_most_3_invites_a_day_from_all_households(
    client_for: OpenClient, api_database_url: str, outbox: list[mail.MailMessage]
) -> None:
    owner = create_user(api_database_url)
    households = [_household(api_database_url, {owner: HouseholdRole.OWNER}) for _ in range(4)]
    client = client_for(owner)
    address = "popular@example.com"

    made = [_invite(_working_in(client, h), address).status_code for h in households[:3]]
    over = _invite(_working_in(client, households[3]), address.upper())

    assert made == [201, 201, 201]
    assert over.status_code == 429
    assert 0 < int(over.headers["Retry-After"]) <= 86400
    assert _invites_to(api_database_url, address) == 3
    assert [message.to for message in outbox] == [address] * 3
    assert _invite(client, "someone-else@example.com").status_code == 201


# ------------------------------------------------------------------- mails


def test_the_account_exists_mail_links_to_sign_in_in_librarys_voice() -> None:
    message = templates.account_exists("a@example.com", "https://library.example.com/login")
    words = message.body.replace("\n", " ").split(" ")
    assert "https://library.example.com/login" in message.body
    assert "#token=" not in message.body
    for banned in ("we", "We", "I", "our", "Our", "sorry", "Sorry", "please", "Please"):
        assert banned not in words, banned
    assert "!" not in message.body
    assert ";" not in message.body
    assert templates.page(None, "/login") == "/login"
    assert timedelta  # imported for symmetry with the other template tests


# ---------------------------------------------------------------- migration

_SIGNUP_STATE = """
SELECT
  (SELECT count(*) FROM information_schema.columns
   WHERE table_name = 'users' AND column_name = 'signed_up_at'),
  to_regclass('public.ix_users_pending_signup') IS NOT NULL,
  to_regclass('public.signup_attempts') IS NOT NULL,
  to_regclass('public.altcha_used_challenges') IS NOT NULL
"""


def test_0081_round_trip_adds_and_removes_signup(admin_database_url: str) -> None:
    """0081 -> 0080 -> 0081, twice; existing users keep every row and are no signup."""
    url = create_database(admin_database_url, "library_signup_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0080")
    execute_sql(
        url, "INSERT INTO users (username, password_hash, display_name) VALUES ('kept', 'x', '')"
    )
    before, after = (0, False, False, False), (1, True, True, True)
    assert fetch_all(url, _SIGNUP_STATE) == [before]
    for _ in range(2):
        command.upgrade(config, "0081")
        assert fetch_all(url, _SIGNUP_STATE) == [after]
        assert fetch_all(url, "SELECT username, signed_up_at FROM users") == [("kept", None)]
        command.downgrade(config, "0080")
        assert fetch_all(url, _SIGNUP_STATE) == [before]
        assert fetch_all(url, "SELECT username FROM users") == [("kept",)]


def test_0081_refuses_a_table_it_did_not_create(admin_database_url: str) -> None:
    url = create_database(admin_database_url, "library_signup_guard")
    config = alembic_config(url)
    command.upgrade(config, "0080")
    execute_sql(url, "CREATE TABLE signup_attempts (id int)")

    with pytest.raises(RuntimeError, match="signup_attempts already exists"):
        command.upgrade(config, "0081")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0080",)]
    assert fetch_all(
        url,
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'users' AND column_name = 'signed_up_at'",
    ) == [(0,)]


# -------------------------------------------------------------- legal pages


@pytest.mark.parametrize("flag", ["true", "false"])
def test_the_legal_pages_are_public_whatever_the_flag(
    flag: str,
    api_app: FastAPI,
    api_database_url: str,
    legal_files: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIBRARY_TERMS_PATH", str(legal_files["terms_path"]))
    monkeypatch.setenv("LIBRARY_PRIVACY_PATH", str(legal_files["privacy_path"]))
    monkeypatch.setenv("LIBRARY_SIGNUP_TERMS_VERSION", "2026-12")
    get_settings.cache_clear()
    with _client(api_app, api_database_url) as client:
        monkeypatch.setenv("LIBRARY_SIGNUP_ENABLED", flag)  # read per request
        get_settings.cache_clear()
        terms = client.get("/api/legal/terms")
        privacy = client.get("/api/legal/privacy")
    get_settings.cache_clear()
    assert terms.status_code == privacy.status_code == 200
    assert terms.headers["content-type"] == "application/json"
    assert terms.json() == {"version": "2026-12", "markdown": "# Terms\n\nUse it kindly.\n"}
    assert privacy.json()["markdown"].startswith("# Privacy")


@pytest.mark.parametrize(
    "setup",
    ["unset", "no-version", "missing-file", "empty-file", "too-large"],
)
def test_a_legal_page_that_is_not_set_up_is_404(
    setup: str,
    api_app: FastAPI,
    api_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = tmp_path / "terms.md"
    page.write_text("# Terms\n", encoding="utf-8")
    monkeypatch.setenv("LIBRARY_SIGNUP_TERMS_VERSION", "2026-12")
    if setup != "unset":
        monkeypatch.setenv("LIBRARY_TERMS_PATH", str(page))
    if setup == "no-version":
        monkeypatch.delenv("LIBRARY_SIGNUP_TERMS_VERSION")
    elif setup == "missing-file":
        page.unlink()
    elif setup == "empty-file":
        page.write_text("  \n", encoding="utf-8")
    elif setup == "too-large":
        page.write_text("x" * (legal.MAX_BYTES + 1), encoding="utf-8")
    get_settings.cache_clear()
    with _client(api_app, api_database_url) as client:
        answer = client.get("/api/legal/terms")
    get_settings.cache_clear()
    assert answer.status_code == 404
