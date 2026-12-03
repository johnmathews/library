"""Rate limiting: login failures, /mcp/token, /mcp/register (library.auth.ratelimit)."""

import asyncio
import hashlib
import ipaddress
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate import PsycopgConnector
from pydantic import ValidationError
from starlette.requests import HTTPConnection

from library.app import warn_if_client_ip_header_without_proxies
from library.auth.deps import CSRF_COOKIE, CSRF_HEADER
from library.auth.ratelimit import (
    SlidingWindowLimiter,
    clear_login_lockouts,
    client_key,
    limiter,
)
from library.auth.service import DEVICE_COOKIE
from library.config import Settings, get_settings
from library.jobs import job_app, procrastinate_conninfo
from tests.conftest import AuthUser, build_test_app, create_user, fetch_all
from tests.test_auth import execute_sql

BASE = "https://testserver"


def _fail(client: TestClient, username: str, **headers: str) -> int:
    response = client.post(
        "/api/auth/login", json={"username": username, "password": "nope"}, headers=headers
    )
    return response.status_code


# ------------------------------------------------------------------ login


def test_login_throttled_after_failures(anon_client: TestClient, auth_user: AuthUser) -> None:
    assert [_fail(anon_client, auth_user.username) for _ in range(5)] == [401] * 5
    response = anon_client.post(
        "/api/auth/login", json={"username": auth_user.username, "password": auth_user.password}
    )
    # Even the right password is refused once the username is locked.
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) > 0


def test_login_throttled_per_client_key(anon_client: TestClient, auth_user: AuthUser) -> None:
    # Twenty different usernames: none trips the per-username limit.
    assert {_fail(anon_client, f"nobody-{i}") for i in range(20)} == {401}
    response = anon_client.post(
        "/api/auth/login", json={"username": auth_user.username, "password": auth_user.password}
    )
    assert response.status_code == 429


def test_successful_login_not_counted(anon_client: TestClient, auth_user: AuthUser) -> None:
    for _ in range(30):
        ok = anon_client.post(
            "/api/auth/login",
            json={"username": auth_user.username, "password": auth_user.password},
        )
        assert ok.status_code == 200
    # Nothing was counted: all five failures are still available...
    assert [_fail(anon_client, auth_user.username) for _ in range(5)] == [401] * 5
    # ...and the successes did not reset the counter either.
    assert _fail(anon_client, auth_user.username) == 429


def test_throttled_login_same_response_for_unknown_user(
    anon_client: TestClient, auth_user: AuthUser, api_database_url: str
) -> None:
    disabled = create_user(api_database_url, is_active=False)
    names = [auth_user.username, "no-such-user", disabled.username]
    for name in names:
        for _ in range(5):
            _fail(anon_client, name)
    responses = [
        anon_client.post("/api/auth/login", json={"username": name, "password": "nope"})
        for name in names
    ]
    assert {r.status_code for r in responses} == {429}
    assert len({r.text for r in responses}) == 1
    assert len({r.headers["retry-after"] for r in responses}) == 1


@contextmanager
def _client_from(app: FastAPI, database_url: str, peer: str) -> Iterator[TestClient]:
    """A TestClient whose socket peer is ``peer`` (the default is "testclient")."""
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(database_url))
    with job_app.replace_connector(connector), TestClient(app, client=(peer, 50000)) as client:
        yield client


def test_trusted_header_used_only_when_configured(
    api_app: FastAPI,
    api_database_url: str,
    auth_user: AuthUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The header counts only with both settings, and only from a proxy peer."""
    with _client_from(api_app, api_database_url, "10.0.0.7") as proxy:

        def exhaust_from_first_address() -> None:
            for i in range(20):
                _fail(proxy, f"nobody-{i}", **{"CF-Connecting-IP": "203.0.113.1"})

        def login_from(address: str) -> int:
            return proxy.post(
                "/api/auth/login",
                json={"username": auth_user.username, "password": auth_user.password},
                headers={"CF-Connecting-IP": address},
            ).status_code

        # Not configured: the header is spoofable noise, everyone is the socket peer.
        exhaust_from_first_address()
        assert login_from("203.0.113.2") == 429

        # The header alone is still ignored: no peer is trusted to set it.
        limiter.reset()
        monkeypatch.setenv("LIBRARY_TRUSTED_CLIENT_IP_HEADER", "CF-Connecting-IP")
        get_settings.cache_clear()
        exhaust_from_first_address()
        assert login_from("203.0.113.2") == 429

        # Header plus a proxy network holding the peer: each address has its own bucket.
        limiter.reset()
        monkeypatch.setenv("LIBRARY_TRUSTED_PROXY_CIDRS", "10.0.0.0/8")
        get_settings.cache_clear()
        exhaust_from_first_address()
        assert login_from("203.0.113.1") == 429
        assert login_from("203.0.113.2") == 200


def test_spoofed_header_from_a_peer_outside_the_proxy_networks_is_ignored(
    api_app: FastAPI,
    api_database_url: str,
    auth_user: AuthUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A LAN caller on the published port cannot pick a fresh key per request."""
    monkeypatch.setenv("LIBRARY_TRUSTED_CLIENT_IP_HEADER", "CF-Connecting-IP")
    monkeypatch.setenv("LIBRARY_TRUSTED_PROXY_CIDRS", "10.0.0.0/8, fd00::/8")
    get_settings.cache_clear()
    with _client_from(api_app, api_database_url, "192.168.1.50") as lan:
        for i in range(20):
            _fail(lan, f"nobody-{i}", **{"CF-Connecting-IP": f"203.0.113.{i + 1}"})
        response = lan.post(
            "/api/auth/login",
            json={"username": auth_user.username, "password": auth_user.password},
            headers={"CF-Connecting-IP": "198.51.100.99"},
        )
    assert response.status_code == 429


def _scope(peer: str | None, headers: dict[str, str] | None = None) -> HTTPConnection:
    return HTTPConnection(
        {
            "type": "http",
            "client": (peer, 1234) if peer is not None else None,
            "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        }
    )


@pytest.mark.parametrize(
    ("peer", "proxies", "expected"),
    [
        ("10.1.2.3", ["10.0.0.0/8"], "198.51.100.7"),  # proxy peer: the header
        ("192.168.1.5", ["10.0.0.0/8"], "192.168.1.5"),  # other peer: itself
        ("10.1.2.3", [], "10.1.2.3"),  # no proxies configured: never the header
        ("fd00::5", ["fd00::/8"], "198.51.100.7"),  # IPv6 proxy
        ("testclient", ["10.0.0.0/8"], "testclient"),  # peer that is not an address
        (None, ["10.0.0.0/8"], "unknown"),  # no peer at all
    ],
)
def test_client_key_trusts_the_header_only_from_a_proxy_peer(
    peer: str | None, proxies: list[str], expected: str
) -> None:
    networks = [ipaddress.ip_network(cidr) for cidr in proxies]
    connection = _scope(peer, {"CF-Connecting-IP": "198.51.100.7"})
    assert client_key(connection, "CF-Connecting-IP", networks) == expected


def test_client_key_falls_back_to_the_proxy_when_the_header_is_missing() -> None:
    networks = [ipaddress.ip_network("10.0.0.0/8")]
    assert client_key(_scope("10.1.2.3"), "CF-Connecting-IP", networks) == "10.1.2.3"


def test_proxy_networks_must_be_networks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIBRARY_TRUSTED_PROXY_CIDRS", "10.0.0.0/8,proxy.example")
    with pytest.raises(ValidationError, match="trusted_proxy_cidrs"):
        Settings()


def test_proxy_networks_parse_from_a_comma_separated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIBRARY_TRUSTED_PROXY_CIDRS", " 10.0.0.0/8 ,172.18.0.5/32,, fd00::/8 ")
    assert [str(n) for n in Settings().trusted_proxy_cidrs] == [
        "10.0.0.0/8",
        "172.18.0.5/32",
        "fd00::/8",
    ]


def test_header_without_proxy_networks_warns_at_startup(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING", logger="library.app"):
        warn_if_client_ip_header_without_proxies("CF-Connecting-IP", [])
    [record] = [r for r in caplog.records if "LIBRARY_TRUSTED_PROXY_CIDRS" in r.message]
    assert "ignored" in record.message


@pytest.mark.parametrize(("header", "proxies"), [(None, []), ("CF-Connecting-IP", ["10.0.0.0/8"])])
def test_no_proxy_warning_when_consistent(
    header: str | None, proxies: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    networks = [ipaddress.ip_network(cidr) for cidr in proxies]
    with caplog.at_level("WARNING", logger="library.app"):
        warn_if_client_ip_header_without_proxies(header, networks)
    assert not [r for r in caplog.records if "LIBRARY_TRUSTED_PROXY_CIDRS" in r.message]


# ------------------------------------------------------------ known devices


def _login(client: TestClient, user: AuthUser, password: str | None = None) -> int:
    return client.post(
        "/api/auth/login",
        json={"username": user.username, "password": password or user.password},
    ).status_code


def test_known_device_signs_in_after_strangers_lock_the_username(
    api_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> None:
    """Five failures from an untrusted client lock out untrusted clients only."""
    with (
        _client_from(api_app, api_database_url, "192.0.2.10") as owner,
        _client_from(api_app, api_database_url, "198.51.100.66") as stranger,
    ):
        assert _login(owner, auth_user) == 200
        assert owner.cookies.get(DEVICE_COOKIE)
        assert [_fail(stranger, auth_user.username) for _ in range(5)] == [401] * 5
        # Untrusted clients, even with the right password, are locked out...
        assert _login(stranger, auth_user) == 429
        # ...but the owner's browser, a known device, is not.
        assert _login(owner, auth_user) == 200


def test_known_device_failures_have_their_own_bucket(
    api_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> None:
    with (
        _client_from(api_app, api_database_url, "192.0.2.10") as owner,
        _client_from(api_app, api_database_url, "192.0.2.11") as other,
    ):
        assert _login(owner, auth_user) == 200
        assert [_fail(owner, auth_user.username) for _ in range(5)] == [401] * 5
        assert _fail(owner, auth_user.username) == 429
        assert _login(owner, auth_user) == 429
        # The shared untrusted bucket never saw those failures.
        assert _login(other, auth_user) == 200


def test_device_cookie_of_another_user_is_not_trusted(
    api_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> None:
    other_user = create_user(api_database_url)
    with (
        _client_from(api_app, api_database_url, "192.0.2.10") as shared_browser,
        _client_from(api_app, api_database_url, "198.51.100.66") as stranger,
    ):
        assert _login(shared_browser, other_user) == 200
        for _ in range(5):
            _fail(stranger, auth_user.username)
        # The browser is a known device of other_user, not of auth_user.
        assert _login(shared_browser, auth_user) == 429


def test_forged_device_cookie_is_not_trusted(
    api_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> None:
    with _client_from(api_app, api_database_url, "198.51.100.66") as stranger:
        for _ in range(5):
            _fail(stranger, auth_user.username)
        stranger.cookies.set(DEVICE_COOKIE, "made-up-value", path="/api/auth")
        assert _login(stranger, auth_user) == 429


def test_device_cookie_is_httponly_scoped_and_survives_logout(
    api_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> None:
    with _client_from(api_app, api_database_url, "192.0.2.10") as owner:
        response = owner.post(
            "/api/auth/login",
            json={"username": auth_user.username, "password": auth_user.password},
        )
        [header] = [
            value
            for value in response.headers.get_list("set-cookie")
            if value.startswith(f"{DEVICE_COOKIE}=")
        ]
        assert "HttpOnly" in header
        assert "Path=/api/auth" in header
        assert "SameSite=lax" in header
        assert f"Max-Age={365 * 24 * 60 * 60}" in header
        raw = owner.cookies.get(DEVICE_COOKIE)
        owner.headers[CSRF_HEADER] = owner.cookies[CSRF_COOKIE]
        assert owner.post("/api/auth/logout").status_code == 204
        assert owner.cookies.get(DEVICE_COOKIE) == raw
    # Only the hash is stored.
    [(stored,)] = fetch_all(
        api_database_url, "SELECT token_hash FROM user_devices WHERE user_id = :u", u=auth_user.id
    )
    assert stored == hashlib.sha256(str(raw).encode()).hexdigest()


def test_signing_in_again_on_a_known_device_reuses_it(
    api_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> None:
    with _client_from(api_app, api_database_url, "192.0.2.10") as owner:
        for _ in range(3):
            assert _login(owner, auth_user) == 200
    rows = fetch_all(
        api_database_url, "SELECT id FROM user_devices WHERE user_id = :u", u=auth_user.id
    )
    assert len(rows) == 1


def test_expired_device_is_not_trusted(
    api_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> None:
    with (
        _client_from(api_app, api_database_url, "192.0.2.10") as owner,
        _client_from(api_app, api_database_url, "198.51.100.66") as stranger,
    ):
        assert _login(owner, auth_user) == 200
        execute_sql(
            api_database_url,
            "UPDATE user_devices SET last_seen_at = now() - interval '366 days' WHERE user_id = :u",
            u=auth_user.id,
        )
        for _ in range(5):
            _fail(stranger, auth_user.username)
        assert _login(owner, auth_user) == 429


def test_clear_login_lockouts_lets_the_user_back_in(
    api_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> None:
    """What a password reset will call: every lockout on the username goes."""
    with (
        _client_from(api_app, api_database_url, "192.0.2.10") as owner,
        _client_from(api_app, api_database_url, "198.51.100.66") as stranger,
    ):
        assert _login(owner, auth_user) == 200
        for _ in range(5):
            _fail(stranger, auth_user.username)
            _fail(owner, auth_user.username)
        assert _login(stranger, auth_user) == 429
        assert _login(owner, auth_user) == 429
        clear_login_lockouts(auth_user.username.upper())
        assert _login(stranger, auth_user) == 200
        assert _login(owner, auth_user) == 200


def test_clear_login_lockouts_leaves_other_usernames_alone(
    anon_client: TestClient, auth_user: AuthUser, api_database_url: str
) -> None:
    other = create_user(api_database_url)
    for _ in range(5):
        _fail(anon_client, auth_user.username)
        _fail(anon_client, other.username)
    clear_login_lockouts(auth_user.username)
    assert _login(anon_client, other) == 429


def test_lockout_message_says_what_happened_and_what_to_do(
    anon_client: TestClient, auth_user: AuthUser
) -> None:
    for _ in range(5):
        _fail(anon_client, auth_user.username)
    response = anon_client.post(
        "/api/auth/login", json={"username": auth_user.username, "password": "nope"}
    )
    assert response.status_code == 429
    detail = response.json()["detail"]
    assert detail.startswith("Too many failed sign-in attempts.")
    assert "15 minutes" in detail
    assert "a device you have signed in on before" in detail


def test_limiter_clear_forgets_one_key() -> None:
    sliding = SlidingWindowLimiter(clock=lambda: 0.0)
    for _ in range(3):
        sliding.record("b", "k", 60.0)
        sliding.record("b", "other", 60.0)
    assert sliding.retry_after("b", "k", 3, 60.0) > 0
    sliding.clear("b", "k")
    assert sliding.retry_after("b", "k", 3, 60.0) == 0
    assert sliding.retry_after("b", "other", 3, 60.0) > 0
    sliding.clear("missing-bucket", "k")  # harmless


def test_window_slides() -> None:
    now = [0.0]
    sliding = SlidingWindowLimiter(clock=lambda: now[0])
    for t in (0.0, 10.0, 20.0):
        now[0] = t
        assert sliding.hit("b", "k", 3, 60.0) == 0
    now[0] = 30.0
    # Full; the oldest hit (t=0) leaves the window at t=60.
    assert sliding.hit("b", "k", 3, 60.0) == 30
    now[0] = 59.0
    assert sliding.hit("b", "k", 3, 60.0) == 1
    now[0] = 60.0  # t=0 slid out; one slot is free, the refusals were not counted
    assert sliding.hit("b", "k", 3, 60.0) == 0
    assert sliding.hit("b", "k", 3, 60.0) > 0
    now[0] = 200.0  # everything expired
    assert sliding.hit("b", "k", 3, 60.0) == 0


def test_limiter_memory_is_bounded() -> None:
    small = SlidingWindowLimiter(clock=lambda: 0.0, max_keys=100)
    for i in range(1_000):
        small.record("b", f"user-{i}", 60.0)
    assert len(small._hits["b"]) == 100


# ------------------------------------------------------------ OAuth endpoints


@pytest.fixture
def oauth_app(
    app_database_url: str,
    system_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[FastAPI]:
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    # The roles a deployment runs as; the startup role check refuses others.
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    monkeypatch.setenv("LIBRARY_COOKIE_SECURE", "false")
    monkeypatch.setenv("LIBRARY_PUBLIC_BASE_URL", BASE)
    get_settings.cache_clear()
    yield build_test_app(app_database_url)
    get_settings.cache_clear()


@asynccontextmanager
async def _machine(app: FastAPI, database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(database_url))
    with job_app.replace_connector(connector):
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url=BASE, timeout=30
            ) as client:
                yield client


async def test_concurrent_login_burst_cannot_exceed_the_limit(
    oauth_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> None:
    """A burst sent all at once gets no more password checks than the limit.

    Checking the counter and recording the attempt are one step, before the
    password hash is verified; if the failure were only recorded afterwards,
    every request already in flight would see the old count and get through.
    """
    async with _machine(oauth_app, api_database_url) as machine:

        async def attempt(index: int) -> int:
            response = await machine.post(
                "/api/auth/login",
                json={"username": auth_user.username, "password": f"wrong-{index}"},
            )
            return response.status_code

        codes = await asyncio.gather(*(attempt(index) for index in range(30)))
    assert Counter(codes) == {401: 5, 429: 25}


async def test_concurrent_successes_do_not_consume_failures(
    oauth_app: FastAPI, api_database_url: str, auth_user: AuthUser
) -> None:
    """Successful logins leave no trace once they finish.

    While in flight an attempt holds a slot (it is counted before the
    password check), so up to the limit may run at once; afterwards every
    success has been uncounted and all five failures are still available.
    """
    async with _machine(oauth_app, api_database_url) as machine:
        right = {"username": auth_user.username, "password": auth_user.password}
        responses = await asyncio.gather(
            *(machine.post("/api/auth/login", json=right) for _ in range(5))
        )
        assert {response.status_code for response in responses} == {200}
        wrong = {"username": auth_user.username, "password": "nope"}
        codes = [(await machine.post("/api/auth/login", json=wrong)).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


async def test_token_endpoint_throttled(oauth_app: FastAPI, api_database_url: str) -> None:
    async with _machine(oauth_app, api_database_url) as machine:
        body = {"grant_type": "refresh_token", "refresh_token": "x", "client_id": "nope"}
        for _ in range(60):
            response = await machine.post("/mcp/token", data=body)
            assert response.status_code != 429
        response = await machine.post("/mcp/token", data=body)
        assert response.status_code == 429
        assert response.json()["error"] == "slow_down"
        assert int(response.headers["retry-after"]) > 0
        # /mcp (slashless) and other paths are not caught by the token limit.
        assert (await machine.get("/healthz")).status_code != 429


async def test_register_endpoint_throttled(oauth_app: FastAPI, api_database_url: str) -> None:
    async with _machine(oauth_app, api_database_url) as machine:
        body = {
            "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
            "token_endpoint_auth_method": "none",
        }
        for _ in range(10):
            response = await machine.post("/mcp/register", json=body)
            assert response.status_code == 201, response.text
        response = await machine.post("/mcp/register", json=body)
        assert response.status_code == 429
        assert int(response.headers["retry-after"]) > 0
        # The token endpoint has its own bucket.
        token = await machine.post("/mcp/token", data={"grant_type": "refresh_token"})
        assert token.status_code != 429


async def test_authorize_get_throttled(oauth_app: FastAPI, api_database_url: str) -> None:
    """Every GET /mcp/authorize can park a request row, so GET counts too."""
    async with _machine(oauth_app, api_database_url) as machine:
        for _ in range(30):
            response = await machine.get("/mcp/authorize", params={"client_id": "nope"})
            assert response.status_code != 429
        response = await machine.get("/mcp/authorize", params={"client_id": "nope"})
        assert response.status_code == 429
        assert response.json()["error"] == "slow_down"
        assert int(response.headers["retry-after"]) > 0
        # GET and POST share the one authorize bucket.
        posted = await machine.post("/mcp/authorize", data={"client_id": "nope"})
        assert posted.status_code == 429


async def test_authorize_post_throttled(oauth_app: FastAPI, api_database_url: str) -> None:
    async with _machine(oauth_app, api_database_url) as machine:
        for _ in range(30):
            response = await machine.post("/mcp/authorize", data={"client_id": "nope"})
            assert response.status_code != 429
        assert (await machine.post("/mcp/authorize", data={"client_id": "x"})).status_code == 429


async def test_revoke_endpoint_throttled(oauth_app: FastAPI, api_database_url: str) -> None:
    async with _machine(oauth_app, api_database_url) as machine:
        body = {"token": "x", "client_id": "nope"}
        for _ in range(30):
            response = await machine.post("/mcp/revoke", data=body)
            assert response.status_code != 429
        response = await machine.post("/mcp/revoke", data=body)
        assert response.status_code == 429
        # The token endpoint is unaffected.
        token = await machine.post("/mcp/token", data={"grant_type": "refresh_token"})
        assert token.status_code != 429


async def test_pin_token_and_register_count_post_only(
    oauth_app: FastAPI, api_database_url: str
) -> None:
    """Pin: a GET to /mcp/token or /mcp/register is not counted.

    Only /mcp/authorize gained GET. Counting GET on the token endpoint would let
    a crawler following the metadata's links eat the connectors' refresh budget.
    """
    async with _machine(oauth_app, api_database_url) as machine:
        for _ in range(61):
            await machine.get("/mcp/token")
        for _ in range(11):
            await machine.get("/mcp/register")
        token = await machine.post("/mcp/token", data={"grant_type": "refresh_token"})
        assert token.status_code != 429
        body = {
            "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
            "token_endpoint_auth_method": "none",
        }
        assert (await machine.post("/mcp/register", json=body)).status_code == 201
