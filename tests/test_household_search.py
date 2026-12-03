"""Search per household: the document query, the vector prefetch and full-text search.

The ``session`` fixture is the owner, a superuser whom row-level security does
not bind, so what these tests see is the app's own household predicate
(docs/architecture.md §1.5.2). The full-text index test runs on
``library_app``, under row-level security, because that is where the index
was lost (docs/architecture.md §1.5.3).
"""

import hashlib
import importlib.util
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.models import Document, DocumentChunk, DocumentSource
from library.search import (
    DocumentFilters,
    build_document_query,
    hybrid_search,
    semantic_search,
)
from library.tenancy import NoHouseholdError, household_context
from tests.conftest import APP_ROLE, SYSTEM_ROLE, fetch_all, role_url
from tests.test_semantic_search import graded_vector, unit_vector

pytestmark = pytest.mark.integration

ROOT: Path = Path(__file__).resolve().parents[1]


def _migration(name: str) -> ModuleType:
    path = ROOT / "migrations" / "versions" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _document(household_id: int, marker: str, text_: str = "") -> Document:
    return Document(
        household_id=household_id,
        sha256=hashlib.sha256(f"{household_id}-{marker}".encode()).hexdigest(),
        mime_type="application/pdf",
        source=DocumentSource.UPLOAD,
        title=marker,
        ocr_text=text_ or marker,
    )


async def _add_documents(session: AsyncSession, documents: list[Document]) -> list[int]:
    session.add_all(documents)
    await session.commit()
    return [document.id for document in documents]


async def _add_chunks(
    session: AsyncSession, household_id: int, document_id: int, vectors: list[list[float]]
) -> None:
    session.add_all(
        DocumentChunk(
            household_id=household_id,
            document_id=document_id,
            chunk_index=index,
            text=f"chunk {index} of {document_id}",
            embedding=vector,
        )
        for index, vector in enumerate(vectors, start=1)
    )
    await session.commit()


@pytest.fixture
def in_b(second_household: int) -> Iterator[int]:
    """Work in the second household for the test's body."""
    with household_context(second_household):
        yield second_household


# ------------------------------------------------------------- the predicate


def test_the_document_query_names_the_household_worked_in() -> None:
    """Both statements, with and without a query, carry the household predicate."""
    with household_context(7):
        queries = [build_document_query(q, DocumentFilters()) for q in ("osprey", None)]
    for query in queries:
        for statement in (query.statement, query.count):
            compiled = statement.compile()
            (name,) = [k for k, v in compiled.params.items() if k.startswith("household_id")]
            assert f"documents.household_id = :{name}" in str(compiled)
            assert compiled.params[name] == 7


def test_the_document_query_refuses_to_run_without_a_household() -> None:
    with household_context(None), pytest.raises(NoHouseholdError):
        build_document_query("osprey", DocumentFilters())


async def test_the_document_query_finds_only_the_households_documents(
    session: AsyncSession, in_b: int
) -> None:
    """Twin documents, the same words in household 1 and in B: B finds its own."""
    _, b_id = await _add_documents(
        session,
        [_document(1, "Twin one", "zebrafinch ledger"), _document(in_b, "Twin b", "zebrafinch")],
    )
    for q in ("zebrafinch", None):
        query = build_document_query(q, DocumentFilters())
        assert (await session.execute(query.count)).scalar_one() == 1
        rows = (await session.execute(query.statement)).all()
        assert [row[0].id for row in rows] == [b_id]


# ---------------------------------------------------------- the vector leg


class _Statements:
    """Every SQL statement the engine sends, with its parameters."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, Any]] = []

    def __call__(self, conn: Any, cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        self.seen.append((statement, parameters))

    def nearest(self) -> tuple[str, Any]:
        """The vector candidate statement: the one ordered by distance with a LIMIT."""
        found = [(s, p) for s, p in self.seen if "<=>" in s and "DISTINCT ON" in s]
        assert len(found) == 1, found
        return found[0]


@pytest.fixture
def statements() -> Iterator[_Statements]:
    recorder = _Statements()
    event.listen(Engine, "before_cursor_execute", recorder)
    try:
        yield recorder
    finally:
        event.remove(Engine, "before_cursor_execute", recorder)


async def test_semantic_search_small_household_recall(
    session: AsyncSession, in_b: int, statements: _Statements
) -> None:
    """With the HNSW index forced, a small household still finds its documents.

    Household 1 holds 300 chunks, every one nearer the query than any of B's
    20. The prefetch takes the 250 nearest chunks (``top_k`` 10): a household
    predicate applied after it would keep none of B's, and so would one inside
    it without ``hnsw.iterative_scan``, since the index scan stops at
    ``ef_search`` rows before the filter. B must get 10 of its own.
    """
    (crowd,) = await _add_documents(session, [_document(1, "crowd")])
    await _add_chunks(session, 1, crowd, [graded_vector(0.99 - k * 0.0001) for k in range(300)])
    b_ids = await _add_documents(session, [_document(in_b, f"small {k}") for k in range(20)])
    for k, document_id in enumerate(b_ids):
        await _add_chunks(session, in_b, document_id, [graded_vector(0.5 - k * 0.001)])

    for setting in ("enable_seqscan", "enable_bitmapscan", "enable_sort"):
        await session.execute(text(f"SET LOCAL {setting} = off"))
    hits = await semantic_search(session, query="", query_embedding=unit_vector(0), top_k=10)
    assert [hit.document.id for hit in hits] == b_ids[:10]

    # The same statement, explained in the same transaction: the index it ran on.
    statement, parameters = statements.nearest()
    connection = await session.connection()
    plan = await connection.exec_driver_sql("EXPLAIN " + statement, parameters)
    assert "ix_document_chunks_embedding" in "\n".join(row[0] for row in plan)


async def test_twin_chunks_in_two_households_only_the_households_comes_back(
    session: AsyncSession, in_b: int
) -> None:
    """The same words and the same vector in household 1 and in B: B gets its own."""
    one_id, b_id = await _add_documents(
        session,
        [_document(1, "Twin kestrel one", "kestrel"), _document(in_b, "Twin kestrel b", "kestrel")],
    )
    for household_id, document_id in ((1, one_id), (in_b, b_id)):
        await _add_chunks(
            session, household_id, document_id, [graded_vector(0.9), graded_vector(0.8)]
        )

    for chunks_per_doc in (1, 3):
        result = await hybrid_search(
            session,
            query="kestrel",
            query_embedding=unit_vector(0),
            filters=DocumentFilters(),
            top_k=10,
            chunks_per_doc=chunks_per_doc,
        )
        assert [hit.document.id for hit in result.hits] == [b_id]
        assert len(result.hits[0].chunk_texts) == min(chunks_per_doc, 2)
        assert (result.coverage.matched, result.coverage.unembedded) == (1, 0)

    with household_context(1):
        hits = await semantic_search(
            session, query="kestrel", query_embedding=unit_vector(0), top_k=10
        )
    assert [hit.document.id for hit in hits] == [one_id]


# ------------------------------------------------------- the full-text leg


@pytest.fixture
async def app_session(api_database_url: str) -> AsyncIterator[AsyncSession]:
    """A session on ``library_app``, under row-level security."""
    engine = create_async_engine(role_url(api_database_url, APP_ROLE), poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session
    finally:
        await engine.dispose()


_GIN_SCANS = text(
    "SELECT coalesce(sum(idx_scan), 0) FROM pg_stat_user_indexes "
    "WHERE indexrelname IN ('ix_documents_search_vector_nl', 'ix_documents_search_vector_en')"
)


async def _gin_scans(app_session: AsyncSession) -> int:
    """How often the two GIN indexes have been scanned, this session's scans included.

    A backend reports its index scans when it goes idle, at most once a
    second unless ``pg_stat_force_next_flush`` asks; the flush runs after the
    transaction that asks, so this commits twice before it reads.
    """
    await app_session.commit()
    await app_session.execute(text("SELECT pg_stat_force_next_flush()"))
    await app_session.commit()
    await app_session.execute(text("SELECT pg_stat_clear_snapshot()"))
    scans = int((await app_session.execute(_GIN_SCANS)).scalar_one())
    await app_session.commit()
    return scans


async def _in_household(app_session: AsyncSession, household_id: int) -> None:
    """Open a transaction on the app role that works in ``household_id``, seq scans off."""
    await app_session.execute(
        text("SELECT set_config('app.household_id', CAST(:h AS text), true)"),
        {"h": str(household_id)},
    )
    await app_session.execute(text("SET LOCAL enable_seqscan = off"))


async def _seed_full_text(session: AsyncSession, household_id: int) -> list[int]:
    """Two thousand documents in household 1 and in ``household_id``; two of B's say 'osprey'.

    Large enough that reading the household's rows costs the planner far more
    than the index, so a plan that can use the GIN index does. One of
    household 1's documents says 'osprey' too.
    """
    await session.execute(
        text(
            "INSERT INTO documents (household_id, sha256, mime_type, source, title, ocr_text) "
            "SELECT h, md5(CAST(h AS text) || '-' || g) || md5(CAST(g AS text)), "
            "'application/pdf', 'upload', 'heron ' || g, 'heron number ' || g "
            "FROM generate_series(1, 2000) g, unnest(ARRAY[1, CAST(:h AS bigint)]) h"
        ),
        {"h": household_id},
    )
    await session.commit()
    documents = [_document(household_id, f"b osprey {k}", "osprey sighting") for k in range(2)]
    documents.append(_document(1, "one osprey", "osprey sighting"))
    ids = await _add_documents(session, documents)
    # Fresh rows wait in the GIN indexes' pending lists, which the planner
    # prices as a cost of the index; clean them, as autovacuum would.
    await session.execute(text("ANALYZE documents"))
    for index in ("ix_documents_search_vector_nl", "ix_documents_search_vector_en"):
        await session.execute(
            text("SELECT gin_clean_pending_list(CAST(:i AS regclass))"), {"i": index}
        )
    await session.commit()
    return ids[:2]


async def test_full_text_search_keeps_its_index_under_row_level_security(
    session: AsyncSession, app_session: AsyncSession, second_household: int
) -> None:
    """The household's full-text search reads the GIN index on the app role.

    Postgres will not evaluate ``@@`` in an index scan ahead of the row-level
    security policy, because it is not ``LEAKPROOF``: the control, a plain
    ``@@`` count, scans no GIN index. The app's count and search go through
    ``documents_matching`` and scan one. Sequential scans are off so a small
    table cannot hide the difference.
    """
    expected = await _seed_full_text(session, second_household)
    with household_context(second_household):
        query = build_document_query("osprey", DocumentFilters())

    before = await _gin_scans(app_session)
    await _in_household(app_session, second_household)
    control = await app_session.execute(
        text(
            "SELECT count(*) FROM documents WHERE search_vector_en @@ "
            "websearch_to_tsquery('english', 'osprey')"
        )
    )
    assert control.scalar_one() == 2
    assert await _gin_scans(app_session) == before

    await _in_household(app_session, second_household)
    assert (await app_session.execute(query.count)).scalar_one() == 2
    rows = (await app_session.execute(query.statement)).all()
    assert sorted(row[0].id for row in rows) == sorted(expected)
    assert await _gin_scans(app_session) > before


# ---------------------------------------------------- documents_matching


#: ``documents_matching`` on the query ``:q``, as the app calls it.
MATCH = text(
    "SELECT documents_matching(websearch_to_tsquery('dutch', :q), "
    "websearch_to_tsquery('english', :q))"
)


async def test_documents_matching_returns_only_the_session_households_documents(
    session: AsyncSession, app_session: AsyncSession, second_household: int
) -> None:
    expected = await _seed_full_text(session, second_household)
    with household_context(None):
        nothing = await app_session.execute(MATCH, {"q": "osprey"})
        assert list(nothing.scalars()) == [], "with no household it must match nothing"
        await app_session.rollback()

    await app_session.execute(
        text("SELECT set_config('app.household_id', CAST(:h AS text), true)"),
        {"h": str(second_household)},
    )
    found = await app_session.execute(MATCH, {"q": "osprey"})
    assert sorted(found.scalars()) == sorted(expected)


async def test_documents_matching_refuses_a_query_past_its_node_cap(
    app_session: AsyncSession,
) -> None:
    """Checked before any row is read, so the refusal depends on the query alone."""
    words = " ".join(
        f"w{k}"
        for k in range(_migration("0054_household_full_text_search").MAX_QUERY_NODES // 2 + 1)
    )
    with pytest.raises(DBAPIError, match="too complex") as raised:
        await app_session.execute(MATCH, {"q": words})
    assert raised.value.orig is not None
    assert getattr(raised.value.orig, "sqlstate", None) == "54001"


def test_documents_matching_is_a_narrow_security_definer(api_database_url: str) -> None:
    """Owned by the system role, not a superuser; a fixed search path; only the
    two runtime roles may call it."""
    rows = fetch_all(
        api_database_url,
        "SELECT p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig, p.provolatile, "
        "p.proisstrict, "
        "has_function_privilege(:app, p.oid, 'EXECUTE'), "
        "EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0) "
        "FROM pg_proc p WHERE p.proname = 'documents_matching'",
        app=APP_ROLE,
    )
    assert rows == [
        (True, SYSTEM_ROLE, ["search_path=pg_catalog, pg_temp"], b"s", True, True, False)
    ]


def test_the_app_matches_through_documents_matching() -> None:
    """The document query carries no bare ``@@`` for the planner to drop the index over."""
    count = str(build_document_query("osprey", DocumentFilters()).count)
    assert "documents_matching" in count
    assert "@@" not in count
