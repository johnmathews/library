"""Invites to a household: made by its admins, opened and accepted by token.

docs/api.md §1.26.3 and docs/admin.md §1.1.4. The token is shown once and
stored as its SHA-256; the invitee, who is not a member yet, finds the invite
through the ``household_invite_by_token`` function (migration 0055), which
answers for one digest and nothing else.
"""

import asyncio
import hashlib
import uuid
from collections.abc import Callable, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate import PsycopgConnector
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.config import get_settings
from library.households import invites
from library.households.service import AlreadyMemberError
from library.jobs import job_app, procrastinate_conninfo
from library.models import HouseholdRole, User
from tests.conftest import AuthUser, create_user, fetch_all, login
from tests.test_tenancy_context import execute

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("created_households")]

OpenClient = Callable[[AuthUser], TestClient]


@pytest.fixture
def client_for(api_app: FastAPI, app_database_url: str) -> Iterator[OpenClient]:
    """Opens a browser client signed in as the user; all closed after the test."""
    opened: list[TestClient] = []
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))

    def open_client(user: AuthUser) -> TestClient:
        client = TestClient(api_app)
        client.__enter__()
        opened.append(client)
        login(client, user)
        return client

    with job_app.replace_connector(connector):
        yield open_client
        for client in opened:
            client.__exit__(None, None, None)


def _household(database_url: str, roles: dict[AuthUser, HouseholdRole]) -> int:
    [(household_id,)] = execute(
        database_url,
        "INSERT INTO households (name) VALUES (:n) RETURNING id",
        n=f"Invited {uuid.uuid4().hex[:8]}",
    )
    for user, role in roles.items():
        execute(
            database_url,
            "INSERT INTO household_memberships (household_id, user_id, role) VALUES (:h, :u, :r)",
            h=household_id,
            u=user.id,
            r=role.value,
        )
    return int(household_id)


def _working_in(client: TestClient, household_id: int) -> TestClient:
    chosen = client.post("/api/auth/active-household", json={"household_id": household_id})
    assert chosen.status_code == 200, chosen.text
    return client


def _email() -> str:
    return f"invitee-{uuid.uuid4().hex[:8]}@example.com"


@pytest.fixture
def admin_and_household(client_for: OpenClient, api_database_url: str) -> tuple[TestClient, int]:
    """A signed-in admin of a fresh household (which also has an owner), working in it."""
    owner, admin = create_user(api_database_url), create_user(api_database_url)
    household = _household(
        api_database_url, {owner: HouseholdRole.OWNER, admin: HouseholdRole.ADMIN}
    )
    return _working_in(client_for(admin), household), household


# --------------------------------------------------------------------- creating


def test_an_invite_shows_its_token_once_and_stores_only_its_hash(
    admin_and_household: tuple[TestClient, int], api_database_url: str
) -> None:
    admin, household = admin_and_household
    email = _email()
    created = admin.post(
        "/api/household/invites", json={"email": f"  {email.upper()} ", "role": "viewer"}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    token = body["token"]
    assert len(token) >= 43
    assert body["email"] == email
    assert body["role"] == "viewer"
    assert body["url"] == f"/invite#token={token}"

    [(stored_hash, stored_household)] = fetch_all(
        api_database_url,
        "SELECT token_hash, household_id FROM household_invites WHERE id = :i",
        i=body["id"],
    )
    assert stored_hash == hashlib.sha256(token.encode()).hexdigest()
    assert stored_household == household

    listed = admin.get("/api/household/invites")
    assert listed.status_code == 200
    [invite] = [i for i in listed.json() if i["id"] == body["id"]]
    assert "token" not in invite
    assert "url" not in invite
    assert token not in listed.text


def test_the_link_is_absolute_when_the_public_url_is_known(
    admin_and_household: tuple[TestClient, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    admin, _ = admin_and_household
    monkeypatch.setenv("LIBRARY_PUBLIC_BASE_URL", "https://library.example.com/")
    get_settings.cache_clear()
    created = admin.post("/api/household/invites", json={"email": _email()})
    assert created.status_code == 201
    body = created.json()
    assert body["role"] == "member"
    assert body["url"] == f"https://library.example.com/invite#token={body['token']}"


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email"},
        {"email": "two@@example.com"},
        {"email": "someone@localhost"},
        {"email": "spaced out@example.com"},
        {"email": "owner-to-be@example.com", "role": "owner"},
        {"email": "x@example.com", "role": "boss"},
        {"email": "x@example.com", "extra": True},
    ],
)
def test_an_invite_needs_an_email_and_a_role_below_owner(
    admin_and_household: tuple[TestClient, int], payload: dict[str, object]
) -> None:
    admin, _ = admin_and_household
    assert admin.post("/api/household/invites", json=payload).status_code == 422


def test_members_and_viewers_cannot_invite_or_see_invites(
    client_for: OpenClient, api_database_url: str
) -> None:
    owner, member = create_user(api_database_url), create_user(api_database_url)
    household = _household(
        api_database_url, {owner: HouseholdRole.OWNER, member: HouseholdRole.MEMBER}
    )
    as_member = _working_in(client_for(member), household)
    assert as_member.post("/api/household/invites", json={"email": _email()}).status_code == 403
    assert as_member.get("/api/household/invites").status_code == 403


# ---------------------------------------------------------- opening and accepting


def test_an_invitee_sees_only_the_name_and_role_then_joins(
    admin_and_household: tuple[TestClient, int],
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    admin, household = admin_and_household
    [(name,)] = fetch_all(
        api_database_url, "SELECT name FROM households WHERE id = :h", h=household
    )
    token = admin.post("/api/household/invites", json={"email": _email(), "role": "admin"}).json()[
        "token"
    ]
    invitee = create_user(api_database_url)
    execute(
        api_database_url,
        "UPDATE users SET display_name = 'Invited Person' WHERE id = :u",
        u=invitee.id,
    )
    as_invitee = client_for(invitee)

    preview = as_invitee.post("/api/invites/preview", json={"token": token})
    assert preview.status_code == 200, preview.text
    assert set(preview.json()) == {"household_name", "role", "expires_at"}
    assert preview.json()["household_name"] == name
    assert preview.json()["role"] == "admin"

    accepted = as_invitee.post("/api/invites/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json() == {"id": household, "name": name, "role": "admin", "active": False}
    [(role,)] = fetch_all(
        api_database_url,
        "SELECT role FROM household_memberships WHERE household_id = :h AND user_id = :u",
        h=household,
        u=invitee.id,
    )
    assert role == "admin"
    # Their recipient there, so documents addressed to them resolve to it.
    recipients = fetch_all(
        api_database_url,
        "SELECT name FROM recipients WHERE household_id = :h AND user_id = :u",
        h=household,
        u=invitee.id,
    )
    assert recipients == [("Invited Person",)]
    [(accepted_by,)] = fetch_all(
        api_database_url,
        "SELECT accepted_by_user_id FROM household_invites WHERE household_id = :h",
        h=household,
    )
    assert accepted_by == invitee.id

    # Used: it opens nothing any more, for them or anyone else.
    assert as_invitee.post("/api/invites/preview", json={"token": token}).status_code == 410
    again = client_for(create_user(api_database_url)).post(
        "/api/invites/accept", json={"token": token}
    )
    assert again.status_code == 410
    assert "already been used" in again.json()["detail"]
    # And it is no longer pending.
    assert admin.get("/api/household/invites").json() == []
    # The new admin can now work in the household.
    assert _working_in(as_invitee, household).get("/api/household").json()["role"] == "admin"


def test_an_unknown_token_is_not_found(client_for: OpenClient, api_database_url: str) -> None:
    client = client_for(create_user(api_database_url))
    for path in ("/api/invites/preview", "/api/invites/accept"):
        assert client.post(path, json={"token": "no-such-token"}).status_code == 404
    assert client.post("/api/invites/accept", json={"token": "x" * 129}).status_code == 422


def test_a_member_accepting_is_told_they_are_one(
    admin_and_household: tuple[TestClient, int], api_database_url: str
) -> None:
    admin, household = admin_and_household
    token = admin.post("/api/household/invites", json={"email": _email()}).json()["token"]
    accepted = admin.post("/api/invites/accept", json={"token": token})
    assert accepted.status_code == 409
    # Still pending for whoever it was meant for.
    [(accepted_at,)] = fetch_all(
        api_database_url,
        "SELECT accepted_at FROM household_invites WHERE household_id = :h",
        h=household,
    )
    assert accepted_at is None


def test_an_expired_invite_cannot_be_used(
    admin_and_household: tuple[TestClient, int], client_for: OpenClient, api_database_url: str
) -> None:
    admin, household = admin_and_household
    token = admin.post("/api/household/invites", json={"email": _email()}).json()["token"]
    execute(
        api_database_url,
        "UPDATE household_invites SET expires_at = now() - interval '1 minute' "
        "WHERE household_id = :h",
        h=household,
    )
    invitee = client_for(create_user(api_database_url))
    refused = invitee.post("/api/invites/accept", json={"token": token})
    assert refused.status_code == 410
    assert "expired" in refused.json()["detail"]
    assert admin.get("/api/household/invites").json() == []


# ------------------------------------------------------------------- revoking


def test_a_revoked_invite_cannot_be_used(
    admin_and_household: tuple[TestClient, int], client_for: OpenClient, api_database_url: str
) -> None:
    admin, _ = admin_and_household
    created = admin.post("/api/household/invites", json={"email": _email()}).json()
    assert admin.delete(f"/api/household/invites/{created['id']}").status_code == 204
    assert admin.delete(f"/api/household/invites/{created['id']}").status_code == 204
    refused = client_for(create_user(api_database_url)).post(
        "/api/invites/accept", json={"token": created["token"]}
    )
    assert refused.status_code == 410
    assert "withdrawn" in refused.json()["detail"]
    assert admin.delete("/api/household/invites/999999999").status_code == 404


def test_an_accepted_invite_cannot_be_revoked(
    admin_and_household: tuple[TestClient, int], client_for: OpenClient, api_database_url: str
) -> None:
    admin, _ = admin_and_household
    created = admin.post("/api/household/invites", json={"email": _email()}).json()
    client_for(create_user(api_database_url)).post(
        "/api/invites/accept", json={"token": created["token"]}
    )
    assert admin.delete(f"/api/household/invites/{created['id']}").status_code == 409


def test_another_households_invite_is_not_found_by_id(
    client_for: OpenClient, api_database_url: str
) -> None:
    """Revoking takes an id of the household worked in only."""
    first_owner, second_owner = create_user(api_database_url), create_user(api_database_url)
    first = _household(api_database_url, {first_owner: HouseholdRole.OWNER})
    second = _household(api_database_url, {second_owner: HouseholdRole.OWNER})
    as_first = _working_in(client_for(first_owner), first)
    as_second = _working_in(client_for(second_owner), second)
    created = as_first.post("/api/household/invites", json={"email": _email()}).json()
    assert as_second.delete(f"/api/household/invites/{created['id']}").status_code == 404
    assert as_second.get("/api/household/invites").json() == []
    assert [i["id"] for i in as_first.get("/api/household/invites").json()] == [created["id"]]


# ------------------------------------------------------ the lookup function


def test_the_app_role_sees_no_other_households_invite_but_the_function_finds_one(
    admin_and_household: tuple[TestClient, int], app_database_url: str
) -> None:
    """Row-level security hides the row from the app role outside its
    household; the definer function answers for the one digest it is given,
    without the email."""
    admin, household = admin_and_household
    token = admin.post("/api/household/invites", json={"email": _email()}).json()["token"]
    digest = hashlib.sha256(token.encode()).hexdigest()

    hidden = fetch_all(
        app_database_url,
        "SELECT count(*) FROM household_invites WHERE token_hash = :d",
        d=digest,
    )
    assert hidden == [(0,)]
    found = fetch_all(
        app_database_url,
        "SELECT household_id, role FROM household_invite_by_token(:d)",
        d=digest,
    )
    assert found == [(household, "member")]
    assert (
        fetch_all(app_database_url, "SELECT * FROM household_invite_by_token(:d)", d="0" * 64) == []
    )


# ------------------------------------------------------------- two at once


def _invite_row(database_url: str, household_id: int, email: str) -> str:
    """A pending member invite to ``household_id``; returns its token."""
    token = uuid.uuid4().hex + uuid.uuid4().hex
    execute(
        database_url,
        "INSERT INTO household_invites (household_id, email, role, token_hash, expires_at) "
        "VALUES (:h, :e, 'member', :t, now() + interval '1 day')",
        h=household_id,
        e=email,
        t=hashlib.sha256(token.encode()).hexdigest(),
    )
    return token


async def _accept_two_at_once(
    database_url: str, user_id: int, first: str, second: str
) -> tuple[bool, BaseException | None]:
    """One user accepts ``first`` and holds the transaction open while accepting ``second``.

    Returns whether the second waited, and what it raised once the first
    committed (``None``: it joined a second time).
    """
    engine = create_async_engine(database_url, poolclass=NullPool)
    one = AsyncSession(engine, expire_on_commit=False)
    two = AsyncSession(engine, expire_on_commit=False)
    try:
        user_one = await one.get(User, user_id)
        user_two = await two.get(User, user_id)
        assert user_one is not None and user_two is not None
        await invites.accept_invite(one, first, user_one)
        racing = asyncio.create_task(invites.accept_invite(two, second, user_two))
        await asyncio.sleep(0.5)
        waiting = not racing.done()
        await one.commit()
        try:
            await racing
        except Exception as error:  # the test asserts which one
            await two.rollback()
            return waiting, error
        await two.commit()
        return waiting, None
    finally:
        await one.close()
        await two.close()
        await engine.dispose()


def test_one_user_accepting_two_invites_at_once_joins_once(
    api_database_url: str, app_database_url: str
) -> None:
    """The second accept waits for the household's membership lock, then is
    told the user is already a member, rather than failing on the key."""
    owner, invitee = create_user(api_database_url), create_user(api_database_url)
    household = _household(api_database_url, {owner: HouseholdRole.OWNER})
    first = _invite_row(api_database_url, household, _email())
    second = _invite_row(api_database_url, household, _email())

    waiting, raised = asyncio.run(_accept_two_at_once(app_database_url, invitee.id, first, second))

    assert waiting, "the second accept did not wait for the first's transaction"
    assert isinstance(raised, AlreadyMemberError), repr(raised)
    rows = fetch_all(
        api_database_url,
        "SELECT role FROM household_memberships WHERE household_id = :h AND user_id = :u",
        h=household,
        u=invitee.id,
    )
    assert [r[0] for r in rows] == ["member"]
