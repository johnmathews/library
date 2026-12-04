"""The routes that take an address answer the same whatever the address.

Two things make that true, and each has its own test here:

- **The answer.** Forgot-password and resend answer an unknown, a verified,
  an unverified and a disabled address with the same status, body and
  headers; only the right account gets a mail.
- **The timing.** The account lookup and the mail job run after the response
  has gone (a background task), so how long the answer takes says nothing.
  A test client runs background tasks before it returns, so it cannot see
  the order: these tests drive the app as raw ASGI and record the order of
  the response's ``send`` events and the lookup.
"""

import asyncio
import json
import uuid
from collections.abc import MutableMapping
from typing import Any

import pytest
from fastapi import FastAPI

import library.api.auth as auth_api
from library.accounts import mail
from library.accounts.models import TokenPurpose
from tests.accounts.conftest import run_mail_jobs
from tests.conftest import AuthUser, OpenClient, create_user
from tests.test_auth import execute_sql

pytestmark = pytest.mark.integration

#: The anonymous routes that take an address, and which account state gets a mail.
ROUTES: dict[str, str] = {
    "/api/auth/forgot-password": "verified",
    "/api/auth/verify-email/resend": "unverified",
}

STATES: tuple[str, ...] = ("unknown", "verified", "unverified", "disabled")


def _address() -> str:
    return f"probe-{uuid.uuid4().hex[:10]}@example.com"


def _account_in(state: str, database_url: str) -> str:
    """An address whose account is in ``state``; ``unknown`` has no account."""
    email = _address()
    if state == "unknown":
        return email
    user: AuthUser = create_user(database_url)
    execute_sql(
        database_url,
        "UPDATE users SET email = :e, email_verified_at = CASE WHEN :v THEN now() END, "
        "is_active = :a WHERE id = :i",
        e=email,
        v=state in ("verified", "disabled"),
        a=state != "disabled",
        i=user.id,
    )
    return email


@pytest.mark.parametrize("path", sorted(ROUTES))
def test_every_address_gets_the_same_answer_and_only_the_right_one_gets_mail(
    path: str,
    client_for: OpenClient,
    api_database_url: str,
    system_database_url: str,
    outbox: list[mail.MailMessage],
) -> None:
    addresses = {state: _account_in(state, api_database_url) for state in STATES}
    anonymous = client_for(None)

    answers = {
        state: anonymous.post(path, json={"email": email}) for state, email in addresses.items()
    }

    drop = {"date"}
    shapes = {
        state: (
            answer.status_code,
            answer.content,
            sorted((k, v) for k, v in answer.headers.items() if k not in drop),
        )
        for state, answer in answers.items()
    }
    assert shapes["unknown"][0] == 202
    assert all(shape == shapes["unknown"] for shape in shapes.values()), shapes
    assert run_mail_jobs(api_database_url, system_database_url) == 1
    assert [message.to for message in outbox] == [addresses[ROUTES[path]]]


# ------------------------------------------------------------------ the timing


def _scope(path: str) -> dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver"), (b"content-type", b"application/json")],
        "client": ("192.0.2.40", 50000),
        "server": ("testserver", 80),
    }


async def _drive(app: FastAPI, path: str, email: str) -> list[str]:
    """POST ``{"email": email}`` to ``path`` as raw ASGI; the events, in order."""
    events: list[str] = []
    body = json.dumps({"email": email}).encode()
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.sleep(3600)  # the client stays connected
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            events.append(f"start {message['status']}")
        elif message["type"] == "http.response.body" and not message.get("more_body"):
            events.append("body sent")

    async def spy(address: str, purpose: TokenPurpose) -> None:
        events.append(f"lookup {purpose.value}")

    original = auth_api.queue_account_mail
    auth_api.queue_account_mail = spy  # type: ignore[assignment]
    try:
        await asyncio.wait_for(app(_scope(path), receive, send), timeout=30)
    finally:
        auth_api.queue_account_mail = original
    return events


@pytest.mark.parametrize("path", sorted(ROUTES))
@pytest.mark.parametrize("state", ["unknown", "verified"])
def test_the_lookup_runs_after_the_response_has_gone(
    path: str, state: str, api_app: FastAPI, client_for: OpenClient, api_database_url: str
) -> None:
    client_for(None)  # the app's lifespan is running, as in production
    email = _account_in(state, api_database_url)

    events = asyncio.run(_drive(api_app, path, email))

    purpose = "reset_password" if path.endswith("forgot-password") else "verify_email"
    assert events == ["start 202", "body sent", f"lookup {purpose}"]
