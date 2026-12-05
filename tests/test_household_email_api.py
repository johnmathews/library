"""The household's mail-in address and allowed senders over the API (plan W27, contract C6).

Every member sees the address, to forward mail to it; a household admin gives
it a new one and sets whose mail it takes. The address is the dropbox's with
the household's token as its ``+tag``, and it is shown again on every read, so
the token is stored encrypted beside its hash.
"""

import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.config import get_settings
from library.email_routing import TOKEN_LENGTH, token_hash
from library.households import email_in
from library.models import HouseholdRole
from tests.conftest import AuthUser, OpenClient, _fetch_all, create_user, fetch_all
from tests.test_tenancy_context import execute

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("created_households")]

ADDRESS = re.compile(rf"^dropbox\+([a-z2-7]{{{TOKEN_LENGTH}}})@example\.com$")


@pytest.fixture
def mail_in_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A mailbox to poll, the dropbox's address and a secret key: mail-in is set up."""
    monkeypatch.setenv("LIBRARY_EMAIL_HOST", "imap.example.test")
    monkeypatch.setenv("LIBRARY_EMAIL_ADDRESS", "dropbox@example.com")
    monkeypatch.setenv("LIBRARY_SECRET_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _household_of(database_url: str, user: AuthUser, role: HouseholdRole) -> int:
    [(household_id,)] = execute(
        database_url,
        "INSERT INTO households (name) VALUES (:n) RETURNING id",
        n=f"Mail-in {uuid.uuid4().hex[:8]}",
    )
    execute(
        database_url,
        "INSERT INTO household_memberships (household_id, user_id, role) VALUES (:h, :u, :r)",
        h=household_id,
        u=user.id,
        r=role.value,
    )
    return int(household_id)


def _working_in(
    client_for: OpenClient, database_url: str, role: HouseholdRole
) -> tuple[TestClient, int]:
    user = create_user(database_url)
    household = _household_of(database_url, user, role)
    client = client_for(user)
    switched = client.post("/api/auth/active-household", json={"household_id": household})
    assert switched.status_code == 200, switched.text
    return client, household


def _tokens(database_url: str, household_id: int) -> list[tuple[str, str, str]]:
    rows = fetch_all(
        database_url,
        "SELECT token_hash, ciphertext, state FROM household_email_tokens "
        "WHERE household_id = :h ORDER BY id",
        h=household_id,
    )
    return [(str(a), str(b), str(c)) for a, b, c in rows]


@pytest.mark.usefixtures("mail_in_on")
def test_a_member_s_first_read_gives_the_household_its_address(
    client_for: OpenClient, api_database_url: str
) -> None:
    client, household = _working_in(client_for, api_database_url, HouseholdRole.VIEWER)

    first = client.get("/api/household/email")
    again = client.get("/api/household/email")

    assert first.status_code == 200, first.text
    body = first.json()
    assert set(body) == {"enabled", "address", "previous_address_until", "senders"}
    assert body["enabled"] is True
    assert body["previous_address_until"] is None
    assert body["senders"] == []
    match = ADDRESS.match(body["address"])
    assert match is not None, body["address"]
    assert again.json() == body
    # Stored as a hash and a ciphertext, never as the token itself.
    [(stored_hash, ciphertext, state)] = _tokens(api_database_url, household)
    assert (stored_hash, state) == (token_hash(match.group(1)), "active")
    assert match.group(1) not in ciphertext


@pytest.mark.usefixtures("mail_in_on")
def test_the_demo_household_gets_no_address(client_for: OpenClient, api_database_url: str) -> None:
    """Strangers use the demo household, so it never has an address to mail (F2).

    A member who is not a demo account (demo accounts are refused the route
    outright) reads it with mail-in set up: no address, and no token stored,
    on the first read or any later one. The control is the first test above.
    """
    client, household = _working_in(client_for, api_database_url, HouseholdRole.OWNER)
    execute(api_database_url, "UPDATE households SET is_demo = true WHERE id = :h", h=household)

    first = client.get("/api/household/email")
    again = client.get("/api/household/email")

    assert first.status_code == 200, first.text
    assert first.json() == {
        "enabled": True,
        "address": None,
        "previous_address_until": None,
        "senders": [],
    }
    assert again.json() == first.json()
    assert _tokens(api_database_url, household) == []


async def test_ensure_token_leaves_the_demo_household_without_one(
    api_database_url: str, mail_in_on: None
) -> None:
    """The service itself, which the CLI calls too: a no-op for the demo household."""
    engine = create_async_engine(api_database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            household = await session.scalar(
                text("INSERT INTO households (name, is_demo) VALUES (:n, true) RETURNING id"),
                {"n": f"Demo {uuid.uuid4().hex[:8]}"},
            )
            await email_in.ensure_token(session, int(household), get_settings())
            await session.commit()
    finally:
        await engine.dispose()
    rows = await _fetch_all(
        api_database_url,
        "SELECT count(*) FROM household_email_tokens WHERE household_id = :h",
        h=household,
    )
    assert rows == [(0,)]


def test_without_mail_in_set_up_there_is_no_address_and_no_rotation(
    client_for: OpenClient, api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARY_EMAIL_HOST", "imap.example.test")
    monkeypatch.delenv("LIBRARY_EMAIL_ADDRESS", raising=False)
    monkeypatch.setenv("LIBRARY_SECRET_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    client, household = _working_in(client_for, api_database_url, HouseholdRole.ADMIN)
    try:
        read = client.get("/api/household/email")
        rotated = client.post("/api/household/email/rotate")
    finally:
        get_settings.cache_clear()

    assert read.status_code == 200
    assert read.json() == {
        "enabled": False,
        "address": None,
        "previous_address_until": None,
        "senders": [],
    }
    assert rotated.status_code == 503
    assert "LIBRARY_EMAIL_ADDRESS" in rotated.json()["detail"]
    assert _tokens(api_database_url, household) == []


@pytest.mark.usefixtures("mail_in_on")
def test_rotating_gives_a_new_address_and_keeps_the_old_one_for_its_grace(
    client_for: OpenClient, api_database_url: str
) -> None:
    client, household = _working_in(client_for, api_database_url, HouseholdRole.ADMIN)
    old = client.get("/api/household/email").json()["address"]

    rotated = client.post("/api/household/email/rotate")

    assert rotated.status_code == 200, rotated.text
    body = rotated.json()
    assert body["address"] != old
    assert ADDRESS.match(body["address"])
    until = datetime.fromisoformat(body["previous_address_until"])
    assert abs(until - (datetime.now(UTC) + email_in.GRACE)).total_seconds() < 60
    assert [state for _, _, state in _tokens(api_database_url, household)] == ["grace", "active"]


@pytest.mark.usefixtures("mail_in_on")
def test_a_token_the_key_cannot_read_is_no_address_logged_and_a_new_one_fixes_it(
    client_for: OpenClient,
    api_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """After ``LIBRARY_SECRET_KEY`` changes, the stored token cannot be shown: the
    household reads no address, the log names it and the remedy, and *Get a new
    address* gives it one again (#267)."""
    client, household = _working_in(client_for, api_database_url, HouseholdRole.ADMIN)
    old = client.get("/api/household/email").json()["address"]
    assert ADDRESS.match(old)
    monkeypatch.setenv("LIBRARY_SECRET_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()

    with caplog.at_level("WARNING", logger="library.households.email_in"):
        read = client.get("/api/household/email")

    assert read.status_code == 200, read.text
    assert read.json()["enabled"] is True
    assert read.json()["address"] is None
    unreadable = [r.getMessage() for r in caplog.records if r.name == "library.households.email_in"]
    assert len(unreadable) == 1, unreadable
    assert f"household {household}" in unreadable[0]
    assert "Get a new address" in unreadable[0]

    rotated = client.post("/api/household/email/rotate")

    assert rotated.status_code == 200, rotated.text
    assert ADDRESS.match(rotated.json()["address"])
    # The unreadable token still routes for its grace: inbound mail is matched
    # on the tag's hash (``email_in.owner_of``), which no key goes into.
    tokens = _tokens(api_database_url, household)
    assert [state for _, _, state in tokens] == ["grace", "active"]
    old_tag = ADDRESS.match(old)
    assert old_tag is not None
    assert tokens[0][0] == token_hash(old_tag.group(1))


@pytest.mark.usefixtures("mail_in_on")
def test_the_senders_are_replaced_whole_with_case_and_duplicates_folded(
    client_for: OpenClient, api_database_url: str
) -> None:
    client, _ = _working_in(client_for, api_database_url, HouseholdRole.ADMIN)

    first = client.put(
        "/api/household/email/senders",
        json={"senders": ["B@Example.org", " a@example.org ", "b@example.org"]},
    )
    cleared = client.put("/api/household/email/senders", json={"senders": []})

    assert first.status_code == 200, first.text
    assert first.json()["senders"] == ["a@example.org", "b@example.org"]
    assert cleared.json()["senders"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"senders": ["a@example.org"], "extra": 1},
        {"senders": ["not-an-address"]},
        {"senders": ["two@at@example.org"]},
        {"senders": ["Name <a@example.org>"]},
        {"senders": [f"{'x' * 250}@example.org"]},
        {"senders": [f"s{i}@example.org" for i in range(email_in.MAX_SENDERS + 1)]},
        {"senders": "a@example.org"},
    ],
)
def test_a_sender_list_it_cannot_take_is_refused(
    client_for: OpenClient, api_database_url: str, body: dict[str, object]
) -> None:
    client, household = _working_in(client_for, api_database_url, HouseholdRole.ADMIN)

    reply = client.put("/api/household/email/senders", json=body)

    assert reply.status_code == 422
    assert (
        fetch_all(
            api_database_url,
            "SELECT 1 FROM household_email_senders WHERE household_id = :h",
            h=household,
        )
        == []
    )


def test_the_limits_themselves_are_taken(client_for: OpenClient, api_database_url: str) -> None:
    client, _ = _working_in(client_for, api_database_url, HouseholdRole.ADMIN)
    longest = f"{'x' * (254 - len('@example.org'))}@example.org"
    senders = [longest, *(f"s{i}@example.org" for i in range(email_in.MAX_SENDERS - 1))]

    reply = client.put("/api/household/email/senders", json={"senders": senders})

    assert reply.status_code == 200, reply.text
    assert len(reply.json()["senders"]) == email_in.MAX_SENDERS


@pytest.mark.usefixtures("mail_in_on")
@pytest.mark.parametrize("role", [HouseholdRole.MEMBER, HouseholdRole.VIEWER])
def test_only_a_household_admin_changes_them(
    client_for: OpenClient, api_database_url: str, role: HouseholdRole
) -> None:
    client, household = _working_in(client_for, api_database_url, role)

    rotated = client.post("/api/household/email/rotate")
    senders = client.put("/api/household/email/senders", json={"senders": ["a@example.org"]})

    assert (rotated.status_code, senders.status_code) == (403, 403)
    assert _tokens(api_database_url, household) == []


@pytest.mark.usefixtures("mail_in_on")
def test_the_triage_page_counts_the_household_s_own_allowlist(
    client_for: OpenClient, api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Routed, the env list counts for the operator's household alone; empty lets no one in."""
    monkeypatch.setenv("LIBRARY_EMAIL_ALLOWED_SENDERS", "legacy-1@example.org,legacy-2@example.org")
    get_settings.cache_clear()
    client, household = _working_in(client_for, api_database_url, HouseholdRole.ADMIN)
    empty = client.get("/api/settings/email-triage").json()["allowlist"]
    client.put("/api/household/email/senders", json={"senders": ["own@example.org"]})
    own = client.get("/api/settings/email-triage").json()["allowlist"]
    monkeypatch.setenv("LIBRARY_EMAIL_HOUSEHOLD_ID", str(household))
    get_settings.cache_clear()
    as_operator = client.get("/api/settings/email-triage").json()["allowlist"]

    assert empty == {"configured": True, "count": 0}
    assert own == {"configured": True, "count": 1}
    assert as_operator == {"configured": True, "count": 3}
