"""Async database engines, session factories, and the FastAPI session dependency.

Two process-wide engines, one per role (docs/deployment.md §1.1.1):

* :func:`get_engine` connects with ``database_url``: ``library_app`` in a
  compose deployment, the role row-level security binds. Requests and jobs
  use it.
* :func:`get_system_engine` connects with ``system_database_url``: a
  ``BYPASSRLS`` role, for work that must see every household. When that URL
  is the same as ``database_url`` (the fallback when it is unset) the two are
  one engine, so a single-role deployment keeps a single pool.

Only the worker and the CLI may use the system role. The api serves every
request, and runs its lifespan, inside :func:`refusing_system_role`, and
there :func:`get_system_engine` and :func:`get_system_sessionmaker` raise
:class:`SystemRoleRefusedError` and record the attempt
(:func:`system_role_refusals`), so a compromised webserver holds no
connection that bypasses row-level security (docs/adr/0002).

:func:`check_database_roles` is the startup check on the roles: row-level
security must bind the app role and, for the worker, not the system role
(docs/deployment.md §1.1.3).
"""

import asyncio
import logging
import traceback
from collections import deque
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sqlalchemy import make_url, text
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from library.config import Settings, get_settings

logger = logging.getLogger(__name__)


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


class SystemRoleRefusedError(RuntimeError):
    """The api asked for the system role, which only the worker and the CLI may use."""


#: True while the api serves a request or runs its lifespan (:func:`refusing_system_role`).
_REFUSING: ContextVar[bool] = ContextVar("library.db.refusing_system_role", default=False)

#: How many refused attempts :data:`_REFUSALS` keeps: enough for a test to
#: see each one, bounded so a refusal in a loop cannot grow it for the
#: process's life. Each one is logged at ERROR as well.
REFUSALS_KEPT: int = 100

#: Where each refused attempt came from, as ``path:line function``, oldest
#: first; the newest :data:`REFUSALS_KEPT`.
_REFUSALS: deque[str] = deque(maxlen=REFUSALS_KEPT)

_SOURCE_ROOT = Path(__file__).resolve().parent


@contextmanager
def refusing_system_role() -> Iterator[None]:
    """Inside the block, and in every task started from it, the system role is refused.

    The api wraps each request (its background tasks included) and its
    lifespan in this (``library.app.RefuseSystemRole``).
    """
    token = _REFUSING.set(True)
    try:
        yield
    finally:
        _REFUSING.reset(token)


def system_role_refusals() -> list[str]:
    """Where each refused attempt to use the system role came from, oldest first.

    Kept because a caller may swallow the error: the test suites assert this
    stays empty.
    """
    return list(_REFUSALS)


def forget_system_role_refusals() -> None:
    _REFUSALS.clear()


def _caller() -> str:
    """The first frame outside this module and ``tenancy``: who asked for the system role."""
    for frame in reversed(traceback.extract_stack()[:-1]):
        path = Path(frame.filename)
        if path.name in {"db.py", "tenancy.py"} and path.parent == _SOURCE_ROOT:
            continue
        if "contextlib" in path.name:
            continue
        where = path.relative_to(_SOURCE_ROOT.parent) if path.is_relative_to(_SOURCE_ROOT) else path
        return f"{where}:{frame.lineno} {frame.name}"
    return "unknown"


def _refuse_in_the_api() -> None:
    if not _REFUSING.get():
        return
    caller = _caller()
    _REFUSALS.append(caller)
    logger.error("the api asked for the system role (%s); only the worker and CLI may", caller)
    raise SystemRoleRefusedError(
        f"the api may not use the system role ({caller}): use the request's session, or a "
        "SECURITY DEFINER function for a lookup across households (docs/architecture.md §1.5.3)"
    )


@lru_cache
def _system_engine() -> AsyncEngine:
    settings = get_settings()
    if settings.system_database_url == settings.database_url:
        return get_engine()
    return create_async_engine(settings.system_database_url, pool_pre_ping=True)


@lru_cache
def _system_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(_system_engine(), expire_on_commit=False)


def get_system_engine() -> AsyncEngine:
    """The process-wide engine for the system role, built lazily.

    The app engine itself when ``system_database_url`` equals
    ``database_url``. Otherwise a pool of its own, which opens no connection
    until something uses it. Raises :class:`SystemRoleRefusedError` inside
    :func:`refusing_system_role`.
    """
    _refuse_in_the_api()
    return _system_engine()


def get_system_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """The process-wide session factory bound to the system engine; refused as it is."""
    _refuse_in_the_api()
    return _system_sessionmaker()


def forget_engines() -> None:
    """Forget the process-wide engines and factories without closing their connections."""
    _system_sessionmaker.cache_clear()
    _system_engine.cache_clear()
    get_sessionmaker.cache_clear()
    get_engine.cache_clear()


async def dispose_engine() -> None:
    """Close the process-wide engines' connections and forget them.

    asyncpg connections belong to the event loop that opened them. The app's
    lifespan calls this on the way out, so the next lifespan (a test client
    runs each app in a loop of its own) builds fresh engines in its own loop
    instead of reusing pooled connections from a loop that has gone away.
    Safe to call when no engine was ever built, and inside
    :func:`refusing_system_role`: closing a pool opens nothing.
    """
    if _system_engine.cache_info().currsize:
        await _system_engine().dispose()
    if get_engine.cache_info().currsize:
        await get_engine().dispose()
    forget_engines()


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


#: How long the startup role check waits for the database before refusing to start.
DB_ROLE_CHECK_TIMEOUT_S: float = 5.0

_DOCS: str = "docs/deployment.md §1.1.1, §1.1.3"


class DatabaseRoleError(RuntimeError):
    """The configured database roles would defeat row-level security; the process must not start.

    The message says which variable is wrong and how to fix it, and never
    carries a URL, because a URL carries a password.
    """


def role_problems(app: DbRole, system: DbRole | None, *, one_url: bool) -> list[str]:
    """What is wrong with the roles, each as a sentence an operator can act on.

    Empty when the app role is neither a superuser nor ``BYPASSRLS`` and the
    system role has ``BYPASSRLS``. ``system`` is ``None`` for the api, which
    does not use the system role. ``one_url`` says the system URL is the app
    URL, as it is when ``LIBRARY_SYSTEM_DATABASE_URL`` is unset.
    """
    problems: list[str] = []
    if app.super or app.bypassrls:
        what = "a superuser" if app.super else "a role with BYPASSRLS"
        problems.append(
            f"LIBRARY_DATABASE_URL connects as {what}. Row-level security does not apply "
            f"to {'a superuser' if app.super else 'it'}, so every household would see every "
            "other household's documents. Point LIBRARY_DATABASE_URL at the library_app "
            f"role ({_DOCS})."
        )
    system_problem = None if system is None else system_role_problem(system, one_url=one_url)
    if system_problem is not None:
        problems.append(system_problem)
    return problems


def system_role_problem(system: DbRole, *, one_url: bool) -> str | None:
    """What is wrong with the system role, as a sentence an operator can act on; else ``None``.

    The system role must have ``BYPASSRLS``: work that spans households (the
    periodic sweeps, the operator's CLI commands) would otherwise find nothing.
    ``one_url`` says the system URL is the app URL.
    """
    if system.bypassrls:
        return None
    source = (
        "LIBRARY_SYSTEM_DATABASE_URL is unset or the same as LIBRARY_DATABASE_URL, and "
        "that URL connects as a role without BYPASSRLS"
        if one_url
        else "LIBRARY_SYSTEM_DATABASE_URL connects as a role without BYPASSRLS"
    )
    return (
        f"{source}. Row-level security would hide every household's rows from it, so "
        "the work that spans households, such as purging deleted documents, the "
        "periodic sweeps and the operator's CLI commands, would find nothing and silently "
        f"do nothing. Point LIBRARY_SYSTEM_DATABASE_URL at the library_system role ({_DOCS})."
    )


async def _role_of(url: str) -> DbRole:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        return await connected_role(engine)
    finally:
        await engine.dispose()


async def _read_roles(settings: Settings, *, system_role: bool) -> tuple[DbRole, DbRole | None]:
    app = await _role_of(settings.database_url)
    if not system_role:
        return app, None
    if settings.system_database_url == settings.database_url:
        return app, app
    return app, await _role_of(settings.system_database_url)


def _describe(error: Exception, settings: Settings) -> str:
    """``error`` in one line, with any URL or password in it masked."""
    first_line = (str(error).splitlines() or [""])[0][:200]
    for url in (settings.database_url, settings.system_database_url):
        first_line = first_line.replace(url, "<url>")
        try:
            password = make_url(url).password
        except ArgumentError:
            password = None
        if password:
            first_line = first_line.replace(str(password), "<password>")
    return f"{type(error).__name__}: {first_line}" if first_line else type(error).__name__


async def check_database_roles(settings: Settings, *, system_role: bool = True) -> DbRole | None:
    """Refuse to start unless row-level security binds the app and not the system role.

    The api's lifespan and the worker run this once, before serving or taking
    jobs (docs/deployment.md §1.1.3). Raises :class:`DatabaseRoleError` when
    ``database_url`` connects as a superuser or a ``BYPASSRLS`` role, when
    ``system_database_url`` connects as a role without ``BYPASSRLS``, or when
    the database cannot be asked within :data:`DB_ROLE_CHECK_TIMEOUT_S`.
    The api passes ``system_role=False``: it never uses the system role, so
    only the app role is checked and ``system_database_url`` is not read.

    Returns the app role, which ``/healthz`` reports as ``db_role``. With
    ``unsafe_skip_db_role_check`` on, each problem is logged as a warning
    instead, and the result is ``None`` when the database could not be asked.

    Each URL gets a connection of its own, closed before returning, so this
    can run in an event loop that ends before the process's real work starts.
    """
    try:
        app, system = await asyncio.wait_for(
            _read_roles(settings, system_role=system_role), timeout=DB_ROLE_CHECK_TIMEOUT_S
        )
    except Exception as error:
        cause = (
            f"it did not answer within {DB_ROLE_CHECK_TIMEOUT_S:g} s"
            if isinstance(error, TimeoutError)
            else _describe(error, settings)
        )
        problem = (
            "it could not ask the database which roles LIBRARY_DATABASE_URL and "
            f"LIBRARY_SYSTEM_DATABASE_URL connect as ({cause}), so it cannot confirm that "
            "row-level security applies. Check that the database is up and that both URLs "
            f"are right ({_DOCS})."
        )
        if settings.unsafe_skip_db_role_check:
            logger.warning(
                "LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK is set, so Library starts anyway, though %s "
                "Never set it in a deployment.",
                problem,
            )
            return None
        raise DatabaseRoleError(f"Library cannot start: {problem}") from None
    problems = role_problems(
        app, system, one_url=settings.system_database_url == settings.database_url
    )
    if problems and settings.unsafe_skip_db_role_check:
        for problem in problems:
            logger.warning(
                "LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK is set, so Library starts anyway, though %s "
                "Never set it in a deployment.",
                problem,
            )
    elif problems:
        raise DatabaseRoleError("Library cannot start: " + " ".join(problems))
    return app
