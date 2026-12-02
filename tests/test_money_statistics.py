"""``MONEY_TABLES`` must cover every table the money views read, and the
refresh must work as the role the app connects as."""

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.money.statistics import MONEY_TABLES, analyze_money_tables
from tests.conftest import APP_ROLE, role_url

pytestmark = pytest.mark.integration

# Base tables reachable from a view through pg_rewrite dependencies, however
# many views deep (spend_facts reads payments, which reads payment_edges).
_BASE_TABLES_OF_VIEW = """
WITH RECURSIVE deps(relid) AS (
  SELECT c.oid FROM pg_class c WHERE c.relname = :view AND c.relkind = 'v'
  UNION
  SELECT d.refobjid
  FROM deps
  JOIN pg_rewrite r ON r.ev_class = deps.relid
  JOIN pg_depend d ON d.objid = r.oid AND d.refobjid <> deps.relid
  WHERE d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
)
SELECT c.relname FROM deps JOIN pg_class c ON c.oid = deps.relid
WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace
"""


async def _base_tables(database_url: str, view: str) -> set[str]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(text(_BASE_TABLES_OF_VIEW), {"view": view})
            return {row[0] for row in rows}
    finally:
        await engine.dispose()


@pytest.mark.parametrize("view", ["payments", "spend_facts"])
def test_money_tables_cover_every_base_table_of_the_money_views(
    migrated_database_url: str, view: str
) -> None:
    base = asyncio.run(_base_tables(migrated_database_url, view))
    assert {"documents", "payment_overrides"} <= base, "the query found no dependencies"
    assert base <= set(MONEY_TABLES), f"{view} reads {sorted(base - set(MONEY_TABLES))}"


async def _analyze_counts(database_url: str) -> dict[str, int]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            # A new connection each time: a transaction caches the statistics
            # snapshot it first read.
            rows = await conn.execute(
                text(
                    "SELECT relname, analyze_count FROM pg_stat_user_tables "
                    "WHERE relname = ANY(CAST(:tables AS name[]))"
                ),
                {"tables": list(MONEY_TABLES)},
            )
            return {str(name): int(count) for name, count in rows}
    finally:
        await engine.dispose()


async def _refresh_as(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            await analyze_money_tables(session)
    finally:
        await engine.dispose()


def test_the_app_role_really_analyses_the_money_tables(migrated_database_url: str) -> None:
    """Run as ``library_app``, ``ANALYZE`` must analyse, not skip.

    A role that neither owns a table nor holds ``MAINTAIN`` on it gets
    ``WARNING: permission denied to analyze`` and no error, so the refresh
    would look done while the planner kept its stale estimates.
    ``analyze_count`` is what Postgres records each time it really ran.
    """
    before = asyncio.run(_analyze_counts(migrated_database_url))
    assert set(before) == set(MONEY_TABLES)

    asyncio.run(_refresh_as(role_url(migrated_database_url, APP_ROLE)))

    after = asyncio.run(_analyze_counts(migrated_database_url))
    skipped = sorted(table for table in MONEY_TABLES if after[table] <= before[table])
    assert skipped == [], f"ANALYZE as {APP_ROLE} skipped {skipped}"
