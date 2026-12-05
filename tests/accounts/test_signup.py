"""W32: public signup, behind ``LIBRARY_SIGNUP_ENABLED`` (docs/accounts.md §1.7).

The acceptance criteria this proves (plan W32, and the coordinator's checks):

1. With the flag off, every signup route answers 404.
2. A signup needs a solved, signed, unexpired ALTCHA challenge, spent once.
3. The daily limits (per client, per email domain, in all) hold, counted in
   ``signup_attempts``.
4. Verifying the email creates exactly one household, owned by the account.
5. A signup to an address that has an account answers exactly like a fresh
   one; the owner gets a mail and no account is made.
6. The newest signup to a pending address replaces it; verifying needs the
   signup's password, which a link alone cannot guess for long.
7. Accounts left unverified for 7 days are purged.
"""

import asyncio
import base64
import hashlib
import json
import logging
import uuid
from collections.abc import Iterator, MutableMapping
from datetime import UTC, datetime, timedelta
from typing import Any

import altcha
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from procrastinate import PsycopgConnector

import library.app as app_module
from library.accounts import mail, signup
from library.accounts.limits import CLIENT_LIMITS, VERIFY_PASSWORD_FAILURES, AccountRoute
from library.accounts.tasks import PURGE_TASK_NAME, purge_signups
from library.auth.route_policy import ROUTE_POLICY
from library.auth.service import authenticate_user
from library.config import get_settings
from library.jobs import job_app, procrastinate_conninfo
from tests.accounts.conftest import run_mail_jobs, system_factory, token_in
from tests.accounts.test_account_email import give_email
from tests.conftest import AuthUser, OpenClient, create_user, fetch_all
from tests.test_auth import execute_sql

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("created_households")]

TERMS: str = "2026-12"
SECRET: str = "s" * 40
PASSWORD: str = "a quiet lantern over seven hills"
OTHER_PASSWORD: str = "four bright kettles in the hallway"


@pytest.fixture(autouse=True)
def signup_on(monkeypatch: pytest.MonkeyPatch, outbox: list[mail.MailMessage]) -> Iterator[None]:
    """Signup on, with an easy proof of work. The startup refusal is taken out here
    (the legal pages, W36, do not exist yet); its own tests are below."""
    monkeypatch.setenv("LIBRARY_SIGNUP_ENABLED", "true")
    monkeypatch.setenv("LIBRARY_SIGNUP_TERMS_VERSION", TERMS)
    monkeypatch.setenv("LIBRARY_ALTCHA_HMAC_SECRET", SECRET)
    monkeypatch.setenv("LIBRARY_ALTCHA_MAX_NUMBER", "1000")

    async def allowed(_: object) -> None:
        return None

    monkeypatch.setattr(app_module, "check_signup_or_refuse", allowed)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _address(domain: str = "example.com") -> str:
    return f"new-{uuid.uuid4().hex[:10]}@{domain}"


def solve(challenge: dict[str, Any]) -> str:
    """What the ALTCHA widget sends: the solved challenge, as base64 JSON."""
    solution = altcha.solve_challenge_v1(
        challenge["challenge"], challenge["salt"], challenge["algorithm"], challenge["maxNumber"]
    )
    assert solution is not None
    payload = {
        "algorithm": challenge["algorithm"],
        "challenge": challenge["challenge"],
        "number": solution.number,
        "salt": challenge["salt"],
        "signature": challenge["signature"],
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()


def proof(client: TestClient) -> str:
    response = client.get("/api/auth/signup/challenge")
    assert response.status_code == 200, response.text
    return solve(response.json())


def form(client: TestClient, email: str, **changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "email": email,
        "password": PASSWORD,
        "display_name": "Ann Example",
        "accept_terms": True,
        "terms_version": TERMS,
        "altcha": proof(client),
    }
    body.update(changes)
    return body


def sign_up(client: TestClient, email: str, **changes: Any) -> Response:
    return client.post("/api/auth/signup", json=form(client, email, **changes))


def _users_with(database_url: str, email: str) -> list[tuple[Any, ...]]:
    return fetch_all(
        database_url,
        "SELECT id, display_name, signed_up_at IS NOT NULL, email_verified_at IS NOT NULL "
        "FROM users WHERE lower(email) = lower(:e)",
        e=email,
    )


def _households_of(database_url: str, user_id: int) -> list[tuple[Any, ...]]:
    return fetch_all(
        database_url,
        "SELECT h.name, m.role FROM household_memberships m "
        "JOIN households h ON h.id = m.household_id WHERE m.user_id = :u",
        u=user_id,
    )


def _verify(client: TestClient, token: str, password: str | None = None) -> Response:
    body: dict[str, str] = {"token": token}
    if password is not None:
        body["password"] = password
    return client.post("/api/auth/verify-email", json=body)


def _login(client: TestClient, name: str, password: str) -> Response:
    return client.post("/api/auth/login", json={"username": name, "password": password})


def _last_mail_to(email: str) -> mail.MailMessage:
    return [message for message in mail.MEMORY_OUTBOX if message.to == email][-1]


# ------------------------------------------------------------------ the flag


#: Every signup route the app has, read from the route policy so a new one is covered.
SIGNUP_ROUTES: list[tuple[str, str]] = sorted(
    key for key in ROUTE_POLICY if key[1].startswith("/api/auth/signup")
)


def test_the_policy_lists_the_three_signup_routes() -> None:
    assert len(SIGNUP_ROUTES) == 3


@pytest.mark.parametrize(("method", "path"), SIGNUP_ROUTES)
def test_every_signup_route_is_404_while_the_flag_is_off(
    method: str, path: str, client_for: OpenClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARY_SIGNUP_ENABLED", "false")
    get_settings.cache_clear()
    response = client_for(None).request(method, path, json={})
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_the_config_says_what_the_form_needs(client_for: OpenClient) -> None:
    response = client_for(None).get("/api/auth/signup/config")
    assert response.status_code == 200
    assert response.json() == {
        "terms_version": TERMS,
        "terms_url": "/api/legal/terms",
        "privacy_url": "/api/legal/privacy",
        "password_min_length": 15,
        "password_max_length": 64,
    }


def test_a_challenge_is_signed_never_cached_and_limited_per_client(
    client_for: OpenClient,
) -> None:
    anonymous = client_for(None)
    first = anonymous.get("/api/auth/signup/challenge")
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    assert set(first.json()) == {"algorithm", "challenge", "maxNumber", "salt", "signature"}
    assert "expires=" in first.json()["salt"]
    for _ in range(CLIENT_LIMITS[AccountRoute.SIGNUP_CHALLENGE].requests - 1):
        anonymous.get("/api/auth/signup/challenge")
    over = anonymous.get("/api/auth/signup/challenge")
    assert over.status_code == 429
    assert int(over.headers["Retry-After"]) > 0


# --------------------------------------------------------- the whole journey


def test_signing_up_and_verifying_creates_one_household_owned_by_the_account(
    client_for: OpenClient, api_database_url: str, system_database_url: str
) -> None:
    anonymous = client_for(None)
    email = _address()

    answer = sign_up(anonymous, email.upper())

    assert answer.status_code == 202, answer.text
    assert answer.content == b""
    [(user_id, name, from_signup, verified)] = _users_with(api_database_url, email)
    assert (name, from_signup, verified) == ("Ann Example", True, False)
    assert fetch_all(
        api_database_url,
        "SELECT email, terms_version, terms_accepted_at IS NOT NULL FROM users WHERE id = :i",
        i=user_id,
    ) == [(email, TERMS, True)]
    assert _households_of(api_database_url, user_id) == []
    # Not before the email is confirmed: a right password says so, a wrong one does not.
    early = _login(anonymous, email, PASSWORD)
    assert early.status_code == 403
    assert "Confirm your email address first" in early.json()["detail"]
    assert _login(anonymous, email, OTHER_PASSWORD).status_code == 401

    assert run_mail_jobs(api_database_url, system_database_url) == 1
    token = token_in(_last_mail_to(email))
    assert _verify(anonymous, token).status_code == 403  # the signup's password is needed
    assert _verify(anonymous, token, PASSWORD).status_code == 204

    assert _households_of(api_database_url, user_id) == [("Ann Example's household", "owner")]
    assert _verify(anonymous, token, PASSWORD).status_code == 400  # used
    assert _households_of(api_database_url, user_id) == [("Ann Example's household", "owner")]
    signed_in = _login(client_for(None), email, PASSWORD)
    assert signed_in.status_code == 200, signed_in.text


def test_an_account_invited_meanwhile_gets_no_household_of_its_own(
    client_for: OpenClient, api_database_url: str, system_database_url: str
) -> None:
    """Exactly one household: verification makes one only for an account in none."""
    anonymous = client_for(None)
    email = _address()
    assert sign_up(anonymous, email).status_code == 202
    [(user_id, *_)] = _users_with(api_database_url, email)
    execute_sql(
        api_database_url,
        "INSERT INTO household_memberships (household_id, user_id, role) VALUES (1, :u, 'member')",
        u=user_id,
    )
    assert run_mail_jobs(api_database_url, system_database_url) == 1

    assert _verify(anonymous, token_in(_last_mail_to(email)), PASSWORD).status_code == 204

    assert len(_households_of(api_database_url, user_id)) == 1


# ------------------------------------------------------------- no enumeration


def test_an_address_with_an_account_gets_the_same_answer_and_its_owner_a_mail(
    client_for: OpenClient,
    api_database_url: str,
    system_database_url: str,
    outbox: list[mail.MailMessage],
) -> None:
    owner: AuthUser = create_user(api_database_url)
    taken = _address()
    give_email(api_database_url, owner, taken)
    anonymous = client_for(None)

    fresh = sign_up(anonymous, _address())
    known = sign_up(anonymous, taken.upper())

    drop = {"date"}
    assert (fresh.status_code, fresh.content) == (known.status_code, known.content) == (202, b"")
    assert {k: v for k, v in fresh.headers.items() if k not in drop} == {
        k: v for k, v in known.headers.items() if k not in drop
    }
    assert [row[0] for row in _users_with(api_database_url, taken)] == [owner.id]
    assert run_mail_jobs(api_database_url, system_database_url) == 2
    exists = _last_mail_to(taken)
    assert exists.subject == "You already have a Library account"
    assert "#token=" not in exists.body
    assert _login(client_for(None), owner.username, owner.password).status_code == 200


async def _drive_signup(app: FastAPI, body: dict[str, Any]) -> list[str]:
    """POST a signup as raw ASGI; the response's events and the account work, in order."""
    events: list[str] = []
    raw = json.dumps(body).encode()
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": raw, "more_body": False}
        await asyncio.sleep(3600)
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            events.append(f"start {message['status']}")
        elif message["type"] == "http.response.body" and not message.get("more_body"):
            events.append("body sent")

    async def spy(form: signup.SignupForm) -> None:
        events.append("account work")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/auth/signup",
        "raw_path": b"/api/auth/signup",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver"), (b"content-type", b"application/json")],
        "client": ("192.0.2.41", 50000),
        "server": ("testserver", 80),
    }
    original = signup.complete_signup
    signup.complete_signup = spy  # type: ignore[assignment]
    try:
        await asyncio.wait_for(app(scope, receive, send), timeout=30)
    finally:
        signup.complete_signup = original
    return events


@pytest.mark.parametrize("taken", [False, True])
def test_the_account_is_looked_up_after_the_answer_has_gone(
    taken: bool, api_app: FastAPI, client_for: OpenClient, api_database_url: str
) -> None:
    anonymous = client_for(None)
    email = _address()
    if taken:
        give_email(api_database_url, create_user(api_database_url), email)

    events = asyncio.run(_drive_signup(api_app, form(anonymous, email)))

    assert events == ["start 202", "body sent", "account work"]


# ------------------------------------------------- squatting and replacement


def test_the_newest_signup_to_a_pending_address_replaces_it(
    client_for: OpenClient, api_database_url: str, system_database_url: str
) -> None:
    """Someone signs up first with another person's address; the owner's own signup
    takes the account back, and the first signup's link stops working."""
    anonymous = client_for(None)
    email = _address()
    assert (
        sign_up(anonymous, email, password=OTHER_PASSWORD, display_name="Squatter").status_code
        == 202
    )
    assert run_mail_jobs(api_database_url, system_database_url) == 1
    first_link = token_in(_last_mail_to(email))

    assert sign_up(anonymous, email).status_code == 202
    assert run_mail_jobs(api_database_url, system_database_url) == 1
    second_link = token_in(_last_mail_to(email))

    [(user_id, name, _, _)] = _users_with(api_database_url, email)
    assert name == "Ann Example"
    assert _verify(anonymous, first_link, OTHER_PASSWORD).status_code == 400
    assert _verify(anonymous, second_link, OTHER_PASSWORD).status_code == 403
    assert _verify(anonymous, second_link, PASSWORD).status_code == 204
    assert _login(client_for(None), email, OTHER_PASSWORD).status_code == 401
    assert _login(client_for(None), email, PASSWORD).status_code == 200
    assert _households_of(api_database_url, user_id) == [("Ann Example's household", "owner")]


def test_replacing_a_pending_signup_is_capped_per_address(
    client_for: OpenClient, api_database_url: str, system_database_url: str
) -> None:
    """Three signup mails an hour per address: a fourth signup replaces nothing."""
    anonymous = client_for(None)
    email = _address()
    passwords = [f"{PASSWORD} {n}" for n in range(4)]
    for password in passwords:
        assert sign_up(anonymous, email, password=password).status_code == 202

    assert run_mail_jobs(api_database_url, system_database_url) == 3
    token = token_in(_last_mail_to(email))
    assert _verify(anonymous, token, passwords[3]).status_code == 403
    assert _verify(anonymous, token, passwords[2]).status_code == 204


def test_wrong_passwords_on_one_link_are_limited_and_leave_it_working(
    client_for: OpenClient, api_database_url: str, system_database_url: str
) -> None:
    anonymous = client_for(None)
    email = _address()
    assert sign_up(anonymous, email).status_code == 202
    assert run_mail_jobs(api_database_url, system_database_url) == 1
    token = token_in(_last_mail_to(email))

    asked = [_verify(anonymous, token).status_code for _ in range(3)]  # no password: not counted
    wrong = [
        _verify(anonymous, token, f"guess {n}").status_code
        for n in range(VERIFY_PASSWORD_FAILURES.requests)
    ]
    over = _verify(anonymous, token, PASSWORD)

    assert asked == [403] * 3
    assert wrong == [403] * VERIFY_PASSWORD_FAILURES.requests
    assert over.status_code == 429
    assert 0 < int(over.headers["Retry-After"]) <= VERIFY_PASSWORD_FAILURES.window_seconds
    assert fetch_all(
        api_database_url,
        "SELECT count(*) FROM account_tokens t JOIN users u ON u.id = t.user_id "
        "WHERE lower(u.email) = :e AND t.used_at IS NULL",
        e=email,
    ) == [(1,)]


# ------------------------------------------------------------- proof of work


def _altcha(**changes: Any) -> str:
    options: dict[str, Any] = {
        "hmac_key": SECRET,
        "max_number": 1000,
        "expires": datetime.now(UTC) + timedelta(minutes=5),
    }
    options.update(changes)
    challenge = altcha.create_challenge_v1(altcha.ChallengeOptionsV1(**options))
    return solve(dict(challenge.to_dict()))


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(lambda: "not base64 at all", id="garbage"),
        pytest.param(
            lambda: _altcha(hmac_key="another key of forty characters at least"), id="wrong-key"
        ),
        pytest.param(
            lambda: _altcha(expires=datetime.now(UTC) - timedelta(seconds=1)), id="expired"
        ),
        pytest.param(lambda: _altcha(expires=None), id="no-expiry"),
    ],
)
def test_a_proof_of_work_that_is_not_ours_or_has_expired_is_refused(
    payload: Any, client_for: OpenClient, api_database_url: str
) -> None:
    anonymous = client_for(None)
    email = _address()
    refused = sign_up(anonymous, email, altcha=payload())
    assert refused.status_code == 400
    assert "did not pass" in refused.json()["detail"]
    assert _users_with(api_database_url, email) == []


def test_the_payload_the_widget_posts_is_accepted(
    client_for: OpenClient, api_database_url: str
) -> None:
    """The altcha 2.3.0 widget reads ``maxNumber`` (or ``maxnumber``) from the
    challenge, hashes ``salt + number`` with SHA-256, and posts base64 of
    ``{algorithm, challenge, number, salt, signature, took}``, in that order."""
    anonymous = client_for(None)
    challenge = anonymous.get("/api/auth/signup/challenge").json()
    number = next(
        n
        for n in range(challenge["maxNumber"] + 1)
        if hashlib.sha256(f"{challenge['salt']}{n}".encode()).hexdigest() == challenge["challenge"]
    )
    posted = {
        "algorithm": "SHA-256",
        "challenge": challenge["challenge"],
        "number": number,
        "salt": challenge["salt"],
        "signature": challenge["signature"],
        "took": 412,
    }
    widget = base64.b64encode(json.dumps(posted, separators=(",", ":")).encode()).decode()
    email = _address()

    assert challenge["algorithm"] == "SHA-256"
    assert sign_up(anonymous, email, altcha=widget).status_code == 202
    assert len(_users_with(api_database_url, email)) == 1


def test_a_proof_of_work_is_spent_once(client_for: OpenClient, api_database_url: str) -> None:
    anonymous = client_for(None)
    payload = proof(anonymous)
    first = sign_up(anonymous, _address(), altcha=payload)
    replay_email = _address()
    replay = sign_up(anonymous, replay_email, altcha=payload)
    assert first.status_code == 202
    assert replay.status_code == 400
    assert _users_with(api_database_url, replay_email) == []


def test_a_spent_challenge_is_kept_in_the_database_for_every_process(
    client_for: OpenClient, api_database_url: str, system_database_url: str
) -> None:
    """Another worker, or the api after a restart, refuses it too: the spend is a row
    in ``altcha_used_challenges``, not a set in one process."""
    anonymous = client_for(None)
    payload = proof(anonymous)
    challenge = json.loads(base64.b64decode(payload))["challenge"]
    assert sign_up(anonymous, _address(), altcha=payload).status_code == 202

    [(stored, expires_in)] = fetch_all(
        api_database_url,
        "SELECT challenge, expires_at - now() FROM altcha_used_challenges WHERE challenge = :c",
        c=challenge,
    )
    assert stored == challenge
    assert timedelta(0) < expires_in <= timedelta(minutes=10)  # type: ignore[operator]

    async def spend_elsewhere() -> None:
        engine, factory = system_factory(system_database_url)  # a new connection
        try:
            async with factory() as session:
                await signup.spend(session, signup.verify_proof(payload, get_settings()))
        finally:
            await engine.dispose()  # type: ignore[attr-defined]

    with pytest.raises(signup.ProofOfWorkError):
        asyncio.run(spend_elsewhere())


# ---------------------------------------------------------------- the form


@pytest.mark.parametrize(
    ("changes", "detail"),
    [
        ({"email": "not an address"}, "does not look like an email address"),
        ({"accept_terms": False}, "Accept the terms"),
        ({"terms_version": "2020-01"}, "The terms have changed"),
        ({"password": "passwordpassword"}, "too easy to guess"),
        ({"display_name": "   "}, "Enter a name"),
    ],
)
def test_a_form_that_does_not_pass_is_refused_with_a_reason(
    changes: dict[str, Any], detail: str, client_for: OpenClient
) -> None:
    email = changes.pop("email", _address())
    refused = sign_up(client_for(None), email, **changes)
    assert refused.status_code == 422
    assert detail in refused.json()["detail"]


# ------------------------------------------------- signup without any terms


@pytest.fixture
def no_terms(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """None of the three legal settings: the owner's decision of 2026-12-05 (ADR 0001)."""
    for name in ("LIBRARY_SIGNUP_TERMS_VERSION", "LIBRARY_TERMS_PATH", "LIBRARY_PRIVACY_PATH"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.usefixtures("no_terms")
def test_with_no_terms_the_config_says_there_are_none(client_for: OpenClient) -> None:
    answer = client_for(None).get("/api/auth/signup/config")
    assert answer.status_code == 200
    body = answer.json()
    assert (body["terms_version"], body["terms_url"], body["privacy_url"]) == (None, None, None)


@pytest.mark.usefixtures("no_terms")
@pytest.mark.parametrize(
    "terms_fields",
    [
        {},  # what the form sends when there are no terms
        {"accept_terms": True, "terms_version": TERMS},  # a page loaded while there were
        {"accept_terms": False},
    ],
)
def test_with_no_terms_a_signup_succeeds_and_records_no_version(
    terms_fields: dict[str, Any], client_for: OpenClient, api_database_url: str
) -> None:
    anonymous = client_for(None)
    email = _address()
    body = form(anonymous, email)
    del body["accept_terms"], body["terms_version"]
    body.update(terms_fields)

    answer = anonymous.post("/api/auth/signup", json=body)

    assert answer.status_code == 202, answer.text
    [(user_id, *_)] = _users_with(api_database_url, email)
    assert fetch_all(
        api_database_url,
        "SELECT terms_version, terms_accepted_at FROM users WHERE id = :i",
        i=user_id,
    ) == [(None, None)]


def test_with_terms_a_signup_that_leaves_them_out_is_refused(client_for: OpenClient) -> None:
    anonymous = client_for(None)
    body = form(anonymous, _address())
    del body["accept_terms"], body["terms_version"]
    refused = anonymous.post("/api/auth/signup", json=body)
    assert refused.status_code == 422
    assert "Accept the terms" in refused.json()["detail"]


def test_an_unknown_field_is_refused(client_for: OpenClient) -> None:
    refused = sign_up(client_for(None), _address(), is_admin=True)
    assert refused.status_code == 422


# ------------------------------------------------------------- daily limits


@pytest.mark.parametrize(
    ("setting", "emails"),
    [
        ("LIBRARY_SIGNUP_DAILY_PER_CLIENT", lambda n: [_address() for _ in range(n)]),
        ("LIBRARY_SIGNUP_DAILY_PER_DOMAIN", lambda n: [_address("example.org") for _ in range(n)]),
        ("LIBRARY_SIGNUP_DAILY_GLOBAL", lambda n: [_address() for _ in range(n)]),
    ],
)
def test_each_daily_limit_holds(
    setting: str,
    emails: Any,
    client_for: OpenClient,
    api_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(setting, "2")
    get_settings.cache_clear()
    anonymous = client_for(None)
    first, second, third = emails(3)

    answers = [sign_up(anonymous, email).status_code for email in (first, second)]
    over = sign_up(anonymous, third)

    assert answers == [202, 202]
    assert over.status_code == 429
    assert over.headers["Retry-After"] == str(signup.LIMIT_RETRY_AFTER)
    assert _users_with(api_database_url, third) == []
    assert fetch_all(api_database_url, "SELECT count(*) FROM signup_attempts") == [(2,)]


def test_the_daily_limit_per_client_follows_the_trusted_header_and_is_5_by_default(
    api_app: FastAPI, api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Behind the proxy each visitor has a budget of 5 a day of their own. A caller
    that reaches the app directly cannot get a fresh one by changing the header."""
    monkeypatch.setenv("LIBRARY_TRUSTED_CLIENT_IP_HEADER", "CF-Connecting-IP")
    monkeypatch.setenv("LIBRARY_TRUSTED_PROXY_CIDRS", "10.0.0.0/8")
    get_settings.cache_clear()
    assert get_settings().signup_daily_per_client == 5
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(api_database_url))

    def post(client: TestClient, visitor: str) -> Response:
        body = form(client, _address())
        return client.post("/api/auth/signup", json=body, headers={"CF-Connecting-IP": visitor})

    # One client at a time: each runs the app in a loop of its own.
    with job_app.replace_connector(connector), TestClient(api_app, client=("10.0.0.7", 1)) as proxy:
        first = [post(proxy, "203.0.113.1").status_code for _ in range(5)]
        over = post(proxy, "203.0.113.1")
        other = post(proxy, "203.0.113.2")
    with (
        job_app.replace_connector(connector),
        TestClient(api_app, client=("192.0.2.9", 1)) as direct,
    ):
        rotating = [post(direct, f"203.0.113.{100 + n}").status_code for n in range(6)]

    assert first == [202] * 5
    assert over.status_code == 429
    assert over.headers["Retry-After"] == "3600"
    assert other.status_code == 202
    assert rotating == [202] * 5 + [429]


def test_the_limits_table_holds_no_address(client_for: OpenClient, api_database_url: str) -> None:
    anonymous = client_for(None)
    assert sign_up(anonymous, _address("example.net")).status_code == 202
    [(client_hash, domain)] = fetch_all(
        api_database_url, "SELECT client_hash, email_domain FROM signup_attempts"
    )
    assert domain == "example.net"
    assert len(str(client_hash)) == 64
    assert "testclient" not in str(client_hash)


def test_a_refused_signup_leaves_its_challenge_spent(
    client_for: OpenClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARY_SIGNUP_DAILY_GLOBAL", "1")
    get_settings.cache_clear()
    anonymous = client_for(None)
    assert sign_up(anonymous, _address()).status_code == 202
    payload = proof(anonymous)
    assert sign_up(anonymous, _address(), altcha=payload).status_code == 429
    monkeypatch.setenv("LIBRARY_SIGNUP_DAILY_GLOBAL", "10")
    get_settings.cache_clear()
    assert sign_up(anonymous, _address(), altcha=payload).status_code == 400


def test_signup_is_limited_per_client_within_the_hour(client_for: OpenClient) -> None:
    anonymous = client_for(None)
    allowed = CLIENT_LIMITS[AccountRoute.SIGNUP].requests
    bodies = [form(anonymous, _address(), altcha="x") for _ in range(allowed + 1)]
    answers = [anonymous.post("/api/auth/signup", json=body).status_code for body in bodies]
    assert answers == [400] * allowed + [429]


# ----------------------------------------------------------------- the logs


def test_a_signup_logs_no_address_password_or_token(
    client_for: OpenClient,
    api_database_url: str,
    system_database_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    anonymous = client_for(None)
    email = _address()
    assert sign_up(anonymous, email).status_code == 202
    assert run_mail_jobs(api_database_url, system_database_url) == 1
    token = token_in(_last_mail_to(email))
    assert _verify(anonymous, token, PASSWORD).status_code == 204

    assert "created unverified account" in caplog.text
    for secret in (email, email.split("@")[0], PASSWORD, token):
        assert secret not in caplog.text


# ------------------------------------------------------------------ the purge


def test_the_purge_deletes_only_stale_unverified_signups_and_old_records(
    api_database_url: str, system_database_url: str
) -> None:
    stale, fresh, verified, operator = (create_user(api_database_url) for _ in range(4))
    old = datetime.now(UTC) - signup.UNVERIFIED_TTL - timedelta(hours=1)
    for user, signed_up, is_verified in (
        (stale, old, False),
        (fresh, datetime.now(UTC), False),
        (verified, old, True),
    ):
        give_email(api_database_url, user, _address(), verified=is_verified)
        execute_sql(
            api_database_url,
            "UPDATE users SET signed_up_at = :s WHERE id = :i",
            s=signed_up,
            i=user.id,
        )
    give_email(api_database_url, operator, _address(), verified=False)
    # An account from signup is in no household until it verifies, and a verified
    # one that has left every household is in none either: it must stay.
    execute_sql(
        api_database_url,
        "DELETE FROM household_memberships WHERE user_id = ANY(:ids)",
        ids=[stale.id, fresh.id, verified.id],
    )
    execute_sql(
        api_database_url,
        "INSERT INTO signup_attempts (client_hash, email_domain, created_at) VALUES "
        "('a', 'example.com', now() - interval '3 days'), ('b', 'example.com', now())",
    )
    execute_sql(
        api_database_url,
        "INSERT INTO altcha_used_challenges (challenge, expires_at) VALUES "
        "('spent-old', now() - interval '1 minute'), ('spent-new', now() + interval '5 minutes')",
    )

    async def run() -> tuple[int, int, int]:
        engine, factory = system_factory(system_database_url)
        try:
            async with factory() as session:
                return await signup.purge(session)
        finally:
            await engine.dispose()  # type: ignore[attr-defined]

    assert asyncio.run(run()) == (1, 1, 1)
    remaining = {row[0] for row in fetch_all(api_database_url, "SELECT id FROM users")}
    assert stale.id not in remaining
    assert {fresh.id, verified.id, operator.id} <= remaining
    assert fetch_all(api_database_url, "SELECT client_hash FROM signup_attempts") == [("b",)]
    assert fetch_all(api_database_url, "SELECT challenge FROM altcha_used_challenges") == [
        ("spent-new",)
    ]


def test_the_purge_spares_a_stale_unverified_signup_that_is_in_a_household(
    client_for: OpenClient, api_database_url: str, system_database_url: str
) -> None:
    """A verified signup that ``user set-email`` sent back to pending, long after it
    signed up, owns a household: the purge must leave it and the household alone."""
    anonymous = client_for(None)
    email = _address()
    assert sign_up(anonymous, email).status_code == 202
    assert run_mail_jobs(api_database_url, system_database_url) == 1
    assert _verify(anonymous, token_in(_last_mail_to(email)), PASSWORD).status_code == 204
    [(user_id, *_)] = _users_with(api_database_url, email)
    execute_sql(
        api_database_url,
        "UPDATE users SET email_verified_at = NULL, signed_up_at = now() - interval '30 days' "
        "WHERE id = :i",
        i=user_id,
    )

    async def run() -> tuple[int, int, int]:
        engine, factory = system_factory(system_database_url)
        try:
            async with factory() as session:
                return await signup.purge(session)
        finally:
            await engine.dispose()  # type: ignore[attr-defined]

    assert asyncio.run(run())[0] == 0
    assert _users_with(api_database_url, email) != []
    assert _households_of(api_database_url, user_id) == [("Ann Example's household", "owner")]
    # Pending again: the right password is told to confirm the address first.
    assert _login(client_for(None), email, PASSWORD).status_code == 403


def test_the_purge_runs_every_night() -> None:
    periodic = job_app.periodic_registry.periodic_tasks[(PURGE_TASK_NAME, "")]
    assert periodic.cron == "23 4 * * *"
    assert periodic.task is purge_signups
    assert periodic.task.queueing_lock == PURGE_TASK_NAME


def test_a_pending_signup_does_not_authenticate(
    client_for: OpenClient, api_database_url: str, system_database_url: str
) -> None:
    """``authenticate_user`` agrees with the login route: not before the email is confirmed."""
    email = _address()
    assert sign_up(client_for(None), email).status_code == 202

    async def check() -> object:
        engine, factory = system_factory(system_database_url)
        try:
            async with factory() as session:
                return await authenticate_user(session, email, PASSWORD)
        finally:
            await engine.dispose()  # type: ignore[attr-defined]

    assert asyncio.run(check()) is None
