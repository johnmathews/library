"""The database roles the app connects as (docs/deployment.md §1.1.1).

Row-level security never applies to a superuser or a ``BYPASSRLS`` role, so
the api and worker must connect as ``library_app``, which is neither. These
tests read what Postgres itself reports for the roles the suite connects as,
and exercise the grants by running the statements the app runs.
"""

import asyncio
import re
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from library import db
from library.config import get_settings
from library.money.statistics import MONEY_TABLES
from tests.conftest import (
    APP_ROLE,
    POSTGRES_IMAGE,
    PROJECT_ROOT,
    SYSTEM_ROLE,
    create_database,
    role_url,
)

pytestmark = pytest.mark.integration

_ROLE_ATTRIBUTES = (
    "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
)


async def _rows(url: str, query: str, **params: object) -> list[tuple[object, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(query), params)
            return [tuple(row) for row in result.all()]
    finally:
        await engine.dispose()


async def _execute(url: str, statements: Sequence[str]) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def _rows_after(url: str, first: str, query: str) -> list[tuple[object, ...]]:
    """``query``'s rows, read in one transaction after running ``first``."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(first))
            result = await connection.execute(text(query))
            return [tuple(row) for row in result.all()]
    finally:
        await engine.dispose()


def _refused(url: str, statement: str) -> str:
    """Run ``statement`` and return Postgres's refusal; fail if it ran."""
    with pytest.raises(DBAPIError) as caught:
        asyncio.run(_execute(url, [statement]))
    return str(caught.value.orig)


def test_the_app_role_is_neither_a_superuser_nor_bypasses_rls(app_database_url: str) -> None:
    rows = asyncio.run(_rows(app_database_url, _ROLE_ATTRIBUTES))
    assert rows == [(APP_ROLE, False, False)]


def test_the_system_role_bypasses_rls_and_is_not_a_superuser(system_database_url: str) -> None:
    rows = asyncio.run(_rows(system_database_url, _ROLE_ATTRIBUTES))
    assert rows == [(SYSTEM_ROLE, False, True)]


def test_the_owner_is_still_the_superuser_migrations_run_as(api_database_url: str) -> None:
    """The fixtures that seed and truncate keep the owner's rights."""
    [(_, is_super, _)] = asyncio.run(_rows(api_database_url, _ROLE_ATTRIBUTES))
    assert is_super is True


@pytest.mark.parametrize("role", [APP_ROLE, SYSTEM_ROLE])
def test_both_roles_may_read_and_write_every_table_and_view(
    api_database_url: str, role: str
) -> None:
    """Every relation in the schema, so a table a later migration adds is covered.

    ``alembic_version`` is the exception: read-only, so only a migration run
    as the owner moves the schema's revision.
    """
    rows = asyncio.run(
        _rows(
            api_database_url,
            """
            SELECT c.relname,
                   has_table_privilege(CAST(:role AS name), c.oid, 'SELECT'),
                   has_table_privilege(CAST(:role AS name), c.oid, 'INSERT')
                     AND has_table_privilege(CAST(:role AS name), c.oid, 'UPDATE')
                     AND has_table_privilege(CAST(:role AS name), c.oid, 'DELETE'),
                   has_table_privilege(CAST(:role AS name), c.oid, 'TRUNCATE')
            FROM pg_class c
            WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'v', 'p')
            """,
            role=role,
        )
    )
    assert len(rows) > 40, "the catalog query found too few relations to mean anything"
    readable = {name for name, can_read, _, _ in rows if can_read}
    writable = {name for name, _, can_write, _ in rows if can_write}
    truncatable = {name for name, _, _, can_truncate in rows if can_truncate}
    every = {str(name) for name, *_ in rows}
    assert readable == every
    assert writable == every - {"alembic_version"}
    assert "alembic_version" not in writable
    assert truncatable == set()


@pytest.mark.parametrize("role", [APP_ROLE, SYSTEM_ROLE])
def test_both_roles_may_maintain_the_money_tables(api_database_url: str, role: str) -> None:
    """``MAINTAIN`` is what lets ``analyze_money_tables`` work as this role.

    Without it ``ANALYZE`` skips the table with a warning and no error
    (tests/test_money_statistics.py shows the effect). A table added to
    ``MONEY_TABLES`` needs a migration granting it too, and fails here until
    it has one.
    """
    rows = asyncio.run(
        _rows(
            api_database_url,
            "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace "
            "AND relname = ANY(CAST(:tables AS name[])) "
            "AND has_table_privilege(CAST(:role AS name), oid, 'MAINTAIN')",
            role=role,
            tables=list(MONEY_TABLES),
        )
    )
    assert {row[0] for row in rows} == set(MONEY_TABLES)


def test_the_app_role_cannot_truncate(app_database_url: str) -> None:
    refusal = _refused(app_database_url, "TRUNCATE TABLE tags")
    assert "permission denied" in refusal


def test_the_app_role_cannot_move_the_schema_revision(app_database_url: str) -> None:
    refusal = _refused(app_database_url, "UPDATE alembic_version SET version_num = version_num")
    assert "permission denied" in refusal
    [(revision,)] = asyncio.run(_rows(app_database_url, "SELECT version_num FROM alembic_version"))
    assert revision


def test_the_app_role_cannot_create_tables(app_database_url: str) -> None:
    refusal = _refused(app_database_url, "CREATE TABLE app_role_probe (id int)")
    assert "permission denied" in refusal


def test_a_table_the_owner_creates_later_is_usable_by_both_roles(
    migrated_database_url: str,
) -> None:
    """Default privileges: a future migration's table needs no grant of its own.

    A ``serial`` column, because the default must cover the sequence as well
    as the table, or the first insert fails on ``nextval``.
    """
    asyncio.run(
        _execute(
            migrated_database_url,
            ["CREATE TABLE later_probe (id serial PRIMARY KEY, note text)"],
        )
    )
    try:
        for role in (APP_ROLE, SYSTEM_ROLE):
            url = role_url(migrated_database_url, role)
            asyncio.run(_execute(url, [f"INSERT INTO later_probe (note) VALUES ('{role}')"]))
        rows = asyncio.run(
            _rows(role_url(migrated_database_url, APP_ROLE), "SELECT note FROM later_probe")
        )
        assert sorted(row[0] for row in rows) == [APP_ROLE, SYSTEM_ROLE]
    finally:
        asyncio.run(_execute(migrated_database_url, ["DROP TABLE later_probe"]))


def test_the_app_role_can_use_the_household_tables(migrated_database_url: str) -> None:
    """0046's tables are covered by 0045's default privileges, identity included.

    ``households.id`` is an identity column, so the insert proves the grant on
    its sequence as well as on the table.
    """
    app_url = role_url(migrated_database_url, APP_ROLE)
    # household_settings has row-level security: the app role reads and writes
    # it only inside the household, as a request in that household does.
    in_the_household = (
        "SELECT set_config('app.household_id', CAST((SELECT id FROM households "
        "WHERE name = 'household-grant-probe') AS text), true)"
    )
    asyncio.run(
        _execute(
            app_url,
            [
                "INSERT INTO users (username, password_hash, display_name) "
                "VALUES ('household-grant-probe', 'x', '')",
                "INSERT INTO households (name) VALUES ('household-grant-probe')",
                "INSERT INTO household_memberships (household_id, user_id, role) "
                "SELECT h.id, u.id, 'member' FROM households h, users u "
                "WHERE h.name = 'household-grant-probe' AND u.username = 'household-grant-probe'",
                in_the_household,
                "INSERT INTO household_settings (household_id) "
                "SELECT id FROM households WHERE name = 'household-grant-probe'",
            ],
        )
    )
    try:
        rows = asyncio.run(
            _rows_after(
                app_url,
                in_the_household,
                "SELECT h.name, m.role, s.household_id = h.id FROM households h "
                "JOIN household_memberships m ON m.household_id = h.id "
                "JOIN household_settings s ON s.household_id = h.id "
                "WHERE h.name = 'household-grant-probe'",
            )
        )
        assert rows == [("household-grant-probe", "member", True)]
    finally:
        asyncio.run(
            _execute(
                migrated_database_url,
                [
                    "DELETE FROM households WHERE name = 'household-grant-probe'",
                    "DELETE FROM users WHERE username = 'household-grant-probe'",
                ],
            )
        )


def test_the_suite_runs_the_database_image_compose_runs() -> None:
    """One pinned build for tests and deployments, so they cannot drift apart.

    Compose names the image twice: ``db`` runs it and ``db-roles`` borrows its
    ``psql``.
    """
    compose = (PROJECT_ROOT / "docker-compose.yml").read_text()
    match = re.search(r"^  db:\n(?:    .*\n|\s*\n)*?    image: (\S+)$", compose, re.MULTILINE)
    assert match is not None, "no image line under the db service"
    assert match.group(1) == POSTGRES_IMAGE
    assert set(re.findall(r"image: (pgvector/\S+)", compose)) == {POSTGRES_IMAGE}
    assert "@sha256:" in POSTGRES_IMAGE


async def _session_role(system: bool) -> tuple[str, bool]:
    """The role a process-wide sessionmaker connects as, and engine sharing."""
    try:
        maker = db.get_system_sessionmaker() if system else db.get_sessionmaker()
        async with maker() as session:
            role = (await session.execute(text("SELECT current_user"))).scalar_one()
        return str(role), db.get_system_engine() is db.get_engine()
    finally:
        await db.dispose_engine()


def test_the_system_sessionmaker_connects_as_the_system_role(
    app_database_url: str, system_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    get_settings.cache_clear()

    assert asyncio.run(_session_role(system=True)) == (SYSTEM_ROLE, False)
    assert asyncio.run(_session_role(system=False)) == (APP_ROLE, False)


def test_without_a_system_url_the_system_sessionmaker_shares_the_app_engine(
    app_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unset, as on a deployment that predates the roles: one role, one pool."""
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.delenv("LIBRARY_SYSTEM_DATABASE_URL", raising=False)
    get_settings.cache_clear()

    assert asyncio.run(_session_role(system=True)) == (APP_ROLE, True)


def test_migrations_run_as_the_migrate_url_when_the_app_url_is_the_app_role(
    admin_database_url: str, migrated_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``migrate`` service's environment: ``LIBRARY_DATABASE_URL`` names
    ``library_app``, which cannot create tables, and
    ``LIBRARY_MIGRATE_DATABASE_URL`` names the owner. No ``sqlalchemy.url``
    in the Alembic config, as in the image. (``migrated_database_url`` only
    makes sure the roles exist and can log in.)"""
    owner_url = create_database(admin_database_url, "library_migrate_url")
    monkeypatch.setenv("LIBRARY_DATABASE_URL", role_url(owner_url, APP_ROLE))
    monkeypatch.setenv("LIBRARY_MIGRATE_DATABASE_URL", owner_url)
    get_settings.cache_clear()
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))

    command.upgrade(config, "head")

    owners = asyncio.run(
        _rows(owner_url, "SELECT DISTINCT tableowner FROM pg_tables WHERE tablename = 'documents'")
    )
    assert owners != [] and APP_ROLE not in {row[0] for row in owners}


async def _run_one_job_as(url: str) -> list[tuple[object, ...]]:
    """Defer one job and work it off with a procrastinate worker on ``url``.

    Its own ``App`` with one harmless task, so none of the real periodic tasks
    fire. The worker registers itself, prunes stalled workers, fetches and
    finishes the job: every procrastinate function the worker calls.
    """
    from procrastinate import App, PsycopgConnector

    from library.jobs import procrastinate_conninfo

    probe_app = App(connector=PsycopgConnector(conninfo=procrastinate_conninfo(url)))
    ran: list[int] = []

    @probe_app.task(name="db_roles_probe", queue="db_roles_probe")
    async def probe(value: int) -> None:
        ran.append(value)

    async with probe_app.open_async():
        await probe.defer_async(value=7)
        await probe_app.run_worker_async(
            queues=["db_roles_probe"], wait=False, install_signal_handlers=False
        )
    assert ran == [7]
    return await _rows(
        url, "SELECT status FROM procrastinate_jobs WHERE queue_name = 'db_roles_probe'"
    )


def test_a_worker_connected_as_the_app_role_defers_and_runs_jobs(app_database_url: str) -> None:
    """The worker service connects as library_app; the procrastinate tables
    stay outside row-level security, so it needs plain DML on them and
    ``EXECUTE`` on their functions, which ``PUBLIC`` has."""
    assert asyncio.run(_run_one_job_as(app_database_url)) == [("succeeded",)]


# ------------------------------------------- the api never uses the system role


def test_inside_refusing_system_role_every_way_to_the_system_role_is_refused() -> None:
    """Outside the block the factories work; inside, each raises and is recorded."""
    from library import tenancy

    db.get_system_engine()  # outside: allowed (builds a pool, opens nothing)
    with db.refusing_system_role():
        with pytest.raises(db.SystemRoleRefusedError):
            db.get_system_engine()
        with pytest.raises(db.SystemRoleRefusedError):
            db.get_system_sessionmaker()
        with pytest.raises(db.SystemRoleRefusedError):
            tenancy.system_sessionmaker()

        async def open_one() -> None:
            async with tenancy.system_session():
                pass

        with pytest.raises(db.SystemRoleRefusedError):
            asyncio.run(open_one())
    db.get_system_engine()  # and allowed again after it
    refusals = db.system_role_refusals()
    db.forget_system_role_refusals()
    assert len(refusals) == 4
    assert all("test_db_roles.py" in where for where in refusals), refusals
    db.forget_engines()


def test_the_record_of_refusals_is_bounded() -> None:
    """A refusal in a loop keeps only the newest ``REFUSALS_KEPT``; each is still logged."""
    with db.refusing_system_role():
        for _ in range(db.REFUSALS_KEPT + 5):
            with pytest.raises(db.SystemRoleRefusedError):
                db.get_system_engine()
    refusals = db.system_role_refusals()
    db.forget_system_role_refusals()
    assert len(refusals) == db.REFUSALS_KEPT


@pytest.fixture
def probe_app(
    app_database_url: str,
    system_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[FastAPI]:
    """The api, as a deployment runs it, with two routes that ask for the system role.

    The system URL is given, as on a host that still passes it, so only the
    refusal stands between the routes and a ``BYPASSRLS`` connection.
    """
    from fastapi import BackgroundTasks, Response

    from library import tenancy
    from tests.conftest import build_test_app

    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    monkeypatch.setenv("LIBRARY_COOKIE_SECURE", "false")
    monkeypatch.delenv("LIBRARY_PUBLIC_BASE_URL", raising=False)
    get_settings.cache_clear()
    db.forget_engines()
    app = build_test_app(app_database_url)

    async def in_the_request() -> dict[str, str]:
        async with tenancy.system_session() as session:
            role = (await session.execute(text("SELECT current_user"))).scalar_one()
        return {"role": str(role)}

    async def swallowed() -> None:
        try:
            async with tenancy.system_session() as session:
                await session.execute(text("SELECT 1"))
        except Exception:  # what a careless caller does
            pass

    async def in_a_background_task(background: BackgroundTasks) -> Response:
        background.add_task(swallowed)
        return Response(status_code=202)

    app.add_api_route("/probe/system-role", in_the_request, methods=["GET"])
    app.add_api_route("/probe/system-role-later", in_a_background_task, methods=["POST"])
    # Ahead of the SPA's GET catch-all, which create_app mounts whenever a
    # built frontend (frontend/dist) exists and which would otherwise answer
    # the probe with index.html.
    probes = app.router.routes[-2:]
    del app.router.routes[-2:]
    app.router.routes[0:0] = probes
    yield app
    get_settings.cache_clear()
    db.forget_engines()


def test_the_api_refuses_the_system_role_in_a_request_and_in_its_background_tasks(
    probe_app: FastAPI,
) -> None:
    """A route that asks gets a 500, not a ``library_system`` connection; a
    background task that swallows the refusal is still recorded."""
    from fastapi.testclient import TestClient
    from procrastinate.testing import InMemoryConnector

    from library.jobs import job_app

    with (
        job_app.replace_connector(InMemoryConnector()),
        TestClient(probe_app, raise_server_exceptions=False) as client,
    ):
        asked = client.get("/probe/system-role")
        later = client.post("/probe/system-role-later")
    refusals = db.system_role_refusals()
    db.forget_system_role_refusals()
    assert asked.status_code == 500, asked.text
    assert SYSTEM_ROLE not in asked.text
    assert later.status_code == 202
    assert [where.rsplit(" ", 1)[-1] for where in refusals] == ["in_the_request", "swallowed"]


def test_the_api_refuses_the_system_role_in_its_lifespan(
    probe_app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The startup checks run inside the refusal too."""
    from fastapi.testclient import TestClient
    from procrastinate.testing import InMemoryConnector

    import library.app as app_module
    from library import tenancy
    from library.jobs import job_app

    seen: list[str] = []

    async def asks_at_startup(settings: object) -> None:
        try:
            async with tenancy.system_session():
                seen.append("connected")
        except db.SystemRoleRefusedError:
            seen.append("refused")

    monkeypatch.setattr(app_module, "check_signup_or_refuse", asks_at_startup)
    with job_app.replace_connector(InMemoryConnector()), TestClient(probe_app):
        pass
    db.forget_system_role_refusals()
    assert seen == ["refused"]


def test_compose_gives_the_system_url_to_the_worker_and_not_the_api() -> None:
    """The api's is blank, overriding any ``.env`` value; the worker's names ``library_system``."""
    import yaml

    services = yaml.safe_load((PROJECT_ROOT / "docker-compose.yml").read_text())["services"]
    assert services["api"]["environment"]["LIBRARY_SYSTEM_DATABASE_URL"] == ""
    assert "library_system" in services["worker"]["environment"]["LIBRARY_SYSTEM_DATABASE_URL"]
