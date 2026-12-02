"""Async database engines, session factories, and the FastAPI session dependency.

Two process-wide engines, one per role (docs/deployment.md §1.1.1):

* :func:`get_engine` connects with ``database_url``: ``library_app`` in a
  compose deployment, the role row-level security binds. Requests and jobs
  use it.
* :func:`get_system_engine` connects with ``system_database_url``: a
  ``BYPASSRLS`` role, for work that must see every household. When that URL
  is the same as ``database_url`` (the fallback when it is unset) the two are
  one engine, so a single-role deployment keeps a single pool.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from library.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    """The process-wide async engine, built lazily from settings.

    SQLAlchemy's default async pool: 5 connections plus 10 overflow, and a
    caller that finds all 15 busy waits up to 30 s for one rather than failing.
    That queueing is what keeps a burst of requests inside Postgres's
    connection budget, which the worker and the events broker share.
    """
    return create_async_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """The process-wide session factory bound to the engine."""
    return async_sessionmaker(get_engine(), expire_on_commit=False)


@lru_cache
def get_system_engine() -> AsyncEngine:
    """The process-wide engine for the system role, built lazily.

    The app engine itself when ``system_database_url`` equals
    ``database_url``. Otherwise a pool of its own, which opens no connection
    until something uses it.
    """
    settings = get_settings()
    if settings.system_database_url == settings.database_url:
        return get_engine()
    return create_async_engine(settings.system_database_url, pool_pre_ping=True)


@lru_cache
def get_system_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """The process-wide session factory bound to the system engine."""
    return async_sessionmaker(get_system_engine(), expire_on_commit=False)


async def dispose_engine() -> None:
    """Close the process-wide engines' connections and forget them.

    asyncpg connections belong to the event loop that opened them. The app's
    lifespan calls this on the way out, so the next lifespan (a test client
    runs each app in a loop of its own) builds fresh engines in its own loop
    instead of reusing pooled connections from a loop that has gone away.
    Safe to call when no engine was ever built.
    """
    if get_system_engine.cache_info().currsize:
        await get_system_engine().dispose()
    if get_engine.cache_info().currsize:
        await get_engine().dispose()
    get_system_sessionmaker.cache_clear()
    get_system_engine.cache_clear()
    get_sessionmaker.cache_clear()
    get_engine.cache_clear()


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding one AsyncSession per request."""
    async with get_sessionmaker()() as session:
        yield session


@dataclass(frozen=True)
class DbRole:
    """What Postgres says about the role an engine connects as.

    Row-level security filters nothing for a superuser or a ``BYPASSRLS``
    role, so both must be false for the app's own role.
    """

    super: bool
    bypassrls: bool


async def connected_role(engine: AsyncEngine) -> DbRole:
    """Ask the database about the role ``engine`` connects as."""
    async with engine.connect() as connection:
        row = (
            await connection.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
            )
        ).one()
    return DbRole(super=bool(row.rolsuper), bypassrls=bool(row.rolbypassrls))
