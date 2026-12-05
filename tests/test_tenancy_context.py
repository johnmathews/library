"""The household a request works in, and how it reaches Postgres.

Row-level security will read ``current_setting('app.household_id')``. The
setting is transaction-local, so these tests read it back from inside a
request at each point where it could be lost:

* in the request's own session, whose transaction ``current_user`` opened
  before anyone knew the household;
* after the endpoint commits in the middle of the request;
* in another session the request opens, from an ``async`` and from a sync
  dependency;
* for a bearer API token bound to a household.

The probes are routes added to an app built for these tests, behind the
same dependencies, in the same order, as the production ``/api`` routes.
Separate tests hit real routes to prove production attaches the dependency.

Household 2 is inserted directly. Nothing filters by household yet, so the
tests can read every row from the owner's connection.
"""

import asyncio
import io
import logging
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Annotated, Any

import anyio.from_thread
import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector
from sqlalchemy import event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library import telemetry, tenancy
from library.auth import service
from library.auth.deps import HOUSEHOLD_HEADER, csrf_protect, current_household, current_user
from library.config import get_settings
from library.db import dispose_engine, get_session, get_sessionmaker, get_system_engine
from library.households.seed import seed_household
from library.jobs import job_app
from library.models import (
    Document,
    DocumentSource,
    DocumentStatus,
    Household,
    Tag,
    User,
)
from tests.conftest import AuthUser, _fetch_all, build_test_app, create_user, login

#: What the probes read: the setting row-level security will use.
_SETTING = text("SELECT current_setting('app.household_id', true)")

# These tests are about where a household comes from, so each starts with none:
# the suite's test-side household 1 (tests/conftest.py) would answer for them.
pytestmark = pytest.mark.no_test_household


# ------------------------------------------------------------------- helpers


async def _execute(database_url: str, statement: str, **params: object) -> list[Any]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(statement), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def execute(database_url: str, statement: str, **params: object) -> list[Any]:
    """Run one statement as the owner, committed, from sync test code."""
    return asyncio.run(_execute(database_url, statement, **params))


def join(database_url: str, user: AuthUser, household_id: int) -> None:
    execute(
        database_url,
        "INSERT INTO household_memberships (household_id, user_id, role) VALUES (:h, :u, 'member')",
        h=household_id,
        u=user.id,
    )


def leave(database_url: str, user: AuthUser, household_id: int) -> None:
    execute(
        database_url,
        "DELETE FROM household_memberships WHERE household_id = :h AND user_id = :u",
        h=household_id,
        u=user.id,
    )


def make_token(database_url: str, user: AuthUser, household_id: int | None) -> str:
    """A bearer API token for ``user``, bound to ``household_id`` (or unbound)."""

    async def _create() -> str:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                row = (await session.execute(select(User).where(User.id == user.id))).scalar_one()
                raw, token = await service.create_api_token(
                    session, row, "tenancy-test", household_id=household_id or 1
                )
                # None stands for a token made before tokens named a household.
                token.household_id = household_id
                await session.commit()
                return raw
        finally:
            await engine.dispose()

    return asyncio.run(_create())


def choose(database_url: str, user: AuthUser, household_id: int | None) -> None:
    """Set the active household of every browser session of ``user``."""
    execute(
        database_url,
        "UPDATE sessions SET active_household_id = :h WHERE user_id = :u",
        h=household_id,
        u=user.id,
    )


def bearer(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


# ------------------------------------------------------------------ fixtures


def _probe_router() -> APIRouter:
    router = APIRouter()

    @router.get("/_probe/request-session")
    async def request_session(
        session: Annotated[AsyncSession, Depends(get_session)],
    ) -> dict[str, Any]:
        transaction_was_open = session.in_transaction()
        setting = (await session.execute(_SETTING)).scalar_one()
        return {"transaction_was_open": transaction_was_open, "setting": setting}

    @router.get("/_probe/after-commit")
    async def after_commit(
        session: Annotated[AsyncSession, Depends(get_session)],
    ) -> dict[str, Any]:
        before = (await session.execute(_SETTING)).scalar_one()
        await session.commit()
        after = (await session.execute(_SETTING)).scalar_one()
        return {"before": before, "after": after}

    async def read_in_helper_session() -> str | None:
        async with get_sessionmaker()() as helper:
            value: str | None = (await helper.execute(_SETTING)).scalar_one()
            return value

    async def from_async_dependency() -> str | None:
        return await read_in_helper_session()

    def from_sync_dependency() -> str | None:
        # A sync dependency runs in a worker thread; this is how it reaches
        # the event loop that owns the engine.
        return anyio.from_thread.run(read_in_helper_session)

    @router.get("/_probe/helper-sessions")
    async def helper_sessions(
        async_dependency: Annotated[str | None, Depends(from_async_dependency)],
        sync_dependency: Annotated[str | None, Depends(from_sync_dependency)],
    ) -> dict[str, Any]:
        return {
            "async_dependency": async_dependency,
            "sync_dependency": sync_dependency,
            "endpoint": await read_in_helper_session(),
        }

    async def sets_in_async() -> None:
        tenancy.current_household.set(-7)

    def sets_in_sync() -> None:
        tenancy.current_household.set(-7)

    @router.get("/_probe/set-by-async-dependency", dependencies=[Depends(sets_in_async)])
    async def set_by_async() -> dict[str, Any]:
        return {"seen": tenancy.current_household.get()}

    @router.get("/_probe/set-by-sync-dependency", dependencies=[Depends(sets_in_sync)])
    async def set_by_sync() -> dict[str, Any]:
        return {"seen": tenancy.current_household.get()}

    return router


@pytest.fixture
def probe_app(
    api_app: FastAPI, app_database_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[FastAPI]:
    """An app like the suite's, plus probe routes behind the ``/api`` dependencies.

    Built per test rather than added to the shared app, so no probe route
    leaks into the route sweeps of other test files. Built without the SPA:
    its catch-all route would answer the probe routes, added after it, with
    a 404 wherever the frontend has been built.
    """
    monkeypatch.delenv("LIBRARY_PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("LIBRARY_FRONTEND_DIST", str(tmp_path / "no-frontend"))
    get_settings.cache_clear()
    application = build_test_app(app_database_url)
    application.include_router(
        _probe_router(),
        prefix="/api",
        dependencies=[Depends(current_user), Depends(csrf_protect), Depends(current_household)],
    )
    yield application


@pytest.fixture
def probe_client(probe_app: FastAPI, auth_user: AuthUser) -> Iterator[TestClient]:
    with job_app.replace_connector(InMemoryConnector()), TestClient(probe_app) as client:
        login(client, auth_user)
        yield client


@pytest.fixture
def anon_probe_client(probe_app: FastAPI) -> Iterator[TestClient]:
    with job_app.replace_connector(InMemoryConnector()), TestClient(probe_app) as client:
        yield client


# ------------------------------------------- the setting, at each risky point


def test_the_request_session_carries_the_household_after_current_user(
    probe_client: TestClient,
) -> None:
    """``current_user`` opened the transaction and did not commit (its touch is
    throttled), so the ``after_begin`` listener ran before the household was
    known. The dependency must set it in that open transaction."""
    response = probe_client.get("/api/_probe/request-session")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transaction_was_open"] is True
    assert body["setting"] == "1"


def test_the_setting_survives_a_commit_in_the_middle_of_a_request(
    probe_client: TestClient,
) -> None:
    response = probe_client.get("/api/_probe/after-commit")
    assert response.status_code == 200, response.text
    assert response.json() == {"before": "1", "after": "1"}


def test_helper_sessions_the_request_opens_carry_the_household(
    probe_client: TestClient,
) -> None:
    response = probe_client.get("/api/_probe/helper-sessions")
    assert response.status_code == 200, response.text
    assert response.json() == {"async_dependency": "1", "sync_dependency": "1", "endpoint": "1"}


def test_a_household_set_in_an_async_dependency_reaches_the_endpoint_and_a_sync_one_does_not(
    probe_client: TestClient,
) -> None:
    """Why ``current_household`` must stay ``async``.

    FastAPI runs a sync dependency in a worker thread with a copy of the
    request's context, so whatever it sets is lost when it returns.
    """
    assert probe_client.get("/api/_probe/set-by-async-dependency").json() == {"seen": -7}
    assert probe_client.get("/api/_probe/set-by-sync-dependency").json() == {"seen": 1}


def test_a_bearer_token_bound_to_a_household_works_in_it(
    anon_probe_client: TestClient,
    api_database_url: str,
    auth_user: AuthUser,
    second_household: int,
) -> None:
    join(api_database_url, auth_user, second_household)
    raw = make_token(api_database_url, auth_user, second_household)

    response = anon_probe_client.get("/api/_probe/request-session", headers=bearer(raw))
    assert response.status_code == 200, response.text
    assert response.json()["setting"] == str(second_household)
    helpers = anon_probe_client.get("/api/_probe/helper-sessions", headers=bearer(raw))
    assert set(helpers.json().values()) == {str(second_household)}


# ----------------------------------------------- resolution, on real routes


def test_real_api_routes_report_the_household_in_a_header(api_client: TestClient) -> None:
    response = api_client.get("/api/documents")
    assert response.status_code == 200, response.text
    assert response.headers[HOUSEHOLD_HEADER] == "1"


def test_a_user_with_no_household_is_refused_but_can_still_sign_out(
    anon_client: TestClient, api_database_url: str
) -> None:
    user = create_user(api_database_url)
    leave(api_database_url, user, 1)
    login(anon_client, user)

    response = anon_client.get("/api/documents")
    assert response.status_code == 403
    assert response.json() == {
        "detail": "You are not a member of any household, so there is no library to show. "
        "Ask whoever runs this Library to add you to a household."
    }
    assert anon_client.get("/api/auth/me").status_code == 200
    assert anon_client.post("/api/auth/logout").status_code == 204


def test_a_user_in_several_households_must_choose_one(
    api_client: TestClient,
    api_database_url: str,
    auth_user: AuthUser,
    second_household: int,
) -> None:
    join(api_database_url, auth_user, second_household)

    response = api_client.get("/api/documents")
    assert response.status_code == 409
    assert response.json() == {
        "detail": "You belong to several households and this session has not chosen one. "
        "Choose a household, then try again."
    }

    choose(api_database_url, auth_user, second_household)
    response = api_client.get("/api/documents")
    assert response.status_code == 200, response.text
    assert response.headers[HOUSEHOLD_HEADER] == str(second_household)


def test_a_session_whose_household_was_left_falls_back_to_the_only_one(
    api_client: TestClient,
    api_database_url: str,
    auth_user: AuthUser,
    second_household: int,
) -> None:
    choose(api_database_url, auth_user, second_household)

    response = api_client.get("/api/documents")
    assert response.status_code == 200, response.text
    assert response.headers[HOUSEHOLD_HEADER] == "1"


def token_household(database_url: str, raw: str) -> object:
    """The ``household_id`` stored on the token whose secret is ``raw``."""
    [(household_id,)] = execute(
        database_url,
        "SELECT household_id FROM api_tokens WHERE token_hash = :h",
        h=service.sha256_hex(raw),
    )
    return household_id


def test_an_unbound_token_is_tied_to_the_only_household_at_first_use(
    anon_client: TestClient,
    api_database_url: str,
    auth_user: AuthUser,
    second_household: int,
) -> None:
    """A token from before tokens named a household keeps the household it
    first worked in, so joining a second one later does not strand it, and it
    never moves on its own."""
    raw = make_token(api_database_url, auth_user, None)
    response = anon_client.get("/api/documents", headers=bearer(raw))
    assert response.status_code == 200, response.text
    assert response.headers[HOUSEHOLD_HEADER] == "1"
    assert token_household(api_database_url, raw) == 1

    join(api_database_url, auth_user, second_household)
    again = anon_client.get("/api/documents", headers=bearer(raw))
    assert again.status_code == 200, again.text
    assert again.headers[HOUSEHOLD_HEADER] == "1"


def test_an_unbound_token_of_a_user_in_several_households_says_what_to_do(
    anon_client: TestClient,
    api_database_url: str,
    auth_user: AuthUser,
    second_household: int,
) -> None:
    join(api_database_url, auth_user, second_household)
    raw = make_token(api_database_url, auth_user, None)

    response = anon_client.get("/api/documents", headers=bearer(raw))
    assert response.status_code == 409
    assert response.json() == {
        "detail": "This API token is not tied to a household and you belong to several, "
        "so Library cannot tell which one to use. Create a new token while working in "
        "the household you want."
    }
    assert token_household(api_database_url, raw) is None


def test_a_new_token_is_tied_to_the_household_worked_in(
    api_client: TestClient,
    anon_client: TestClient,
    api_database_url: str,
    auth_user: AuthUser,
    second_household: int,
) -> None:
    """Created in household 2 by a member of 1 and 2: it works in 2 only."""
    join(api_database_url, auth_user, second_household)
    choose(api_database_url, auth_user, second_household)

    created = api_client.post("/api/auth/tokens", json={"name": "for two"})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["household_id"] == second_household
    assert token_household(api_database_url, body["token"]) == second_household
    [listed] = [t for t in api_client.get("/api/auth/tokens").json() if t["id"] == body["id"]]
    assert listed["household_id"] == second_household

    choose(api_database_url, auth_user, 1)
    response = anon_client.get("/api/documents", headers=bearer(body["token"]))
    assert response.status_code == 200, response.text
    assert response.headers[HOUSEHOLD_HEADER] == str(second_household)


def test_creating_a_token_needs_a_household_to_tie_it_to(
    api_client: TestClient,
    api_database_url: str,
    auth_user: AuthUser,
    second_household: int,
) -> None:
    """In several households with none chosen, nothing is created."""
    join(api_database_url, auth_user, second_household)

    response = api_client.post("/api/auth/tokens", json={"name": "which one"})
    assert response.status_code == 409
    assert response.json() == {
        "detail": "You belong to several households and this session has not chosen one. "
        "Choose a household, then try again."
    }
    assert execute(
        api_database_url, "SELECT count(*) FROM api_tokens WHERE user_id = :u", u=auth_user.id
    ) == [(0,)]


def test_a_token_whose_household_the_user_left_is_refused(
    anon_client: TestClient,
    api_database_url: str,
    auth_user: AuthUser,
    second_household: int,
) -> None:
    """Not moved to the household the user still has: the token was issued for
    another one."""
    raw = make_token(api_database_url, auth_user, second_household)

    response = anon_client.get("/api/documents", headers=bearer(raw))
    assert response.status_code == 403
    assert response.json() == {
        "detail": "This API token was issued for a household you are no longer a member of. "
        "Create a new token in a household you belong to."
    }


# --------------------------------------------- the household_id column default


@pytest.fixture
async def household_sessions(
    api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[None]:
    """Point the process-wide engines at the test database, as the owner."""
    monkeypatch.setenv("LIBRARY_DATABASE_URL", api_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", api_database_url)
    get_settings.cache_clear()
    await dispose_engine()
    yield
    await dispose_engine()
    get_settings.cache_clear()


def _document(marker: str, **fields: Any) -> Document:
    return Document(
        sha256=uuid.uuid5(uuid.NAMESPACE_URL, marker).hex * 2,
        mime_type="application/pdf",
        source=DocumentSource.UPLOAD,
        status=DocumentStatus.INDEXED,
        title=marker,
        **fields,
    )


async def test_an_orm_tag_link_takes_the_household_of_the_session(
    household_sessions: None, api_database_url: str, second_household: int
) -> None:
    """The ORM writes a link row with its two references and nothing else.

    With only the database default, the row lands in household 1 and the
    composite key to a household-2 document fails.
    """
    marker = f"tenancy-link-{uuid.uuid4().hex[:8]}"
    async with tenancy.household_session(second_household) as session:
        tag = Tag(household_id=second_household, slug=marker, name=marker)
        document = _document(marker, household_id=second_household, tags=[tag])
        session.add(document)
        await session.commit()
        document_id = document.id

    rows = await _fetch_all(
        api_database_url,
        "SELECT household_id FROM document_tags WHERE document_id = :id",
        id=document_id,
    )
    assert rows == [(second_household,)]


async def test_rows_written_in_a_household_session_land_in_that_household(
    household_sessions: None, api_database_url: str, second_household: int
) -> None:
    marker = f"tenancy-row-{uuid.uuid4().hex[:8]}"
    async with tenancy.household_session(second_household) as session:
        document = _document(marker, tags=[Tag(slug=marker, name=marker)])
        session.add(document)
        await session.commit()
        document_id = document.id
        setting = (await session.execute(_SETTING)).scalar_one()

    assert setting == str(second_household)
    assert await _fetch_all(
        api_database_url, "SELECT household_id FROM documents WHERE id = :id", id=document_id
    ) == [(second_household,)]
    assert await _fetch_all(
        api_database_url,
        "SELECT household_id FROM document_tags WHERE document_id = :id",
        id=document_id,
    ) == [(second_household,)]
    assert tenancy.current_household.get() is None


async def test_without_a_household_a_row_is_refused_not_filed_in_household_one(
    household_sessions: None, api_database_url: str
) -> None:
    """The ``household_id`` default is the transaction's household (migration
    0082): with none set it is ``NULL``, and the row is refused. Before, it
    went into household 1."""
    marker = f"tenancy-none-{uuid.uuid4().hex[:8]}"
    token = tenancy.current_household.set(None)
    try:
        async with get_sessionmaker()() as session:
            session.add(Tag(slug=marker, name=marker))
            with pytest.raises(IntegrityError, match='null value in column "household_id"'):
                await session.flush()
    finally:
        tenancy.current_household.reset(token)
    assert (
        await _fetch_all(api_database_url, "SELECT 1 FROM tags WHERE slug = :slug", slug=marker)
        == []
    )


async def test_a_row_naming_no_household_lands_in_the_sessions(
    household_sessions: None, api_database_url: str, second_household: int
) -> None:
    """Household 2, so a default of 1 would show. A link row the ORM writes with
    its two references only (``Document.tags``) lands there too."""
    marker = f"tenancy-session-{uuid.uuid4().hex[:8]}"
    async with tenancy.household_session(second_household) as session:
        tag = Tag(slug=marker, name=marker)
        document = _document(marker)
        document.tags.append(tag)
        session.add(document)
        await session.flush()
        # Read back in the same INSERT, so it is there without another query.
        assert (tag.household_id, document.household_id) == (second_household, second_household)
        await session.commit()
    assert await _fetch_all(
        api_database_url,
        "SELECT household_id FROM document_tags WHERE tag_id = "
        "(SELECT id FROM tags WHERE slug = :slug)",
        slug=marker,
    ) == [(second_household,)]


async def test_a_system_session_writes_in_the_household_of_transaction_in_household(
    household_sessions: None, api_database_url: str, second_household: int
) -> None:
    """A system session has no household of its own. Inside
    :func:`tenancy.transaction_in_household` the rows it writes without one take
    that household, and after the block a row is refused again."""
    marker = f"tenancy-system-{uuid.uuid4().hex[:8]}"
    async with tenancy.system_session() as session:
        async with tenancy.transaction_in_household(session, second_household):
            session.add(Tag(slug=marker, name=marker))
        session.add(Tag(slug=f"{marker}-after", name=marker))
        with pytest.raises(IntegrityError, match='null value in column "household_id"'):
            await session.flush()
        await session.rollback()
    async with tenancy.system_session() as session:
        async with tenancy.transaction_in_household(session, second_household):
            session.add(Tag(slug=marker, name=marker))
        await session.commit()
    assert await _fetch_all(
        api_database_url, "SELECT household_id FROM tags WHERE slug = :slug", slug=marker
    ) == [(second_household,)]


@pytest.mark.usefixtures("created_households")
async def test_a_savepoint_inside_transaction_in_household_keeps_the_blocks_household(
    household_sessions: None, api_database_url: str
) -> None:
    """A session bound to household 1 seeds a new household inside a savepoint
    inside the block. ``after_begin`` fires for the savepoint too; it must hand
    Postgres the block's household, not the session's, or row-level security
    refuses the seed and a row naming no household lands in household 1."""
    marker = f"tenancy-block-savepoint-{uuid.uuid4().hex[:8]}"
    async with tenancy.household_session(1) as session:
        household = Household(name=marker)
        session.add(household)
        await session.flush()
        household_id = household.id
        async with tenancy.transaction_in_household(session, household_id):
            async with session.begin_nested():
                await seed_household(session, household_id)
                session.add(Tag(slug=marker, name=marker))
                await session.flush()
            assert (await session.execute(_SETTING)).scalar_one() == str(household_id)
        assert (await session.execute(_SETTING)).scalar_one() == "1"
        await session.commit()
    assert await _fetch_all(
        api_database_url, "SELECT household_id FROM tags WHERE slug = :slug", slug=marker
    ) == [(household_id,)]
    kinds = await _fetch_all(
        api_database_url, "SELECT count(*) FROM kinds WHERE household_id = :h", h=household_id
    )
    assert kinds[0][0] > 0


async def test_household_of_inside_transaction_in_household_is_the_blocks_household(
    household_sessions: None, second_household: int
) -> None:
    """A session bound to household 1 works in household 2 for a block.

    Postgres is handed the block's household (``_session_household``), so the
    app's own filter (``household_of``, through ``get_in_household``) must use
    it too. With the session's own household it filters on household 1, and a
    row the block just wrote in household 2 comes back as ``None``.
    """
    marker = f"tenancy-block-of-{uuid.uuid4().hex[:8]}"
    async with tenancy.household_session(1) as session:
        assert tenancy.household_of(session) == 1
        async with tenancy.transaction_in_household(session, second_household):
            assert tenancy.household_of(session) == second_household
            document = _document(marker)
            session.add(document)
            await session.flush()
            found = await tenancy.get_in_household(session, Document, document.id)
            assert found is document
            assert found.household_id == second_household
        assert tenancy.household_of(session) == 1
        assert await tenancy.get_in_household(session, Document, document.id) is None
        await session.rollback()


async def test_a_session_without_a_household_follows_the_context_within_a_transaction(
    household_sessions: None, api_database_url: str, second_household: int
) -> None:
    """The email poll's shape: a system session opened with no household, its
    rows written inside ``household_context``. Each flush hands Postgres the
    household the context names then, so the database default files each row
    there, as the Python-side default did before migration 0082."""
    marker = f"tenancy-follow-{uuid.uuid4().hex[:8]}"
    async with tenancy.system_session() as session:
        await session.execute(text("SELECT 1"))  # the transaction begins with no household
        with tenancy.household_context(second_household):
            session.add(Tag(slug=f"{marker}-2", name=marker))
            await session.flush()
        with tenancy.household_context(1):
            session.add(Tag(slug=f"{marker}-1", name=marker))
            await session.flush()
        await session.commit()
    assert await _fetch_all(
        api_database_url,
        "SELECT slug, household_id FROM tags WHERE name = :name ORDER BY slug",
        name=marker,
    ) == [(f"{marker}-1", 1), (f"{marker}-2", second_household)]


async def test_a_household_setting_a_savepoint_rolled_back_is_set_again(
    household_sessions: None, api_database_url: str, second_household: int
) -> None:
    """Rolling a savepoint back undoes the setting made inside it, so the next
    flush must make it again rather than trust what it made before."""
    marker = f"tenancy-savepoint-{uuid.uuid4().hex[:8]}"
    async with tenancy.system_session() as session:
        await session.execute(text("SELECT 1"))
        with tenancy.household_context(second_household):
            savepoint = await session.begin_nested()
            session.add(Tag(slug=f"{marker}-gone", name=marker))
            await session.flush()
            await savepoint.rollback()
            session.add(Tag(slug=f"{marker}-kept", name=marker))
            await session.flush()
        await session.commit()
    assert await _fetch_all(
        api_database_url, "SELECT slug, household_id FROM tags WHERE name = :name", name=marker
    ) == [(f"{marker}-kept", second_household)]


async def test_a_household_is_handed_once_per_change_not_once_per_flush(
    household_sessions: None, api_database_url: str, second_household: int
) -> None:
    """Every flush runs inside a subtransaction of SQLAlchemy's, which is no
    savepoint, so its end leaves the setting alone: two flushes in one
    household send it once, and a change of household sends it again."""
    marker = f"tenancy-once-{uuid.uuid4().hex[:8]}"
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if "set_config('app.household_id'" in statement:
            statements.append(statement)

    engine = get_system_engine().sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        async with tenancy.system_session() as session:
            await session.execute(text("SELECT 1"))
            with tenancy.household_context(second_household):
                for n in range(2):
                    session.add(Tag(slug=f"{marker}-2-{n}", name=marker))
                    await session.flush()
            with tenancy.household_context(1):
                session.add(Tag(slug=f"{marker}-1", name=marker))
                await session.flush()
            await session.commit()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert len(statements) == 2
    assert await _fetch_all(
        api_database_url,
        "SELECT household_id, count(*) FROM tags WHERE name = :name "
        "GROUP BY household_id ORDER BY household_id",
        name=marker,
    ) == [(1, 1), (second_household, 2)]


# -------------------------------------------------- sessions and the context


async def test_system_sessions_carry_no_household(household_sessions: None) -> None:
    token = tenancy.current_household.set(1)
    try:
        async with tenancy.system_session() as session:
            setting = (await session.execute(_SETTING)).scalar_one()
            inside = tenancy.current_household.get()
        assert tenancy.current_household.get() == 1
    finally:
        tenancy.current_household.reset(token)
    assert setting in (None, "")
    assert inside is None


async def test_apply_household_sets_the_open_transaction_and_the_next_one(
    household_sessions: None,
) -> None:
    async with get_sessionmaker()() as session:
        assert (await session.execute(_SETTING)).scalar_one() in (None, "")
        await tenancy.apply_household(session, 1)
        assert (await session.execute(_SETTING)).scalar_one() == "1"
        await session.commit()
        assert (await session.execute(_SETTING)).scalar_one() == "1"


def test_require_household() -> None:
    with pytest.raises(tenancy.NoHouseholdError):
        tenancy.require_household()
    token = tenancy.current_household.set(3)
    try:
        assert tenancy.require_household() == 3
    finally:
        tenancy.current_household.reset(token)


async def test_a_plain_connection_gets_no_household(household_sessions: None) -> None:
    """Only sessions get the listener: a bare connection sees nothing."""
    from library.db import get_engine

    token = tenancy.current_household.set(1)
    try:
        async with get_engine().connect() as connection:
            setting = (await connection.execute(_SETTING)).scalar_one()
    finally:
        tenancy.current_household.reset(token)
    assert setting in (None, "")


# ----------------------------------------------------------------------- logs


def test_log_lines_name_the_household() -> None:
    logger = logging.getLogger("library.tests.tenancy")
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter(telemetry.LOG_FORMAT))
    tenancy.install_household_log_filter([handler])
    tenancy.install_household_log_filter([handler])
    assert sum(isinstance(f, tenancy.HouseholdLogFilter) for f in handler.filters) == 1
    logger.addHandler(handler)
    try:
        logger.warning("outside")
        token = tenancy.current_household.set(2)
        try:
            logger.warning("inside")
        finally:
            tenancy.current_household.reset(token)
    finally:
        logger.removeHandler(handler)
    outside, inside = stream.getvalue().splitlines()
    assert "household=- outside" in outside
    assert "household=2 inside" in inside


def test_configure_logging_filters_every_root_handler() -> None:
    root = logging.getLogger()
    telemetry.configure_logging(logging.WARNING)
    try:
        assert root.handlers
        for handler in root.handlers:
            assert any(isinstance(f, tenancy.HouseholdLogFilter) for f in handler.filters)
    finally:
        for handler in root.handlers:
            for log_filter in [
                f for f in handler.filters if isinstance(f, tenancy.HouseholdLogFilter)
            ]:
                handler.removeFilter(log_filter)
