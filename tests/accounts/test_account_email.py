"""W31: account email, verification, password reset and password change, over HTTP.

The acceptance criteria this proves (plan W31):

1. Reset tokens are single-use and expire.
2. After a reset, every session and token is revoked.
3. Forgot-password is identical for known and unknown emails, and the memory
   outbox holds exactly one mail.
4. After a password change, another session's cookie returns 401.
"""

import logging
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate import PsycopgConnector

from library.accounts import mail
from library.accounts.limits import ADDRESS_LIMIT, CLIENT_LIMITS, AccountRoute
from library.auth.ratelimit import LOGIN_DEVICE_FAILURES, LOGIN_USER_FAILURES
from library.config import get_settings
from library.jobs import job_app, procrastinate_conninfo
from tests.accounts.conftest import (
    BASE_URL,
    bearer_accepted,
    connect_app,
    live_oauth_credentials,
    queued_mail_jobs,
    run_mail_jobs,
    token_in,
)
from tests.conftest import AuthUser, OpenClient, create_user, fetch_all
from tests.test_auth import execute_sql, make_token

pytestmark = pytest.mark.integration

NEW_PASSWORD: str = "a quiet lantern over seven hills"
OTHER_PASSWORD: str = "four bright kettles in the hallway"


def _address() -> str:
    return f"person-{uuid.uuid4().hex[:10]}@example.com"


def give_email(database_url: str, user: AuthUser, email: str, *, verified: bool = True) -> None:
    execute_sql(
        database_url,
        "UPDATE users SET email = :e, email_verified_at = CASE WHEN :v THEN now() END "
        "WHERE id = :i",
        e=email,
        v=verified,
        i=user.id,
    )


@pytest.fixture
def person(api_database_url: str) -> tuple[AuthUser, str]:
    """An active user with a verified email."""
    user = create_user(api_database_url)
    email = _address()
    give_email(api_database_url, user, email)
    return user, email


def _forgot(client: TestClient, email: str) -> object:
    return client.post("/api/auth/forgot-password", json={"email": email})


def _reset_mail(
    client: TestClient, email: str, database_url: str, system_url: str
) -> mail.MailMessage:
    assert _forgot(client, email).status_code == 202  # type: ignore[attr-defined]
    assert run_mail_jobs(database_url, system_url) == 1
    [message] = [m for m in mail.MEMORY_OUTBOX if m.to == email][-1:]
    return message


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------------------- forgot password


def test_forgot_password_is_identical_for_known_and_unknown_addresses(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
    outbox: list[mail.MailMessage],
) -> None:
    """AC3: the same status, body and headers whatever the address, and one mail, to the account."""
    _, email = person
    anonymous = client_for(None)

    known = anonymous.post("/api/auth/forgot-password", json={"email": email.upper()})
    unknown = anonymous.post("/api/auth/forgot-password", json={"email": _address()})

    assert known.status_code == unknown.status_code == 202
    assert known.content == unknown.content == b""
    drop = {"date", "content-length"}
    assert {k: v for k, v in known.headers.items() if k not in drop} == {
        k: v for k, v in unknown.headers.items() if k not in drop
    }
    assert run_mail_jobs(api_database_url, system_database_url) == 1
    assert len(outbox) == 1
    [message] = outbox
    assert message.to == email
    assert f"{BASE_URL}/reset-password#token=" in message.body


def test_an_unverified_or_disabled_account_gets_no_reset_mail(
    client_for: OpenClient,
    api_database_url: str,
    system_database_url: str,
    outbox: list[mail.MailMessage],
) -> None:
    unverified, disabled = create_user(api_database_url), create_user(api_database_url)
    first, second = _address(), _address()
    give_email(api_database_url, unverified, first, verified=False)
    give_email(api_database_url, disabled, second)
    execute_sql(api_database_url, "UPDATE users SET is_active = false WHERE id = :i", i=disabled.id)
    anonymous = client_for(None)

    for email in (first, second):
        assert _forgot(anonymous, email).status_code == 202  # type: ignore[attr-defined]

    assert queued_mail_jobs(api_database_url) == []
    assert run_mail_jobs(api_database_url, system_database_url) == 0
    assert outbox == []


def test_the_mail_job_carries_no_address_and_no_token(
    client_for: OpenClient, person: tuple[AuthUser, str], api_database_url: str
) -> None:
    user, email = person
    assert _forgot(client_for(None), email).status_code == 202  # type: ignore[attr-defined]

    assert [args for _, args in queued_mail_jobs(api_database_url)] == [
        {"user_id": user.id, "purpose": "reset_password"}
    ]


# --------------------------------------------------------------- reset password


def test_a_reset_link_works_once(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
) -> None:
    """AC1: single use. The new password signs in; the link does nothing the second time."""
    user, email = person
    anonymous = client_for(None)
    token = token_in(_reset_mail(anonymous, email, api_database_url, system_database_url))

    first = anonymous.post(
        "/api/auth/reset-password", json={"token": token, "password": NEW_PASSWORD}
    )
    again = anonymous.post(
        "/api/auth/reset-password", json={"token": token, "password": OTHER_PASSWORD}
    )

    assert first.status_code == 204, first.text
    assert again.status_code == 400
    assert "does not work any more" in again.json()["detail"]
    login = client_for(None).post(
        "/api/auth/login", json={"username": user.username, "password": NEW_PASSWORD}
    )
    assert login.status_code == 200
    [(used,)] = fetch_all(
        api_database_url,
        "SELECT count(*) FROM account_tokens WHERE user_id = :i AND used_at IS NOT NULL",
        i=user.id,
    )
    assert used == 1


def test_an_expired_reset_link_is_refused(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
) -> None:
    """AC1: expiry. One second past its time the link changes nothing."""
    user, email = person
    anonymous = client_for(None)
    token = token_in(_reset_mail(anonymous, email, api_database_url, system_database_url))
    execute_sql(
        api_database_url,
        "UPDATE account_tokens SET expires_at = now() - interval '1 second' WHERE user_id = :i",
        i=user.id,
    )

    refused = anonymous.post(
        "/api/auth/reset-password", json={"token": token, "password": NEW_PASSWORD}
    )

    assert refused.status_code == 400
    assert (
        client_for(None)
        .post("/api/auth/login", json={"username": user.username, "password": user.password})
        .status_code
        == 200
    )


def test_a_reset_link_expires_after_an_hour(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
) -> None:
    user, email = person
    _reset_mail(client_for(None), email, api_database_url, system_database_url)

    [(lifetime,)] = fetch_all(
        api_database_url,
        "SELECT extract(epoch FROM expires_at - created_at) FROM account_tokens WHERE user_id = :i",
        i=user.id,
    )
    assert 3590 <= float(lifetime) <= 3610  # type: ignore[arg-type]


def test_a_reset_stores_only_the_token_digest(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
) -> None:
    user, email = person
    token = token_in(_reset_mail(client_for(None), email, api_database_url, system_database_url))

    rows = fetch_all(
        api_database_url,
        "SELECT CAST(t AS text) FROM account_tokens t WHERE user_id = :i",
        i=user.id,
    )
    assert len(rows) == 1
    assert token not in str(rows[0][0])


def test_a_reset_revokes_every_session_and_token_and_lifts_the_lockout(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
) -> None:
    """AC2: after a reset every session, API token and connected app is dead, and the
    account can sign in again at once even after its lockout."""
    user, email = person
    signed_in = client_for(user)
    bearer = str(make_token(signed_in)["token"])
    oauth = connect_app(api_database_url, user.id)
    assert signed_in.get("/api/auth/me").status_code == 200
    assert client_for(None).get("/api/auth/me", headers=_bearer(bearer)).status_code == 200
    assert bearer_accepted(api_database_url, oauth)
    attacker = client_for(None)
    for _ in range(LOGIN_USER_FAILURES):
        attacker.post("/api/auth/login", json={"username": user.username, "password": "wrong"})
    locked = client_for(None).post(
        "/api/auth/login", json={"username": user.username, "password": user.password}
    )
    assert locked.status_code == 429

    anonymous = client_for(None)
    token = token_in(_reset_mail(anonymous, email, api_database_url, system_database_url))
    reset = anonymous.post(
        "/api/auth/reset-password", json={"token": token, "password": NEW_PASSWORD}
    )

    assert reset.status_code == 204, reset.text
    assert signed_in.get("/api/auth/me").status_code == 401
    assert client_for(None).get("/api/auth/me", headers=_bearer(bearer)).status_code == 401
    assert live_oauth_credentials(api_database_url, user.id) == 0
    assert not bearer_accepted(api_database_url, oauth)
    assert fetch_all(
        api_database_url, "SELECT count(*) FROM sessions WHERE user_id = :i", i=user.id
    ) == [(0,)]
    assert (
        client_for(None)
        .post("/api/auth/login", json={"username": user.username, "password": NEW_PASSWORD})
        .status_code
        == 200
    )


def test_a_refused_password_leaves_the_reset_link_working(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
) -> None:
    _, email = person
    anonymous = client_for(None)
    token = token_in(_reset_mail(anonymous, email, api_database_url, system_database_url))

    short = anonymous.post("/api/auth/reset-password", json={"token": token, "password": "short"})
    good = anonymous.post(
        "/api/auth/reset-password", json={"token": token, "password": NEW_PASSWORD}
    )

    assert short.status_code == 422
    assert "too short" in short.json()["detail"]
    assert good.status_code == 204


def test_a_reset_link_stops_working_when_the_account_changes_its_email(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
) -> None:
    user, email = person
    anonymous = client_for(None)
    token = token_in(_reset_mail(anonymous, email, api_database_url, system_database_url))
    give_email(api_database_url, user, _address())

    refused = anonymous.post(
        "/api/auth/reset-password", json={"token": token, "password": NEW_PASSWORD}
    )

    assert refused.status_code == 400


def test_an_unknown_reset_token_is_refused(client_for: OpenClient) -> None:
    refused = client_for(None).post(
        "/api/auth/reset-password", json={"token": "x" * 43, "password": NEW_PASSWORD}
    )
    assert refused.status_code == 400


# ------------------------------------------------------------- password change


def test_a_password_change_signs_out_every_other_session(
    client_for: OpenClient, person: tuple[AuthUser, str], api_database_url: str
) -> None:
    """AC4: another session's cookie returns 401, and every API token and connected app is
    revoked; the session that changed it stays in."""
    user, _ = person
    here, elsewhere = client_for(user), client_for(user)
    bearer = str(make_token(elsewhere)["token"])
    oauth = connect_app(api_database_url, user.id)
    assert bearer_accepted(api_database_url, oauth)

    changed = here.post(
        "/api/auth/password",
        json={"current_password": user.password, "new_password": NEW_PASSWORD},
    )

    assert changed.status_code == 204, changed.text
    assert elsewhere.get("/api/auth/me").status_code == 401
    assert client_for(None).get("/api/auth/me", headers=_bearer(bearer)).status_code == 401
    assert live_oauth_credentials(api_database_url, user.id) == 0
    assert not bearer_accepted(api_database_url, oauth)
    assert here.get("/api/auth/me").status_code == 200
    assert (
        client_for(None)
        .post("/api/auth/login", json={"username": user.username, "password": NEW_PASSWORD})
        .status_code
        == 200
    )


def test_a_password_change_closes_open_reset_links(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
) -> None:
    user, email = person
    anonymous = client_for(None)
    token = token_in(_reset_mail(anonymous, email, api_database_url, system_database_url))

    changed = client_for(user).post(
        "/api/auth/password",
        json={"current_password": user.password, "new_password": NEW_PASSWORD},
    )

    assert changed.status_code == 204
    reset = anonymous.post(
        "/api/auth/reset-password", json={"token": token, "password": OTHER_PASSWORD}
    )
    assert reset.status_code == 400


def test_a_wrong_current_password_changes_nothing_and_is_counted(
    client_for: OpenClient, person: tuple[AuthUser, str]
) -> None:
    user, _ = person
    here, elsewhere = client_for(user), client_for(user)
    body = {"current_password": "not the password", "new_password": NEW_PASSWORD}

    refusals = [here.post("/api/auth/password", json=body).status_code for _ in range(5)]
    over = here.post(
        "/api/auth/password",
        json={"current_password": user.password, "new_password": NEW_PASSWORD},
    )

    assert refusals == [403] * 5
    assert over.status_code == 429
    assert int(over.headers["Retry-After"]) > 0
    assert elsewhere.get("/api/auth/me").status_code == 200
    # Nothing changed: the old password still signs in.
    assert (
        client_for(None)
        .post("/api/auth/login", json={"username": user.username, "password": user.password})
        .status_code
        == 200
    )


def test_a_weak_new_password_is_refused(
    client_for: OpenClient, person: tuple[AuthUser, str]
) -> None:
    user, _ = person
    refused = client_for(user).post(
        "/api/auth/password",
        json={"current_password": user.password, "new_password": "passwordpassword"},
    )
    assert refused.status_code == 422
    assert "too easy to guess" in refused.json()["detail"]
    assert (
        client_for(None)
        .post("/api/auth/login", json={"username": user.username, "password": user.password})
        .status_code
        == 200
    )


def test_an_api_token_cannot_change_the_password(
    client_for: OpenClient, person: tuple[AuthUser, str]
) -> None:
    user, _ = person
    bearer = str(make_token(client_for(user))["token"])
    refused = client_for(None).post(
        "/api/auth/password",
        json={"current_password": user.password, "new_password": NEW_PASSWORD},
        headers=_bearer(bearer),
    )
    assert refused.status_code == 403
    assert "API token" in refused.json()["detail"]
    assert (
        client_for(None)
        .post("/api/auth/login", json={"username": user.username, "password": user.password})
        .status_code
        == 200
    )


def test_the_password_change_body_refuses_unknown_fields(
    client_for: OpenClient, person: tuple[AuthUser, str]
) -> None:
    user, _ = person
    refused = client_for(user).post(
        "/api/auth/password", json={"password": user.password, "new_password": NEW_PASSWORD}
    )
    assert refused.status_code == 422


# ----------------------------------------------------------------- verification


def test_an_unverified_address_is_verified_by_its_link_once(
    client_for: OpenClient,
    api_database_url: str,
    system_database_url: str,
    outbox: list[mail.MailMessage],
) -> None:
    user = create_user(api_database_url)
    email = _address()
    give_email(api_database_url, user, email, verified=False)
    anonymous = client_for(None)

    resent = anonymous.post("/api/auth/verify-email/resend", json={"email": email})
    assert resent.status_code == 202
    assert run_mail_jobs(api_database_url, system_database_url) == 1
    [message] = outbox
    assert message.to == email
    assert f"{BASE_URL}/verify-email#token=" in message.body
    token = token_in(message)

    verified = anonymous.post("/api/auth/verify-email", json={"token": token})
    again = anonymous.post("/api/auth/verify-email", json={"token": token})

    assert verified.status_code == 204, verified.text
    assert again.status_code == 400
    [(verified_at,)] = fetch_all(
        api_database_url, "SELECT email_verified_at FROM users WHERE id = :i", i=user.id
    )
    assert verified_at is not None


def test_resend_is_identical_whatever_the_address(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
    outbox: list[mail.MailMessage],
) -> None:
    """A verified address and an unknown one get the same 202 and no mail."""
    _, email = person
    anonymous = client_for(None)

    answers = [
        anonymous.post("/api/auth/verify-email/resend", json={"email": address})
        for address in (email, _address())
    ]

    assert [(a.status_code, a.content) for a in answers] == [(202, b""), (202, b"")]
    assert run_mail_jobs(api_database_url, system_database_url) == 0
    assert outbox == []


def test_a_reset_link_does_not_verify_an_email(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
) -> None:
    _, email = person
    anonymous = client_for(None)
    token = token_in(_reset_mail(anonymous, email, api_database_url, system_database_url))

    assert anonymous.post("/api/auth/verify-email", json={"token": token}).status_code == 400


# ------------------------------------------------------------- signing in by email


def test_a_verified_email_signs_in_and_an_unverified_one_does_not(
    client_for: OpenClient, api_database_url: str
) -> None:
    verified, unverified = create_user(api_database_url), create_user(api_database_url)
    first, second = _address(), _address()
    give_email(api_database_url, verified, first)
    give_email(api_database_url, unverified, second, verified=False)

    by_email = client_for(None).post(
        "/api/auth/login", json={"username": first.upper(), "password": verified.password}
    )
    refused = client_for(None).post(
        "/api/auth/login", json={"username": second, "password": unverified.password}
    )

    assert by_email.status_code == 200, by_email.text
    assert by_email.json()["username"] == verified.username
    assert refused.status_code == 401


def _fail_login(client: TestClient, name: str) -> int:
    return client.post("/api/auth/login", json={"username": name, "password": "wrong"}).status_code


def test_a_username_and_its_email_share_one_lockout_budget(
    client_for: OpenClient, person: tuple[AuthUser, str]
) -> None:
    """Typing the email instead of the username does not buy a second budget."""
    user, email = person
    names = [user.username, email, email.upper()]
    failures = [
        _fail_login(client_for(None), names[i % len(names)]) for i in range(LOGIN_USER_FAILURES)
    ]

    by_name = client_for(None).post(
        "/api/auth/login", json={"username": user.username, "password": user.password}
    )
    by_email = client_for(None).post(
        "/api/auth/login", json={"username": email, "password": user.password}
    )

    assert failures == [401] * LOGIN_USER_FAILURES
    assert by_name.status_code == 429
    assert by_email.status_code == 429


def test_a_known_device_has_one_budget_for_the_username_and_the_email(
    client_for: OpenClient, person: tuple[AuthUser, str]
) -> None:
    user, email = person
    device = client_for(None)
    assert (
        device.post(
            "/api/auth/login", json={"username": user.username, "password": user.password}
        ).status_code
        == 200
    )
    failures = [
        _fail_login(device, (user.username, email)[i % 2]) for i in range(LOGIN_DEVICE_FAILURES)
    ]

    again = device.post("/api/auth/login", json={"username": email, "password": user.password})

    assert failures == [401] * LOGIN_DEVICE_FAILURES
    assert again.status_code == 429
    # The device's lockout is its own: the account still signs in elsewhere.
    assert (
        client_for(None)
        .post("/api/auth/login", json={"username": email, "password": user.password})
        .status_code
        == 200
    )


# ------------------------------------------------------------------ rate limits


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/auth/forgot-password", {"email": "someone@example.com"}),
        ("/api/auth/verify-email/resend", {"email": "someone@example.com"}),
        ("/api/auth/verify-email", {"token": "x" * 43}),
        ("/api/auth/reset-password", {"token": "x" * 43, "password": NEW_PASSWORD}),
    ],
)
def test_each_anonymous_account_route_limits_each_client(
    client_for: OpenClient, path: str, body: dict[str, str]
) -> None:
    route = {
        "/api/auth/forgot-password": AccountRoute.FORGOT_PASSWORD,
        "/api/auth/verify-email/resend": AccountRoute.RESEND_VERIFICATION,
        "/api/auth/verify-email": AccountRoute.VERIFY_EMAIL,
        "/api/auth/reset-password": AccountRoute.RESET_PASSWORD,
    }[path]
    anonymous = client_for(None)
    allowed = CLIENT_LIMITS[route].requests

    under = [anonymous.post(path, json=body).status_code for _ in range(allowed)]
    over = anonymous.post(path, json=body)

    assert 429 not in under
    assert over.status_code == 429
    assert int(over.headers["Retry-After"]) > 0


def test_mail_to_one_address_stops_at_its_limit_with_the_same_answer(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Past the per-address limit the answer is still 202 and no job is queued."""
    _, email = person
    anonymous = client_for(None)
    # Each request from an address of its own, so only the per-address limit binds.
    keys = iter(f"203.0.113.{n}" for n in range(1, 100))
    monkeypatch.setattr("library.api.auth.client_key", lambda *_: next(keys))

    answers = [
        _forgot(anonymous, email).status_code  # type: ignore[attr-defined]
        for _ in range(ADDRESS_LIMIT.requests + 1)
    ]

    assert answers == [202] * (ADDRESS_LIMIT.requests + 1)
    assert len(queued_mail_jobs(api_database_url)) == ADDRESS_LIMIT.requests


# ---------------------------------------------------------------- what is logged


def test_no_address_and_no_token_reach_the_logs(
    client_for: OpenClient,
    person: tuple[AuthUser, str],
    api_database_url: str,
    system_database_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, email = person
    caplog.set_level(logging.DEBUG)
    anonymous = client_for(None)

    token = token_in(_reset_mail(anonymous, email, api_database_url, system_database_url))
    anonymous.post("/api/auth/reset-password", json={"token": token, "password": NEW_PASSWORD})

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "reset_password" in logged  # the flow was logged at all
    assert email not in logged
    assert email.split("@")[0] not in logged
    assert token not in logged


# --------------------------------------------------------------- request bodies


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/auth/forgot-password", {"email": "not an address"}),
        ("/api/auth/forgot-password", {"email": "a@example.com\r\nBcc: b@example.com"}),
        ("/api/auth/verify-email/resend", {"email": "a@example.com\nBcc: b@example.com"}),
        ("/api/auth/forgot-password", {"email": "a@example.com", "username": "x"}),
        ("/api/auth/verify-email/resend", {"address": "a@example.com"}),
        ("/api/auth/verify-email", {"token": "x" * 129}),
        ("/api/auth/reset-password", {"token": "x", "new_password": NEW_PASSWORD}),
    ],
)
def test_a_malformed_body_is_refused(
    client_for: OpenClient, path: str, body: dict[str, str]
) -> None:
    assert client_for(None).post(path, json=body).status_code == 422


def test_account_limits_follow_the_trusted_client_header_only_from_a_trusted_proxy(
    api_app: FastAPI, api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Behind the proxy each client has its own bucket; a caller that reaches the app
    directly cannot get a fresh bucket by changing the header."""
    monkeypatch.setenv("LIBRARY_TRUSTED_CLIENT_IP_HEADER", "CF-Connecting-IP")
    monkeypatch.setenv("LIBRARY_TRUSTED_PROXY_CIDRS", "10.0.0.0/8")
    get_settings.cache_clear()
    limit = CLIENT_LIMITS[AccountRoute.FORGOT_PASSWORD]
    body = {"email": "someone@example.com"}
    path = "/api/auth/forgot-password"
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(api_database_url))

    def post(client: TestClient, header: str) -> object:
        return client.post(path, json=body, headers={"CF-Connecting-IP": header})

    # One client at a time: each runs the app in a loop of its own.
    with job_app.replace_connector(connector), TestClient(api_app, client=("10.0.0.7", 1)) as proxy:
        first = [post(proxy, "203.0.113.1").status_code for _ in range(limit.requests)]  # type: ignore[attr-defined]
        over = post(proxy, "203.0.113.1")
        other = post(proxy, "203.0.113.2")
    with (
        job_app.replace_connector(connector),
        TestClient(api_app, client=("192.0.2.9", 1)) as direct,
    ):
        rotating = [
            post(direct, f"203.0.113.{100 + i}").status_code  # type: ignore[attr-defined]
            for i in range(limit.requests + 1)
        ]

    assert first == [202] * limit.requests
    assert over.status_code == 429  # type: ignore[attr-defined]
    assert 0 < int(over.headers["Retry-After"]) <= limit.window_seconds  # type: ignore[attr-defined]
    assert other.status_code == 202  # type: ignore[attr-defined]
    assert rotating == [202] * limit.requests + [429]


# ------------------------------------------------------------ /api/auth/me


def test_me_shows_the_accounts_own_email_and_whether_it_is_confirmed(
    client_for: OpenClient, api_database_url: str
) -> None:
    confirmed, pending, none = (create_user(api_database_url) for _ in range(3))
    first, second = _address(), _address()
    give_email(api_database_url, confirmed, first)
    give_email(api_database_url, pending, second, verified=False)

    answers = {
        user.id: client_for(user).get("/api/auth/me").json() for user in (confirmed, pending, none)
    }

    assert (answers[confirmed.id]["email"], answers[confirmed.id]["email_verified"]) == (
        first,
        True,
    )
    assert (answers[pending.id]["email"], answers[pending.id]["email_verified"]) == (
        second,
        False,
    )
    assert (answers[none.id]["email"], answers[none.id]["email_verified"]) == (None, False)


def test_no_other_members_email_shows(client_for: OpenClient, api_database_url: str) -> None:
    """Members see each other in the household, but not each other's addresses."""
    me, other = create_user(api_database_url), create_user(api_database_url)
    theirs = _address()
    give_email(api_database_url, other, theirs)
    client = client_for(me)

    for path in ("/api/auth/me", "/api/household/members", "/api/household"):
        answer = client.get(path)
        assert answer.status_code == 200, (path, answer.text)
        assert theirs not in answer.text, path
