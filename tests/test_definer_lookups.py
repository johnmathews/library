"""The SECURITY DEFINER functions the app role calls, and the operator routes on them.

The api holds no connection that bypasses row-level security (docs/adr/0002).
What it must read across households goes through a function owned by
``library_system`` and executable by ``library_app`` only. Migration 0083 adds
two, for the operator's pages: ``llm_spend_by_household(since)`` and
``document_storage_by_household()``. Each returns per-household totals and
never a row's own columns; a household's session still sees none of another
household's rows itself. The tests seed rows the totals must leave out (a
released call, a row before ``since``) and rows in two households and in none
(the evaluation commands'), so a function that summed the wrong rows, or read
only the caller's household, gives a different answer.
"""

import asyncio
import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.models import Document, DocumentSource, DocumentStatus
from tests.conftest import APP_ROLE, SYSTEM_ROLE

pytestmark = pytest.mark.integration

SPEND_FUNCTION = "public.llm_spend_by_household(timestamp with time zone)"
STORAGE_FUNCTION = "public.document_storage_by_household()"


async def _run(url: str, statements: Sequence[tuple[str, dict[str, Any]]]) -> list[Any]:
    """Run ``statements`` in one transaction on ``url``; the last one's rows."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            rows: list[Any] = []
            for statement, params in statements:
                result = await connection.execute(text(statement), params)
                rows = list(result.all()) if result.returns_rows else []
            return rows
    finally:
        await engine.dispose()


def run(url: str, *statements: tuple[str, dict[str, Any]]) -> list[Any]:
    return asyncio.run(_run(url, statements))


def in_household(household_id: int) -> tuple[str, dict[str, Any]]:
    return ("SELECT set_config('app.household_id', :h, true)", {"h": str(household_id)})


# ------------------------------------------------------------------ the catalog


def test_every_security_definer_function_is_narrowly_owned_and_granted(
    api_database_url: str,
) -> None:
    """Each one: owned by ``library_system`` (no superuser), its search path
    pinned, not executable by ``PUBLIC``, executable by ``library_app``."""
    rows = run(
        api_database_url,
        (
            "SELECT p.oid::regprocedure::text, r.rolname, r.rolsuper, p.proconfig, "
            "has_function_privilege(:app, p.oid, 'EXECUTE'), "
            "EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
            "        WHERE a.grantee = 0) "
            "FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
            "WHERE p.prosecdef AND p.pronamespace = 'public'::regnamespace ORDER BY 1",
            {"app": APP_ROLE},
        ),
    )
    by_name = {row[0]: row[1:] for row in rows}
    ours = {signature.removeprefix("public.") for signature in (SPEND_FUNCTION, STORAGE_FUNCTION)}
    assert ours <= set(by_name)
    for signature, (owner, superuser, config, app_may, public_may) in by_name.items():
        assert (owner, superuser) == (SYSTEM_ROLE, False), signature
        assert config == ["search_path=pg_catalog, pg_temp"], signature
        assert app_may, signature
        assert not public_may, signature


@pytest.mark.parametrize(
    ("call", "columns"),
    [
        (
            "public.llm_spend_by_household(now())",
            ["household_id", "surface", "calls", "settled_usd", "reserved_usd"],
        ),
        ("public.document_storage_by_household()", ["household_id", "used_bytes", "documents"]),
    ],
)
def test_the_operator_functions_return_totals_never_a_rows_columns(
    app_database_url: str, call: str, columns: list[str]
) -> None:
    async def keys() -> list[str]:
        engine = create_async_engine(app_database_url, poolclass=NullPool)
        try:
            async with engine.connect() as connection:
                return list((await connection.execute(text(f"SELECT * FROM {call}"))).keys())
        finally:
            await engine.dispose()

    assert asyncio.run(keys()) == columns


# ------------------------------------------------------------------- AI spend

#: How old a row inside the window is; ``since`` is an hour ago.
_RECENT = timedelta(minutes=1)

_SPEND_ROW = (
    "INSERT INTO llm_spend (household_id, surface, model, backend, status, "
    "reserved_usd, cost_usd, created_at) "
    "VALUES (:h, :surface, 'm', 'api', :status, :reserved, :cost, :at)"
)


def _seed_spend(owner_url: str, other: int) -> None:
    rows = [
        # household 1: a settled and an open call, one released call that counts nowhere
        (1, "extraction", "settled", "0", "1.50", _RECENT),
        (1, "extraction", "reserved", "0.25", "0", _RECENT),
        (1, "extraction", "released", "9.99", "0", _RECENT),
        (1, "ask", "settled", "0", "0.10", _RECENT),
        # the other household: one settled call in range, one before ``since``
        (other, "ask", "settled", "0", "2.00", _RECENT),
        (other, "ask", "settled", "0", "40.00", timedelta(hours=3)),
        # the evaluation commands': no household
        (None, "eval", "settled", "0", "0.70", _RECENT),
    ]
    run(
        owner_url,
        *[
            (
                _SPEND_ROW,
                {
                    "h": h,
                    "surface": s,
                    "status": st,
                    "reserved": Decimal(r),
                    "cost": Decimal(c),
                    "at": datetime.now(UTC) - age,
                },
            )
            for h, s, st, r, c, age in rows
        ],
    )


_SINCE = "now() - interval '1 hour'"


def test_spend_totals_are_the_owners_own_and_hide_every_row(
    api_database_url: str, app_database_url: str, second_household: int
) -> None:
    _seed_spend(api_database_url, second_household)
    through_function = sorted(
        run(
            app_database_url,
            in_household(1),
            (f"SELECT * FROM public.llm_spend_by_household({_SINCE})", {}),
        ),
        key=lambda row: (row[0] is None, row[0] or 0, row[1]),
    )
    # The owner's own aggregation, written differently on purpose.
    owners = sorted(
        run(
            api_database_url,
            (
                "SELECT household_id, surface, "
                "sum(CASE WHEN status <> 'released' THEN 1 ELSE 0 END), "
                "sum(CASE WHEN status = 'settled' THEN cost_usd ELSE 0 END), "
                "sum(CASE WHEN status = 'reserved' THEN reserved_usd ELSE 0 END) "
                f"FROM llm_spend WHERE created_at >= {_SINCE} GROUP BY 1, 2",
                {},
            ),
        ),
        key=lambda row: (row[0] is None, row[0] or 0, row[1]),
    )
    assert [tuple(row) for row in through_function] == [tuple(row) for row in owners]
    assert (second_household, "ask", 1, Decimal("2.000000"), Decimal("0.000000")) in [
        tuple(row) for row in through_function
    ]
    assert (1, "extraction", 2, Decimal("1.500000"), Decimal("0.250000")) in [
        tuple(row) for row in through_function
    ]
    # The same session reads none of the other household's rows, nor the eval rows.
    visible = run(
        app_database_url,
        in_household(1),
        ("SELECT DISTINCT household_id FROM llm_spend", {}),
    )
    assert visible == [(1,)]


def test_the_operators_ai_usage_reads_every_household_on_the_app_role(
    admin_client: TestClient, api_database_url: str, second_household: int
) -> None:
    """The routes run as ``library_app`` with the system role refused
    (``tests/conftest.py`` fails a test that asked for it)."""
    run(
        api_database_url,
        *[
            (
                _SPEND_ROW,
                {
                    "h": h,
                    "surface": s,
                    "status": "settled",
                    "reserved": Decimal(0),
                    "cost": Decimal(c),
                    "at": datetime.now(UTC) - _RECENT,
                },
            )
            for h, s, c in [(second_household, "ask", "2.00"), (None, "eval", "0.70")]
        ],
    )

    listed = admin_client.get("/api/admin/ai-usage")
    capped = admin_client.patch(
        f"/api/admin/households/{second_household}/ai-cap", json={"monthly_ai_cap_usd": 12.5}
    )

    assert listed.status_code == 200, listed.text
    entry = next(h for h in listed.json()["households"] if h["household_id"] == second_household)
    assert (entry["settled_usd"], entry["name"]) == (2.0, "Second")
    assert listed.json()["eval_usd"] == 0.7
    assert capped.status_code == 200, capped.text
    assert {key: capped.json()[key] for key in ("settled_usd", "cap_usd", "cap_is_default")} == {
        "settled_usd": 2.0,
        "cap_usd": 12.5,
        "cap_is_default": False,
    }


# --------------------------------------------------------------------- storage


async def _seed_documents(owner_url: str, other: int) -> None:
    engine = create_async_engine(owner_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            for household_id, size, marker, trashed in [
                (1, 100, "one-a", False),
                (1, None, "one-b", False),  # not backfilled: counts, as 0 bytes
                (other, 1_000, "two-a", False),
                (other, 24, "two-b", True),  # in the trash: still counts
            ]:
                document = Document(
                    household_id=household_id,
                    sha256=hashlib.sha256(f"{other}-{marker}".encode()).hexdigest(),
                    mime_type="text/plain",
                    source=DocumentSource.UPLOAD,
                    status=DocumentStatus.INDEXED,
                    title=marker,
                    size_bytes=size,
                )
                if trashed:
                    document.deleted_at = datetime.now(UTC)
                session.add(document)
            await session.commit()
    finally:
        await engine.dispose()


def test_storage_totals_are_the_owners_own_and_hide_every_row(
    api_database_url: str, app_database_url: str, second_household: int
) -> None:
    asyncio.run(_seed_documents(api_database_url, second_household))
    through_function = sorted(
        run(
            app_database_url,
            in_household(1),
            ("SELECT * FROM public.document_storage_by_household()", {}),
        )
    )
    owners = sorted(
        run(
            api_database_url,
            (
                "SELECT household_id, CAST(sum(coalesce(size_bytes, 0)) AS bigint), count(id) "
                "FROM documents GROUP BY 1",
                {},
            ),
        )
    )
    assert [tuple(row) for row in through_function] == [tuple(row) for row in owners]
    assert (second_household, 1024, 2) in [tuple(row) for row in through_function]
    visible = run(
        app_database_url, in_household(1), ("SELECT DISTINCT household_id FROM documents", {})
    )
    assert visible == [(1,)]


def test_the_operators_storage_routes_read_every_household_on_the_app_role(
    admin_client: TestClient, api_database_url: str, second_household: int
) -> None:
    asyncio.run(_seed_documents(api_database_url, second_household))

    listed = admin_client.get("/api/admin/storage")
    limited = admin_client.patch(
        f"/api/admin/households/{second_household}/storage-quota",
        json={"storage_quota_bytes": 5_000, "document_quota": None},
    )

    assert listed.status_code == 200, listed.text
    entry = next(h for h in listed.json()["households"] if h["household_id"] == second_household)
    assert (entry["used_bytes"], entry["documents"], entry["name"]) == (1024, 2, "Second")
    assert limited.status_code == 200, limited.text
    assert {key: limited.json()[key] for key in ("used_bytes", "documents", "max_bytes")} == {
        "used_bytes": 1024,
        "documents": 2,
        "max_bytes": 5_000,
    }
