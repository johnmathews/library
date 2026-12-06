"""Neither side of a deploy's migration waits for ever on the other (#287).

On 2026-12-06 migration 0093's ``ALTER TABLE households`` waited 19 minutes
on an app transaction left idle for 14 hours, and every signed-in request
queued behind the ``ALTER``. Two settings close that:

- **The app role's idle transactions end after 30 minutes** (migration 0094):
  ``library_app`` connects with ``idle_in_transaction_session_timeout = 30min``,
  and the owner does not. The migration's downgrade removes it and the
  upgrade restores it, checked on a database of its own.
- **A migration waits at most a few seconds for a lock** (``migrations/env.py``,
  ``lock_timeout``). The incident is replayed: a transaction holds
  ``households`` open, 0093 runs, and a reader queries ``households`` behind
  it. The migration must fail on its lock within seconds, leave the database
  at 0092, and let the reader through. Without the setting the migration
  waits until the test ends the blocker, and the reader hits its own
  ``statement_timeout``: the test fails instead of hanging.
"""

import asyncio
import threading
import time

import psycopg
import pytest
from alembic import command
from sqlalchemy import exc, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from library.jobs import procrastinate_conninfo
from tests.conftest import APP_ROLE, alembic_config, create_database, fetch_all, role_url

pytestmark = pytest.mark.integration

#: Where Postgres keeps ``ALTER ROLE ... IN DATABASE ... SET``.
_ROLE_SETTINGS: str = (
    "SELECT s.setconfig FROM pg_db_role_setting s "
    "JOIN pg_roles r ON r.oid = s.setrole "
    "JOIN pg_database d ON d.oid = s.setdatabase "
    "WHERE r.rolname = :role AND d.datname = current_database()"
)

_IDLE_TIMEOUT: str = "idle_in_transaction_session_timeout=30min"

#: Longer than the migration's lock timeout, far shorter than "for ever".
_PATIENCE_SECONDS: float = 30.0


def _role_settings(url: str) -> list[str]:
    rows = fetch_all(url, _ROLE_SETTINGS, role=APP_ROLE)
    return [setting for (config,) in rows for setting in config]  # type: ignore[attr-defined]


async def _show(database_url: str, setting: str) -> str:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return str((await connection.execute(text(f"SHOW {setting}"))).scalar_one())
    finally:
        await engine.dispose()


def test_the_app_role_connects_with_the_idle_transaction_timeout_and_the_owner_does_not(
    api_database_url: str, app_database_url: str
) -> None:
    setting = "idle_in_transaction_session_timeout"
    assert asyncio.run(_show(app_database_url, setting)) == "30min"
    assert asyncio.run(_show(api_database_url, setting)) == "0"


def test_0094_sets_the_idle_transaction_timeout_and_its_downgrade_removes_it(
    admin_database_url: str,
) -> None:
    url = create_database(admin_database_url, "library_idle_timeout")
    config = alembic_config(url)
    app_url = role_url(url, APP_ROLE)

    command.upgrade(config, "0094")
    assert _IDLE_TIMEOUT in _role_settings(url)
    assert asyncio.run(_show(app_url, "idle_in_transaction_session_timeout")) == "30min"

    command.downgrade(config, "0094-1")
    assert _IDLE_TIMEOUT not in _role_settings(url)
    assert "jit=off" in _role_settings(url), "the downgrade must leave 0090's setting alone"
    assert asyncio.run(_show(app_url, "idle_in_transaction_session_timeout")) == "0"

    command.upgrade(config, "head")
    assert _IDLE_TIMEOUT in _role_settings(url)


def test_a_migration_behind_an_open_transaction_gives_up_and_lets_readers_through(
    admin_database_url: str,
) -> None:
    url = create_database(admin_database_url, "library_lock_timeout")
    config = alembic_config(url)
    command.upgrade(config, "0092")
    libpq = procrastinate_conninfo(url)

    # The abandoned app transaction: it read households and never finished.
    blocker = psycopg.connect(libpq)
    blocker.execute("SELECT count(*) FROM households")
    blocker_pid = blocker.info.backend_pid

    migration: dict[str, object] = {}

    def migrate() -> None:
        started = time.monotonic()
        try:
            command.upgrade(config, "0093")
        except Exception as error:  # the error is what is asserted
            migration["error"] = error
        migration["seconds"] = time.monotonic() - started

    reader: dict[str, object] = {}

    def read() -> None:
        # A signed-in request's session lookup, queued behind the ALTER.
        started = time.monotonic()
        with psycopg.connect(libpq) as connection:
            connection.execute(f"SET statement_timeout = '{int(_PATIENCE_SECONDS)}s'")
            try:
                connection.execute("SELECT count(*) FROM households").fetchone()
            except psycopg.Error as error:
                reader["error"] = error
        reader["seconds"] = time.monotonic() - started

    migrating = threading.Thread(target=migrate)
    reading = threading.Thread(target=read)
    try:
        migrating.start()
        _wait_for_lock_wait(libpq, blocker_pid)
        reading.start()
        migrating.join(_PATIENCE_SECONDS)
        reading.join(_PATIENCE_SECONDS + 5)
        waited_for_ever = migrating.is_alive()
    finally:
        # Free a migration that is still waiting, so a failing run ends.
        with psycopg.connect(libpq, autocommit=True) as admin:
            admin.execute("SELECT pg_terminate_backend(%s)", (blocker_pid,))
        migrating.join()
        reading.join()
        blocker.close()

    assert not waited_for_ever, "the migration was still waiting for its lock"
    error = migration.get("error")
    assert isinstance(error, exc.DBAPIError), f"the migration should fail on its lock: {error!r}"
    assert "lock timeout" in str(error)
    assert float(migration["seconds"]) < 20  # type: ignore[arg-type]

    [(revision,)] = fetch_all(url, "SELECT version_num FROM alembic_version")
    assert revision == "0092", "a migration that gave up must leave nothing half-applied"
    assert "error" not in reader, f"the reader behind the ALTER failed: {reader['error']!r}"
    assert float(reader["seconds"]) < 20  # type: ignore[arg-type]


def _wait_for_lock_wait(libpq: str, blocker_pid: int) -> None:
    """Return once some backend is waiting on a lock that ``blocker_pid`` holds."""
    deadline = time.monotonic() + _PATIENCE_SECONDS
    with psycopg.connect(libpq, autocommit=True) as watcher:
        while time.monotonic() < deadline:
            waiting = watcher.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid))",
                (blocker_pid,),
            ).fetchone()
            if waiting and waiting[0]:
                return
            time.sleep(0.05)
    raise AssertionError("the migration never queued behind the open transaction")
