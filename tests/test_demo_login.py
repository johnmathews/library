"""The demo login: ``GET`` and ``POST /api/auth/demo`` (docs/api.md §1.9.10).

A signed-out visitor clicks "Try the demo" and gets a throwaway viewer
account in the demo household (``households.is_demo``), signed in at once.
The acceptance criteria this proves (plan W2):

- with ``LIBRARY_DEMO_ENABLED`` off, or with no demo household, both routes
  answer ``404``, the way the signup config does while signup is off;
- a mint signs the client in: session and CSRF cookies, ``GET
  /api/auth/me`` shows ``is_demo`` and the demo household active with the
  viewer role, and the next request works in the demo household;
- every mint is a new account, with no email, no signup and no usable
  password;
- the per-client limit answers ``429`` with ``Retry-After`` on the 11th
  mint in an hour, and the ceiling on live demo accounts answers ``503``,
  both before any account is made;
- the account is a demo account to the gate (W1): it is refused ``POST
  /api/households`` with the demo ``403``.
"""

import uuid
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate import PsycopgConnector

from library.auth.deps import CSRF_COOKIE, CSRF_HEADER, HOUSEHOLD_HEADER, SESSION_COOKIE
from library.config import get_settings
from library.jobs import job_app, procrastinate_conninfo
from tests.conftest import OpenClient, fetch_all
from tests.test_tenancy_context import execute

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("created_households")]

DEMO: str = "/api/auth/demo"
#: What a visitor reads when the demo has as many accounts as it may hold.
DEMO_FULL: str = "The demo is full. Try again tomorrow."
#: The demo refusal of the route gate (W1), word for word.
DEMO_REFUSAL: str = "Not available in the demo."
#: The proxy the client-address tests sit behind, and the header it sets.
PROXY: tuple[str, int] = ("10.9.8.7", 50000)
CLIENT_HEADER: str = "CF-Connecting-IP"


def _set_env(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()


@pytest.fixture
def demo_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    _set_env(monkeypatch, LIBRARY_DEMO_ENABLED="true")
    yield
    get_settings.cache_clear()


@pytest.fixture
def demo_household(api_database_url: str, created_households: None) -> int:
    """The demo household; ``created_households`` deletes it after the test
    (at most one household may be the demo: ``uq_households_one_demo``).

    Asks for ``created_households`` itself, so its baseline is read first
    whatever order the test lists its fixtures in."""
    [(household_id,)] = execute(
        api_database_url,
        "INSERT INTO households (name, is_demo) VALUES (:n, true) RETURNING id",
        n=f"Demo {uuid.uuid4().hex[:8]}",
    )
    return int(household_id)


def _demo_users(database_url: str) -> list[tuple[object, ...]]:
    return fetch_all(
        database_url,
        "SELECT id, username, display_name, email, signed_up_at, is_active "
        "FROM users WHERE is_demo ORDER BY id",
    )


def _mint(client: TestClient, **headers: str) -> TestClient:
    response = client.post(DEMO, headers=headers)
    assert response.status_code == 200, response.text
    return client


# ------------------------------------------------------------------ off


def test_both_routes_answer_404_with_the_flag_off(
    client_for: OpenClient, api_database_url: str, demo_household: int
) -> None:
    client = client_for(None)
    assert get_settings().demo_enabled is False  # the default
    for method in ("GET", "POST"):
        response = client.request(method, DEMO)
        assert response.status_code == 404, (method, response.text)
        assert response.json() == {"detail": "Not Found"}
    assert _demo_users(api_database_url) == []


@pytest.mark.usefixtures("demo_on")
def test_both_routes_answer_404_with_no_demo_household(
    client_for: OpenClient, api_database_url: str
) -> None:
    client = client_for(None)
    for method in ("GET", "POST"):
        response = client.request(method, DEMO)
        assert response.status_code == 404, (method, response.text)
        assert response.json() == {"detail": "Not Found"}
    assert _demo_users(api_database_url) == []


@pytest.mark.usefixtures("demo_on")
def test_a_demo_household_being_erased_is_no_demo(
    client_for: OpenClient, api_database_url: str, demo_household: int
) -> None:
    execute(
        api_database_url, "UPDATE households SET erasing_at = now() WHERE id = :h", h=demo_household
    )
    client = client_for(None)
    assert client.get(DEMO).status_code == 404
    assert client.post(DEMO).status_code == 404
    assert _demo_users(api_database_url) == []


# ------------------------------------------------------------------ on


@pytest.mark.usefixtures("demo_on", "demo_household")
def test_the_config_says_the_demo_is_on(client_for: OpenClient) -> None:
    response = client_for(None).get(DEMO)
    assert response.status_code == 200, response.text
    assert response.json() == {"enabled": True}


@pytest.mark.usefixtures("demo_on")
def test_a_mint_signs_the_visitor_in_to_the_demo_household(
    client_for: OpenClient, api_database_url: str, demo_household: int
) -> None:
    client = client_for(None)
    response = client.post(DEMO)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_demo"] is True
    assert body["username"].startswith("demo-")
    assert body["display_name"] == "Demo visitor"
    assert body["email"] is None
    assert body["is_operator"] is False
    assert body["active_household"]["id"] == demo_household
    assert body["active_household"]["role"] == "viewer"
    # The session and CSRF cookies, as login sets them; no known-device cookie.
    assert client.cookies.get(SESSION_COOKIE)
    assert client.cookies.get(CSRF_COOKIE)
    set_cookies = response.headers.get_list("set-cookie")
    assert any(c.startswith(f"{SESSION_COOKIE}=") and "HttpOnly" in c for c in set_cookies)
    assert any(c.startswith(f"{CSRF_COOKIE}=") and "HttpOnly" not in c for c in set_cookies)
    assert len(set_cookies) == 2

    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["is_demo"] is True
    assert me.json()["id"] == body["id"]
    assert me.json()["active_household"] == {
        "id": demo_household,
        "name": body["active_household"]["name"],
        "role": "viewer",
    }

    # The next request works in the demo household.
    documents = client.get("/api/documents")
    assert documents.status_code == 200, documents.text
    assert documents.headers[HOUSEHOLD_HEADER] == str(demo_household)

    [row] = _demo_users(api_database_url)
    user_id, username, display_name, email, signed_up_at, is_active = row
    assert (user_id, username) == (body["id"], body["username"])
    assert display_name == "Demo visitor"
    assert email is None
    assert signed_up_at is None
    assert is_active is True
    assert fetch_all(
        api_database_url,
        "SELECT household_id, role FROM household_memberships WHERE user_id = :u",
        u=user_id,
    ) == [(demo_household, "viewer")]
    # No recipient named after the visitor (W1's add_member).
    assert (
        fetch_all(
            api_database_url,
            "SELECT count(*) FROM recipients WHERE household_id = :h",
            h=demo_household,
        )[0][0]
        == 0
    )


@pytest.mark.usefixtures("demo_on", "demo_household")
def test_the_account_has_no_password_anyone_can_sign_in_with(client_for: OpenClient) -> None:
    username = _mint(client_for(None)).get("/api/auth/me").json()["username"]
    for password in ("demo", "correct horse battery staple", username):
        response = client_for(None).post(
            "/api/auth/login", json={"username": username, "password": password}
        )
        assert response.status_code == 401, response.text


@pytest.mark.usefixtures("demo_on", "demo_household")
def test_every_mint_is_a_new_account(client_for: OpenClient, api_database_url: str) -> None:
    first = client_for(None).post(DEMO).json()
    second = client_for(None).post(DEMO).json()
    assert first["id"] != second["id"]
    assert first["username"] != second["username"]
    assert [row[0] for row in _demo_users(api_database_url)] == [first["id"], second["id"]]


@pytest.mark.usefixtures("demo_on", "demo_household")
def test_a_cross_site_post_starts_no_demo(client_for: OpenClient, api_database_url: str) -> None:
    """A form on another site cannot swap a signed-in member's session for a demo one."""
    answer = client_for(None).post(DEMO, headers={"Sec-Fetch-Site": "cross-site"})
    assert answer.status_code == 403
    assert answer.json()["detail"] == "Start the demo from Library's own sign-in page."
    assert "library_session" not in answer.cookies
    assert _demo_users(api_database_url) == []
    for same in ("same-origin", "none"):
        assert client_for(None).post(DEMO, headers={"Sec-Fetch-Site": same}).status_code == 200


@pytest.mark.usefixtures("demo_on", "demo_household")
def test_a_demo_account_is_refused_a_household_of_its_own(client_for: OpenClient) -> None:
    client = _mint(client_for(None))
    client.headers[CSRF_HEADER] = client.cookies[CSRF_COOKIE]
    response = client.post("/api/households", json={"name": "Mine now"})
    assert response.status_code == 403, response.text
    assert response.json() == {"detail": DEMO_REFUSAL}


# ------------------------------------------------------------------ the limits


@pytest.fixture
def behind_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app trusts ``PROXY`` to name the client in ``CLIENT_HEADER``."""
    _set_env(
        monkeypatch,
        LIBRARY_TRUSTED_CLIENT_IP_HEADER=CLIENT_HEADER,
        LIBRARY_TRUSTED_PROXY_CIDRS="10.0.0.0/8",
    )


@pytest.fixture
def proxied(api_app: FastAPI, app_database_url: str) -> Iterator[TestClient]:
    """A client whose requests arrive from ``PROXY``."""
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))
    with job_app.replace_connector(connector), TestClient(api_app, client=PROXY) as client:
        yield client


@pytest.mark.usefixtures("demo_on", "demo_household", "behind_proxy")
def test_the_eleventh_mint_from_one_client_in_an_hour_is_refused(
    proxied: TestClient, api_database_url: str
) -> None:
    assert get_settings().demo_logins_per_client_per_hour == 10  # the default
    one = {CLIENT_HEADER: "203.0.113.5"}
    for _ in range(10):
        assert proxied.post(DEMO, headers=one).status_code == 200
        proxied.cookies.clear()
    refused = proxied.post(DEMO, headers=one)
    assert refused.status_code == 429, refused.text
    wait = int(refused.headers["Retry-After"])
    assert 3500 < wait <= 3600
    assert refused.json() == {
        "detail": "Too many demo sessions were started from your network in the last hour. "
        "Try again in 60 minutes."
    }
    assert SESSION_COOKIE not in refused.cookies
    assert len(_demo_users(api_database_url)) == 10
    # Another client is not held back by the first.
    other = proxied.post(DEMO, headers={CLIENT_HEADER: "198.51.100.7"})
    assert other.status_code == 200, other.text
    assert len(_demo_users(api_database_url)) == 11


@pytest.mark.usefixtures("demo_on", "demo_household")
def test_the_per_client_limit_is_a_setting(
    client_for: OpenClient, api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_env(monkeypatch, LIBRARY_DEMO_LOGINS_PER_CLIENT_PER_HOUR="2")
    client = client_for(None)
    assert client.post(DEMO).status_code == 200
    assert client.post(DEMO).status_code == 200
    refused = client.post(DEMO)
    assert refused.status_code == 429, refused.text
    assert "Retry-After" in refused.headers
    assert len(_demo_users(api_database_url)) == 2


@pytest.mark.usefixtures("demo_on", "demo_household")
def test_the_demo_is_full_at_the_ceiling(
    client_for: OpenClient, api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert get_settings().demo_max_accounts == 300  # the default
    _set_env(monkeypatch, LIBRARY_DEMO_MAX_ACCOUNTS="2")
    _mint(client_for(None))
    _mint(client_for(None))
    client = client_for(None)
    refused = client.post(DEMO)
    assert refused.status_code == 503, refused.text
    assert refused.json() == {"detail": DEMO_FULL}
    assert SESSION_COOKIE not in refused.cookies
    assert len(_demo_users(api_database_url)) == 2
    # The config still says the demo is on: it is full, not off.
    assert client.get(DEMO).json() == {"enabled": True}


@pytest.mark.usefixtures("demo_on")
def test_the_ceiling_counts_every_live_demo_account(
    client_for: OpenClient,
    api_database_url: str,
    demo_household: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Accounts made some other way count too, and accounts that are not demo
    accounts do not."""
    _set_env(monkeypatch, LIBRARY_DEMO_MAX_ACCOUNTS="2")
    execute(
        api_database_url,
        "INSERT INTO users (username, password_hash, display_name, is_demo) "
        "VALUES (:a, 'x', '', false), (:b, 'x', '', false), (:c, 'x', '', true)",
        a=f"real-{uuid.uuid4().hex[:8]}",
        b=f"real-{uuid.uuid4().hex[:8]}",
        c=f"demo-{uuid.uuid4().hex[:8]}",
    )
    _mint(client_for(None))
    assert client_for(None).post(DEMO).status_code == 503
    for table in ("sessions", "household_memberships"):
        execute(
            api_database_url,
            f"DELETE FROM {table} WHERE user_id IN (SELECT id FROM users WHERE is_demo)",
        )
    execute(api_database_url, "DELETE FROM users WHERE is_demo")
    assert client_for(None).post(DEMO).status_code == 200
