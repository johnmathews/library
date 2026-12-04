"""Row-level security is the floor under every household table (docs/architecture.md §1.5.3).

Each test reads what Postgres does for the roles the app connects as:
``library_app`` (filtered), ``library_system`` (``BYPASSRLS``) and the owner
(a superuser, which seeds). Rows are seeded as the owner in household 1 and in
``second_household``, and each case looks at them through one role, with or
without a household set.

The boot check (``db.check_database_roles``) is tested here too, because a
policy that binds nothing proves nothing: it must refuse a superuser or
``BYPASSRLS`` app role, and a system role without ``BYPASSRLS``.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library import db, worker
from library.app import create_app
from library.config import Settings, get_settings
from library.jobs import job_app
from library.models import TENANT_TABLES, LlmSpend

pytestmark = pytest.mark.integration

#: The views that read household tables.
MONEY_VIEWS: frozenset[str] = frozenset({"payment_edges", "payments", "spend_facts"})

#: What every policy must say, as ``pg_get_expr`` prints it.
POLICY_EXPRESSION: str = "(household_id = app_household_id())"

RLS_REFUSAL: str = "new row violates row-level security policy"


async def _with_connection[T](url: str, work: Callable[[AsyncConnection], Awaitable[T]]) -> T:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await work(connection)
    finally:
        await engine.dispose()


def _rows(
    url: str, sql: str, *, household: int | None = None, **params: object
) -> list[tuple[Any, ...]]:
    """``sql``'s rows read through ``url``, in one transaction working in ``household``."""

    async def work(connection: AsyncConnection) -> list[tuple[Any, ...]]:
        async with connection.begin():
            if household is not None:
                await connection.execute(
                    text("SELECT set_config('app.household_id', CAST(:h AS text), true)"),
                    {"h": str(household)},
                )
            return [tuple(row) for row in (await connection.execute(text(sql), params)).all()]

    return asyncio.run(_with_connection(url, work))


def _execute(
    url: str, statements: Sequence[tuple[str, dict[str, object]]], *, household: int | None
) -> None:
    """Run ``statements`` as one committed transaction through ``url``, working in ``household``."""

    async def work(connection: AsyncConnection) -> None:
        async with connection.begin():
            if household is not None:
                await connection.execute(
                    text("SELECT set_config('app.household_id', CAST(:h AS text), true)"),
                    {"h": str(household)},
                )
            for sql, params in statements:
                await connection.execute(text(sql), params)

    asyncio.run(_with_connection(url, work))


@dataclass(frozen=True)
class HouseholdRows:
    """One household's seeded sender and money document."""

    household_id: int
    sender_id: int
    document_id: int


def _seed_household(owner_url: str, household_id: int) -> HouseholdRows:
    """A sender and a paid document in ``household_id``, inserted as the owner."""
    marker = uuid.uuid4().hex

    async def work(connection: AsyncConnection) -> HouseholdRows:
        async with connection.begin():
            sender_id = (
                await connection.execute(
                    text(
                        "INSERT INTO senders (household_id, name) VALUES (:h, :name) RETURNING id"
                    ),
                    {"h": household_id, "name": f"rls sender {marker}"},
                )
            ).scalar_one()
            document_id = (
                await connection.execute(
                    text(
                        "INSERT INTO documents (household_id, sha256, mime_type, source, status, "
                        "title, sender_id, document_date, amount_total, currency, amount_kind) "
                        "VALUES (:h, :sha, 'application/pdf', 'upload', 'indexed', :title, "
                        ":sender, DATE '2026-03-15', 12.50, 'EUR', 'payment_made') RETURNING id"
                    ),
                    {
                        "h": household_id,
                        "sha": marker + marker,
                        "title": f"rls document {marker}",
                        "sender": sender_id,
                    },
                )
            ).scalar_one()
        return HouseholdRows(household_id, int(sender_id), int(document_id))

    return asyncio.run(_with_connection(owner_url, work))


@pytest.fixture
def two_households(
    api_database_url: str, second_household: int
) -> tuple[HouseholdRows, HouseholdRows]:
    """Household 1's rows and the second household's, the same shape in each."""
    return _seed_household(api_database_url, 1), _seed_household(api_database_url, second_household)


# ------------------------------------------------------------------ the catalog


#: The tables under the household policy: every tenant table, and the AI spend
#: ledger, which has the policy but no foreign key to ``households`` and so is
#: not a tenant table (migration 0057).
POLICY_TABLES: frozenset[str] = TENANT_TABLES | {LlmSpend.__tablename__}


def test_every_tenant_table_is_forced_with_the_household_policy(api_database_url: str) -> None:
    rows = _rows(
        api_database_url,
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, p.polname, "
        "CAST(p.polcmd AS text), p.polpermissive, pg_get_expr(p.polqual, p.polrelid), "
        "pg_get_expr(p.polwithcheck, p.polrelid) "
        "FROM pg_class c LEFT JOIN pg_policy p ON p.polrelid = c.oid "
        "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') "
        "AND (c.relrowsecurity OR c.relforcerowsecurity OR p.oid IS NOT NULL "
        "OR c.relname = ANY(CAST(:tables AS name[])))",
        tables=sorted(POLICY_TABLES),
    )
    by_table: dict[str, list[tuple[Any, ...]]] = {}
    for row in rows:
        by_table.setdefault(str(row[0]), []).append(row[1:])
    # Exactly the tenant tables and the AI spend ledger, both ways: none missed
    # and none extra.
    assert set(by_table) == POLICY_TABLES
    expected = [
        (True, True, "household_isolation", "*", True, POLICY_EXPRESSION, POLICY_EXPRESSION)
    ]
    wrong = {table: found for table, found in by_table.items() if found != expected}
    assert wrong == {}


def test_every_view_reads_as_the_caller(api_database_url: str) -> None:
    """A view without ``security_invoker`` reads as its superuser owner: unfiltered."""
    views = dict(
        _rows(
            api_database_url,
            "SELECT relname, coalesce('security_invoker=true' = ANY(reloptions), false) "
            "FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind IN ('v', 'm')",
        )
    )
    assert set(views) == MONEY_VIEWS
    assert all(views.values()), views


def test_procrastinate_tables_have_no_row_level_security(api_database_url: str) -> None:
    rows = _rows(
        api_database_url,
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' "
        "AND relname LIKE 'procrastinate%'",
    )
    assert {str(row[0]) for row in rows} >= {"procrastinate_jobs", "procrastinate_events"}
    assert [row for row in rows if row[1] or row[2]] == []


def test_the_app_role_queues_jobs_with_no_household(app_database_url: str) -> None:
    """The worker reads and writes Procrastinate's tables before it knows any household."""
    _execute(
        app_database_url,
        [
            (
                "INSERT INTO procrastinate_jobs (queue_name, task_name, args) "
                "VALUES ('rls-test', 'rls_test_task', '{}')",
                {},
            )
        ],
        household=None,
    )
    assert _rows(
        app_database_url, "SELECT count(*) FROM procrastinate_jobs WHERE queue_name = 'rls-test'"
    ) == [(1,)]


# ------------------------------------------------------------- what roles see


def test_with_no_household_the_app_role_sees_nothing(
    app_database_url: str, two_households: tuple[HouseholdRows, HouseholdRows]
) -> None:
    ids = [rows.document_id for rows in two_households]
    assert _rows(app_database_url, "SELECT app_household_id()") == [(None,)]
    assert _rows(app_database_url, "SELECT id FROM documents WHERE id = ANY(:ids)", ids=ids) == []
    assert _rows(app_database_url, "SELECT count(*) FROM senders") == [(0,)]
    assert _rows(app_database_url, "SELECT count(*) FROM spend_facts") == [(0,)]


def test_with_no_household_the_app_role_cannot_insert(app_database_url: str) -> None:
    with pytest.raises(DBAPIError) as caught:
        _execute(
            app_database_url,
            [("INSERT INTO senders (household_id, name) VALUES (1, 'no household')", {})],
            household=None,
        )
    assert RLS_REFUSAL in str(caught.value.orig)


def test_in_household_2_the_app_role_sees_only_household_2(
    app_database_url: str, two_households: tuple[HouseholdRows, HouseholdRows]
) -> None:
    first, second = two_households
    ids = [first.document_id, second.document_id]
    h = second.household_id
    assert _rows(
        app_database_url, "SELECT id FROM documents WHERE id = ANY(:ids)", household=h, ids=ids
    ) == [(second.document_id,)]
    assert _rows(app_database_url, "SELECT id FROM senders", household=h) == [(second.sender_id,)]
    # Through the money views: security_invoker, so the policy applies inside them.
    assert _rows(
        app_database_url,
        "SELECT document_id FROM spend_facts WHERE document_id = ANY(:ids)",
        household=h,
        ids=ids,
    ) == [(second.document_id,)]
    assert _rows(
        app_database_url,
        "SELECT document_id FROM payments WHERE document_id = ANY(:ids)",
        household=h,
        ids=ids,
    ) == [(second.document_id,)]
    # The control: household 1 sees its own row through the same view.
    assert _rows(
        app_database_url,
        "SELECT document_id FROM spend_facts WHERE document_id = ANY(:ids)",
        household=1,
        ids=ids,
    ) == [(first.document_id,)]


def test_the_app_role_cannot_write_into_another_household(
    app_database_url: str, two_households: tuple[HouseholdRows, HouseholdRows]
) -> None:
    first, second = two_households
    with pytest.raises(DBAPIError) as caught:
        _execute(
            app_database_url,
            [
                (
                    "INSERT INTO senders (household_id, name) VALUES (:h, 'planted')",
                    {"h": first.household_id},
                )
            ],
            household=second.household_id,
        )
    assert RLS_REFUSAL in str(caught.value.orig)
    # Another household's row is invisible to an update, so nothing changes.
    _execute(
        app_database_url,
        [("UPDATE senders SET name = 'renamed' WHERE id = :id", {"id": first.sender_id})],
        household=second.household_id,
    )
    assert _rows(
        app_database_url, "SELECT name FROM senders WHERE id = :id", household=1, id=first.sender_id
    ) != [("renamed",)]


def test_the_system_role_sees_every_household_with_no_household_set(
    system_database_url: str, two_households: tuple[HouseholdRows, HouseholdRows]
) -> None:
    ids = sorted(rows.document_id for rows in two_households)
    assert _rows(
        system_database_url, "SELECT id FROM documents WHERE id = ANY(:ids) ORDER BY id", ids=ids
    ) == [(i,) for i in ids]


def test_the_system_role_reads_the_money_views_one_household_at_a_time(
    system_database_url: str, two_households: tuple[HouseholdRows, HouseholdRows]
) -> None:
    """The money views filter by household themselves (docs/money-facts.md §4.4),
    so on the system role, which no policy binds, they read nothing without a
    household and only that household's rows with one."""
    ids = sorted(rows.document_id for rows in two_households)
    for view in sorted(MONEY_VIEWS - {"payment_edges"}):
        sql = f"SELECT document_id FROM {view} WHERE document_id = ANY(:ids)"
        assert _rows(system_database_url, sql, ids=ids) == [], view
        for rows in two_households:
            assert _rows(system_database_url, sql, household=rows.household_id, ids=ids) == [
                (rows.document_id,)
            ], view


def test_a_pooled_connection_after_a_commit_sees_nothing_and_does_not_fail(
    app_database_url: str, two_households: tuple[HouseholdRows, HouseholdRows]
) -> None:
    """The ``nullif`` case: after a commit the setting reads back as ``''``, not unset.

    One pooled connection serves a session working in household 1, which
    commits, and then a plain connection with no household. A bare
    ``''::bigint`` in the policy would make that second read an error.
    """
    first, _ = two_households

    async def run() -> tuple[int, int, str | None, int]:
        engine = create_async_engine(app_database_url, pool_size=1, max_overflow=0)
        try:
            async with AsyncSession(engine, info={"household_id": 1}) as session:
                pid = (await session.execute(text("SELECT pg_backend_pid()"))).scalar_one()
                seen = (
                    await session.execute(
                        text("SELECT count(*) FROM documents WHERE id = :id"),
                        {"id": first.document_id},
                    )
                ).scalar_one()
                await session.commit()
            async with engine.connect() as connection:
                again = (await connection.execute(text("SELECT pg_backend_pid()"))).scalar_one()
                setting = (
                    await connection.execute(
                        text("SELECT current_setting('app.household_id', true)")
                    )
                ).scalar_one()
                count = (
                    await connection.execute(text("SELECT count(*) FROM documents"))
                ).scalar_one()
            assert again == pid, "the pool handed out another connection; the case is not tested"
            return int(seen), int(count), setting, int(again == pid)
        finally:
            await engine.dispose()

    seen, count, setting, same = asyncio.run(run())
    assert (seen, same) == (1, 1)
    assert setting == ""
    assert count == 0


def test_the_deferred_spend_lines_check_sees_household_2_at_commit(
    app_database_url: str, second_household: int
) -> None:
    """``spend_lines_sum_matches`` runs at COMMIT, inside the policy, in household 2.

    Lines that sum to the total commit; lines that do not are refused by the
    trigger, which can only happen if it saw the household's rows.
    """
    h = second_household

    def document_with_lines(lines: Sequence[str]) -> None:
        sha = uuid.uuid4().hex * 2
        statements: list[tuple[str, dict[str, object]]] = [
            (
                "INSERT INTO documents (household_id, sha256, mime_type, source, status, title, "
                "amount_total, currency, amount_kind) VALUES (:h, :sha, 'application/pdf', "
                "'upload', 'indexed', 'split', 10.00, 'EUR', 'payment_made')",
                {"h": h, "sha": sha},
            )
        ]
        for amount in lines:
            statements.append(
                (
                    "INSERT INTO spend_lines (household_id, document_id, amount) "
                    "SELECT :h, id, CAST(:amount AS numeric) FROM documents WHERE sha256 = :sha",
                    {"h": h, "amount": amount, "sha": sha},
                )
            )
        _execute(app_database_url, statements, household=h)

    document_with_lines(["6.00", "4.00"])
    with pytest.raises(DBAPIError) as caught:
        document_with_lines(["6.00", "3.00"])
    assert "sum to 9.00 but the document total is 10.00" in str(caught.value.orig)


# --------------------------------------------------------------- the boot check


def _settings(app_url: str, system_url: str, **extra: object) -> Settings:
    return Settings(database_url=app_url, system_database_url=system_url, **extra)  # type: ignore[arg-type]


def test_the_boot_check_accepts_the_app_and_system_roles(
    app_database_url: str, system_database_url: str
) -> None:
    role = asyncio.run(db.check_database_roles(_settings(app_database_url, system_database_url)))
    assert role == db.DbRole(super=False, bypassrls=False)


def test_the_boot_check_refuses_a_superuser_app_url(
    api_database_url: str, system_database_url: str
) -> None:
    with pytest.raises(db.DatabaseRoleError) as caught:
        asyncio.run(db.check_database_roles(_settings(api_database_url, system_database_url)))
    message = str(caught.value)
    assert message.startswith("Library cannot start: LIBRARY_DATABASE_URL connects as a superuser.")
    assert "library_app" in message
    assert "docs/deployment.md" in message
    assert "LIBRARY_SYSTEM_DATABASE_URL" not in message


def test_the_boot_check_refuses_a_bypassrls_app_url(system_database_url: str) -> None:
    with pytest.raises(db.DatabaseRoleError) as caught:
        asyncio.run(db.check_database_roles(_settings(system_database_url, system_database_url)))
    assert "LIBRARY_DATABASE_URL connects as a role with BYPASSRLS." in str(caught.value)


def test_the_boot_check_refuses_a_system_url_without_bypassrls(
    app_database_url: str,
) -> None:
    """One URL for both, as a deployment that sets only LIBRARY_DATABASE_URL has."""
    with pytest.raises(db.DatabaseRoleError) as caught:
        asyncio.run(db.check_database_roles(_settings(app_database_url, app_database_url)))
    message = str(caught.value)
    assert "LIBRARY_SYSTEM_DATABASE_URL" in message
    assert "without BYPASSRLS" in message
    assert "library_system" in message
    assert "LIBRARY_DATABASE_URL connects as a" not in message


def test_the_boot_check_refuses_a_database_it_cannot_reach() -> None:
    url = "postgresql+asyncpg://library_app:x@db-does-not-resolve.invalid:5432/library"
    with pytest.raises(db.DatabaseRoleError) as caught:
        asyncio.run(db.check_database_roles(_settings(url, url)))
    message = str(caught.value)
    assert "could not ask the database" in message
    # The URL carries the password: never in the message.
    assert ":x@" not in message


def test_the_unsafe_opt_out_starts_with_a_warning(
    api_database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    settings = _settings(api_database_url, api_database_url, unsafe_skip_db_role_check=True)
    with caplog.at_level(logging.WARNING, logger="library.db"):
        role = asyncio.run(db.check_database_roles(settings))
    assert role == db.DbRole(super=True, bypassrls=True)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK" in w and "superuser" in w for w in warnings), (
        warnings
    )


def test_the_opt_out_is_off_by_default() -> None:
    assert Settings().unsafe_skip_db_role_check is False


def test_the_api_does_not_start_as_a_superuser(
    api_database_url: str, system_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARY_DATABASE_URL", api_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    monkeypatch.delenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", raising=False)
    get_settings.cache_clear()
    try:
        app = create_app()
        with (
            job_app.replace_connector(InMemoryConnector()),
            pytest.raises(
                db.DatabaseRoleError, match="LIBRARY_DATABASE_URL connects as a superuser"
            ),
            TestClient(app),
        ):
            pass
    finally:
        get_settings.cache_clear()


def test_for_the_api_the_boot_check_reads_only_the_app_role(app_database_url: str) -> None:
    """The same one-role settings the worker is refused on: the api does not use the
    system role, so it is not asked about it."""
    settings = _settings(app_database_url, app_database_url)
    role = asyncio.run(db.check_database_roles(settings, system_role=False))
    assert role == db.DbRole(super=False, bypassrls=False)


def test_the_api_starts_with_only_the_app_role(
    app_database_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """``LIBRARY_SYSTEM_DATABASE_URL`` unset, as the api is deployed (docs/adr/0002)."""
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.delenv("LIBRARY_SYSTEM_DATABASE_URL", raising=False)
    monkeypatch.delenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", raising=False)
    get_settings.cache_clear()
    try:
        with (
            caplog.at_level(logging.WARNING, logger="library.app"),
            job_app.replace_connector(InMemoryConnector()),
            TestClient(create_app()) as client,
        ):
            health = client.get("/healthz").json()
    finally:
        get_settings.cache_clear()
    assert health["db_role"] == {"super": False, "bypassrls": False}
    assert not any("LIBRARY_SYSTEM_DATABASE_URL" in r.getMessage() for r in caplog.records)


def test_the_api_warns_that_it_ignores_a_system_url(
    app_database_url: str,
    system_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A host that still passes it keeps its api, and is told to take it out."""
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    monkeypatch.delenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", raising=False)
    get_settings.cache_clear()
    try:
        with (
            caplog.at_level(logging.WARNING, logger="library.app"),
            job_app.replace_connector(InMemoryConnector()),
            TestClient(create_app()) as client,
        ):
            assert client.get("/healthz").status_code == 200
    finally:
        get_settings.cache_clear()
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(
        "LIBRARY_SYSTEM_DATABASE_URL is set, and the api ignores it" in w for w in warnings
    ), warnings


def test_the_worker_does_not_start_with_a_system_url_without_bypassrls(
    app_database_url: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.delenv("LIBRARY_SYSTEM_DATABASE_URL", raising=False)
    monkeypatch.delenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", raising=False)
    get_settings.cache_clear()
    started: list[str] = []
    monkeypatch.setattr(job_app, "run_worker", lambda **kwargs: started.append("worker"))
    monkeypatch.setattr(worker, "configure_logging", lambda level: None)
    try:
        with (
            caplog.at_level(logging.CRITICAL, logger="library.worker"),
            pytest.raises(SystemExit) as exited,
        ):
            worker.main()
    finally:
        get_settings.cache_clear()
    assert exited.value.code == 1
    assert started == []
    assert any("LIBRARY_SYSTEM_DATABASE_URL" in r.getMessage() for r in caplog.records), [
        r.getMessage() for r in caplog.records
    ]
