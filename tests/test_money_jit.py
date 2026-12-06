"""Money queries run without JIT as the app role (migration 0090, #269).

JIT compilation made ``sum_amount`` about 2.5 times slower on a 4,000-document
household (docs/money-facts.md §4.4). Migration 0090 turns it off for
``library_app`` in the database, so every money reader is covered.

The checks are built so that they cannot pass by accident:

- **JIT is forced to qualify.** Each statement runs with ``jit_above_cost = 0``,
  so a tiny test database plans JIT exactly as a large household would. Without
  that, a small fixture's estimates stay under the threshold, and "no JIT"
  would hold with or without the setting.
- **The probe can see JIT.** The same statement as the owner, which the setting
  does not cover, must show a JIT section. Otherwise "no JIT section" could
  just mean the server cannot compile.
- **The setting comes and goes with the migration**, checked on a database of
  its own: downgrading past 0090 removes it, and upgrading again restores it.
"""

import asyncio
import json
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from library.models import AMOUNT_SIGN, SUMMABLE_AMOUNT_KINDS
from tests.conftest import APP_ROLE, alembic_config, create_database, fetch_all, role_url

pytestmark = pytest.mark.integration

_SUMMABLE = ", ".join(f"'{kind.value}'" for kind in sorted(SUMMABLE_AMOUNT_KINDS))
_SIGNED = "f.amount * (CASE f.amount_kind {} ELSE 0 END)".format(
    " ".join(f"WHEN '{kind.value}' THEN {sign}" for kind, sign in AMOUNT_SIGN.items())
)

#: The canonical money sum: every counted payment once, signed, per currency.
CANONICAL_SUM: str = (
    f"SELECT f.currency, sum({_SIGNED}) FROM spend_facts f "
    f"WHERE f.is_canonical AND f.amount_kind IN ({_SUMMABLE}) GROUP BY 1"
)

#: Where Postgres keeps ``ALTER ROLE ... IN DATABASE ... SET``.
_ROLE_SETTINGS: str = (
    "SELECT s.setconfig FROM pg_db_role_setting s "
    "JOIN pg_roles r ON r.oid = s.setrole "
    "JOIN pg_database d ON d.oid = s.setdatabase "
    "WHERE r.rolname = :role AND d.datname = current_database()"
)


def _role_settings(url: str) -> list[str]:
    rows = fetch_all(url, _ROLE_SETTINGS, role=APP_ROLE)
    return [setting for (config,) in rows for setting in config]  # type: ignore[attr-defined]


async def _plan(database_url: str) -> dict[str, Any]:
    """``EXPLAIN (ANALYZE)`` of the canonical sum on a fresh connection, JIT forced to qualify."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await _in_household_1(connection)
            await connection.execute(text("SET LOCAL jit_above_cost = 0"))
            raw = (
                await connection.execute(text(f"EXPLAIN (ANALYZE, FORMAT JSON) {CANONICAL_SUM}"))
            ).scalar_one()
    finally:
        await engine.dispose()
    plans = json.loads(raw) if isinstance(raw, str) else raw
    return dict(plans[0])


async def _in_household_1(connection: AsyncConnection) -> None:
    await connection.execute(text("SELECT set_config('app.household_id', '1', true)"))


async def _show_jit(database_url: str) -> str:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return str((await connection.execute(text("SHOW jit"))).scalar_one())
    finally:
        await engine.dispose()


def test_the_app_role_connects_with_jit_off_and_the_owner_does_not(
    api_database_url: str, app_database_url: str
) -> None:
    assert asyncio.run(_show_jit(app_database_url)) == "off"
    assert asyncio.run(_show_jit(api_database_url)) == "on"


def test_the_canonical_sum_compiles_nothing_as_the_app_role(
    api_database_url: str, app_database_url: str
) -> None:
    [(available,)] = fetch_all(api_database_url, "SELECT pg_jit_available()")
    assert available is True, "this server cannot JIT, so the check below would prove nothing"

    owner = asyncio.run(_plan(api_database_url))
    assert "JIT" in owner, f"the owner's plan should show JIT at jit_above_cost = 0: {owner}"

    app = asyncio.run(_plan(app_database_url))
    assert "JIT" not in app, f"the app role compiled the money sum: {app['JIT']}"


def test_0090_sets_jit_off_for_the_app_role_and_its_downgrade_removes_it(
    admin_database_url: str,
) -> None:
    url = create_database(admin_database_url, "library_money_jit")
    config = alembic_config(url)

    command.upgrade(config, "0090")
    assert _role_settings(url) == ["jit=off"]
    assert asyncio.run(_show_jit(role_url(url, APP_ROLE))) == "off"

    command.downgrade(config, "0090-1")
    assert _role_settings(url) == []
    assert asyncio.run(_show_jit(role_url(url, APP_ROLE))) == "on"

    command.upgrade(config, "head")
    # Later migrations add settings of their own (0094's idle timeout).
    assert "jit=off" in _role_settings(url)
