"""Households: yours, switching, the household worked in, its members, and the last owner.

docs/api.md §1.26 and docs/admin.md §1.1.4. The acceptance criteria this
proves: the last owner cannot leave or be demoted, including when two
requests race (the advisory lock); switching needs a membership; a removed
member's tokens are revoked; and an operator in no household reaches the
operator's routes and sees no household's rows.
"""

import asyncio
import uuid
from collections.abc import Callable, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate import PsycopgConnector
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.auth.deps import HOUSEHOLD_HEADER, NO_HOUSEHOLD_DETAIL
from library.households import service
from library.households.service import LastOwnerError, management_refusal
from library.jobs import job_app, procrastinate_conninfo
from library.models import HouseholdRole
from tests.conftest import AuthUser, create_user, fetch_all, login
from tests.test_tenancy_context import bearer, execute, make_token

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("created_households")]

OWNER, ADMIN, MEMBER, VIEWER = (
    HouseholdRole.OWNER,
    HouseholdRole.ADMIN,
    HouseholdRole.MEMBER,
    HouseholdRole.VIEWER,
)


#: Opens a browser client signed in as the user.
OpenClient = Callable[[AuthUser | None], TestClient]


def _name(prefix: str = "Household") -> str:
    return f"{prefix} {uuid.uuid4().hex[:8]}"


@pytest.fixture
def client_for(api_app: FastAPI, app_database_url: str) -> Iterator[OpenClient]:
    """Opens a browser client signed in as the user (``None``: signed out); closed after."""
    opened: list[TestClient] = []
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))

    def open_client(user: AuthUser | None) -> TestClient:
        client = TestClient(api_app)
        client.__enter__()
        opened.append(client)
        if user is not None:
            login(client, user)
        return client

    with job_app.replace_connector(connector):
        yield open_client
        for client in opened:
            client.__exit__(None, None, None)


def _household_with(database_url: str, roles: dict[AuthUser, HouseholdRole]) -> int:
    """A bare household (no seed) with these memberships, made as the owner."""
    [(household_id,)] = execute(
        database_url, "INSERT INTO households (name) VALUES (:n) RETURNING id", n=_name("Bare")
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


def _role(database_url: str, household_id: int, user: AuthUser) -> str | None:
    rows = fetch_all(
        database_url,
        "SELECT role FROM household_memberships WHERE household_id = :h AND user_id = :u",
        h=household_id,
        u=user.id,
    )
    return str(rows[0][0]) if rows else None


# ----------------------------------------------------------------- your households


def test_a_new_household_is_owned_seeded_and_listed(
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    user = create_user(api_database_url)
    client = client_for(user)
    name = _name("Created")
    created = client.post("/api/households", json={"name": f"  {name} "})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == name
    assert body["role"] == "owner"
    # Two households now, and the session has chosen neither.
    assert body["active"] is False
    household_id = body["id"]

    assert _role(api_database_url, household_id, user) == "owner"
    kinds = fetch_all(
        api_database_url, "SELECT count(*) FROM kinds WHERE household_id = :h", h=household_id
    )
    assert kinds[0][0] == 15
    recipients = fetch_all(
        api_database_url,
        "SELECT user_id FROM recipients WHERE household_id = :h",
        h=household_id,
    )
    assert recipients == [(user.id,)]

    listed = client.get("/api/households")
    assert listed.status_code == 200
    assert {(h["id"], h["role"]) for h in listed.json()} == {(1, "member"), (household_id, "owner")}


def test_creating_a_household_needs_a_name(client_for: OpenClient, api_database_url: str) -> None:
    client = client_for(create_user(api_database_url))
    assert client.post("/api/households", json={"name": "   "}).status_code == 422
    assert client.post("/api/households", json={"name": "x", "extra": 1}).status_code == 422


def test_a_user_in_no_household_creates_one_and_works_in_it_at_once(
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    user = create_user(api_database_url)
    execute(api_database_url, "DELETE FROM household_memberships WHERE user_id = :u", u=user.id)
    client = client_for(user)
    assert client.get("/api/documents").json()["detail"] == NO_HOUSEHOLD_DETAIL

    created = client.post("/api/households", json={"name": _name()})
    assert created.status_code == 201
    assert created.json()["active"] is True
    documents = client.get("/api/documents")
    assert documents.status_code == 200
    assert documents.headers[HOUSEHOLD_HEADER] == str(created.json()["id"])


# ----------------------------------------------------------------------- switching


def test_switching_needs_a_membership(client_for: OpenClient, api_database_url: str) -> None:
    """Acceptance 2: a household you are not in cannot be chosen; one you are in can."""
    stranger = create_user(api_database_url)
    user = create_user(api_database_url)
    other = _household_with(api_database_url, {stranger: OWNER})
    mine = _household_with(api_database_url, {user: OWNER})
    client = client_for(user)

    refused = client.post("/api/auth/active-household", json={"household_id": other})
    assert refused.status_code == 403
    assert "not a member" in refused.json()["detail"]
    unknown = client.post("/api/auth/active-household", json={"household_id": 999_999_999})
    assert unknown.status_code == 403

    chosen = client.post("/api/auth/active-household", json={"household_id": mine})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["active_household"]["id"] == mine
    assert client.get("/api/auth/me").json()["active_household"]["id"] == mine
    assert client.get("/api/documents").headers[HOUSEHOLD_HEADER] == str(mine)
    assert {h["id"]: h["active"] for h in client.get("/api/households").json()} == {
        1: False,
        mine: True,
    }

    back = client.post("/api/auth/active-household", json={"household_id": 1})
    assert back.status_code == 200
    assert client.get("/api/documents").headers[HOUSEHOLD_HEADER] == "1"


def test_an_api_token_cannot_switch(client_for: OpenClient, api_database_url: str) -> None:
    user = create_user(api_database_url)
    mine = _household_with(api_database_url, {user: OWNER})
    token = make_token(api_database_url, user, 1)
    response = client_for(None).post(
        "/api/auth/active-household", json={"household_id": mine}, headers=bearer(token)
    )
    assert response.status_code == 409
    assert "issued for" in response.json()["detail"]


# ------------------------------------------------------------ the household worked in


def test_the_household_and_its_rename(client_for: OpenClient, api_database_url: str) -> None:
    owner = create_user(api_database_url)
    member = create_user(api_database_url)
    household = _household_with(api_database_url, {owner: OWNER, member: MEMBER})
    as_owner, as_member = client_for(owner), client_for(member)
    for client in (as_owner, as_member):
        assert (
            client.post("/api/auth/active-household", json={"household_id": household}).status_code
            == 200
        )

    shown = as_member.get("/api/household")
    assert shown.status_code == 200
    assert shown.json()["id"] == household
    assert shown.json()["role"] == "member"

    assert as_member.patch("/api/household", json={"name": "Nope"}).status_code == 403
    renamed = as_owner.patch("/api/household", json={"name": "Renamed house"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Renamed house"
    assert as_member.get("/api/household").json()["name"] == "Renamed house"


def test_members_are_listed_for_members_not_viewers(
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    owner, viewer = create_user(api_database_url), create_user(api_database_url)
    household = _household_with(api_database_url, {owner: OWNER, viewer: VIEWER})
    as_owner, as_viewer = client_for(owner), client_for(viewer)
    for client in (as_owner, as_viewer):
        client.post("/api/auth/active-household", json={"household_id": household})

    members = as_owner.get("/api/household/members")
    assert members.status_code == 200
    assert {(m["user_id"], m["role"]) for m in members.json()} == {
        (owner.id, "owner"),
        (viewer.id, "viewer"),
    }
    assert {m["username"] for m in members.json()} == {owner.username, viewer.username}
    assert as_viewer.get("/api/household/members").status_code == 403


# --------------------------------------------------------- who may manage whom


@pytest.mark.parametrize(
    ("actor", "target", "new_role", "allowed"),
    [
        (OWNER, OWNER, ADMIN, True),
        (OWNER, ADMIN, OWNER, True),
        (OWNER, MEMBER, OWNER, True),
        (OWNER, VIEWER, None, True),
        (ADMIN, MEMBER, ADMIN, True),
        (ADMIN, VIEWER, MEMBER, True),
        (ADMIN, MEMBER, None, True),
        (ADMIN, VIEWER, None, True),
        (ADMIN, MEMBER, OWNER, False),
        (ADMIN, ADMIN, MEMBER, False),
        (ADMIN, OWNER, MEMBER, False),
        (ADMIN, ADMIN, None, False),
        (ADMIN, OWNER, None, False),
        (MEMBER, VIEWER, MEMBER, False),
        (VIEWER, VIEWER, None, False),
    ],
)
def test_who_may_manage_whom(
    actor: HouseholdRole, target: HouseholdRole, new_role: HouseholdRole | None, allowed: bool
) -> None:
    assert (management_refusal(actor, target, new_role) is None) is allowed


def test_role_changes_follow_the_rule_over_http(
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    owner, admin, member = (create_user(api_database_url) for _ in range(3))
    household = _household_with(api_database_url, {owner: OWNER, admin: ADMIN, member: MEMBER})
    as_owner, as_admin, as_member = client_for(owner), client_for(admin), client_for(member)
    for client in (as_owner, as_admin, as_member):
        client.post("/api/auth/active-household", json={"household_id": household})

    path = f"/api/household/members/{member.id}"
    assert as_member.patch(path, json={"role": "viewer"}).status_code == 403
    made_owner = as_admin.patch(path, json={"role": "owner"})
    assert made_owner.status_code == 403
    assert "only an owner makes someone an owner" in made_owner.json()["detail"]
    promoted = as_admin.patch(path, json={"role": "admin"})
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["role"] == "admin"
    # Now an admin: only an owner changes them.
    assert as_admin.patch(path, json={"role": "member"}).status_code == 403
    assert as_owner.patch(path, json={"role": "member"}).status_code == 200
    assert _role(api_database_url, household, member) == "member"
    assert (
        as_owner.patch("/api/household/members/999999999", json={"role": "viewer"}).status_code
        == 404
    )
    assert as_owner.patch(path, json={"role": "boss"}).status_code == 422


# -------------------------------------------------------------- the last owner


def test_the_last_owner_cannot_leave_be_demoted_or_removed(
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    """Acceptance 1, one request at a time."""
    owner, admin = create_user(api_database_url), create_user(api_database_url)
    household = _household_with(api_database_url, {owner: OWNER, admin: ADMIN})
    as_owner = client_for(owner)
    as_owner.post("/api/auth/active-household", json={"household_id": household})

    left = as_owner.post("/api/household/leave", json={"household_id": household})
    assert left.status_code == 409
    assert "only owner" in left.json()["detail"]
    demoted = as_owner.patch(f"/api/household/members/{owner.id}", json={"role": "admin"})
    assert demoted.status_code == 409
    removed_self = as_owner.delete(f"/api/household/members/{owner.id}")
    assert removed_self.status_code == 400
    assert _role(api_database_url, household, owner) == "owner"

    # With a second owner, the first may step down, and then leave.
    assert (
        as_owner.patch(f"/api/household/members/{admin.id}", json={"role": "owner"}).status_code
        == 200
    )
    assert (
        as_owner.patch(f"/api/household/members/{owner.id}", json={"role": "member"}).status_code
        == 200
    )
    assert (
        as_owner.post("/api/household/leave", json={"household_id": household}).status_code == 204
    )
    assert _role(api_database_url, household, owner) is None
    # The second owner is now the last one.
    as_admin = client_for(admin)
    as_admin.post("/api/auth/active-household", json={"household_id": household})
    assert (
        as_admin.post("/api/household/leave", json={"household_id": household}).status_code == 409
    )
    assert _owners(api_database_url, household) == [admin.id]


async def _sessions(database_url: str, household_id: int, count: int) -> list[AsyncSession]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    return [
        AsyncSession(engine, expire_on_commit=False, info={"household_id": household_id})
        for _ in range(count)
    ]


async def _race_two_owners_leaving(
    database_url: str, household_id: int, first: int, second: int
) -> tuple[bool, BaseException | None]:
    """``first`` leaves and holds its transaction open while ``second`` tries.

    Returns whether ``second`` was still waiting while ``first`` was open,
    and what ``second`` raised once ``first`` committed (``None``: it left).
    """
    one, two = await _sessions(database_url, household_id, 2)
    try:
        await service.leave_household(one, household_id, first)
        racing = asyncio.create_task(service.leave_household(two, household_id, second))
        await asyncio.sleep(0.5)
        waiting = not racing.done()
        await one.commit()
        try:
            await racing
        except LastOwnerError as error:
            await two.rollback()
            return waiting, error
        await two.commit()
        return waiting, None
    finally:
        await one.close()
        await two.close()
        await one.bind.dispose()  # type: ignore[union-attr]


def _owners(database_url: str, household_id: int) -> list[int]:
    return [
        int(row[0])
        for row in fetch_all(
            database_url,
            "SELECT user_id FROM household_memberships WHERE household_id = :h AND role = 'owner'",
            h=household_id,
        )
    ]


def test_two_owners_leaving_at_once_leave_one_owner(
    api_database_url: str, app_database_url: str
) -> None:
    """Acceptance 1, concurrently: the second waits for the lock, then counts one owner."""
    first, second = create_user(api_database_url), create_user(api_database_url)
    household = _household_with(api_database_url, {first: OWNER, second: OWNER})

    waiting, raised = asyncio.run(
        _race_two_owners_leaving(app_database_url, household, first.id, second.id)
    )

    assert waiting, "the second owner's leave did not wait for the first's transaction"
    assert isinstance(raised, LastOwnerError)
    assert _owners(api_database_url, household) == [second.id]


def test_without_the_lock_two_owners_leaving_at_once_leave_none(
    api_database_url: str, app_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control: the race is real. With the lock taken out, both see two
    owners, both leave, and the household is left with no owner."""

    async def no_lock(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(service, "lock_in_household", no_lock)
    first, second = create_user(api_database_url), create_user(api_database_url)
    household = _household_with(api_database_url, {first: OWNER, second: OWNER})

    waiting, raised = asyncio.run(
        _race_two_owners_leaving(app_database_url, household, first.id, second.id)
    )

    assert not waiting
    assert raised is None
    assert _owners(api_database_url, household) == []


# ------------------------------------------------- removal and leaving revoke


def _token_revoked(database_url: str, token_household: int | None, user: AuthUser) -> list[bool]:
    clause = "household_id IS NULL" if token_household is None else "household_id = :h"
    return [
        row[0] is not None
        for row in fetch_all(
            database_url,
            f"SELECT revoked_at FROM api_tokens WHERE user_id = :u AND {clause}",
            u=user.id,
            h=token_household,
        )
    ]


def test_a_removed_members_credentials_for_the_household_are_revoked(
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    """Acceptance 3. Tokens and grants bound to the household, and untied ones,
    are revoked; those of their other household are not. Sessions working in
    the household forget it."""
    owner, member = create_user(api_database_url), create_user(api_database_url)
    household = _household_with(api_database_url, {owner: OWNER, member: MEMBER})
    here = make_token(api_database_url, member, household)
    elsewhere = make_token(api_database_url, member, 1)
    make_token(api_database_url, member, None)
    client_id = f"client-{uuid.uuid4().hex[:8]}"
    execute(
        api_database_url,
        "INSERT INTO oauth_clients (client_id, client_name, client_info) "
        "VALUES (:c, 'Test app', CAST('{}' AS jsonb))",
        c=client_id,
    )
    execute(
        api_database_url,
        "INSERT INTO oauth_grants (user_id, client_id, household_id) VALUES (:u, :c, :h)",
        u=member.id,
        c=client_id,
        h=household,
    )
    as_member = client_for(member)
    as_member.post("/api/auth/active-household", json={"household_id": household})
    signed_out = client_for(None)
    assert signed_out.get("/api/documents", headers=bearer(here)).status_code == 200

    as_owner = client_for(owner)
    as_owner.post("/api/auth/active-household", json={"household_id": household})
    removed = as_owner.delete(f"/api/household/members/{member.id}")
    assert removed.status_code == 204, removed.text

    assert _role(api_database_url, household, member) is None
    assert _token_revoked(api_database_url, household, member) == [True]
    assert _token_revoked(api_database_url, None, member) == [True]
    assert _token_revoked(api_database_url, 1, member) == [False]
    [(grant_revoked,)] = fetch_all(
        api_database_url, "SELECT revoked_at FROM oauth_grants WHERE user_id = :u", u=member.id
    )
    assert grant_revoked is not None
    sessions = fetch_all(
        api_database_url,
        "SELECT active_household_id FROM sessions WHERE user_id = :u",
        u=member.id,
    )
    assert sessions == [(None,)]
    assert signed_out.get("/api/documents", headers=bearer(here)).status_code == 401
    assert signed_out.get("/api/documents", headers=bearer(elsewhere)).status_code == 200
    # Still signed in, now working in their only household.
    assert as_member.get("/api/documents").headers[HOUSEHOLD_HEADER] == "1"


def test_leaving_revokes_the_leavers_tokens_for_the_household(
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    owner, viewer = create_user(api_database_url), create_user(api_database_url)
    household = _household_with(api_database_url, {owner: OWNER, viewer: VIEWER})
    make_token(api_database_url, viewer, household)
    as_viewer = client_for(viewer)
    as_viewer.post("/api/auth/active-household", json={"household_id": household})
    assert (
        as_viewer.post("/api/household/leave", json={"household_id": household}).status_code == 204
    )
    assert _role(api_database_url, household, viewer) is None
    assert _token_revoked(api_database_url, household, viewer) == [True]
    assert _role(api_database_url, 1, viewer) == "member"


def test_leaving_names_the_household_worked_in(
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    """A leave aimed at another household (another tab switched) leaves neither."""
    owner, member = create_user(api_database_url), create_user(api_database_url)
    household = _household_with(api_database_url, {owner: OWNER, member: MEMBER})
    as_member = client_for(member)
    as_member.post("/api/auth/active-household", json={"household_id": household})
    wrong = as_member.post("/api/household/leave", json={"household_id": 1})
    assert wrong.status_code == 409
    assert as_member.post("/api/household/leave", json={}).status_code == 422
    assert _role(api_database_url, household, member) == "member"
    assert _role(api_database_url, 1, member) == "member"


def test_an_admin_cannot_remove_an_owner_or_an_admin(
    client_for: OpenClient,
    api_database_url: str,
) -> None:
    owner, admin, other_admin, viewer = (create_user(api_database_url) for _ in range(4))
    household = _household_with(
        api_database_url, {owner: OWNER, admin: ADMIN, other_admin: ADMIN, viewer: VIEWER}
    )
    as_admin = client_for(admin)
    as_admin.post("/api/auth/active-household", json={"household_id": household})
    assert as_admin.delete(f"/api/household/members/{owner.id}").status_code == 403
    assert as_admin.delete(f"/api/household/members/{other_admin.id}").status_code == 403
    assert as_admin.delete(f"/api/household/members/{viewer.id}").status_code == 204
    assert as_admin.delete("/api/household/members/999999999").status_code == 404


# ------------------------------------------------- the operator in no household


def test_an_operator_in_no_household_reaches_operator_routes_and_no_household_data(
    client_for: OpenClient, api_database_url: str, seeded_document_id: int
) -> None:
    """The operator's routes need no household; the household's routes still do,
    and the system page counts no household's documents (W21 acceptance 4)."""
    operator = create_user(api_database_url, is_admin=True)
    execute(api_database_url, "DELETE FROM household_memberships WHERE user_id = :u", u=operator.id)
    client = client_for(operator)
    system = client.get("/api/admin/system")
    users = client.get("/api/admin/users")
    documents = client.get(f"/api/documents/{seeded_document_id}")
    # Making a user needs a household named: there is none to default to.
    unplaced = client.post(
        "/api/admin/users",
        json={"username": f"unplaced-{uuid.uuid4().hex[:8]}", "password": "a-strong-pw-12345"},
    )
    assert system.status_code == 200, system.text
    assert system.json()["stats"]["documents_total"] == 0
    assert users.status_code == 200
    assert documents.status_code == 403
    assert documents.json()["detail"] == NO_HOUSEHOLD_DETAIL
    assert unplaced.status_code == 422
    assert "Say which household" in unplaced.json()["detail"]


# ------------------------------------------------- the actor's role, read under the lock


async def _race_demotion_against_removal(
    database_url: str, household_id: int, owner: int, admin: int, member: int
) -> tuple[bool, BaseException | None]:
    """The owner demotes the admin and holds the transaction open while the
    admin, whose request started as an admin, tries to remove a member.

    Returns whether the admin's removal waited, and what it raised once the
    demotion committed (``None``: the member was removed).
    """
    one, two = await _sessions(database_url, household_id, 2)
    try:
        await service.set_role(
            one, household_id, actor_user_id=owner, user_id=admin, role=HouseholdRole.MEMBER
        )
        racing = asyncio.create_task(
            service.remove_member(two, household_id, actor_user_id=admin, user_id=member)
        )
        await asyncio.sleep(0.5)
        waiting = not racing.done()
        await one.commit()
        try:
            await racing
        except service.ManagementRefused as error:
            await two.rollback()
            return waiting, error
        await two.commit()
        return waiting, None
    finally:
        await one.close()
        await two.close()
        await one.bind.dispose()  # type: ignore[union-attr]


def test_an_admin_demoted_while_waiting_cannot_act_as_an_admin(
    api_database_url: str, app_database_url: str
) -> None:
    """The acting member's role is read under the membership lock, not taken
    from the start of the request, so a demotion that commits first wins."""
    owner, admin, member = (create_user(api_database_url) for _ in range(3))
    household = _household_with(api_database_url, {owner: OWNER, admin: ADMIN, member: MEMBER})

    waiting, raised = asyncio.run(
        _race_demotion_against_removal(app_database_url, household, owner.id, admin.id, member.id)
    )

    assert waiting, "the admin's removal did not wait for the owner's transaction"
    assert isinstance(raised, service.ManagementRefused)
    assert _role(api_database_url, household, member) == MEMBER.value
    assert _role(api_database_url, household, admin) == MEMBER.value


def test_a_removed_actor_is_refused(api_database_url: str, app_database_url: str) -> None:
    """Someone no longer in the household cannot manage its members."""
    owner, outsider, member = (create_user(api_database_url) for _ in range(3))
    household = _household_with(api_database_url, {owner: OWNER, member: MEMBER})

    async def attempt() -> BaseException | None:
        [session] = await _sessions(app_database_url, household, 1)
        try:
            await service.remove_member(
                session, household, actor_user_id=outsider.id, user_id=member.id
            )
        except service.ManagementRefused as error:
            return error
        finally:
            await session.rollback()
            await session.close()
            await session.bind.dispose()  # type: ignore[union-attr]
        return None

    assert isinstance(asyncio.run(attempt()), service.ManagementRefused)
    assert _role(api_database_url, household, member) == MEMBER.value
