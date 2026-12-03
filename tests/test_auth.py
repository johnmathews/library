"""Integration tests for W8 authentication: sessions, CSRF, API tokens.

Uses the shared API test database; usernames are randomized per test
(see ``create_user`` in conftest), so tests do not collide.
"""

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.auth import service
from library.auth.deps import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE
from library.config import get_settings
from library.models import (
    ApiToken,
    HouseholdRole,
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthGrant,
    OAuthToken,
    User,
)
from library.models import Session as SessionModel
from tests.conftest import AuthUser, _insert_user, create_user, fetch_all, login
from tests.isolation.route_classes import ROUTE_CLASSES, RouteClass

pytestmark = pytest.mark.integration


async def _execute_sql(database_url: str, query: str, **params: object) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(query), params)
    finally:
        await engine.dispose()


def execute_sql(database_url: str, query: str, **params: object) -> None:
    asyncio.run(_execute_sql(database_url, query, **params))


def _set_cookie_header(response_headers: list[str], cookie_name: str) -> str:
    for header in response_headers:
        if header.startswith(f"{cookie_name}="):
            return header
    raise AssertionError(f"no Set-Cookie for {cookie_name}")


def make_token(client: TestClient, name: str = "test-token") -> dict[str, object]:
    response = client.post("/api/auth/tokens", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------- login/logout


def test_login_sets_cookies_and_returns_user(anon_client: TestClient, auth_user: AuthUser) -> None:
    response = anon_client.post(
        "/api/auth/login", json={"username": auth_user.username, "password": auth_user.password}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["username"] == auth_user.username
    assert body["id"] == auth_user.id
    assert "password" not in body and "password_hash" not in body

    set_cookies = response.headers.get_list("set-cookie")
    session_cookie = _set_cookie_header(set_cookies, SESSION_COOKIE)
    csrf_cookie = _set_cookie_header(set_cookies, CSRF_COOKIE)
    assert "httponly" in session_cookie.lower()
    assert "samesite=lax" in session_cookie.lower()
    assert "httponly" not in csrf_cookie.lower()  # JS must read it
    assert "samesite=lax" in csrf_cookie.lower()
    # cookie_secure=false in tests, so no Secure flag here.
    assert "secure" not in session_cookie.lower()


def test_login_cookie_secure_flag_follows_settings(
    api_app: FastAPI,
    api_database_url: str,
    auth_user: AuthUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from procrastinate.testing import InMemoryConnector

    from library.config import get_settings
    from library.jobs import job_app

    monkeypatch.setenv("LIBRARY_COOKIE_SECURE", "true")
    get_settings.cache_clear()
    try:
        with job_app.replace_connector(InMemoryConnector()), TestClient(api_app) as client:
            response = client.post(
                "/api/auth/login",
                json={"username": auth_user.username, "password": auth_user.password},
            )
            assert response.status_code == 200
            session_cookie = _set_cookie_header(
                response.headers.get_list("set-cookie"), SESSION_COOKIE
            )
            assert "secure" in session_cookie.lower()
    finally:
        monkeypatch.setenv("LIBRARY_COOKIE_SECURE", "false")
        get_settings.cache_clear()


def test_login_wrong_password_and_disabled_user_same_401(
    anon_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    disabled = create_user(api_database_url, is_active=False)
    wrong = anon_client.post(
        "/api/auth/login", json={"username": auth_user.username, "password": "nope"}
    )
    unknown = anon_client.post(
        "/api/auth/login", json={"username": "no-such-user", "password": "nope"}
    )
    off = anon_client.post(
        "/api/auth/login", json={"username": disabled.username, "password": disabled.password}
    )
    assert wrong.status_code == unknown.status_code == off.status_code == 401
    # Identical bodies: no account enumeration.
    assert wrong.json() == unknown.json() == off.json()
    assert SESSION_COOKIE not in anon_client.cookies


def test_session_token_stored_hashed(
    api_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    raw = api_client.cookies[SESSION_COOKIE]
    rows = fetch_all(
        api_database_url,
        "SELECT token_hash FROM sessions WHERE user_id = :uid",
        uid=auth_user.id,
    )
    hashes = {row[0] for row in rows}
    assert raw not in hashes
    assert hashlib.sha256(raw.encode()).hexdigest() in hashes


def test_me_returns_current_user(api_client: TestClient, auth_user: AuthUser) -> None:
    body = api_client.get("/api/auth/me").json()
    assert body["id"] == auth_user.id
    assert body["username"] == auth_user.username
    assert "password" not in body and "password_hash" not in body


def _household_name(database_url: str, household_id: int) -> str:
    rows = fetch_all(database_url, "SELECT name FROM households WHERE id = :h", h=household_id)
    return str(rows[0][0])


def test_me_reports_a_member_and_their_household(
    api_client: TestClient, api_database_url: str
) -> None:
    body = api_client.get("/api/auth/me").json()
    assert body["is_operator"] is False
    assert body["is_admin"] is False
    assert body["active_household"] == {
        "id": 1,
        "name": _household_name(api_database_url, 1),
        "role": "member",
    }


def test_me_reports_the_operator(admin_client: TestClient) -> None:
    """``is_admin`` stays, with the same value, for one release."""
    body = admin_client.get("/api/auth/me").json()
    assert body["is_operator"] is True
    assert body["is_admin"] is True
    assert body["active_household"]["role"] == "owner"


def test_me_and_login_report_a_viewer(
    api_app: FastAPI, api_database_url: str, anon_client: TestClient
) -> None:
    viewer = create_user(api_database_url, role=HouseholdRole.VIEWER)
    response = anon_client.post(
        "/api/auth/login", json={"username": viewer.username, "password": viewer.password}
    )
    assert response.status_code == 200
    assert response.json()["active_household"]["role"] == "viewer"
    assert anon_client.get("/api/auth/me").json()["active_household"]["role"] == "viewer"


def test_me_answers_with_no_household_to_work_in(
    api_database_url: str, anon_client: TestClient
) -> None:
    """``/api/auth/me`` works without a household: ``active_household`` is null."""
    user = create_user(api_database_url, is_admin=True)
    execute_sql(api_database_url, "DELETE FROM household_memberships WHERE user_id = :u", u=user.id)
    login(anon_client, user)
    response = anon_client.get("/api/auth/me")
    assert response.status_code == 200
    assert response.json()["active_household"] is None
    assert response.json()["is_operator"] is True


def test_choosing_the_active_household_needs_a_signed_in_member(
    api_database_url: str, anon_client: TestClient
) -> None:
    """Signed out: 401. Signed in: the household must be one of yours, and
    ``/api/auth/me`` then names it (docs/api.md §1.9.5)."""
    assert (
        anon_client.post("/api/auth/active-household", json={"household_id": 1}).status_code == 401
    )
    user = create_user(api_database_url)
    login(anon_client, user)
    chosen = anon_client.post("/api/auth/active-household", json={"household_id": 1})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["active_household"]["id"] == 1
    assert anon_client.get("/api/auth/me").json()["active_household"]["id"] == 1
    assert (
        anon_client.post("/api/auth/active-household", json={"household_id": 0}).status_code == 422
    )


def test_me_includes_default_preferences(api_client: TestClient) -> None:
    body = api_client.get("/api/auth/me").json()
    assert body["preferences"]["dashboard_fields"] == [
        "kind",
        "sender",
        "tags",
        "date",
        "language",
        "status",
    ]


def test_logout_deletes_session_and_clears_cookies(
    api_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    raw = api_client.cookies[SESSION_COOKIE]
    token_hash = hashlib.sha256(raw.encode()).hexdigest()
    response = api_client.post("/api/auth/logout")
    assert response.status_code == 204
    rows = fetch_all(api_database_url, "SELECT 1 FROM sessions WHERE token_hash = :h", h=token_hash)
    assert rows == []
    # The cookie value is dead server-side even if a client kept it.
    api_client.cookies.set(SESSION_COOKIE, raw)
    assert api_client.get("/api/auth/me").status_code == 401


def test_expired_session_is_rejected(
    api_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    execute_sql(
        api_database_url,
        "UPDATE sessions SET expires_at = now() - interval '1 minute' WHERE user_id = :uid",
        uid=auth_user.id,
    )
    assert api_client.get("/api/auth/me").status_code == 401


def test_sliding_expiry_extends_stale_session(
    api_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    # Make the session look 10 days old and last touched 10 days ago.
    execute_sql(
        api_database_url,
        "UPDATE sessions SET expires_at = now() + interval '20 days',"
        " last_seen_at = now() - interval '10 days' WHERE user_id = :uid",
        uid=auth_user.id,
    )
    assert api_client.get("/api/auth/me").status_code == 200
    [(expires_at, last_seen_at)] = fetch_all(
        api_database_url,
        "SELECT expires_at, last_seen_at FROM sessions WHERE user_id = :uid",
        uid=auth_user.id,
    )
    assert isinstance(expires_at, datetime) and isinstance(last_seen_at, datetime)
    now = datetime.now(UTC)
    assert expires_at > now + timedelta(days=29)  # pushed out to ~30 days again
    assert last_seen_at > now - timedelta(minutes=1)


def test_sliding_expiry_write_is_throttled(
    api_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    # Fresh session, last_seen_at just set by login: a use within the
    # throttle window must not rewrite the row.
    [(before,)] = fetch_all(
        api_database_url,
        "SELECT expires_at FROM sessions WHERE user_id = :uid",
        uid=auth_user.id,
    )
    assert api_client.get("/api/auth/me").status_code == 200
    [(after,)] = fetch_all(
        api_database_url,
        "SELECT expires_at FROM sessions WHERE user_id = :uid",
        uid=auth_user.id,
    )
    assert after == before


# ------------------------------------------------------------------------ CSRF


def test_cookie_post_without_csrf_header_403(anon_client: TestClient, auth_user: AuthUser) -> None:
    response = anon_client.post(
        "/api/auth/login", json={"username": auth_user.username, "password": auth_user.password}
    )
    assert response.status_code == 200
    # Logged in via cookie, but no X-CSRF-Token header set.
    denied = anon_client.post("/api/auth/tokens", json={"name": "x"})
    assert denied.status_code == 403


def test_cookie_post_with_mismatched_csrf_header_403(
    anon_client: TestClient, auth_user: AuthUser
) -> None:
    login(anon_client, auth_user)
    denied = anon_client.post(
        "/api/auth/tokens", json={"name": "x"}, headers={CSRF_HEADER: "wrong-value"}
    )
    assert denied.status_code == 403


def test_cookie_post_with_correct_csrf_header_succeeds(api_client: TestClient) -> None:
    # api_client carries the header by default (see conftest.login).
    assert api_client.post("/api/auth/tokens", json={"name": "ok"}).status_code == 201


def test_cookie_get_needs_no_csrf_header(anon_client: TestClient, auth_user: AuthUser) -> None:
    response = anon_client.post(
        "/api/auth/login", json={"username": auth_user.username, "password": auth_user.password}
    )
    assert response.status_code == 200
    assert anon_client.get("/api/auth/me").status_code == 200


def test_bearer_post_is_csrf_exempt(api_client: TestClient, anon_client: TestClient) -> None:
    secret = make_token(api_client)["token"]
    response = anon_client.post(
        "/api/auth/tokens",
        json={"name": "made-via-bearer"},
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert response.status_code == 201


# ------------------------------------------------------------------ API tokens


def test_create_token_returns_secret_once(
    api_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    body = make_token(api_client, "ios-shortcut")
    secret = body["token"]
    assert isinstance(secret, str) and secret.startswith("library_")
    assert set(body) == {"id", "name", "token", "created_at", "household_id"}
    assert body["household_id"] == 1

    # Only the hash is stored.
    [(stored_hash,)] = fetch_all(
        api_database_url, "SELECT token_hash FROM api_tokens WHERE id = :id", id=body["id"]
    )
    assert stored_hash == hashlib.sha256(secret.encode()).hexdigest()
    assert stored_hash != secret

    # And the list never shows it again.
    listed = api_client.get("/api/auth/tokens").json()
    [item] = [entry for entry in listed if entry["id"] == body["id"]]
    assert set(item) == {"id", "name", "created_at", "last_used_at", "revoked_at", "household_id"}
    assert item["household_id"] == 1
    assert secret not in str(listed) and stored_hash not in str(listed)


def test_bearer_token_works_on_documents_api(
    api_client: TestClient, anon_client: TestClient
) -> None:
    secret = make_token(api_client)["token"]
    response = anon_client.get("/api/documents", headers={"Authorization": f"Bearer {secret}"})
    assert response.status_code == 200


def test_revoked_token_401(api_client: TestClient, anon_client: TestClient) -> None:
    body = make_token(api_client)
    deleted = api_client.delete(f"/api/auth/tokens/{body['id']}")
    assert deleted.status_code == 204
    response = anon_client.get(
        "/api/documents", headers={"Authorization": f"Bearer {body['token']}"}
    )
    assert response.status_code == 401
    # The revoked token stays listed, with revoked_at set.
    [item] = [t for t in api_client.get("/api/auth/tokens").json() if t["id"] == body["id"]]
    assert item["revoked_at"] is not None


def test_garbage_bearer_token_401(anon_client: TestClient) -> None:
    response = anon_client.get(
        "/api/documents", headers={"Authorization": "Bearer library_not-a-real-token"}
    )
    assert response.status_code == 401


def test_cross_user_token_delete_404(
    api_client: TestClient,
    anon_client: TestClient,
    api_database_url: str,
) -> None:
    token_id = make_token(api_client)["id"]
    other = create_user(api_database_url)
    login(anon_client, other)
    assert anon_client.delete(f"/api/auth/tokens/{token_id}").status_code == 404
    # And the other user's list does not contain it.
    assert all(t["id"] != token_id for t in anon_client.get("/api/auth/tokens").json())


def test_uploads_record_uploader(
    api_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    content = f"uploader test {auth_user.username}".encode()
    response = api_client.post(
        "/api/documents", files={"file": ("note.txt", content, "text/plain")}
    )
    assert response.status_code == 201
    [(uploader_id,)] = fetch_all(
        api_database_url,
        "SELECT uploader_id FROM documents WHERE id = :id",
        id=response.json()["id"],
    )
    assert uploader_id == auth_user.id


# ------------------------------------------------------------- protection sweep


def test_every_api_route_requires_auth(api_app: FastAPI, anon_client: TestClient) -> None:
    """Every /api route outside the ``PUBLIC`` class must 401 anonymously.

    Iterates the live route table so routes added later are covered
    automatically; which routes are public comes from the isolation
    harness's class map (``tests/isolation/route_classes.py``), so a route
    without a class fails here too.
    """
    expected = {
        key
        for key, route_class in ROUTE_CLASSES.items()
        if key.split(" ", 1)[1].startswith("/api/") and route_class is not RouteClass.PUBLIC
    }
    checked: set[str] = set()
    for route in api_app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api"):
            continue
        path = route.path.format(
            **dict.fromkeys(route.param_convertors, "1")  # any path params -> "1"
        )
        for method in route.methods - {"HEAD", "OPTIONS"}:
            key = f"{method} {route.path}"
            assert key in ROUTE_CLASSES, f"{key} has no class in tests/isolation/route_classes.py"
            if ROUTE_CLASSES[key] is RouteClass.PUBLIC:
                continue
            response = anon_client.request(method, path)
            assert response.status_code == 401, (
                f"{method} {path} returned {response.status_code}, expected 401"
            )
            checked.add(key)
    assert checked == expected


# --------------------------------------- service-layer session/token lifecycle
#
# These call ``library.auth.service`` directly against the API test database.
# The HTTP tests above exercise the same paths, but TestClient runs the app in
# a worker thread that coverage does not trace, so the security-relevant branches
# (expired-session reject, token accept/revoke, revoke-all) need direct coverage.


@asynccontextmanager
async def _service_session(database_url: str) -> AsyncIterator[AsyncSession]:
    """An AsyncSession bound to the test database for calling service functions."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session
    finally:
        await engine.dispose()


async def _load_user(db: AsyncSession, user_id: int) -> User:
    return (await db.execute(select(User).where(User.id == user_id))).scalar_one()


async def test_authenticate_user_accepts_correct_and_rejects_wrong(
    api_database_url: str, auth_user: AuthUser
) -> None:
    async with _service_session(api_database_url) as db:
        ok = await service.authenticate_user(db, auth_user.username, auth_user.password)
        assert ok is not None and ok.id == auth_user.id
        assert await service.authenticate_user(db, auth_user.username, "wrong") is None
        assert await service.authenticate_user(db, "no-such-user", "wrong") is None


async def test_validate_session_accepts_then_rejects_when_expired(
    api_database_url: str, auth_user: AuthUser
) -> None:
    async with _service_session(api_database_url) as db:
        user = await _load_user(db, auth_user.id)
        raw = await service.create_session(db, user)

        accepted = await service.validate_session(db, raw)
        assert accepted is not None and accepted.id == auth_user.id

        record = (
            await db.execute(
                select(SessionModel).where(SessionModel.token_hash == service.sha256_hex(raw))
            )
        ).scalar_one()
        record.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await db.commit()

        assert await service.validate_session(db, raw) is None
        assert await service.validate_session(db, "not-a-real-session") is None


async def test_validate_session_refreshes_stale_sliding_expiry(
    api_database_url: str, auth_user: AuthUser
) -> None:
    async with _service_session(api_database_url) as db:
        user = await _load_user(db, auth_user.id)
        raw = await service.create_session(db, user)

        # Age the session past the touch throttle so validation rewrites it.
        record = (
            await db.execute(
                select(SessionModel).where(SessionModel.token_hash == service.sha256_hex(raw))
            )
        ).scalar_one()
        record.last_seen_at = datetime.now(UTC) - timedelta(minutes=10)
        record.expires_at = datetime.now(UTC) + timedelta(days=1)
        await db.commit()

        assert (await service.validate_session(db, raw)) is not None
        refreshed = (
            await db.execute(
                select(SessionModel).where(SessionModel.token_hash == service.sha256_hex(raw))
            )
        ).scalar_one()
        now = datetime.now(UTC)
        assert refreshed.expires_at > now + timedelta(days=29)  # pushed back to ~30 days
        assert refreshed.last_seen_at > now - timedelta(minutes=1)


async def test_revoke_session_deletes_row(api_database_url: str, auth_user: AuthUser) -> None:
    async with _service_session(api_database_url) as db:
        user = await _load_user(db, auth_user.id)
        raw = await service.create_session(db, user)

        await service.revoke_session(db, raw)

        assert await service.validate_session(db, raw) is None
        remaining = (
            (
                await db.execute(
                    select(SessionModel).where(SessionModel.token_hash == service.sha256_hex(raw))
                )
            )
            .scalars()
            .all()
        )
        assert remaining == []


async def test_validate_api_token_accepts_then_rejects_revoked(
    api_database_url: str, auth_user: AuthUser
) -> None:
    async with _service_session(api_database_url) as db:
        user = await _load_user(db, auth_user.id)
        raw, token = await service.create_api_token(db, user, "unit-token", household_id=1)

        accepted = await service.validate_api_token(db, raw)
        assert accepted is not None and accepted.id == auth_user.id

        assert await service.revoke_api_token(db, user, token.id) is True

        assert await service.validate_api_token(db, raw) is None
        assert await service.validate_api_token(db, "library_garbage") is None

        stamped = (
            await db.execute(select(ApiToken.revoked_at).where(ApiToken.id == token.id))
        ).scalar_one()
        assert stamped is not None


async def test_revoke_api_token_unknown_id_returns_false(
    api_database_url: str, auth_user: AuthUser
) -> None:
    async with _service_session(api_database_url) as db:
        user = await _load_user(db, auth_user.id)
        assert await service.revoke_api_token(db, user, 10_000_000) is False


@pytest.fixture
def bystander(api_database_url: str) -> AuthUser:
    """A second active user, whose credentials must survive the first one's disable."""
    return create_user(api_database_url)


async def _seed_oauth(db: AsyncSession, user_id: int, client_id: str) -> OAuthGrant:
    """A client, a live grant for ``user_id``, live access + refresh tokens and a code."""
    if await db.get(OAuthClient, client_id) is None:
        db.add(OAuthClient(client_id=client_id, client_name="Test app", client_info={}))
        await db.flush()
    grant = OAuthGrant(user_id=user_id, client_id=client_id)
    db.add(grant)
    await db.flush()
    later = datetime.now(UTC) + timedelta(hours=1)
    for kind in ("access", "refresh"):
        db.add(
            OAuthToken(
                grant_id=grant.id,
                kind=kind,
                token_hash=hashlib.sha256(f"{client_id}-{user_id}-{kind}".encode()).hexdigest(),
                family_id=f"family-{client_id}-{user_id}",
                scopes=["library"],
                expires_at=later,
            )
        )
    db.add(
        OAuthAuthorizationCode(
            code_hash=hashlib.sha256(f"{client_id}-{user_id}-code".encode()).hexdigest(),
            grant_id=grant.id,
            code_challenge="challenge",
            redirect_uri="https://claude.ai/api/mcp/auth_callback",
            redirect_uri_provided_explicitly=True,
            scopes=["library"],
            expires_at=later,
        )
    )
    await db.commit()
    return grant


async def test_revoke_all_credentials_deletes_sessions_and_revokes_live_tokens(
    api_database_url: str, auth_user: AuthUser, bystander: AuthUser
) -> None:
    async with _service_session(api_database_url) as db:
        user = await _load_user(db, auth_user.id)
        client_id = f"client-{auth_user.id}"
        grant = await _seed_oauth(db, user.id, client_id)
        # Another user connected the same app; disabling this user leaves it alone.
        other_grant = await _seed_oauth(db, bystander.id, client_id)
        raw_a = await service.create_session(db, user)
        raw_b = await service.create_session(db, user)
        _, live = await service.create_api_token(db, user, "live-token", household_id=1)
        _, already = await service.create_api_token(db, user, "already-revoked", household_id=1)

        # Pre-revoke one token so we can assert revoke_all leaves its stamp alone.
        await service.revoke_api_token(db, user, already.id)
        already_ts = (
            await db.execute(select(ApiToken.revoked_at).where(ApiToken.id == already.id))
        ).scalar_one()
        assert already_ts is not None

        await service.revoke_all_credentials(db, user.id)

        # Both sessions are gone and no longer authenticate.
        remaining = (
            (await db.execute(select(SessionModel).where(SessionModel.user_id == user.id)))
            .scalars()
            .all()
        )
        assert remaining == []
        assert await service.validate_session(db, raw_a) is None
        assert await service.validate_session(db, raw_b) is None

        # The live token now carries a revoked_at stamp.
        live_ts = (
            await db.execute(select(ApiToken.revoked_at).where(ApiToken.id == live.id))
        ).scalar_one()
        assert live_ts is not None

        # The already-revoked token keeps its original stamp (is-None filter skipped it).
        unchanged = (
            await db.execute(select(ApiToken.revoked_at).where(ApiToken.id == already.id))
        ).scalar_one()
        assert unchanged == already_ts

        # OAuth: the grant and both its tokens are revoked, its pending code is
        # gone, so the connected app can neither call /mcp nor refresh.
        grant_stamp = select(OAuthGrant.revoked_at).where(OAuthGrant.id == grant.id)
        assert (await db.execute(grant_stamp)).scalar_one() is not None
        token_stamps = (
            (await db.execute(select(OAuthToken.revoked_at).where(OAuthToken.grant_id == grant.id)))
            .scalars()
            .all()
        )
        assert len(token_stamps) == 2
        assert all(stamp is not None for stamp in token_stamps)
        codes = (
            await db.execute(
                select(OAuthAuthorizationCode.id).where(OAuthAuthorizationCode.grant_id == grant.id)
            )
        ).all()
        assert codes == []

        # The bystander's grant, tokens and code are untouched.
        other_stamp = select(OAuthGrant.revoked_at).where(OAuthGrant.id == other_grant.id)
        assert (await db.execute(other_stamp)).scalar_one() is None
        other_stamps = (
            (
                await db.execute(
                    select(OAuthToken.revoked_at).where(OAuthToken.grant_id == other_grant.id)
                )
            )
            .scalars()
            .all()
        )
        assert other_stamps == [None, None]
        other_codes = (
            await db.execute(
                select(OAuthAuthorizationCode.id).where(
                    OAuthAuthorizationCode.grant_id == other_grant.id
                )
            )
        ).all()
        assert len(other_codes) == 1


# ------------------------------------------------- account hygiene: timing


async def test_unknown_and_inactive_users_still_verify_a_password(
    api_database_url: str, auth_user: AuthUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every failed lookup pays for one Argon2 verify, against a dummy hash.

    Without it an unknown or disabled username answers ~40 ms sooner than a
    wrong password, which tells a caller which usernames exist and are live.
    """
    disabled = AuthUser(id=0, username=f"disabled-{uuid.uuid4().hex[:12]}", password="right-one")
    await _insert_user(api_database_url, disabled.username, disabled.password, is_active=False)
    calls: list[tuple[str, str]] = []
    real_verify = service.verify_password

    def spy(password: str, password_hash: str) -> bool:
        calls.append((password, password_hash))
        return real_verify(password, password_hash)

    monkeypatch.setattr(service, "verify_password", spy)
    async with _service_session(api_database_url) as db:
        assert await service.authenticate_user(db, "no-such-user", "guess-one") is None
        assert await service.authenticate_user(db, disabled.username, disabled.password) is None
        assert await service.authenticate_user(db, auth_user.username, "guess-three") is None
    dummy = service.dummy_password_hash()
    assert dummy.startswith("$argon2id$")
    assert calls[0] == ("guess-one", dummy)
    assert calls[1] == (disabled.password, dummy)
    # A real user with a wrong password is checked against their own hash.
    assert calls[2][0] == "guess-three" and calls[2][1] != dummy
    assert len(calls) == 3


def test_dummy_hash_is_built_once() -> None:
    assert service.dummy_password_hash() is service.dummy_password_hash()


# ------------------------------------------- account hygiene: session lifetime


async def test_validate_session_rejects_a_session_past_the_absolute_cap(
    api_database_url: str, auth_user: AuthUser
) -> None:
    async with _service_session(api_database_url) as db:
        user = await _load_user(db, auth_user.id)
        raw = await service.create_session(db, user)
        record = (
            await db.execute(
                select(SessionModel).where(SessionModel.token_hash == service.sha256_hex(raw))
            )
        ).scalar_one()
        now = datetime.now(UTC)
        # In use a minute ago and not near its sliding expiry: only its age counts.
        record.last_seen_at = now - timedelta(minutes=1)
        record.expires_at = now + timedelta(days=29)
        record.created_at = now - timedelta(days=89)
        await db.commit()
        assert await service.validate_session(db, raw) is not None

        record.created_at = now - timedelta(days=90, minutes=1)
        await db.commit()
        assert await service.validate_session(db, raw) is None


def test_session_older_than_the_cap_returns_401(
    api_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    execute_sql(
        api_database_url,
        "UPDATE sessions SET created_at = now() - interval '91 days',"
        " last_seen_at = now(), expires_at = now() + interval '29 days'"
        " WHERE user_id = :uid",
        uid=auth_user.id,
    )
    assert api_client.get("/api/auth/me").status_code == 401


def test_session_cap_follows_the_setting(
    api_client: TestClient,
    api_database_url: str,
    auth_user: AuthUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    execute_sql(
        api_database_url,
        "UPDATE sessions SET created_at = now() - interval '10 days' WHERE user_id = :uid",
        uid=auth_user.id,
    )
    assert api_client.get("/api/auth/me").status_code == 200
    monkeypatch.setenv("LIBRARY_SESSION_ABSOLUTE_DAYS", "7")
    get_settings.cache_clear()
    assert api_client.get("/api/auth/me").status_code == 401


# ------------------------------------------------ account hygiene: devices


async def test_remember_device_creates_then_reuses(
    api_database_url: str, auth_user: AuthUser
) -> None:
    async with _service_session(api_database_url) as db:
        user = await _load_user(db, auth_user.id)
        raw = await service.remember_device(db, user, None, None)
        device = await service.find_known_device(db, raw, user.username)
        assert device is not None and device.user_id == user.id
        # Signing in again on that device keeps its token; the cookie is renewed.
        assert await service.remember_device(db, user, device, raw) == raw
        assert await service.find_known_device(db, raw, "someone-else") is None
        assert await service.find_known_device(db, "forged", user.username) is None


async def test_a_user_keeps_at_most_twenty_devices(
    api_database_url: str, auth_user: AuthUser
) -> None:
    async with _service_session(api_database_url) as db:
        user = await _load_user(db, auth_user.id)
        first = await service.remember_device(db, user, None, None)
        for _ in range(service.MAX_DEVICES_PER_USER + 2):
            await service.remember_device(db, user, None, None)
        count = (
            await db.execute(
                text("SELECT count(*) FROM user_devices WHERE user_id = :u"), {"u": user.id}
            )
        ).scalar_one()
        assert count == service.MAX_DEVICES_PER_USER == 20
        # The least recently seen device went first.
        assert await service.find_known_device(db, first, user.username) is None


async def test_revoke_all_credentials_forgets_known_devices(
    api_database_url: str, auth_user: AuthUser, bystander: AuthUser
) -> None:
    async with _service_session(api_database_url) as db:
        user = await _load_user(db, auth_user.id)
        other = await _load_user(db, bystander.id)
        raw = await service.remember_device(db, user, None, None)
        other_raw = await service.remember_device(db, other, None, None)
        await service.revoke_all_credentials(db, user.id)
        assert await service.find_known_device(db, raw, user.username) is None
        assert await service.find_known_device(db, other_raw, other.username) is not None
