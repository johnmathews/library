"""Row-level security is forced, with a policy, on every tenant table.

Row-level security does not exist yet, so ``rls.catalog`` is in the ledger and
this asserts the opposite: no tenant table has it. The migration that turns it
on makes this fail until the entry leaves the ledger; from then on it asserts
every table is covered. Never skipped either way.
"""

import pytest

from library.models import TENANT_TABLES
from tests.isolation.passes import IsolationPass
from tests.isolation.recipes import World, rls_catalog, unprotected_tables

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

RLS_CATALOG: str = "rls.catalog"


def test_the_catalog_query_finds_every_tenant_table(isolation_world: World) -> None:
    """The control: a table the query missed could never be reported unprotected."""
    assert set(rls_catalog(isolation_world.owner_rows)) == TENANT_TABLES


def test_rls_catalog(isolation_world: World, isolation_pass: IsolationPass) -> None:
    unprotected = unprotected_tables(rls_catalog(isolation_world.owner_rows))
    if RLS_CATALOG in isolation_pass.ledger.unscoped:
        # Still leaks: row-level security is off on every tenant table.
        covered = sorted(TENANT_TABLES - unprotected)
        assert unprotected == TENANT_TABLES, (
            f"row-level security now covers {covered}. Once it covers every tenant "
            f"table, remove {RLS_CATALOG!r} from {isolation_pass.ledger.source}."
        )
    else:
        assert unprotected == frozenset(), (
            f"tenant tables without forced RLS: {sorted(unprotected)}"
        )
