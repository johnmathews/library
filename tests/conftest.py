"""Shared test fixtures for the Library backend."""

import asyncio
import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate import PsycopgConnector
from procrastinate.testing import InMemoryConnector
from sqlalchemy import delete, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.types import ASGIApp, Receive, Scope, Send
from testcontainers.postgres import PostgresContainer

from library.app import create_app
from library.auth.deps import CSRF_COOKIE, CSRF_HEADER
from library.auth.passwords import hash_password
from library.config import get_settings
from library.db import (
    dispose_engine,
    forget_engines,
    forget_system_role_refusals,
    get_session,
    system_role_refusals,
)
from library.extraction import apply as extraction_apply_module
from library.facets.vocabulary import create_facet, create_value, set_document_label
from library.jobs import job_app, procrastinate_conninfo
from library.models import (
    TENANT_TABLES,
    AmountKind,
    Base,
    Document,
    DocumentSource,
    DocumentStatus,
    FxRate,
    HouseholdMembership,
    HouseholdRole,
    Sender,
    User,
)
from tests import sharding

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

#: The database image, pinned to the digest docker-compose.yml runs, so the
#: suite tests the Postgres and pgvector builds a deployment gets.
#: tests/test_db_roles.py checks the two stay equal.
POSTGRES_IMAGE: str = (
    "pgvector/pgvector:pg17@sha256:7d0a41464797aeb9862dfdc0bbf1526b82cfd324cdd8036df19e3545f4a9ccb8"
)

#: The runtime roles migration 0045 creates without a login, and the passwords
#: the suite gives them (docker/db-roles.sql does the same in compose).
APP_ROLE: str = "library_app"
SYSTEM_ROLE: str = "library_system"
_ROLE_PASSWORDS: dict[str, str] = {APP_ROLE: "library_app", SYSTEM_ROLE: "library_system"}


@pytest.fixture(scope="session", autouse=True)
def _cheap_password_hashing() -> Iterator[None]:
    """Argon2id at throwaway cost parameters for the whole test session.

    Production parameters (t=3, m=64 MiB, p=4) are deliberately ~30 ms per
    hash *and* per verify. Nearly every API test pays both — ``auth_user``
    inserts a user and ``api_client`` logs it in — so at ~500 client tests
    that is ~30 s of pure key-stretching. The algorithm and both code paths
    are unchanged; only the work factor drops, so a test can still prove that
    a wrong password fails and a right one succeeds.
    """
    from pwdlib import PasswordHash
    from pwdlib.hashers.argon2 import Argon2Hasher

    import library.auth.passwords as passwords

    original = passwords._password_hash
    passwords._password_hash = PasswordHash(
        (Argon2Hasher(time_cost=1, memory_cost=8, parallelism=1),)
    )
    try:
        yield
    finally:
        passwords._password_hash = original


@pytest.fixture(autouse=True)
def _llm_backend_is_the_api(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep the suite on the metered-API backend, whatever the default is.

    ``ask_llm_backend`` ships defaulting to "subscription" so the deployed app
    uses the Claude subscription. Tests must not: that path shells out to the
    bundled Claude CLI and would make real network calls against real
    credentials. Pin it here rather than in each test, so a new test that
    exercises ask cannot silently start billing someone's subscription.

    Tests covering the subscription path set the backend explicitly and stub the
    SDK (see tests/test_ask_backend.py).
    """
    monkeypatch.setenv("LIBRARY_ASK_LLM_BACKEND", "api")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _password_breach_check_off(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No test calls Have I Been Pwned: the check is off, and armed to fail.

    ``LIBRARY_PASSWORD_BREACH_CHECK`` defaults on in production. Off here,
    and in case a test turns it on without stubbing the HTTP client, the
    client factory is swapped for one whose every request fails the test.
    Tests of the check install their own ``httpx.MockTransport`` client
    (tests/test_password_policy.py).
    """
    import httpx

    from library.auth import password_policy

    def _no_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"a test reached the network: {request.url}")

    monkeypatch.setenv("LIBRARY_PASSWORD_BREACH_CHECK", "false")
    monkeypatch.setattr(
        password_policy,
        "_new_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(_no_network)),
    )
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _rate_limiter_reset() -> Iterator[None]:
    """Fresh login / OAuth rate-limit counters (and clock) for every test.

    The limiter is process-wide state, and every test logs in from the same
    TestClient address, so without this the suite would throttle itself.
    """
    from library.auth.ratelimit import limiter

    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture(autouse=True)
def _api_never_uses_the_system_role() -> Iterator[None]:
    """Fail any test in which the api asked for the system role (docs/adr/0002).

    The api refuses it (``library.app.RefuseSystemRole``), but a caller with a
    broad ``except`` can swallow the refusal and answer as if nothing
    happened, so the record is checked rather than the response. A test that
    provokes a refusal on purpose clears the record itself.
    """
    forget_system_role_refusals()
    yield
    refusals = system_role_refusals()
    forget_system_role_refusals()
    assert refusals == [], f"the api asked for the system role: {refusals}"


@pytest.fixture(autouse=True)
def _embedding_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep the suite hermetic: embeddings off unless a test opts in.

    The embedding stage reaches for a network sidecar; defaulting it off means
    pipeline tests never make real HTTP calls. Tests exercising embedding set
    ``LIBRARY_EMBEDDING_ENABLED=true`` and monkeypatch the embed call.
    """
    monkeypatch.setenv("LIBRARY_EMBEDDING_ENABLED", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _facet_labelling_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep the suite hermetic: the ingest facet-labelling hook is a no-op by default.

    ``apply_extraction``'s success path calls ``label_and_apply``, which reaches
    the Anthropic API. Several extraction tests build a ``Settings`` with a
    *fake* API key (``anthropic_api_key="test-key"``, see
    ``test_extraction_apply.py::settings``) so ``extract`` itself can be
    monkeypatched — but that same fake key is enough for ``label_and_apply`` to
    open a real connection to api.anthropic.com and get a 401 back. The broad
    ``except Exception`` in the hook swallows that, so tests still pass, but the
    suite is no longer hermetic and now depends on network access. Default the
    hook to a no-op here, the same way embeddings are defaulted off above; a
    test exercising the hook itself monkeypatches
    ``library.extraction.apply.label_and_apply`` back to a stub (see
    ``test_extraction_apply.py::test_apply_extraction_calls_the_facet_labeller``).
    """

    async def _noop_label_and_apply(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(extraction_apply_module, "label_and_apply", _noop_label_and_apply)
    yield


#: The command-line switch that runs the ``ledger_gate`` tests (docs/testing.md).
LEDGER_GATE_OPTION: str = "--ledger-gate"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        LEDGER_GATE_OPTION,
        action="store_true",
        default=False,
        help="Run the ledger_gate tests: tests/isolation's test_ledger_is_empty, red until "
        "the isolation ledger is empty (docs/testing.md).",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Deselect the ``ledger_gate`` tests unless ``--ledger-gate`` was given.

    Deselected, not skipped: the summary line counts them ("1 deselected"),
    and no skip reaches the JUnit report. ``test_ledger_is_empty`` is red by
    design until every household route is isolated; the ratchet tests that
    run every time already pin the ledger's exact size.
    """
    if not config.getoption(LEDGER_GATE_OPTION):
        gated = [item for item in items if item.get_closest_marker("ledger_gate")]
        if gated:
            config.hook.pytest_deselected(items=gated)
            items[:] = [item for item in items if not item.get_closest_marker("ledger_gate")]
    _keep_this_shard(config, items)


def _keep_this_shard(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Under ``LIBRARY_TEST_SHARD=k/n``, keep only shard k's test files.

    The split is ``tests/sharding.py``'s; after the ledger gate, so every shard
    splits the same list. With ``LIBRARY_TEST_SHARD_SUMMARY`` set, writes the
    shard's counts there for scripts/check_shards.py. Both variables leave the
    environment here, before any test runs, so a pytest a test starts runs
    whole (``sharding.take_from_env``).
    """
    shard, summary_path = sharding.take_from_env()
    if shard is None:
        return
    unit_by_item = {
        item.nodeid: sharding.unit_of(item.path.relative_to(config.rootpath).as_posix())
        for item in items
    }
    placed = sharding.assign(unit_by_item.values(), sharding.load_durations(), shard.count)
    total = len(items)
    others = [item for item in items if placed[unit_by_item[item.nodeid]] != shard.index]
    if others:
        config.hook.pytest_deselected(items=others)
        items[:] = [item for item in items if placed[unit_by_item[item.nodeid]] == shard.index]
    if summary_path:
        units = sorted({unit for unit, index in placed.items() if index == shard.index})
        Path(summary_path).write_text(
            json.dumps(
                {
                    "shard": shard.index,
                    "count": shard.count,
                    "collected": total,
                    "selected": len(items),
                    "units": units,
                },
                indent=2,
            )
        )


#: The household test-side code works in, unless a test names another: the one
#: every migrated row, every seeded kind and every ``create_user`` user is in.
TEST_HOUSEHOLD_ID: int = 1


@pytest.fixture(autouse=True)
def _test_side_code_in_household_1(request: pytest.FixtureRequest) -> Iterator[None]:
    """Test-side code works in household 1; the app under test in none.

    Test-side code (seed helpers, a test's own sessions, a production
    function a test calls directly) works in household 1 through the
    ``current_household`` context variable, as the suite's fixtures and seed
    data do. The app under test does not inherit it: ``build_test_app`` starts
    every request with no household, as a deployment does, so a request path
    that sets none writes rows the ``household_id`` default (migration 0082)
    refuses.

    A test of an entry point that must set its own household (the CLI, the
    consume folder, the email poll, a job) is marked
    ``@pytest.mark.no_test_household``: it then starts with no household at
    all, so this fixture cannot stand in for the household the entry point
    forgot.
    """
    from library import tenancy

    household = None if request.node.get_closest_marker("no_test_household") else TEST_HOUSEHOLD_ID
    token = tenancy.current_household.set(household)
    try:
        yield
    finally:
        tenancy.current_household.reset(token)


@dataclass(frozen=True)
class AuthUser:
    """Credentials of a user created directly in the test database."""

    id: int
    username: str
    password: str
    #: The household the user was made a member of.
    household_id: int = TEST_HOUSEHOLD_ID


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    """A fresh application instance (job queue swapped for an in-memory one).

    It has no database: the default URL's host, ``db``, does not resolve.
    ``LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK`` lets its lifespan start anyway,
    where the role check would otherwise refuse (docs/deployment.md §1.1.3).
    """
    monkeypatch.setenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", "true")
    get_settings.cache_clear()
    with job_app.replace_connector(InMemoryConnector()):
        yield create_app()
    get_settings.cache_clear()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    """An HTTP test client bound to the app fixture."""
    with TestClient(app) as test_client:
        yield test_client


def alembic_config(database_url: str) -> Config:
    """An Alembic Config pointed at this repo's migrations and the given database."""
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


async def _create_database(admin_url: str, name: str) -> None:
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
            await connection.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        await engine.dispose()


def create_database(admin_url: str, name: str) -> str:
    """Create (or recreate) a database in the test Postgres; return its asyncpg URL."""
    asyncio.run(_create_database(admin_url, name))
    return admin_url.rsplit("/", 1)[0] + f"/{name}"


@pytest.fixture(scope="session")
def postgres_container() -> Iterator[PostgresContainer]:
    """A real ephemeral Postgres 17 (with pgvector) for integration tests.

    Pinned to ``C.UTF-8`` so text ordering is byte-wise — matching both the
    existing production cluster (C collation) and Python's ``sorted``. The
    Debian-based pgvector image would otherwise default to a glibc linguistic
    collation and silently reorder taxonomy/sender listings. See docs/deployment.md.
    """
    container = PostgresContainer(POSTGRES_IMAGE, driver="asyncpg").with_env(
        "POSTGRES_INITDB_ARGS", "--locale=C.UTF-8"
    )
    with container:
        yield container


@pytest.fixture(scope="session")
def admin_database_url(postgres_container: PostgresContainer) -> str:
    """asyncpg URL for the container's default database (used to create others)."""
    return postgres_container.get_connection_url()


async def _enable_role_logins(owner_url: str) -> None:
    engine = create_async_engine(owner_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            for role, password in _ROLE_PASSWORDS.items():
                # Fixed identifiers, not input: ALTER ROLE takes no bind parameters.
                await connection.execute(text(f"ALTER ROLE {role} LOGIN PASSWORD '{password}'"))
    finally:
        await engine.dispose()


def role_url(owner_url: str, role: str) -> str:
    """``owner_url`` with the user and password swapped for one runtime role."""
    url = make_url(owner_url).set(username=role, password=_ROLE_PASSWORDS[role])
    return url.render_as_string(hide_password=False)


def migrate_to_head(owner_url: str) -> None:
    """Migrate as the owner, then let the runtime roles log in.

    The migration creates ``library_app`` and ``library_system`` without a
    login, as it must in production, where the operator sets the passwords.
    Roles belong to the whole cluster, so this covers every database in the
    container.
    """
    command.upgrade(alembic_config(owner_url), "head")
    asyncio.run(_enable_role_logins(owner_url))


@pytest.fixture(scope="session")
def migrated_database_url(admin_database_url: str) -> str:
    """A dedicated database migrated to head, shared by model-level tests."""
    url = create_database(admin_database_url, "library_models")
    migrate_to_head(url)
    return url


@pytest.fixture(scope="session")
def api_database_url(admin_database_url: str) -> str:
    """The owner's URL for the database the API-level integration tests share.

    The owner is the container's superuser, as ``library`` is in production.
    Seed helpers and the truncation between tests use it: the app role may
    not ``TRUNCATE``. The app under test connects with ``app_database_url``.
    """
    url = create_database(admin_database_url, "library_api")
    migrate_to_head(url)
    return url


@pytest.fixture(scope="session")
def app_database_url(api_database_url: str) -> str:
    """The API test database as ``library_app``: no superuser, no BYPASSRLS.

    What ``api_app`` and the clients connect with, as the api and worker do
    in a compose deployment.
    """
    return role_url(api_database_url, APP_ROLE)


@pytest.fixture(scope="session")
def system_database_url(api_database_url: str) -> str:
    """The API test database as ``library_system``, the BYPASSRLS role."""
    return role_url(api_database_url, SYSTEM_ROLE)


#: Tables the migrations seed as reference data. Truncating these would break
#: every test that resolves a kind slug or a recipient, and they are not test
#: state — they are part of a migrated schema.
#:
#: ``households`` holds household 1, which the migrations' seed rows are in.
#: It must never be truncated: with ``CASCADE`` that would empty
#: every table referencing it, the seeded kinds included.
_SEEDED_TABLES: frozenset[str] = frozenset(
    {"kinds", "recipients", "fx_rates", "alembic_version", "households"}
)

#: Procrastinate's own tables. Not in Base.metadata (they are created by
#: Procrastinate's migrations, not ours), so they must be named explicitly or a
#: test's deferred jobs leak into the next test's job assertions.
_PROCRASTINATE_TABLES: tuple[str, ...] = (
    "procrastinate_events",
    "procrastinate_jobs",
    "procrastinate_periodic_defers",
)


@pytest.fixture(scope="session")
def _api_truncate_connection(api_database_url: str) -> Iterator[Any]:
    """A sync psycopg connection used only to truncate between tests.

    Sync and separate on purpose. The app's sessions are created inside
    TestClient's own event loop (see ``api_app``), and asyncpg connections are
    loop-bound, so a truncation running on the test's loop cannot safely share
    the app's connection. A plain psycopg connection sidesteps the question
    entirely and costs one connection for the whole session.
    """
    import psycopg

    conninfo = procrastinate_conninfo(api_database_url)
    with psycopg.connect(conninfo, autocommit=True) as connection:
        yield connection


@pytest.fixture(autouse=True)
def _truncate_api_database(
    request: pytest.FixtureRequest,
) -> Iterator[None]:
    """Leave the shared API database empty after every test that touched it.

    ``api_database_url`` is **session-scoped** — one migrated database shared by
    the whole API suite — so without this every test inherits the rows of every
    test that ran before it. That produced real, recurring bugs rather than
    theoretical ones: list endpoints default to ``limit=25``, so assertions on
    totals or on ``.first()`` silently depended on execution order, and two
    files had already grown their own ``delete(Document)`` workarounds.

    **In teardown, not setup.** A setup-time truncate would delete the
    ``auth_user`` row that ``api_client`` created for the test that is about to
    run. Cleaning up after means each test starts from whatever the previous
    test's teardown left, which is nothing.

    **No ``RESTART IDENTITY``.** Sequences stay monotonic, so a stale id held by
    a test can never coincidentally match a live row from a later one — it fails
    loudly with a 404 instead of quietly addressing someone else's data.

    Only runs for tests that actually requested the database: the fixture is
    autouse, so it must be cheap and silent for the ~900 tests that do not.
    """
    yield
    if "api_database_url" not in request.fixturenames:
        return
    connection = request.getfixturevalue("_api_truncate_connection")
    targets = [
        table.name for table in Base.metadata.sorted_tables if table.name not in _SEEDED_TABLES
    ]
    targets.extend(_PROCRASTINATE_TABLES)
    # One statement: TRUNCATE takes an ACCESS EXCLUSIVE lock per table, and
    # naming them together avoids both deadlock risk and per-table round trips.
    # CASCADE covers FK edges to anything not listed (procrastinate's, mainly).
    with connection.cursor() as cursor:
        cursor.execute(f"TRUNCATE TABLE {', '.join(targets)} CASCADE")


class _NoInheritedHousehold:
    """ASGI wrapper: each request and the lifespan start with no household.

    TestClient and ``httpx.ASGITransport`` run the app in a copy of the
    calling test's context, so without this the test's household (see
    ``_test_side_code_in_household_1``) would reach every request and stand in
    for a route that sets none. A deployment's request starts with none.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        from library.tenancy import current_household

        token = current_household.set(None)
        try:
            await self.app(scope, receive, send)
        finally:
            current_household.reset(token)


def build_test_app(database_url: str) -> FastAPI:
    """``create_app()`` with the session dependency on a per-request NullPool
    engine against ``database_url`` (created lazily inside the app's event
    loop: TestClient runs the app in its own loop, and asyncpg connections
    are loop-bound). Reads settings at call time — see ``_api_app_instance``.

    Each request starts with no household, as in a deployment
    (``_NoInheritedHousehold``).
    """
    application = create_app()
    application.add_middleware(_NoInheritedHousehold)

    async def override_session() -> AsyncIterator[AsyncSession]:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                yield session
        finally:
            await engine.dispose()

    application.dependency_overrides[get_session] = override_session
    return application


@pytest.fixture(scope="session")
def _api_app_instance(app_database_url: str) -> FastAPI:
    """The single FastAPI instance shared by the whole API suite.

    ``create_app()`` costs ~110 ms — almost all of it FastAPI rebuilding the
    dependant graph and Pydantic TypeAdapters for ~250 routes — so the shared
    object saves ~27% of the suite's wall clock over building it per test.
    Sharing is sound because construction reads only two settings:
    ``frontend_dist`` (whether a built SPA is mounted; tests/test_spa.py builds
    its own apps for that) and ``public_base_url``, which turns MCP OAuth on.
    The latter is cleared here so the shared app is always the OAuth-off app,
    whatever the developer's shell exports; tests that need OAuth on build
    their own app with
    ``build_test_app`` (tests/test_mcp_oauth.py). Every other ``get_settings()``
    call happens inside a request or the lifespan, and per-test state there
    (env vars, the settings cache) is reset by the ``api_app`` wrapper below.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("LIBRARY_PUBLIC_BASE_URL", raising=False)
        get_settings.cache_clear()
        application = build_test_app(app_database_url)
    get_settings.cache_clear()
    return application


@pytest.fixture
def api_app(
    _api_app_instance: FastAPI,
    app_database_url: str,
    system_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[FastAPI]:
    """An app wired to the test database, with data_dir pointed at tmp_path.

    The app connects as ``library_app``, the role a deployment's api runs as.
    The session dependency is overridden with a NullPool engine created
    lazily inside the app's event loop (TestClient runs the app in its own
    loop, and asyncpg connections are loop-bound).
    """
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    # TestClient speaks plain http://testserver; Secure cookies would never
    # be sent back, so tests run with the dev override.
    monkeypatch.setenv("LIBRARY_COOKIE_SECURE", "false")
    get_settings.cache_clear()
    # Forget any process-wide engine an earlier test built from other settings:
    # a task queued outside a configured runtime (a backlog count, W28) builds
    # an engine against the default URL, and the app would reuse it.
    forget_engines()
    yield _api_app_instance
    get_settings.cache_clear()


@pytest.fixture
async def runtime_engines(
    app_database_url: str,
    system_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[None]:
    """Point the process-wide engines at the test database, as the runtime has them.

    Code that opens its own sessions through ``library.db`` and
    ``library.tenancy`` (a task, the AI spend ledger) then connects as
    ``library_app``, and its system sessions as ``library_system``, as in a
    compose deployment. The engines are disposed on both sides: asyncpg
    connections belong to the test's own loop. Leaves ``data_dir`` alone.
    """
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    get_settings.cache_clear()
    await dispose_engine()
    yield
    await dispose_engine()
    get_settings.cache_clear()


@pytest.fixture
async def worker_database(
    runtime_engines: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[None]:
    """The process-wide engines on the test database (``runtime_engines``), as the worker has them.

    Tasks open their sessions through ``library.db`` and ``library.tenancy``,
    not through an injected factory. ``data_dir`` is ``tmp_path``.
    """
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def seed_new_household(database_url: str, household_id: int) -> None:
    """Give ``household_id`` what a new household starts with, as the owner.

    ``households.seed.seed_household``: the default kinds and the facet
    vocabulary. On the owner's connection, which row-level security does not
    bind, and with no household set, so the seed must name the household
    itself.
    """
    from library.households.seed import seed_household

    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session, session.begin():
            await seed_household(session, household_id)
    finally:
        await engine.dispose()


@pytest.fixture
def second_household(api_database_url: str, _api_truncate_connection: Any) -> Iterator[int]:
    """A second household, inserted and seeded as the owner, removed again after the test.

    Seeded as a new household is (``seed_new_household``): the same default
    kinds and facet vocabulary household 1 has, so the two share every kind
    slug and facet key.

    ``households`` is never truncated between tests (household 1 must
    survive), so this fixture deletes the household's own rows, children
    first, and then the household. Only its rows: a ``TRUNCATE`` of the
    household tables would also empty household 1's seeded kinds for every
    later test.
    """
    with _api_truncate_connection.cursor() as cursor:
        cursor.execute("INSERT INTO households (name) VALUES ('Second') RETURNING id")
        row = cursor.fetchone()
    assert row is not None
    household_id = int(row[0])
    assert household_id != 1
    asyncio.run(seed_new_household(api_database_url, household_id))
    yield household_id
    tenant = [
        table.name for table in reversed(Base.metadata.sorted_tables) if table.name in TENANT_TABLES
    ]
    with _api_truncate_connection.cursor() as cursor:
        for table in tenant:
            cursor.execute(f"DELETE FROM {table} WHERE household_id = %s", (household_id,))
        cursor.execute("DELETE FROM households WHERE id = %s", (household_id,))


def delete_households(connection: Any, household_ids: Sequence[int]) -> None:
    """Delete these households and every row of theirs, children first, as the owner."""
    if not household_ids:
        return
    ids = list(household_ids)
    tenant = [
        table.name for table in reversed(Base.metadata.sorted_tables) if table.name in TENANT_TABLES
    ]
    with connection.cursor() as cursor:
        for table in tenant:
            cursor.execute(f"DELETE FROM {table} WHERE household_id = ANY(%s)", (ids,))
        cursor.execute("DELETE FROM households WHERE id = ANY(%s)", (ids,))


@pytest.fixture
def created_households(api_database_url: str, _api_truncate_connection: Any) -> Iterator[None]:
    """Households the test creates through the app or the CLI are gone after it.

    ``households`` is never truncated (household 1 must survive), and a new
    household's seeded kinds and recipients sit in tables that are not either.
    So every household newer than the newest one at the start is deleted with
    its rows, as ``second_household`` deletes its own.
    """
    with _api_truncate_connection.cursor() as cursor:
        cursor.execute("SELECT coalesce(max(id), 1) FROM households")
        row = cursor.fetchone()
    baseline = int(row[0]) if row else 1
    yield
    with _api_truncate_connection.cursor() as cursor:
        cursor.execute("SELECT id FROM households WHERE id > %s AND id <> 1", (baseline,))
        created = [int(found[0]) for found in cursor.fetchall()]
    delete_households(_api_truncate_connection, created)


@pytest.fixture
def cleanup_households(_api_truncate_connection: Any) -> Iterator[list[int]]:
    """Households the test appends here are deleted with their rows after it, if any remain.

    For a test that makes households as the owner, or erases some (an erased
    one is simply gone). Household 1 is never deleted.
    """
    created: list[int] = []
    yield created
    delete_households(_api_truncate_connection, [h for h in created if h != 1])


#: Opens a browser client signed in as the user (``None``: signed out).
OpenClient = Callable[["AuthUser | None"], TestClient]


@pytest.fixture
def client_for(api_app: FastAPI, app_database_url: str) -> Iterator[OpenClient]:
    """Opens a browser client signed in as the user (``None``: signed out); closed after.

    Deferred jobs land in the test database's ``procrastinate_jobs``.
    """
    opened: list[TestClient] = []
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))

    def open_client(user: "AuthUser | None") -> TestClient:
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


@pytest.fixture
async def job_connector() -> AsyncIterator[InMemoryConnector]:
    """An open in-memory Procrastinate connector.

    Needed by tests that drive pipeline code directly (``advance_pipeline``
    defers the thumbnail job after OCR); deferred jobs can be inspected via
    ``connector.jobs``.
    """
    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        async with job_app.open_async():
            yield connector


async def _insert_user(
    database_url: str,
    username: str,
    password: str,
    *,
    is_active: bool = True,
    is_admin: bool = False,
    household_id: int = TEST_HOUSEHOLD_ID,
    role: HouseholdRole | None = None,
) -> int:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            user = User(
                username=username,
                password_hash=hash_password(password),
                is_active=is_active,
                is_admin=is_admin,
            )
            session.add(user)
            await session.flush()
            # Every user belongs to one household, household 1 unless the
            # caller names another, as migration 0046 and `library user add`
            # arrange outside the suite.
            if role is None:
                role = HouseholdRole.OWNER if is_admin else HouseholdRole.MEMBER
            session.add(HouseholdMembership(household_id=household_id, user_id=user.id, role=role))
            await session.commit()
            return user.id
    finally:
        await engine.dispose()


def create_user(
    database_url: str,
    username: str | None = None,
    password: str = "correct horse battery staple",
    *,
    is_active: bool = True,
    is_admin: bool = False,
    household_id: int = TEST_HOUSEHOLD_ID,
    role: HouseholdRole | None = None,
) -> AuthUser:
    """Insert a user (random unique username by default) from sync test code.

    The user is a member of ``household_id``: an owner when ``is_admin``,
    else a member, unless ``role`` says otherwise.
    """
    name = username or f"user-{uuid.uuid4().hex[:12]}"
    user_id = asyncio.run(
        _insert_user(
            database_url,
            name,
            password,
            is_active=is_active,
            is_admin=is_admin,
            household_id=household_id,
            role=role,
        )
    )
    return AuthUser(id=user_id, username=name, password=password, household_id=household_id)


@pytest.fixture
def auth_user(api_database_url: str) -> AuthUser:
    """A fresh active user in the API test database."""
    return create_user(api_database_url)


@pytest.fixture
def admin_user(api_database_url: str) -> AuthUser:
    """A fresh active admin user in the API test database."""
    return create_user(api_database_url, is_admin=True)


def login(client: TestClient, user: AuthUser) -> None:
    """Log the client in as the given user and arm it for CSRF checks.

    Sets the ``X-CSRF-Token`` default header from the ``library_csrftoken``
    cookie so state-changing requests pass the double-submit check without
    per-test ceremony.
    """
    response = client.post(
        "/api/auth/login", json={"username": user.username, "password": user.password}
    )
    assert response.status_code == 200, response.text
    client.headers[CSRF_HEADER] = client.cookies[CSRF_COOKIE]


@pytest.fixture
def api_client(
    api_app: FastAPI, app_database_url: str, auth_user: AuthUser
) -> Iterator[TestClient]:
    """Authenticated HTTP client against api_app with a real Procrastinate connector.

    Logged in as ``auth_user`` via the session cookie, with the CSRF header
    pre-set. Deferred jobs land in the test database's procrastinate_jobs
    table, so tests can assert on real queue rows.
    """
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))
    with job_app.replace_connector(connector), TestClient(api_app) as test_client:
        login(test_client, auth_user)
        yield test_client


@pytest.fixture
def admin_client(
    api_app: FastAPI, app_database_url: str, admin_user: AuthUser
) -> Iterator[TestClient]:
    """Authenticated HTTP client logged in as an admin user."""
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))
    with job_app.replace_connector(connector), TestClient(api_app) as test_client:
        login(test_client, admin_user)
        yield test_client


@pytest.fixture
def anon_client(api_app: FastAPI, app_database_url: str) -> Iterator[TestClient]:
    """Unauthenticated HTTP client against api_app (same wiring as api_client)."""
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))
    with job_app.replace_connector(connector), TestClient(api_app) as test_client:
        yield test_client


async def _fetch_all(database_url: str, query: str, **params: object) -> list[tuple[object, ...]]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(query), params)
            return [tuple(row) for row in result.all()]
    finally:
        await engine.dispose()


def fetch_all(database_url: str, query: str, **params: object) -> list[tuple[object, ...]]:
    """Run a query against the given database from sync test code."""
    return asyncio.run(_fetch_all(database_url, query, **params))


@pytest.fixture
def seeded_document_id(api_database_url: str) -> int:
    """One indexed document, for tests that only need a valid documents.id."""
    import asyncio
    import hashlib
    import uuid as _uuid

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.pool import NullPool

    from library.models import Document, DocumentSource, DocumentStatus

    async def _seed() -> int:
        engine = create_async_engine(api_database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                marker = f"facet-fixture:{_uuid.uuid4()}"
                doc = Document(
                    sha256=hashlib.sha256(marker.encode()).hexdigest(),
                    mime_type="application/pdf",
                    source=DocumentSource.UPLOAD,
                    status=DocumentStatus.INDEXED,
                    title=marker,
                )
                session.add(doc)
                await session.flush()
                await session.commit()
                return doc.id
        finally:
            await engine.dispose()

    return asyncio.run(_seed())


@pytest.fixture
def payment_pair(api_database_url: str) -> tuple[int, int]:
    """Two documents the R1 rule merges into one payment: same sender, date,
    amount and currency, with complementary amount kinds."""
    import asyncio
    import hashlib
    import uuid as _uuid
    from datetime import date
    from decimal import Decimal

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.pool import NullPool

    from library.models import (
        AmountKind,
        Document,
        DocumentSource,
        DocumentStatus,
        Sender,
    )

    async def _seed() -> tuple[int, int]:
        engine = create_async_engine(api_database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                sender = Sender(name=f"PayVendor-{_uuid.uuid4().hex[:8]}")
                session.add(sender)
                await session.flush()
                ids: list[int] = []
                for kind in (AmountKind.PAYMENT_DUE, AmountKind.PAYMENT_MADE):
                    marker = f"paypair:{_uuid.uuid4()}"
                    doc = Document(
                        sha256=hashlib.sha256(marker.encode()).hexdigest(),
                        mime_type="application/pdf",
                        source=DocumentSource.UPLOAD,
                        status=DocumentStatus.INDEXED,
                        title=marker,
                        sender_id=sender.id,
                        document_date=date(2026, 8, 4),
                        amount_total=Decimal("48.00"),
                        currency="EUR",
                        amount_kind=kind,
                    )
                    session.add(doc)
                    await session.flush()
                    ids.append(doc.id)
                await session.commit()
                return ids[0], ids[1]
        finally:
            await engine.dispose()

    return asyncio.run(_seed())


# --- The charts-engine fixture vocabulary -----------------------------------
#
# `session`, `facets` and `document` are the shared building blocks for the
# spend-lines / spend-facts / chart-query work. They live here rather than in
# one test file because seven later tasks build on exactly this shape.

#: The date every fixture document carries unless the caller names another.
#: A real date rather than NULL on purpose: the R1 payment rule (same sender,
#: same currency, same amount, *same day*) can only ever merge two documents
#: that share a date, so a NULL default would make merge behaviour untestable
#: from these fixtures.
FIXTURE_DOCUMENT_DATE: date = date(2026, 3, 15)

#: The vocabulary the `facets` fixture creates. Deliberately contains two
#: facets carrying values that could be confused for each other's — `scope`
#: has no `services`, `category` does — so a test can prove a line label
#: cannot claim one facet while pointing at another facet's value.
FIXTURE_VOCABULARY: dict[str, tuple[str, ...]] = {
    "category": ("software", "services", "supplies", "accountancy"),
    "scope": ("business", "personal"),
    "cost_type": ("subscription", "usage"),
}


@pytest.fixture
async def session(api_database_url: str) -> AsyncIterator[AsyncSession]:
    """An ``AsyncSession`` on the shared API database.

    Requesting ``api_database_url`` is what arms the autouse truncation, so a
    test using this fixture leaves nothing behind. ``expire_on_commit=False``
    matches the app's own session factory, so an ORM object read after a commit
    does not go looking for a fresh connection.

    **Do not copy a local ``session`` fixture from another test file.** Six-plus
    files define their own over ``migrated_database_url``, which is *not*
    truncated between tests; copying one shadows this fixture and silently
    leaves rows behind for every later test in the run.
    """
    engine = create_async_engine(api_database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as db_session:
            yield db_session
    finally:
        await engine.dispose()


@pytest.fixture
async def facets(session: AsyncSession) -> dict[str, tuple[str, ...]]:
    """Create ``FIXTURE_VOCABULARY`` and return it.

    Committed rather than flushed: other sessions (an API client, a second
    engine) must be able to see the vocabulary a test's documents are labelled
    against.
    """
    for ordinal, (facet_key, value_keys) in enumerate(FIXTURE_VOCABULARY.items()):
        await create_facet(session, facet_key, facet_key.replace("_", " ").title(), ordinal)
        for value_key in value_keys:
            await create_value(session, facet_key, value_key, value_key.title())
    await session.commit()
    return FIXTURE_VOCABULARY


class DocumentFactory(Protocol):
    """Signature of the `document` fixture. See its docstring for the defaults."""

    async def __call__(
        self,
        *,
        amount_total: Decimal | str | None = None,
        amount_kind: AmountKind | None = None,
        document_date: date | None = FIXTURE_DOCUMENT_DATE,
        currency: str | None = "EUR",
        labels: Mapping[str, str] | None = None,
        deleted: bool = False,
        title: str | None = None,
        sender: str | None = None,
        reference: str | None = None,
    ) -> Document: ...


@pytest.fixture
async def document(session: AsyncSession, facets: dict[str, tuple[str, ...]]) -> DocumentFactory:
    """Make a document, committed, with everything the chart work needs on it.

    Depends on `facets` so `labels=` always resolves; the vocabulary is cheap
    and truncated with everything else, and making the dependency implicit
    removes an ordering trap from every later task.

    `sender` defaults to **None**, so two fixture documents never merge into one
    payment by accident — the payment rules all require a non-NULL, matching
    `sender_id`. A test that wants a merge names the sender on both documents;
    senders are created on demand and shared by name within a test.
    """

    async def _sender_id(name: str) -> int:
        existing = await session.scalar(select(Sender.id).where(Sender.name == name))
        if existing is not None:
            return int(existing)
        row = Sender(name=name)
        session.add(row)
        await session.flush()
        return row.id

    async def _make(
        *,
        amount_total: Decimal | str | None = None,
        amount_kind: AmountKind | None = None,
        document_date: date | None = FIXTURE_DOCUMENT_DATE,
        currency: str | None = "EUR",
        labels: Mapping[str, str] | None = None,
        deleted: bool = False,
        title: str | None = None,
        sender: str | None = None,
        reference: str | None = None,
    ) -> Document:
        marker = uuid.uuid4().hex
        row = Document(
            sha256=hashlib.sha256(marker.encode()).hexdigest(),
            mime_type="application/pdf",
            source=DocumentSource.UPLOAD,
            status=DocumentStatus.INDEXED,
            title=title if title is not None else f"fixture-{marker[:8]}",
            document_date=document_date,
            amount_total=Decimal(amount_total) if amount_total is not None else None,
            amount_kind=amount_kind,
            # R2 (same sender + same reference, any date gap) is the strongest
            # merge rule and the one 0034's sign guard exists for, so a
            # canonicality test needs to be able to set this.
            reference=reference,
            currency=currency,
            sender_id=await _sender_id(sender) if sender is not None else None,
            deleted_at=datetime.now(UTC) if deleted else None,
        )
        session.add(row)
        await session.flush()
        for facet_key, value_key in (labels or {}).items():
            await set_document_label(session, row.id, facet_key, value_key)
        await session.commit()
        return row

    return _make


class FxRateFactory(Protocol):
    """Signature of the `fx_rates` fixture. See its docstring for the direction."""

    async def __call__(self, rows: Sequence[tuple[str | date, str, str | Decimal]]) -> None: ...


@pytest.fixture
async def fx_rates(session: AsyncSession) -> AsyncIterator[FxRateFactory]:
    """Write reference FX rows for a test, and take exactly those out again.

    ``fx_rates`` is in ``_SEEDED_TABLES``: migration 0015 fills it with a yearly
    snapshot and the autouse truncation deliberately leaves the table alone. So
    a test adding rows must remove its own, or it silently changes every later
    test's conversions. Only the ids inserted here are deleted; the seeded
    snapshot is never touched, and a collision with a seeded ``(currency,
    as_of)`` raises on insert rather than overwriting it.

    **Direction.** ``rate_to_base`` is the value of ONE UNIT of ``currency`` in
    USD (``library.fx``: base = USD, USD itself is 1.0 in code and not stored).
    So ``("2026-04-01", "GBP", "1.20")`` means GBP 1 buys USD 1.20, and GBP 100
    converts to USD 120. ``test_the_fixture_writes_usd_per_unit_not_the_inverse``
    pins that so a flipped fixture cannot quietly make a conversion test pass.
    """
    inserted: list[int] = []

    async def _add(rows: Sequence[tuple[str | date, str, str | Decimal]]) -> None:
        for as_of, currency, rate in rows:
            row = FxRate(
                currency=currency,
                as_of=date.fromisoformat(as_of) if isinstance(as_of, str) else as_of,
                rate_to_base=Decimal(rate),
            )
            session.add(row)
            await session.flush()
            inserted.append(row.id)
        await session.commit()

    yield _add
    if inserted:
        # Unconditional: a test body that left the session in a failed
        # transaction would make the DELETE raise `PendingRollbackError`, and
        # because `fx_rates` is never truncated the inserted rates would then
        # survive into every later test in the run.
        await session.rollback()
        await session.execute(delete(FxRate).where(FxRate.id.in_(inserted)))
        await session.commit()


#: Invented vendors for the `seeded` corpus. Distinct senders are what make
#: `split="sender"` a non-trivial axis; none of these names is real.
SEEDED_SENDERS: tuple[str, str, str] = (
    "Cygnus Test Software",
    "Draco Test Services",
    "Eridanus Test Supplies",
)


@pytest.fixture
async def seeded(document: DocumentFactory) -> Sequence[Document]:
    """A small corpus that varies across `category`, `scope` AND `sender`.

    Shaped for the split-invariance property (spec §9.2), which is asserted by
    comparing series to each other rather than against a literal — so the
    fixture has to be able to *break* that comparison if the split were applied
    as a filter. It therefore contains, deliberately:

    * a document unlabelled for every facet and with no sender, which a
      filtering split would drop from all three axes;
    * a document labelled for `category` but not `scope`, which a filtering
      split would drop from one axis only — so the three axes disagree rather
      than all being wrong together;
    * a refund, which must lower a bucket rather than vanish;
    * a non-contributing kind (a coverage ceiling), large enough that its
      accidental inclusion is unmissable;
    * two months, so the time axis has more than one bucket.

    Everything is EUR, so a chart drawn in EUR converts one-to-one and the
    invariance under test is not entangled with FX.
    """
    software, services, supplies = SEEDED_SENDERS
    return [
        await document(
            amount_total=Decimal("120.00"),
            amount_kind=AmountKind.PAYMENT_MADE,
            document_date=date(2026, 3, 4),
            labels={"category": "software", "scope": "business"},
            sender=software,
        ),
        await document(
            amount_total=Decimal("60.00"),
            amount_kind=AmountKind.PAYMENT_MADE,
            document_date=date(2026, 3, 20),
            labels={"category": "supplies", "scope": "personal"},
            sender=supplies,
        ),
        await document(
            amount_total=Decimal("80.00"),
            amount_kind=AmountKind.PAYMENT_MADE,
            document_date=date(2026, 4, 2),
            labels={"category": "services", "scope": "personal"},
            sender=services,
        ),
        await document(
            amount_total=Decimal("45.50"),
            amount_kind=AmountKind.PAYMENT_DUE,
            document_date=date(2026, 4, 10),
            # Labelled for `category` only: unlabelled for `scope`.
            labels={"category": "software"},
            sender=software,
        ),
        await document(
            amount_total=Decimal("15.00"),
            amount_kind=AmountKind.REFUND,
            document_date=date(2026, 4, 20),
            labels={"category": "services", "scope": "personal"},
            sender=services,
        ),
        # Unlabelled entirely, and no sender: NULL on all three axes.
        await document(
            amount_total=Decimal("30.00"),
            amount_kind=AmountKind.PAYMENT_MADE,
            document_date=date(2026, 4, 18),
        ),
        # Never summed, whatever the split.
        await document(
            amount_total=Decimal("9000.00"),
            amount_kind=AmountKind.COVERAGE_LIMIT,
            document_date=date(2026, 4, 22),
            labels={"category": "accountancy", "scope": "business"},
            sender=services,
        ),
    ]


class _StubMessages:
    """The ``client.messages`` namespace, recording which method was called."""

    def __init__(self, stub: "StubAnthropic") -> None:
        self._stub = stub

    async def parse(self, **kwargs: Any) -> Any:
        self._stub.record("parse", kwargs)
        from types import SimpleNamespace

        return SimpleNamespace(
            parsed_output=self._stub.parsed_output(),
            usage=SimpleNamespace(input_tokens=101, output_tokens=17),
        )

    async def create(self, **kwargs: Any) -> Any:
        """Deliberately usable.

        A stub whose ``create`` raised would make
        ``test_the_backend_uses_messages_parse_not_messages_create`` pass for the
        wrong reason: the mutant would die on the exception rather than on the
        assertion. This returns a well-formed message so a
        ``create`` + ``json.loads`` implementation passes every *behavioural*
        test — which is exactly what happened in GH #108 and #116 — and only the
        call-shape assertion catches it.
        """
        self._stub.record("create", kwargs)
        from types import SimpleNamespace

        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self._stub.payload_json())],
            usage=SimpleNamespace(input_tokens=101, output_tokens=17),
        )


class StubAnthropic:
    """Stands in for the Anthropic client ``library.charts.draft`` gets through metering.

    Is both the *class* (called with ``api_key=``), the async context manager it
    yields, and the client — so the production path under test is the real one,
    including its API-key branch. ``used`` is the point of the whole fixture: it
    records which ``messages`` method the implementation invoked.
    """

    def __init__(self) -> None:
        self.used: str | None = None
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.messages = _StubMessages(self)
        self._payload: dict[str, Any] | None = None

    # -- test-facing ---------------------------------------------------------
    def returns(self, *, rule: Mapping[str, Any], proposed_split: str | None = None) -> None:
        """Set the rule the stubbed model will draft."""
        self._payload = {**dict(rule), "split": proposed_split}

    # -- client-facing -------------------------------------------------------
    def __call__(self, **kwargs: Any) -> "StubAnthropic":
        return self

    async def __aenter__(self) -> "StubAnthropic":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def record(self, method: str, kwargs: dict[str, Any]) -> None:
        self.used = method
        self.calls.append((method, kwargs))

    def _require_payload(self) -> dict[str, Any]:
        if self._payload is None:
            raise RuntimeError("stub_anthropic.returns(...) was never called")
        return self._payload

    def payload_json(self) -> str:
        import json as _json

        return _json.dumps(self._require_payload())

    def parsed_output(self) -> Any:
        from library.charts.draft import DraftedRule

        return DraftedRule.model_validate(self._require_payload())


@pytest.fixture
def stub_anthropic(monkeypatch: pytest.MonkeyPatch) -> StubAnthropic:
    """A stubbed Anthropic client for ``library.charts.draft``.

    Patched over ``metering.new_anthropic_client``, the one place a client is
    built (not passed in as an argument), so the test drives ``draft_rule``'s
    real two-argument signature and the real metering around the call,
    and over ``get_settings`` so the key branch is satisfied without an env var.
    """
    from library.charts import draft as draft_module
    from library.config import Settings
    from library.llm import metering

    stub = StubAnthropic()
    monkeypatch.setattr(metering, "new_anthropic_client", stub)
    monkeypatch.setattr(
        draft_module, "get_settings", lambda: Settings(anthropic_api_key="stub-key")
    )
    return stub
