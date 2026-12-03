"""Each probe can fail: it tells a leak from isolation.

A probe that passes whatever the code does proves nothing. The app's document
routes have no household filter of their own yet, so there is no app filter to
break. Instead:

- The documents cross-access probe (the judge the ``GET /api/documents/{id}``
  recipe uses) runs over a hand-written query with no household predicate and
  over the same query scoped to A, and must call the first a leak and the
  second isolated.
- A pytest subprocess runs the scoped case with ``LIBRARY_TEST_SABOTAGE=documents``,
  which drops the predicate, the only thing isolating it, and must fail; the
  same run without the sabotage must pass.
- The payment, job and catalog probes, which pass or fail on real mechanisms,
  are each shown the opposite state: a payment paired across households once
  the money views lose their household predicates and the composite sender
  key is gone, a job run for another household once its check is stubbed
  out, and row-level security switched off on one table. Database changes
  happen inside a transaction that is rolled back.
- Row-level security alone isolates any route in ``ledger_bypass.RLS_ONLY``
  in the ``rls`` pass, so its probes (by id, writes and lists) are seen
  leaking in the ``bypass`` pass, where nothing else isolates it
  (``test_still_leaks`` in ``test_cross_access.py`` and
  ``test_list_aggregate.py``). The set is empty now; each route left it only
  after its probes had been seen leaking there and its own filter then
  closed them.
"""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import psycopg
import pytest

from library import jobs
from library.jobs import procrastinate_conninfo
from library.models import TENANT_TABLES
from tests.conftest import PROJECT_ROOT
from tests.isolation.conftest import REUSE_ENV
from tests.isolation.corpus import TwinCorpus, corpus_to_json
from tests.isolation.recipes import (
    LEAKY_DOCUMENT_SQL,
    RECIPES,
    SABOTAGE_ENV,
    SCOPED_DOCUMENT_SQL,
    ProbeContext,
    connection_rows,
    document_probe,
    money_pairing_observation,
    rls_catalog,
    scoped_document_reader,
    sql_document_reader,
    unprotected_tables,
)

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

#: The test the sabotage run targets.
SABOTAGE_TARGET: str = "test_documents_probe_passes_on_the_scoped_query"


def test_the_documents_probe_tells_a_leaky_query_from_a_scoped_one(
    twin_corpus: TwinCorpus, isolation_owner_url: str
) -> None:
    conninfo = procrastinate_conninfo(isolation_owner_url)
    household = twin_corpus.a.household_id

    leaky = document_probe(
        twin_corpus, sql_document_reader(conninfo, LEAKY_DOCUMENT_SQL, household)
    )
    scoped = document_probe(
        twin_corpus, sql_document_reader(conninfo, SCOPED_DOCUMENT_SQL, household)
    )

    assert (leaky.control, leaky.leak) == (True, True), leaky.detail
    assert (scoped.control, scoped.leak) == (True, False), scoped.detail


def test_documents_probe_passes_on_the_scoped_query(
    twin_corpus: TwinCorpus, isolation_owner_url: str
) -> None:
    """The sabotage target: isolated unless ``LIBRARY_TEST_SABOTAGE`` names ``documents``."""
    observation = document_probe(
        twin_corpus,
        scoped_document_reader(
            procrastinate_conninfo(isolation_owner_url), twin_corpus.a.household_id
        ),
    )
    assert observation.control, observation.detail
    assert not observation.leak, f"documents leak across households: {observation.detail}"


def _run_target(
    twin_corpus: TwinCorpus, owner_url: str, data_dir: Path, sabotage: str | None
) -> subprocess.CompletedProcess[str]:
    """Run the sabotage target in a pytest subprocess on this run's database."""
    env = {key: value for key, value in os.environ.items() if key != SABOTAGE_ENV}
    env[REUSE_ENV] = json.dumps(
        {"owner_url": owner_url, "data_dir": str(data_dir), "corpus": corpus_to_json(twin_corpus)}
    )
    if sabotage is not None:
        env[SABOTAGE_ENV] = sabotage
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            f"{Path(__file__).relative_to(PROJECT_ROOT)}::{SABOTAGE_TARGET}",
        ],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def test_sabotage_turns_the_documents_probe_red(
    twin_corpus: TwinCorpus, isolation_owner_url: str, isolation_data_dir: Path
) -> None:
    clean = _run_target(twin_corpus, isolation_owner_url, isolation_data_dir, None)
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "1 passed" in clean.stdout

    sabotaged = _run_target(twin_corpus, isolation_owner_url, isolation_data_dir, "documents")
    assert sabotaged.returncode == 1, sabotaged.stdout + sabotaged.stderr
    assert f"FAILED tests/isolation/test_proves_red.py::{SABOTAGE_TARGET}" in sabotaged.stdout
    assert "documents leak across households" in sabotaged.stdout


def _open_owner_transaction(owner_url: str, statements: list[tuple[str, dict[str, Any]]]) -> Any:
    """An owner connection with ``statements`` run in a transaction the caller must roll back."""
    connection = psycopg.connect(procrastinate_conninfo(owner_url))
    for sql, params in statements:
        connection.execute(sql, params)
    return connection


def _views_without_households() -> list[tuple[str, dict[str, Any]]]:
    """The statements that put back the money views as they were before migration 0051.

    Taken from that migration's own downgrade SQL. Those views pair and rank
    across every household they can read, which for the owner is all of them.
    """
    path = PROJECT_ROOT / "migrations" / "versions" / "0051_money_views_household.py"
    spec = importlib.util.spec_from_file_location("migration_0051", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    # psycopg reads `%` as a placeholder when parameters are passed, even empty ones.
    return [
        *((f"DROP VIEW {view}", {}) for view in migration.VIEWS_TOP_DOWN),
        *((statement.replace("%", "%%"), {}) for statement in migration.VIEWS_0049),
    ]


def _pair_b_due_with_a(twin_corpus: TwinCorpus) -> list[tuple[str, dict[str, Any]]]:
    """B's payment due points at A's sender, with the composite key out of the way."""
    return [
        ("ALTER TABLE documents DROP CONSTRAINT fk_documents_household_id_sender_id_senders", {}),
        (
            "UPDATE documents SET sender_id = %(sender)s WHERE id = %(id)s",
            {"sender": twin_corpus.a.sender_id, "id": twin_corpus.b.due_document_id},
        ),
    ]


def _money_observation(
    twin_corpus: TwinCorpus, owner_url: str, statements: list[tuple[str, dict[str, Any]]]
) -> Any:
    connection = _open_owner_transaction(owner_url, statements)
    try:
        return money_pairing_observation(twin_corpus, connection_rows(connection))
    finally:
        connection.rollback()
        connection.close()


def test_the_money_probe_sees_a_payment_paired_across_households(
    twin_corpus: TwinCorpus, isolation_owner_url: str
) -> None:
    """With the views' household predicates gone and the composite key dropped,
    B's payment due points at A's sender and joins A's payment."""
    sabotaged = _money_observation(
        twin_corpus,
        isolation_owner_url,
        [*_views_without_households(), *_pair_b_due_with_a(twin_corpus)],
    )

    assert sabotaged.control, sabotaged.detail
    assert sabotaged.leak, sabotaged.detail
    assert "payments spanning households []" not in sabotaged.detail


def test_the_views_keep_payments_apart_without_the_composite_key(
    twin_corpus: TwinCorpus, isolation_owner_url: str
) -> None:
    """The composite key dropped and B's payment due pointed at A's sender: the
    views' own household predicates still keep the two payments apart."""
    observation = _money_observation(
        twin_corpus, isolation_owner_url, _pair_b_due_with_a(twin_corpus)
    )

    assert observation.control, observation.detail
    assert "payments spanning households []" in observation.detail
    assert "other households' documents seen {'a': [], 'b': []}" in observation.detail


def test_the_job_probe_sees_a_job_that_skips_its_household_check(probe: ProbeContext) -> None:
    """With the household lookup stubbed to find nothing, a job named for A runs on B's row."""

    async def no_household(*args: object, **kwargs: object) -> None:
        return None

    probe.monkeypatch.setattr(jobs, "_household_of", no_household)
    observation = RECIPES["worker.context"](probe)

    assert observation.control, observation.detail
    assert observation.leak, observation.detail


def test_the_catalog_probe_sees_row_level_security_switched_off(
    isolation_owner_url: str,
) -> None:
    """Each way a table can lose its protection is reported: not forced, disabled, no policy."""
    connection = _open_owner_transaction(
        isolation_owner_url,
        [
            ("ALTER TABLE documents NO FORCE ROW LEVEL SECURITY", {}),
            ("ALTER TABLE senders DISABLE ROW LEVEL SECURITY", {}),
            ("DROP POLICY household_isolation ON tags", {}),
        ],
    )
    try:
        catalog = rls_catalog(connection_rows(connection))
    finally:
        connection.rollback()
        connection.close()

    assert set(catalog) == TENANT_TABLES
    assert unprotected_tables(catalog) == {"documents", "senders", "tags"}
