"""Migration round-trip tests against a real ephemeral Postgres 17."""

import asyncio
import re
from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from library import models
from library.extraction.schema import KIND_SLUGS
from library.jobs import _HOUSEHOLD_BACKLOG
from library.models import FTS_EXPRESSION
from tests.conftest import APP_ROLE, SYSTEM_ROLE, alembic_config, create_database, fetch_all

pytestmark = pytest.mark.integration

EXPECTED_TABLES: set[str] = {
    "users",
    "sessions",
    "api_tokens",
    "user_devices",
    "kinds",
    "senders",
    "tags",
    "document_tags",
    "documents",
    "document_chunks",
    "document_pages",
    "ingestion_events",
    "note_versions",
    "ask_threads",
    "ask_turns",
    "projects",
    "document_projects",
    "households",
    "household_memberships",
    "household_settings",
}

PROCRASTINATE_TABLES: set[str] = {
    "procrastinate_jobs",
    "procrastinate_events",
    "procrastinate_periodic_defers",
    "procrastinate_workers",
}

EXPECTED_KIND_SLUGS: set[str] = {
    "invoice",
    "receipt",
    "certificate",
    "utility-bill",
    "parking-ticket",
    "warranty",
    "manual",
    "reference",
    "research",
    "note",
    "letter",
    "contract",
    "ticket",
    "other",
    "quote",
    "tax",
}


async def _fetch_scalars(database_url: str, query: str) -> list[object]:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(query))
            return list(result.scalars())
    finally:
        await engine.dispose()


async def _execute(database_url: str, statements: list[str]) -> None:
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


def _table_names(database_url: str) -> set[str]:
    rows = asyncio.run(
        _fetch_scalars(
            database_url,
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()",
        )
    )
    return {str(row) for row in rows}


#: Who else is connected to the cycle's database, and what each is waiting on.
_ACTIVITY = text(
    """
    SELECT pid, usename, application_name, backend_type, state,
           wait_event_type, wait_event, pg_blocking_pids(pid) AS blocked_by,
           xact_start, left(query, 300) AS query
    FROM pg_stat_activity
    WHERE datname = current_database() AND pid <> pg_backend_pid()
    ORDER BY pid
    """
)

#: The locks those sessions hold or wait for, with relation names resolved.
_LOCKS = text(
    """
    SELECT l.pid, l.locktype, l.mode, l.granted, l.relation::regclass::text AS relation
    FROM pg_locks AS l
    WHERE l.database = (SELECT oid FROM pg_database WHERE datname = current_database())
      AND l.pid <> pg_backend_pid()
    ORDER BY l.pid, l.granted
    """
)


async def _activity_report(database_url: str) -> str:
    """Every other session on ``database_url``'s database and its locks, one per line.

    The cycle deadlocked once in about six full runs (#270): the downgrade's
    ``DROP INDEX`` on ``fx_rates`` met a second connection to the per-test
    database, whose source is unknown, since Alembic uses one. This names it
    the next time.
    """
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            sessions = (await connection.execute(_ACTIVITY)).mappings().all()
            locks = (await connection.execute(_LOCKS)).mappings().all()
    finally:
        await engine.dispose()
    lines = ["pg_stat_activity (other sessions on this database):"]
    lines += [f"  {dict(row)}" for row in sessions] or ["  none"]
    lines.append("pg_locks (held or awaited by those sessions):")
    lines += [f"  {dict(row)}" for row in locks] or ["  none"]
    return "\n".join(lines)


def test_upgrade_downgrade_upgrade_cycle(admin_database_url: str) -> None:
    """upgrade head -> downgrade base -> upgrade head runs clean on an empty database.

    A failure carries a snapshot of the database's other sessions and locks
    (:func:`_activity_report`), taken the moment it failed.
    """
    url = create_database(admin_database_url, "library_migrations")
    config = alembic_config(url)
    try:
        command.upgrade(config, "head")
        tables = _table_names(url)
        assert tables >= EXPECTED_TABLES
        assert tables >= PROCRASTINATE_TABLES

        command.downgrade(config, "base")
        leftover = _table_names(url) - {"alembic_version"}
        assert leftover == set(), f"downgrade base left tables behind: {leftover}"

        command.upgrade(config, "head")
        assert _table_names(url) >= EXPECTED_TABLES | PROCRASTINATE_TABLES
    except Exception as error:
        try:
            error.add_note(asyncio.run(_activity_report(url)))
        except Exception as report_error:  # the report must never mask the failure
            error.add_note(f"activity report failed: {type(report_error).__name__}: {report_error}")
        raise


def test_the_activity_report_names_another_session_and_its_lock(
    admin_database_url: str,
) -> None:
    """The cycle's failure report shows a second connection and the lock it holds."""
    url = create_database(admin_database_url, "library_migrations_report")

    async def hold_a_lock_and_report() -> str:
        engine = create_async_engine(url, poolclass=NullPool)
        try:
            async with engine.connect() as holder:
                await holder.execute(text("CREATE TABLE held (n int)"))
                await holder.commit()  # else the reporter cannot resolve its name
                await holder.execute(text("LOCK TABLE held IN ACCESS EXCLUSIVE MODE"))
                pid = (await holder.execute(text("SELECT pg_backend_pid()"))).scalar_one()
                return f"{pid}\n" + await _activity_report(url)
        finally:
            await engine.dispose()

    pid, report = asyncio.run(hold_a_lock_and_report()).split("\n", 1)
    assert f"'pid': {pid}," in report.split("pg_locks")[0], report
    assert f"'pid': {pid}, 'locktype': 'relation', 'mode': 'AccessExclusiveLock'" in report, report
    assert "'relation': 'held'" in report, report


def test_kinds_seeded(migrated_database_url: str) -> None:
    slugs = asyncio.run(_fetch_scalars(migrated_database_url, "SELECT slug FROM kinds"))
    assert len(slugs) == 16
    assert {str(slug) for slug in slugs} == EXPECTED_KIND_SLUGS


def test_extraction_enum_covers_seeded_kinds(migrated_database_url: str) -> None:
    """The extractor's vocabulary must equal what the migrations actually seed.

    A kind seeded by a migration but missing from ``KIND_SLUGS`` is unreachable:
    the classification prompt never mentions it and the structured-output
    Literal would reject it (this is how ``quote`` went unclassifiable for a
    month). ``POST /api/kinds`` lets users add arbitrary kinds at runtime, so
    the assertion is against a freshly migrated database — the seeded set.
    """
    slugs = asyncio.run(_fetch_scalars(migrated_database_url, "SELECT slug FROM kinds"))
    assert {str(slug) for slug in slugs} == EXPECTED_KIND_SLUGS
    assert set(KIND_SLUGS) == EXPECTED_KIND_SLUGS


def test_new_kinds_seeded(migrated_database_url: str) -> None:
    slugs = asyncio.run(_fetch_scalars(migrated_database_url, "SELECT slug FROM kinds"))
    assert {"reference", "research", "note"} <= {str(slug) for slug in slugs}


def test_fts_indexes_exist(migrated_database_url: str) -> None:
    indexes = asyncio.run(
        _fetch_scalars(
            migrated_database_url,
            "SELECT indexname FROM pg_indexes WHERE tablename = 'documents'",
        )
    )
    names = {str(name) for name in indexes}
    assert "ix_documents_search_vector_nl" in names
    assert "ix_documents_search_vector_en" in names


def test_vector_extension_enabled(migrated_database_url: str) -> None:
    extensions = asyncio.run(
        _fetch_scalars(migrated_database_url, "SELECT extname FROM pg_extension")
    )
    assert "vector" in {str(name) for name in extensions}


# --- Accent folding (#138 / migration 0039) ----------------------------------


def test_unaccent_extension_and_immutable_wrapper_exist(migrated_database_url: str) -> None:
    """0039 installs the extension itself rather than leaving it a manual host
    step: `unaccent` is TRUSTED from PG13 on and the application role owns the
    database, so no superuser is involved. If that ever stops being true this
    fails at migration time rather than as a mysterious search bug."""
    extensions = asyncio.run(
        _fetch_scalars(migrated_database_url, "SELECT extname FROM pg_extension")
    )
    assert "unaccent" in {str(name) for name in extensions}

    functions = asyncio.run(
        _fetch_scalars(
            migrated_database_url,
            "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = 'immutable_unaccent'",
        )
    )
    assert [str(name) for name in functions] == ["immutable_unaccent"]


def test_immutable_unaccent_is_actually_immutable(migrated_database_url: str) -> None:
    """The whole reason the wrapper exists. `unaccent()`'s one-argument form is
    STABLE (it looks the dictionary up at runtime), and Postgres refuses a
    STABLE function in a generated column or an index. Declaring the wrapper
    IMMUTABLE is what makes 0039's generated columns legal — so assert the
    declared volatility rather than trusting that the migration said so."""
    volatility = asyncio.run(
        _fetch_scalars(
            migrated_database_url,
            "SELECT provolatile::text FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = 'immutable_unaccent'",
        )
    )
    assert [str(v) for v in volatility] == ["i"]  # i = immutable


def test_fts_expression_matches_the_generated_columns(migrated_database_url: str) -> None:
    """`library.models.FTS_EXPRESSION` and the migrations are two copies of one
    expression, by necessity — a migration must be frozen at the schema it
    shipped, so it cannot import the constant.

    This closes that gap without a code-to-code comparison that could fail
    open: it reads the definition back out of the LIVE database and compares it
    to the constant the ORM believes in. If a future migration changes one and
    not the other, this goes red.
    """
    rows = fetch_all(
        migrated_database_url,
        "SELECT a.attname, pg_get_expr(d.adbin, d.adrelid) "
        "FROM pg_attrdef d "
        "JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum "
        "WHERE d.adrelid = 'documents'::regclass "
        "AND a.attname IN ('search_vector_nl', 'search_vector_en')",
    )
    found = {str(name): str(expr) for name, expr in rows}
    assert set(found) == {"search_vector_nl", "search_vector_en"}

    for column, config in (("search_vector_nl", "dutch"), ("search_vector_en", "english")):
        rendered = FTS_EXPRESSION.format(config=config)
        # Postgres normalises whitespace and adds its own casts/parens when it
        # stores an expression, so compare on the load-bearing tokens rather
        # than the exact string: the fold must be present, applied to the
        # concatenated source, under the right config.
        expr = found[column]
        assert "immutable_unaccent" in expr, f"{column} is not accent-folded: {expr}"
        assert config in expr
        for source_column in ("title", "summary", "pages_markdown", "ocr_text", "topics"):
            assert source_column in expr, f"{column} lost {source_column}: {expr}"
            assert source_column in rendered


def test_document_chunks_indexes_exist(migrated_database_url: str) -> None:
    indexes = asyncio.run(
        _fetch_scalars(
            migrated_database_url,
            "SELECT indexname FROM pg_indexes WHERE tablename = 'document_chunks'",
        )
    )
    names = {str(name) for name in indexes}
    assert "ix_document_chunks_embedding" in names
    assert "ix_document_chunks_document_id" in names


def test_users_have_preferences_column(migrated_database_url: str) -> None:
    rows = fetch_all(
        migrated_database_url,
        """
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_name = 'users' AND column_name = 'preferences'
        """,
    )
    assert rows == [("preferences", "jsonb", "NO")]


def test_document_chunks_have_page_number_column(migrated_database_url: str) -> None:
    rows = fetch_all(
        migrated_database_url,
        """
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_name = 'document_chunks' AND column_name = 'page_number'
        """,
    )
    assert rows == [("page_number", "integer", "YES")]


def test_documents_have_pages_markdown_column(migrated_database_url: str) -> None:
    """0025 adds a nullable documents.pages_markdown text column."""
    rows = fetch_all(
        migrated_database_url,
        """
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_name = 'documents' AND column_name = 'pages_markdown'
        """,
    )
    assert rows == [("pages_markdown", "text", "YES")]


def test_0025_backfills_pages_markdown_and_fts_from_existing_pages(
    admin_database_url: str,
) -> None:
    """The 0025 backfill fills pages_markdown (and regenerates the FTS vector)
    for rows that already had document_pages BEFORE the migration ran.

    Fresh-DB schema tests migrate an empty database, so the ``string_agg``
    backfill touches zero rows — they cover the destination, not the journey.
    This migrates to 0024, inserts pre-0025-shaped data (pages + thin OCR, no
    mirror column), upgrades to head, and asserts the backfill populated the
    mirror and the search vector.
    """
    url = create_database(admin_database_url, "library_backfill")
    config = alembic_config(url)

    command.upgrade(config, "0024")
    asyncio.run(
        _execute(
            url,
            [
                # Doc 901: thin OCR letterhead + two out-of-order markdown pages.
                "INSERT INTO documents (id, sha256, mime_type, status, source, language, ocr_text) "
                "VALUES (901, 'sha-with-pages', 'application/pdf', 'indexed', 'upload', 'eng', "
                "'ACME Corporation letterhead')",
                "INSERT INTO document_pages (document_id, page_number, markdown, char_count) "
                "VALUES (901, 2, 'Line item widget zorptastic-5501', 99)",
                "INSERT INTO document_pages (document_id, page_number, markdown, char_count) "
                "VALUES (901, 1, 'Invoice header', 99)",
                # Doc 902: OCR body, no pages — the fallback path.
                "INSERT INTO documents (id, sha256, mime_type, status, source, language, ocr_text) "
                "VALUES (902, 'sha-no-pages', 'application/pdf', 'indexed', 'upload', 'eng', "
                "'plain ocr body quixolate-4420')",
            ],
        )
    )

    command.upgrade(config, "head")  # applies 0025 + backfill

    # Doc 901: pages concatenated in page order into the mirror column.
    assert fetch_all(url, "SELECT pages_markdown FROM documents WHERE id = 901") == [
        ("Invoice header\n\nLine item widget zorptastic-5501",)
    ]
    # Doc 902: no pages -> mirror stays NULL (FTS falls back to ocr_text).
    assert fetch_all(url, "SELECT pages_markdown FROM documents WHERE id = 902") == [(None,)]

    # The regenerated FTS vector indexes the backfilled page body (901)...
    from_pages = asyncio.run(
        _fetch_scalars(
            url,
            "SELECT id FROM documents "
            "WHERE search_vector_en @@ websearch_to_tsquery('english', 'zorptastic-5501')",
        )
    )
    assert [int(row) for row in from_pages] == [901]
    # ...and still matches the OCR fallback body (902).
    from_ocr = asyncio.run(
        _fetch_scalars(
            url,
            "SELECT id FROM documents "
            "WHERE search_vector_en @@ websearch_to_tsquery('english', 'quixolate-4420')",
        )
    )
    assert [int(row) for row in from_ocr] == [902]


def test_documents_have_topics_column(migrated_database_url: str) -> None:
    rows = fetch_all(
        migrated_database_url,
        """
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_name = 'documents' AND column_name = 'topics'
        """,
    )
    assert rows == [("topics", "jsonb", "YES")]


def test_ask_turns_has_messages_column(migrated_database_url: str) -> None:
    rows = fetch_all(
        migrated_database_url,
        """
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_name = 'ask_turns' AND column_name = 'messages'
        """,
    )
    assert rows == [("messages", "jsonb", "NO")]


def test_projects_slug_unique_and_archived_at_nullable(migrated_database_url: str) -> None:
    archived = fetch_all(
        migrated_database_url,
        """
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_name = 'projects' AND column_name = 'archived_at'
        """,
    )
    assert archived == [("archived_at", "timestamp with time zone", "YES")]

    unique = fetch_all(
        migrated_database_url,
        """
        SELECT con.conname
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        WHERE rel.relname = 'projects' AND con.contype = 'u'
        """,
    )
    # Unique within the household since 0052, which dropped `uq_projects_slug`.
    assert ("uq_projects_household_id_slug",) in unique
    assert ("uq_projects_slug",) not in unique


def test_document_projects_project_id_index_exists(migrated_database_url: str) -> None:
    indexes = asyncio.run(
        _fetch_scalars(
            migrated_database_url,
            "SELECT indexname FROM pg_indexes WHERE tablename = 'document_projects'",
        )
    )
    assert "ix_document_projects_project_id" in {str(name) for name in indexes}


def test_documents_source_check_allows_note(migrated_database_url: str) -> None:
    rows = fetch_all(
        migrated_database_url,
        """
        SELECT pg_get_constraintdef(con.oid)
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        WHERE rel.relname = 'documents' AND con.conname = 'ck_documents_document_source'
        """,
    )
    assert rows, "documents source CHECK constraint is missing"
    assert "'note'" in rows[0][0]


def test_ask_logs_table_is_gone(migrated_database_url: str) -> None:
    rows = fetch_all(
        migrated_database_url,
        "SELECT tablename FROM pg_tables WHERE tablename = 'ask_logs'",
    )
    assert rows == []


#: The legacy series stack's tables, dropped by 0038. Children first — the order
#: `0038._DROP_ORDER` uses, and the order its `downgrade` reverses.
SERIES_STACK_TABLES: tuple[str, ...] = (
    "authored_series_members",
    "authored_series_suggestions",
    "authored_series_exclusions",
    "authored_series",
    "series_membership_overrides",
    "series_meta_overrides",
    "series_insights",
)


def test_series_stack_tables_are_dropped(migrated_database_url: str) -> None:
    """0038 drops all seven legacy series tables.

    This replaced a guard that asserted `series_membership_overrides` *existed*
    (0015's NULLS-NOT-DISTINCT unique). That guard was kept deliberately through
    the code-deletion PR so the drop could not leak forward early; it inverts
    here, at the migration that actually drops them.
    """
    tables = _table_names(migrated_database_url)
    survivors = sorted(set(SERIES_STACK_TABLES) & tables)
    assert survivors == [], f"series tables survived 0038: {survivors}"
    # Not a vacuous pass: a migrated database is still a populated one.
    assert {"documents", "charts", "spend_lines"} <= tables


#: Everything about the seven tables that the 0037 schema fixes and a rewritten
#: `create_table` can silently get wrong: column types and nullability, server
#: defaults, every constraint's rendered definition (so `NULLS NOT DISTINCT`,
#: `ON DELETE` actions and CHECK bodies are all in scope), and every index.
_SERIES_STACK_SCHEMA_QUERIES: dict[str, str] = {
    # `ordinal_position` is **selected**, not just ordered by: without it in the
    # row, two tables holding the same columns in a different order compare
    # equal, and a reordered `create_table` slips through. `udt_name` and
    # `collation_name` cost nothing and close the same class of gap (a `char(3)`
    # rebuilt as `varchar(3)` shares a `data_type`; a column rebuilt under a
    # different collation reorders text silently).
    "columns": """
        SELECT table_name, ordinal_position, column_name, data_type, udt_name,
               is_nullable, column_default, character_maximum_length,
               numeric_precision, numeric_scale, collation_name
        FROM information_schema.columns
        WHERE table_name = ANY(:tables)
        ORDER BY table_name, ordinal_position
    """,
    "constraints": """
        SELECT rel.relname, con.conname, con.contype, pg_get_constraintdef(con.oid)
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        WHERE rel.relname = ANY(:tables)
        ORDER BY 1, 2
    """,
    "indexes": """
        SELECT tablename, indexname, indexdef
        FROM pg_indexes
        WHERE tablename = ANY(:tables)
        ORDER BY 1, 2
    """,
}


def _series_stack_schema(database_url: str) -> dict[str, list[tuple[object, ...]]]:
    return {
        key: fetch_all(database_url, query, tables=list(SERIES_STACK_TABLES))
        for key, query in _SERIES_STACK_SCHEMA_QUERIES.items()
    }


def test_0038_downgrade_restores_the_seven_tables_empty(admin_database_url: str) -> None:
    """`downgrade` to 0037 restores schema, never rows — and `upgrade` re-drops.

    The point of the reverse is that an older image can boot. What it must not
    do is bring the data back: those rows are gone for good, and only a database
    backup returns them. Schema *fidelity* is
    `test_0038_downgrade_restores_the_exact_0037_schema` below; this is the
    round-trip and the emptiness.
    """
    url = create_database(admin_database_url, "library_drop_series")
    config = alembic_config(url)

    command.upgrade(config, "head")
    assert set(SERIES_STACK_TABLES) & _table_names(url) == set()

    command.downgrade(config, "0037")
    missing = sorted(set(SERIES_STACK_TABLES) - _table_names(url))
    assert missing == [], f"downgrade did not restore: {missing}"

    for table in SERIES_STACK_TABLES:
        assert fetch_all(url, f"SELECT count(*) FROM {table}")[0][0] == 0, (
            f"{table} came back non-empty — downgrade restores schema, not rows"
        )

    command.upgrade(config, "head")
    assert set(SERIES_STACK_TABLES) & _table_names(url) == set()


def test_0038_downgrade_restores_the_exact_0037_schema(admin_database_url: str) -> None:
    """The recreated tables must equal the ones 0038 dropped, not resemble them.

    0038's `downgrade` is a hand-written mirror of six migrations' `create_table`
    calls (0009, 0015, 0018, 0019, 0021, 0029) — the kind of transcription where
    a lost `postgresql_nulls_not_distinct`, a forgotten `ON DELETE CASCADE`, one
    of the three columns 0029 added later, or 0021's state CHECK all vanish
    silently and only surface when an older image runs against the result. So
    rather than assert the handful of properties one remembers to name, this
    migrates a second database to 0037 directly and diffs the two schemas.

    Both sides come from the migrations themselves, so neither can drift into
    agreement: the left is the schema 0038 actually removed.
    """
    original = create_database(admin_database_url, "library_series_at_0037")
    command.upgrade(alembic_config(original), "0037")

    roundtrip = create_database(admin_database_url, "library_series_roundtrip")
    config = alembic_config(roundtrip)
    command.upgrade(config, "0038")
    command.downgrade(config, "0037")

    before, after = _series_stack_schema(original), _series_stack_schema(roundtrip)
    for key in _SERIES_STACK_SCHEMA_QUERIES:
        assert before[key], f"no {key} found at 0037 — the diff would pass vacuously"
        assert after[key] == before[key], (
            f"{key} differ after the downgrade\n"
            f"lost: {[row for row in before[key] if row not in after[key]]}\n"
            f"gained: {[row for row in after[key] if row not in before[key]]}"
        )


def test_recipients_table_and_john_seeded(migrated_database_url: str) -> None:
    """0016 adds the recipients lookup table and seeds a "John" row."""
    cols = fetch_all(
        migrated_database_url,
        """
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_name = 'recipients'
        ORDER BY column_name
        """,
    )
    names = {name for name, _ in cols}
    assert {"id", "name", "created_at"} <= names
    unique = fetch_all(
        migrated_database_url,
        """
        SELECT con.conname
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        WHERE rel.relname = 'recipients' AND con.contype = 'u'
        """,
    )
    # Unique within the household since 0052, which dropped `uq_recipients_name`.
    assert ("uq_recipients_household_id_name",) in unique
    assert ("uq_recipients_name",) not in unique
    recipient_names = {
        str(name)
        for name in asyncio.run(
            _fetch_scalars(migrated_database_url, "SELECT name FROM recipients")
        )
    }
    assert "John" in recipient_names


def test_documents_have_recipient_id_column_and_index(migrated_database_url: str) -> None:
    """0016 adds a nullable documents.recipient_id FK plus its index."""
    rows = fetch_all(
        migrated_database_url,
        """
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_name = 'documents' AND column_name = 'recipient_id'
        """,
    )
    assert rows == [("recipient_id", "integer", "YES")]
    indexes = asyncio.run(
        _fetch_scalars(
            migrated_database_url,
            "SELECT indexname FROM pg_indexes WHERE tablename = 'documents'",
        )
    )
    assert "ix_documents_recipient_id" in {str(name) for name in indexes}


def test_email_selection_traces_table_exists(migrated_database_url: str) -> None:
    """0027 adds the durable per-email skip-audit table plus its created_at index."""
    cols = fetch_all(
        migrated_database_url,
        """
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_name = 'email_selection_traces'
        ORDER BY column_name
        """,
    )
    by_name = {name: (data_type, nullable) for name, data_type, nullable in cols}
    assert by_name == {
        "id": ("bigint", "NO"),
        "message_id": ("text", "YES"),
        "subject": ("text", "YES"),
        "from_address": ("text", "YES"),
        "decisions": ("jsonb", "NO"),
        "created_at": ("timestamp with time zone", "NO"),
        # 0046.
        "household_id": ("bigint", "NO"),
    }
    indexes = asyncio.run(
        _fetch_scalars(
            migrated_database_url,
            "SELECT indexname FROM pg_indexes WHERE tablename = 'email_selection_traces'",
        )
    )
    assert "ix_email_selection_traces_created_at" in {str(name) for name in indexes}


def test_fx_rates_table_seeded(migrated_database_url: str) -> None:
    """0015 adds fx_rates and seeds a researched historical snapshot."""
    cols = fetch_all(
        migrated_database_url,
        """
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_name = 'fx_rates'
        ORDER BY column_name
        """,
    )
    names = {name for name, _ in cols}
    assert {"id", "currency", "as_of", "rate_to_base"} <= names
    count = fetch_all(migrated_database_url, "SELECT count(*) FROM fx_rates")[0][0]
    assert count > 0
    currencies = {
        row[0] for row in fetch_all(migrated_database_url, "SELECT DISTINCT currency FROM fx_rates")
    }
    assert {"EUR", "GBP"} <= currencies


def test_check_constraint_names_match_the_naming_convention(
    migrated_database_url: str,
) -> None:
    """`sa.CheckConstraint(name=...)` is substituted *into* the "ck" naming
    convention's `%(constraint_name)s` token, not used verbatim: passing an
    already-prefixed name (`ck_charts_default_grain`) doubles the prefix in
    the live database (`ck_charts_ck_charts_default_grain`). 0035 and 0036
    pass the convention-relative suffix instead — this pins the actual
    database-side names so a future CHECK doesn't repeat the doubling."""
    checks = fetch_all(
        migrated_database_url,
        """
        SELECT rel.relname, con.conname
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        WHERE con.contype = 'c'
          AND rel.relname IN ('charts', 'spend_lines')
        """,
    )
    by_table = dict(checks)
    assert by_table["charts"] == "ck_charts_default_grain"
    assert by_table["spend_lines"] == "ck_spend_lines_origin"


#: `spend_facts` as Postgres stores it: its columns with their types, and the
#: deparsed definition. `pg_get_viewdef` normalises whitespace and drops
#: comments, so equal definitions compare equal however the SQL was written.
_SPEND_FACTS_COLUMNS = """
SELECT column_name, data_type, ordinal_position
FROM information_schema.columns
WHERE table_name = 'spend_facts'
ORDER BY ordinal_position
"""
_SPEND_FACTS_VIEWDEF = "SELECT pg_get_viewdef('spend_facts'::regclass, true)"


def test_0041_downgrade_restores_the_exact_0040_view(admin_database_url: str) -> None:
    """0041 replaces `spend_facts`, and its downgrade carries a copy of 0035's
    SQL. A copy can drift from what it copied, so rather than assert a few
    remembered properties this diffs the downgraded view against a database
    migrated straight to 0040, then upgrades again.

    The head side is asserted too: 0041 keeps every 0040 column, in its place,
    and adds exactly `label_conflict` and `twin_labels` after them."""
    original = create_database(admin_database_url, "library_spend_facts_at_0040")
    command.upgrade(alembic_config(original), "0040")

    roundtrip = create_database(admin_database_url, "library_spend_facts_roundtrip")
    config = alembic_config(roundtrip)
    command.upgrade(config, "0041")
    at_0041 = fetch_all(roundtrip, _SPEND_FACTS_COLUMNS)
    command.downgrade(config, "0040")

    before = fetch_all(original, _SPEND_FACTS_COLUMNS)
    assert before, "no spend_facts at 0040; the diff would pass vacuously"
    assert fetch_all(roundtrip, _SPEND_FACTS_COLUMNS) == before
    assert fetch_all(roundtrip, _SPEND_FACTS_VIEWDEF) == fetch_all(original, _SPEND_FACTS_VIEWDEF)

    assert at_0041[: len(before)] == before
    assert [(name, kind) for name, kind, _ in at_0041[len(before) :]] == [
        ("label_conflict", "boolean"),
        ("twin_labels", "ARRAY"),
    ]

    # To 0041, not head: 0042 appends `twin_rank`, which its own test pins.
    command.upgrade(config, "0041")
    assert fetch_all(roundtrip, _SPEND_FACTS_COLUMNS) == at_0041


def test_0042_adds_twin_rank_and_its_downgrade_restores_the_exact_0041_view(
    admin_database_url: str,
) -> None:
    """0042 appends `twin_rank` (the view's twin order, a `row_number()`, so
    `bigint`) after every 0041 column, and its downgrade carries a copy of
    0041's SQL. Run 0041 -> 0042 -> 0041 -> 0042 and diff each side against a
    database migrated straight to 0041, so a drifted copy or a moved column
    goes red rather than a remembered property passing."""
    original = create_database(admin_database_url, "library_spend_facts_at_0041")
    command.upgrade(alembic_config(original), "0041")
    before = fetch_all(original, _SPEND_FACTS_COLUMNS)
    assert before, "no spend_facts at 0041; the diff would pass vacuously"

    roundtrip = create_database(admin_database_url, "library_spend_facts_roundtrip_0042")
    config = alembic_config(roundtrip)
    command.upgrade(config, "0042")
    at_0042 = fetch_all(roundtrip, _SPEND_FACTS_COLUMNS)
    viewdef_0042 = fetch_all(roundtrip, _SPEND_FACTS_VIEWDEF)
    assert at_0042[: len(before)] == before
    assert [(name, kind) for name, kind, _ in at_0042[len(before) :]] == [("twin_rank", "bigint")]

    command.downgrade(config, "0041")
    assert fetch_all(roundtrip, _SPEND_FACTS_COLUMNS) == before
    assert fetch_all(roundtrip, _SPEND_FACTS_VIEWDEF) == fetch_all(original, _SPEND_FACTS_VIEWDEF)

    command.upgrade(config, "0042")
    assert fetch_all(roundtrip, _SPEND_FACTS_COLUMNS) == at_0042
    assert fetch_all(roundtrip, _SPEND_FACTS_VIEWDEF) == viewdef_0042


#: The three money views, as Postgres stores them: each one's columns, deparsed
#: definition and options (``security_invoker``).
_MONEY_VIEWS: tuple[str, ...] = ("payment_edges", "payments", "spend_facts")
_VIEW_STATE = """
SELECT c.relname, c.reloptions, pg_get_viewdef(c.oid, true),
       ARRAY(SELECT a.attname || ' ' || format_type(a.atttypid, a.atttypmod)
             FROM pg_attribute a
             WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
             ORDER BY a.attnum)
FROM pg_class c
WHERE c.relnamespace = CAST('public' AS regnamespace) AND c.relkind = 'v'
ORDER BY c.relname
"""
#: The chart-name uniques: the instance-wide one 0051 drops and its replacement.
_CHART_NAME_UNIQUES = """
SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint
WHERE conrelid = CAST('charts' AS regclass) AND contype = 'u'
ORDER BY conname
"""


def _money_state(url: str) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
    return fetch_all(url, _VIEW_STATE), fetch_all(url, _CHART_NAME_UNIQUES)


def test_0051_round_trip_restores_the_0050_views_and_chart_name_unique(
    admin_database_url: str,
) -> None:
    """0051 -> 0050 -> 0051, twice. The downgrade must give back exactly what a
    database migrated straight to 0050 has: the three views' columns, bodies
    and ``security_invoker``, and ``uq_charts_name``. The upgrade must give
    back exactly what the first upgrade made: each view with ``household_id``
    last and still ``security_invoker``, and no instance-wide chart-name
    unique beside the per-household one."""
    original = create_database(admin_database_url, "library_money_views_at_0050")
    command.upgrade(alembic_config(original), "0050")
    at_0050 = _money_state(original)
    views_0050, uniques_0050 = at_0050
    assert [row[0] for row in views_0050] == sorted(_MONEY_VIEWS)
    assert all(row[1] == ["security_invoker=true"] for row in views_0050), views_0050
    assert [row[0] for row in uniques_0050] == ["uq_charts_household_id_name", "uq_charts_name"]

    roundtrip = create_database(admin_database_url, "library_money_views_roundtrip")
    config = alembic_config(roundtrip)
    command.upgrade(config, "0051")
    at_0051 = _money_state(roundtrip)
    views_0051, uniques_0051 = at_0051
    assert [row[0] for row in views_0051] == sorted(_MONEY_VIEWS)
    for name, options, definition, columns in views_0051:
        assert options == ["security_invoker=true"], name
        assert list(columns)[-1] == "household_id bigint", (name, columns)
        assert "app_household_id()" in str(definition), name
    # Every 0050 column keeps its name, type and place.
    for before, after in zip(views_0050, views_0051, strict=True):
        assert list(after[3])[:-1] == list(before[3]), before[0]
    assert [row[0] for row in uniques_0051] == ["uq_charts_household_id_name"]

    for _ in range(2):
        command.downgrade(config, "0050")
        assert _money_state(roundtrip) == at_0050
        command.upgrade(config, "0051")
        assert _money_state(roundtrip) == at_0051


def test_0051_refuses_to_drop_the_chart_name_unique_without_its_replacement(
    admin_database_url: str,
) -> None:
    """With no per-household unique beside it, dropping ``uq_charts_name`` would
    leave a chart's name unique nowhere: the upgrade refuses and changes nothing."""
    url = create_database(admin_database_url, "library_money_views_guard")
    config = alembic_config(url)
    command.upgrade(config, "0050")
    asyncio.run(_execute(url, ["ALTER TABLE charts DROP CONSTRAINT uq_charts_household_id_name"]))

    with pytest.raises(RuntimeError, match="uq_charts_household_id_name"):
        command.upgrade(config, "0051")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0050",)]
    assert [row[0] for row in fetch_all(url, _CHART_NAME_UNIQUES)] == ["uq_charts_name"]


def test_0051_downgrade_fails_once_two_households_share_a_chart_name(
    admin_database_url: str,
) -> None:
    """The way back is closed once two households each save a chart of the same
    name: the downgrade cannot recreate ``uq_charts_name`` and changes nothing."""
    url = create_database(admin_database_url, "library_money_views_shared")
    config = alembic_config(url)
    command.upgrade(config, "0051")
    chart = (
        "INSERT INTO charts (household_id, name, question_text, rule, display_currency) "
        "VALUES ({h}, 'Groceries', 'q', CAST('{{}}' AS jsonb), 'EUR')"
    )
    asyncio.run(
        _execute(
            url,
            [
                "INSERT INTO households (id, name) VALUES (2, 'second')",
                chart.format(h=1),
                chart.format(h=2),
            ],
        )
    )

    with pytest.raises(IntegrityError, match="uq_charts_name"):
        command.downgrade(config, "0050")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0051",)]
    assert fetch_all(url, "SELECT household_id, name FROM charts ORDER BY household_id") == [
        (1, "Groceries"),
        (2, "Groceries"),
    ]


#: The seven instance-wide uniques 0052 drops: ``(name, table, column)``.
_TAXONOMY_UNIQUES: tuple[tuple[str, str, str], ...] = (
    ("uq_senders_name", "senders", "name"),
    ("uq_recipients_name", "recipients", "name"),
    ("uq_tags_slug", "tags", "slug"),
    ("uq_kinds_slug", "kinds", "slug"),
    ("uq_projects_slug", "projects", "slug"),
    ("uq_matters_slug", "matters", "slug"),
    ("facets_key", "facets", "key"),
)

#: Every unique constraint on the seven taxonomy tables, with its definition.
_TAXONOMY_UNIQUES_STATE = """
SELECT rel.relname, con.conname, pg_get_constraintdef(con.oid)
FROM pg_constraint con JOIN pg_class rel ON rel.oid = con.conrelid
WHERE con.contype = 'u'
  AND rel.relname IN ('senders', 'recipients', 'tags', 'kinds', 'projects', 'matters', 'facets')
ORDER BY rel.relname, con.conname
"""


def test_0052_round_trip_restores_the_taxonomy_uniques(admin_database_url: str) -> None:
    """0052 -> 0051 -> 0052, twice. The upgrade leaves the per-household uniques
    alone on the seven taxonomy tables; the downgrade gives back exactly what a
    database migrated straight to 0051 has, the seven instance-wide uniques with
    their names and definitions."""
    original = create_database(admin_database_url, "library_taxonomy_at_0051")
    command.upgrade(alembic_config(original), "0051")
    at_0051 = fetch_all(original, _TAXONOMY_UNIQUES_STATE)
    names_0051 = {row[1] for row in at_0051}
    for name, table, column in _TAXONOMY_UNIQUES:
        assert (table, name, f"UNIQUE ({column})") in at_0051, name

    roundtrip = create_database(admin_database_url, "library_taxonomy_roundtrip")
    config = alembic_config(roundtrip)
    command.upgrade(config, "0052")
    at_0052 = fetch_all(roundtrip, _TAXONOMY_UNIQUES_STATE)
    dropped = {name for name, _, _ in _TAXONOMY_UNIQUES}
    assert {row[1] for row in at_0052} == names_0051 - dropped
    replacements = {f"uq_{table}_household_id_{column}" for _, table, column in _TAXONOMY_UNIQUES}
    assert {(row[0], row[2]) for row in at_0052 if row[1] in replacements} == {
        (table, f"UNIQUE (household_id, {column})") for _, table, column in _TAXONOMY_UNIQUES
    }

    for _ in range(2):
        command.downgrade(config, "0051")
        assert fetch_all(roundtrip, _TAXONOMY_UNIQUES_STATE) == at_0051
        command.upgrade(config, "0052")
        assert fetch_all(roundtrip, _TAXONOMY_UNIQUES_STATE) == at_0052


@pytest.mark.parametrize(
    ("table", "replacement"),
    [
        ("kinds", "uq_kinds_household_id_slug"),
        ("facets", "uq_facets_household_id_key"),
        ("recipients", "uq_recipients_household_id_name"),
    ],
)
def test_0052_refuses_to_drop_a_taxonomy_unique_without_its_replacement(
    admin_database_url: str, table: str, replacement: str
) -> None:
    """With a per-household unique missing, dropping the instance-wide one beside
    it would leave the name unique nowhere: the upgrade refuses, names the
    missing one, and drops none of the seven."""
    url = create_database(admin_database_url, f"library_taxonomy_guard_{table}")
    config = alembic_config(url)
    command.upgrade(config, "0051")
    asyncio.run(_execute(url, [f"ALTER TABLE {table} DROP CONSTRAINT {replacement}"]))

    with pytest.raises(RuntimeError, match=replacement):
        command.upgrade(config, "0052")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0051",)]
    names = {row[1] for row in fetch_all(url, _TAXONOMY_UNIQUES_STATE)}
    assert {name for name, _, _ in _TAXONOMY_UNIQUES} <= names


@pytest.mark.parametrize(
    ("shared", "unique"),
    [
        ("INSERT INTO senders (household_id, name) VALUES ({h}, 'Twin Energy Co')", "senders"),
        (
            "INSERT INTO kinds (household_id, slug, name) VALUES ({h}, 'invoice', 'Invoice')",
            "kinds",
        ),
        ("INSERT INTO facets (household_id, key, label) VALUES ({h}, 'category', 'C')", "facets"),
    ],
)
def test_0052_downgrade_fails_once_two_households_share_a_value(
    admin_database_url: str, shared: str, unique: str
) -> None:
    """The way back is closed once two households hold the same name, slug or
    key: the downgrade cannot recreate the instance-wide unique, and nothing
    changes. A second household seeded with the default kinds is already such
    a pair (``invoice``, which household 1 has from 0001)."""
    url = create_database(admin_database_url, f"library_taxonomy_shared_{unique}")
    config = alembic_config(url)
    command.upgrade(config, "0052")
    statements = ["INSERT INTO households (id, name) VALUES (2, 'second')"]
    if unique != "kinds":
        statements.append(shared.format(h=1))
    statements.append(shared.format(h=2))
    asyncio.run(_execute(url, statements))
    before = fetch_all(url, _TAXONOMY_UNIQUES_STATE)

    with pytest.raises(IntegrityError, match="could not create unique index"):
        command.downgrade(config, "0051")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0052",)]
    assert fetch_all(url, _TAXONOMY_UNIQUES_STATE) == before


# The release that added the subscription backend (#76) merged at this instant;
# every earlier turn can only have been answered by the Messages API.
_SETTING_SAVED = "2026-08-20 17:08:02+00"
_TURN_TIMES = {
    "before_release": "2026-08-20 14:12:59+00",
    "at_release": "2026-08-20 14:13:00+00",
    "before_setting": "2026-08-20 17:08:01+00",
    "at_setting": _SETTING_SAVED,
    "later": "2026-11-07 17:00:00+00",
}
_ACCOUNTING_COLUMNS = (
    "backend",
    "fresh_input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "model_calls",
)


@pytest.mark.parametrize(
    ("stored", "after_setting"),
    [
        ('"subscription"', "subscription"),
        ('"api"', "api"),
        # An unrecognised value makes resolve_backend fall back to the
        # environment default, which the database cannot see.
        ('"bogus"', None),
        (None, None),
    ],
)
def test_0043_backfills_backend_only_where_the_history_proves_it(
    admin_database_url: str, stored: str | None, after_setting: str | None
) -> None:
    """0043 adds the per-turn accounting columns and fills ``backend`` for old
    turns: ``api`` before the subscription release, the stored setting's value
    from the moment it was last saved (every save moves ``updated_at``), and
    null where nothing proves which backend answered. Runs 0042 -> 0043 -> 0042
    -> 0043 so a downgrade that leaves a column behind goes red."""
    suffix = (stored or "none").strip('"')
    url = create_database(admin_database_url, f"library_backfill_backend_{suffix}")
    config = alembic_config(url)
    command.upgrade(config, "0042")
    statements = ["INSERT INTO ask_threads (id, title) VALUES (1, 't')"]
    for i, (label, at) in enumerate(_TURN_TIMES.items(), start=1):
        statements.append(
            "INSERT INTO ask_turns (id, thread_id, query, answer, model, input_tokens, "
            "output_tokens, cost_usd, created_at) "
            f"VALUES ({i}, 1, '{label}', 'a', 'm', 100, 10, 0.01, '{at}')"
        )
    if stored is not None:
        statements.append(
            "INSERT INTO instance_settings (key, value, updated_at) "
            f"VALUES ('llm_backend.ask', '{stored}', '{_SETTING_SAVED}')"
        )
    asyncio.run(_execute(url, statements))

    expected = {
        "before_release": "api",
        "at_release": None,
        "before_setting": None,
        "at_setting": after_setting,
        "later": after_setting,
    }
    listed = ", ".join(f"'{c}'" for c in _ACCOUNTING_COLUMNS)
    present = (
        "SELECT column_name FROM information_schema.columns "
        f"WHERE table_name = 'ask_turns' AND column_name IN ({listed})"
    )
    for _ in range(2):
        command.upgrade(config, "0043")
        rows = fetch_all(
            url, f"SELECT query, {', '.join(_ACCOUNTING_COLUMNS)} FROM ask_turns ORDER BY id"
        )
        assert {row[0]: row[1] for row in rows} == expected
        # The token split and call count were never recorded for old turns.
        assert {row[2:] for row in rows} == {(None, None, None, None)}
        command.downgrade(config, "0042")
        assert fetch_all(url, present) == []


#: What 0045 grants, read from the catalog: per role, whether it can log in,
#: bypass RLS, write `documents`, use its id sequence and maintain it, and how
#: many default-privilege entries (tables, sequences) name it.
_ROLE_STATE = """
SELECT r.rolname, r.rolcanlogin, r.rolbypassrls,
       has_table_privilege(r.oid, 'documents', 'INSERT'),
       has_sequence_privilege(r.oid, 'documents_id_seq', 'USAGE'),
       has_table_privilege(r.oid, 'documents', 'MAINTAIN'),
       (SELECT count(DISTINCT d.oid) FROM pg_default_acl d, aclexplode(d.defaclacl) a
        WHERE a.grantee = r.oid)
FROM pg_roles r WHERE r.rolname IN ('library_app', 'library_system') ORDER BY r.rolname
"""


def test_0045_roles_survive_a_downgrade_and_the_upgrade_reuses_them(
    admin_database_url: str, migrated_database_url: str
) -> None:
    """Roles belong to the cluster, not the database, so the downgrade only
    revokes, and the next upgrade finds the roles already there.

    They already exist when this runs: ``migrated_database_url`` migrated
    another database in this container and gave both roles a login, as an
    operator would. Re-running 0045 must keep that login.
    """
    url = create_database(admin_database_url, "library_roles_cycle")
    config = alembic_config(url)
    granted = [
        (APP_ROLE, True, False, True, True, True, 2),
        (SYSTEM_ROLE, True, True, True, True, True, 2),
    ]

    command.upgrade(config, "head")
    assert fetch_all(url, _ROLE_STATE) == granted

    command.downgrade(config, "0044")
    assert fetch_all(url, _ROLE_STATE) == [
        (APP_ROLE, True, False, False, False, False, 0),
        (SYSTEM_ROLE, True, True, False, False, False, 0),
    ]

    command.upgrade(config, "head")
    assert fetch_all(url, _ROLE_STATE) == granted


# --- Households and the tenant column (0046) ---------------------------------

#: The tables 0046 gives `household_id NOT NULL DEFAULT 1`: every table that
#: holds a household's data. Written out here rather than read from
#: `library.models.TENANT_TABLES`, so the migration is checked against a list of
#: its own; `test_tenant_tables_match_the_catalog` checks the model's constant
#: against the database.
_TENANT_COLUMN_TABLES: tuple[str, ...] = (
    "documents",
    "document_chunks",
    "document_pages",
    "document_comments",
    "ingestion_events",
    "note_versions",
    "document_tags",
    "document_projects",
    "document_matters",
    "document_labels",
    "spend_lines",
    "line_labels",
    "payment_overrides",
    "facet_value_suggestions",
    "senders",
    "recipients",
    "kinds",
    "tags",
    "projects",
    "matters",
    "facets",
    "facet_values",
    "facet_value_aliases",
    "charts",
    "held_emails",
    "email_selection_traces",
    "ask_threads",
    "ask_turns",
    "saved_views",
)

#: The parents later composite keys point at, each with `UNIQUE (household_id, id)`.
_HOUSEHOLD_PARENTS: tuple[str, ...] = (
    "documents",
    "senders",
    "recipients",
    "kinds",
    "tags",
    "projects",
    "matters",
    "facets",
    "facet_values",
    "spend_lines",
    "document_comments",
    "ask_threads",
)

_HOUSEHOLD_TABLES: frozenset[str] = frozenset(
    {"households", "household_memberships", "household_settings"}
)

#: A pre-0046 database with rows in every tenant table, rows that point at each
#: other, users with and without admin, and a session, an API token and an OAuth
#: grant. Ids are fixed so the assertions can name them.
_DIRTY_ROWS_AT_0045: tuple[str, ...] = (
    "INSERT INTO users (id, username, password_hash, display_name, is_admin, is_active) VALUES "
    "(501, 'probe-admin', 'x', '', true, true), "
    "(502, 'probe-member', 'x', '', false, true), "
    "(503, 'probe-disabled-admin', 'x', '', true, false)",
    "INSERT INTO sessions (id, token_hash, user_id, expires_at) "
    "VALUES (601, 'session-hash', 501, now() + interval '1 day')",
    "INSERT INTO api_tokens (id, user_id, name, token_hash) VALUES (602, 502, 't', 'token-hash')",
    "INSERT INTO oauth_clients (client_id, client_info) VALUES ('probe-client', '{}')",
    "INSERT INTO oauth_grants (id, user_id, client_id) VALUES (603, 501, 'probe-client')",
    "INSERT INTO senders (id, name) VALUES (701, 'Probe Sender')",
    "INSERT INTO recipients (id, name, user_id) VALUES (702, 'Probe Recipient', 502)",
    "INSERT INTO kinds (id, slug, name) VALUES (703, 'probe-kind', 'Probe kind')",
    "INSERT INTO tags (id, slug, name) VALUES (704, 'probe-tag', 'Probe tag')",
    "INSERT INTO projects (id, slug, name) VALUES (705, 'probe-project', 'Probe project')",
    "INSERT INTO matters (id, slug, name) VALUES (706, 'probe-matter', 'Probe matter')",
    "INSERT INTO facets (id, key, label) VALUES (707, 'probe-facet', 'Probe facet')",
    "INSERT INTO facet_values (id, facet_id, key, label) VALUES (708, 707, 'v', 'V')",
    "INSERT INTO facet_value_aliases (facet_value_id, alias) VALUES (708, 'vee')",
    "INSERT INTO documents (id, sha256, mime_type, source, uploader_id, sender_id, "
    "recipient_id, kind_id, amount_total, currency) VALUES "
    "(801, 'probe-sha-1', 'application/pdf', 'upload', 502, 701, 702, 703, 10.00, 'EUR'), "
    "(802, 'probe-sha-2', 'application/pdf', 'note', 501, 701, NULL, NULL, NULL, NULL)",
    "INSERT INTO document_comments (id, document_id, author_id, body) VALUES (811, 801, 502, 'c')",
    "INSERT INTO document_chunks (id, document_id, chunk_index, text, embedding, comment_id) "
    "VALUES (812, 801, 1, 'chunk', CAST(array_fill(0.1, ARRAY[1024]) AS vector), 811)",
    "INSERT INTO document_pages (document_id, page_number, markdown, char_count) "
    "VALUES (801, 1, 'page', 4)",
    "INSERT INTO ingestion_events (id, document_id, event) VALUES (813, 801, 'received')",
    "INSERT INTO note_versions (id, document_id, version_no, body) VALUES (814, 802, 1, 'v1')",
    "INSERT INTO document_tags (document_id, tag_id) VALUES (801, 704)",
    "INSERT INTO document_projects (document_id, project_id) VALUES (801, 705)",
    "INSERT INTO document_matters (document_id, matter_id) VALUES (801, 706)",
    "INSERT INTO document_labels (document_id, facet_id, facet_value_id) VALUES (801, 707, 708)",
    "INSERT INTO spend_lines (id, document_id, amount) VALUES (815, 801, 10.00)",
    "INSERT INTO line_labels (line_id, facet_id, facet_value_id) VALUES (815, 707, 708)",
    "INSERT INTO payment_overrides (id, kind, doc_a, doc_b) VALUES (816, 'SPLIT', 801, 802)",
    "INSERT INTO facet_value_suggestions (id, facet_id, document_id, suggested_label, reason) "
    "VALUES (817, 707, 801, 'w', 'r')",
    "INSERT INTO charts (id, name, question_text, rule, display_currency) "
    "VALUES (818, 'probe chart', 'q', '{}', 'EUR')",
    "INSERT INTO held_emails (id, verdict, imap_folder, owner_id) "
    "VALUES (819, 'llm_hold', 'INBOX', 502)",
    "INSERT INTO email_selection_traces (id, decisions) VALUES (820, '[]')",
    "INSERT INTO ask_threads (id, user_id, title) VALUES (821, 502, 't')",
    "INSERT INTO ask_turns (id, thread_id, query, answer, model, input_tokens, output_tokens, "
    "cost_usd) VALUES (822, 821, 'q', 'a', 'm', 1, 1, 0.0)",
    "INSERT INTO saved_views (id, user_id, name) VALUES (823, 502, 'v')",
)

#: Rows that point at each other, read back by their keys. Equal before 0046,
#: after it, after its downgrade and after the second upgrade.
_REFERENCES = """
SELECT d.id, d.sender_id, d.recipient_id, d.kind_id, d.uploader_id,
       c.comment_id, l.id, ll.facet_value_id, t.thread_id, r.user_id
FROM documents d
JOIN document_chunks c ON c.document_id = d.id
JOIN spend_lines l ON l.document_id = d.id
JOIN line_labels ll ON ll.line_id = l.id
JOIN recipients r ON r.id = d.recipient_id
CROSS JOIN ask_turns t
WHERE d.id = 801
"""


def _row_counts(url: str) -> dict[str, int]:
    tables = (*_TENANT_COLUMN_TABLES, "users", "sessions", "api_tokens", "oauth_grants")
    return {table: int(fetch_all(url, f"SELECT count(*) FROM {table}")[0][0]) for table in tables}


def _columns_named(url: str, column: str) -> set[str]:
    rows = fetch_all(
        url,
        "SELECT table_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND column_name = :column",
        column=column,
    )
    return {str(row[0]) for row in rows}


def _dirty_database_at_0045(admin_database_url: str, name: str) -> str:
    url = create_database(admin_database_url, name)
    command.upgrade(alembic_config(url), "0045")
    asyncio.run(_execute(url, list(_DIRTY_ROWS_AT_0045)))
    return url


def _assert_everything_is_in_household_1(url: str) -> None:
    """Every tenant row is in household 1, the only household, and the next is 2."""
    assert fetch_all(url, "SELECT id FROM households") == [(1,)]
    for table in _TENANT_COLUMN_TABLES:
        rows = fetch_all(url, f"SELECT DISTINCT household_id FROM {table}")
        assert rows == [(1,)], f"{table}: {rows}"
    assert fetch_all(
        url,
        "SELECT (SELECT active_household_id FROM sessions WHERE id = 601), "
        "(SELECT household_id FROM api_tokens WHERE id = 602), "
        "(SELECT household_id FROM oauth_grants WHERE id = 603)",
    ) == [(1, 1, 1)]
    # The identity hands out 2 next: household 1 went in with an explicit id,
    # and without the setval this insert would collide with it.
    asyncio.run(_execute(url, ["INSERT INTO households (name) VALUES ('probe')"]))
    assert fetch_all(url, "SELECT id FROM households ORDER BY id") == [(1,), (2,)]
    asyncio.run(_execute(url, ["DELETE FROM households WHERE id = 2"]))


def test_0046_backfills_a_membership_for_every_user_by_admin_bit(
    admin_database_url: str,
) -> None:
    """Admins become owners and everyone else a member, active or not."""
    url = _dirty_database_at_0045(admin_database_url, "library_households_backfill")
    command.upgrade(alembic_config(url), "0046")

    rows = fetch_all(
        url,
        "SELECT household_id, user_id, role FROM household_memberships ORDER BY user_id",
    )
    assert rows == [(1, 501, "owner"), (1, 502, "member"), (1, 503, "owner")]


def test_0046_upgrade_downgrade_upgrade_keeps_every_row(admin_database_url: str) -> None:
    """0045 -> 0046 -> 0045 -> 0046 on a database already holding data.

    Every tenant row lands in household 1, rows that point at each other still
    do, and the downgrade takes away exactly what 0046 added and no row.
    """
    url = _dirty_database_at_0045(admin_database_url, "library_households_cycle")
    config = alembic_config(url)
    counts = _row_counts(url)
    references = fetch_all(url, _REFERENCES)
    assert len(references) == 1 and None not in references[0]
    assert all(count > 0 for count in counts.values()), counts

    for _ in range(2):
        command.upgrade(config, "0046")
        _assert_everything_is_in_household_1(url)
        assert _row_counts(url) == counts
        assert fetch_all(url, _REFERENCES) == references
        assert len(fetch_all(url, "SELECT 1 FROM household_memberships")) == 3

        command.downgrade(config, "0045")
        assert _table_names(url) & _HOUSEHOLD_TABLES == set()
        assert _columns_named(url, "household_id") == set()
        assert _columns_named(url, "active_household_id") == set()
        assert _row_counts(url) == counts
        assert fetch_all(url, _REFERENCES) == references


#: Every constraint that names `households`, and every `UNIQUE (household_id, id)`.
_TENANCY_CONSTRAINTS = """
SELECT conrelid::regclass::text, conname, CAST(contype AS text), CAST(confdeltype AS text),
       pg_get_constraintdef(oid)
FROM pg_constraint
WHERE connamespace = 'public'::regnamespace
  AND (confrelid = 'households'::regclass OR conname LIKE '%household_id_id')
"""


def test_0046_names_every_constraint_it_adds(migrated_database_url: str) -> None:
    """Later migrations reference these by name, so the names are pinned.

    ``confdeltype``: ``r`` RESTRICT, ``c`` CASCADE, ``n`` SET NULL.
    """
    rows = fetch_all(migrated_database_url, _TENANCY_CONSTRAINTS)
    found = {
        str(name): (str(table), str(kind), str(on_delete))
        for table, name, kind, on_delete, _ in rows
    }
    definitions = {str(name): str(definition) for _, name, _, _, definition in rows}

    # 0055's household_invites, 0056's household_exports, 0059's
    # household_pdf_passwords and 0060's two mail-in tables reference
    # households the same way.
    for table in (
        *_TENANT_COLUMN_TABLES,
        "household_invites",
        "household_exports",
        "household_pdf_passwords",
        "household_email_tokens",
        "household_email_senders",
    ):
        assert found.pop(f"fk_{table}_household_id_households") == (table, "f", "r")
    for table in _HOUSEHOLD_PARENTS:
        name = f"uq_{table}_household_id_id"
        assert found.pop(name)[:2] == (table, "u")
        assert definitions[name] == "UNIQUE (household_id, id)"
    assert found == {
        "fk_household_memberships_household_id_households": ("household_memberships", "f", "c"),
        "fk_household_settings_household_id_households": ("household_settings", "f", "c"),
        "fk_sessions_active_household_id_households": ("sessions", "f", "n"),
        "fk_api_tokens_household_id_households": ("api_tokens", "f", "c"),
        "fk_oauth_grants_household_id_households": ("oauth_grants", "f", "c"),
    }

    indexes = dict(
        fetch_all(
            migrated_database_url,
            "SELECT indexname, indexdef FROM pg_indexes WHERE indexname IN "
            "('ix_document_chunks_household_id_document_id', 'ix_household_memberships_user_id')",
        )
    )
    assert "btree (household_id, document_id)" in str(
        indexes["ix_document_chunks_household_id_document_id"]
    )
    assert "btree (user_id)" in str(indexes["ix_household_memberships_user_id"])


def test_0046_membership_roles_are_the_four_roles(migrated_database_url: str) -> None:
    [(definition,)] = fetch_all(
        migrated_database_url,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'ck_household_memberships_role'",
    )
    assert set(re.findall(r"'(\w+)'", str(definition))) == {"owner", "admin", "member", "viewer"}


def test_0048_gives_every_user_without_a_household_a_membership_once(
    admin_database_url: str,
) -> None:
    """Users created since 0046 with no membership join household 1, by admin bit.

    A user who already has a membership, in any household, is left alone, and
    running the migration a second time changes nothing.
    """
    url = create_database(admin_database_url, "library_membership_rebackfill")
    config = alembic_config(url)
    command.upgrade(config, "0047")
    asyncio.run(
        _execute(
            url,
            [
                "INSERT INTO users (id, username, password_hash, display_name, is_admin, "
                "is_active) VALUES "
                "(511, 'late-admin', 'x', '', true, true), "
                "(512, 'late-member', 'x', '', false, true), "
                "(513, 'late-disabled', 'x', '', false, false), "
                "(514, 'already-elsewhere', 'x', '', true, true)",
                "INSERT INTO households (name) VALUES ('Second')",
                "INSERT INTO household_memberships (household_id, user_id, role) "
                "VALUES (2, 514, 'viewer')",
            ],
        )
    )
    memberships = "SELECT household_id, user_id, role FROM household_memberships ORDER BY user_id"
    expected = [
        (1, 511, "owner"),
        (1, 512, "member"),
        (1, 513, "member"),
        (2, 514, "viewer"),
    ]

    command.upgrade(config, "0048")
    assert fetch_all(url, memberships) == expected

    # The downgrade keeps the memberships, so the next upgrade is a second run.
    command.downgrade(config, "0047")
    assert fetch_all(url, memberships) == expected
    command.upgrade(config, "0048")
    assert fetch_all(url, memberships) == expected


def test_tenant_tables_match_the_catalog(migrated_database_url: str) -> None:
    """``TENANT_TABLES`` is the set row-level security will cover, so it must
    equal the database's, both ways.

    Every entry has a ``household_id`` that is ``NOT NULL`` and references
    ``households``; every table with a ``household_id`` column is an entry,
    apart from the three that tie a user or a credential to a household rather
    than hold a household's data. Tables only: the money views carry a
    ``household_id`` column too (migration 0051), read from their tables.
    """
    rows = fetch_all(
        migrated_database_url,
        """
        SELECT c.table_name, c.is_nullable, c.data_type, c.column_default,
               EXISTS (
                 SELECT 1 FROM pg_constraint k
                 WHERE k.conrelid = CAST(CAST(c.table_name AS text) AS regclass) AND k.contype = 'f'
                   AND k.confrelid = CAST('households' AS regclass)
                   AND k.conkey = ARRAY[CAST(c.ordinal_position AS smallint)]
               )
        FROM information_schema.columns c
        JOIN information_schema.tables t
          ON t.table_schema = c.table_schema AND t.table_name = c.table_name
        WHERE c.table_schema = 'public' AND c.column_name = 'household_id'
          AND t.table_type = 'BASE TABLE'
        """,
    )
    by_table = {str(table): tuple(rest) for table, *rest in rows}

    assert set(by_table) == models.TENANT_TABLES | {
        "household_memberships",
        "api_tokens",
        "oauth_grants",
        "llm_spend",
    }
    # Tables made after row-level security (0049) carry their own policy.
    assert (
        set(_TENANT_COLUMN_TABLES)
        | {
            "household_settings",
            "household_invites",
            "household_exports",
            "household_pdf_passwords",
            "household_email_tokens",
            "household_email_senders",
        }
        == models.TENANT_TABLES
    )
    for table in models.TENANT_TABLES:
        nullable, data_type, default, references_households = by_table[table]
        assert (nullable, data_type, references_households) == ("NO", "bigint", True), table
        if table != "household_settings":
            # The household of the transaction, never a fixed one (0082).
            assert default == "app_household_id()", table
    for table in ("api_tokens", "oauth_grants"):
        assert by_table[table][:3] == ("YES", "bigint", None)
    # The AI spend ledger (0057): no foreign key, so its rows outlive an erasure.
    assert by_table["llm_spend"] == ("YES", "bigint", None, False)


# --- A user's recipient per household (0053) ---------------------------------

#: Every unique constraint on ``recipients``, with its definition.
_RECIPIENT_UNIQUES_STATE = """
SELECT con.conname, pg_get_constraintdef(con.oid)
FROM pg_constraint con
WHERE con.contype = 'u' AND con.conrelid = CAST('recipients' AS regclass)
ORDER BY con.conname
"""

#: 0053's unique: at most one recipient per user in each household.
_RECIPIENT_USER_UNIQUE: tuple[str, str] = (
    "uq_recipients_household_id_user_id",
    "UNIQUE (household_id, user_id)",
)


def test_0053_round_trip_adds_and_removes_the_recipient_user_unique(
    admin_database_url: str,
) -> None:
    """0053 -> 0052 -> 0053, twice. The upgrade adds only the one unique; the
    downgrade gives back exactly what 0052 has. The model declares it too."""
    url = create_database(admin_database_url, "library_recipient_user_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0052")
    at_0052 = fetch_all(url, _RECIPIENT_UNIQUES_STATE)
    command.upgrade(config, "0053")
    at_0053 = fetch_all(url, _RECIPIENT_UNIQUES_STATE)
    assert sorted(at_0053) == sorted([*at_0052, _RECIPIENT_USER_UNIQUE])

    for _ in range(2):
        command.downgrade(config, "0052")
        assert fetch_all(url, _RECIPIENT_UNIQUES_STATE) == at_0052
        command.upgrade(config, "0053")
        assert fetch_all(url, _RECIPIENT_UNIQUES_STATE) == at_0053

    declared = {
        (str(constraint.name), tuple(column.name for column in constraint.columns))
        for constraint in models.Recipient.__table__.constraints
        if str(constraint.name) == _RECIPIENT_USER_UNIQUE[0]
    }
    assert declared == {(_RECIPIENT_USER_UNIQUE[0], ("household_id", "user_id"))}


def test_0053_refuses_a_user_with_two_recipients_in_one_household(
    admin_database_url: str,
) -> None:
    """A user linked to two recipients of household 1 cannot keep both: the
    upgrade refuses, names the recipients, and changes nothing. A user with one
    recipient in each of two households, and recipients linked to no one, are
    no such pair. Once the pair is undone the upgrade runs, and the unique then
    refuses a second recipient for a user in one household."""
    url = create_database(admin_database_url, "library_recipient_user_guard")
    config = alembic_config(url)
    command.upgrade(config, "0052")
    asyncio.run(
        _execute(
            url,
            [
                "INSERT INTO households (id, name) VALUES (2, 'second')",
                "INSERT INTO users (id, username, password_hash, display_name) VALUES "
                "(901, 'twice', 'x', ''), (902, 'two-households', 'x', '')",
                "INSERT INTO recipients (id, household_id, name, user_id) VALUES "
                "(9001, 1, 'Twice A', 901), (9002, 1, 'Twice B', 901), "
                "(9003, 1, 'Both', 902), (9004, 2, 'Both', 902), "
                "(9005, 1, 'Nobody one', NULL), (9006, 1, 'Nobody two', NULL)",
            ],
        )
    )
    before = fetch_all(url, _RECIPIENT_UNIQUES_STATE)

    with pytest.raises(RuntimeError, match=r"user 901 in household 1: recipients 9001, 9002"):
        command.upgrade(config, "0053")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0052",)]
    assert fetch_all(url, _RECIPIENT_UNIQUES_STATE) == before

    asyncio.run(_execute(url, ["UPDATE recipients SET user_id = NULL WHERE id = 9002"]))
    command.upgrade(config, "0053")
    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0053",)]
    with pytest.raises(IntegrityError, match="uq_recipients_household_id_user_id"):
        asyncio.run(
            _execute(
                url,
                ["INSERT INTO recipients (household_id, name, user_id) VALUES (2, 'Again', 902)"],
            )
        )


# --- Full-text search per household (0054) ------------------------------------

#: ``documents_matching`` as the catalog has it: security definer, owner,
#: settings, and whether ``PUBLIC`` and each runtime role may call it.
_MATCHING_STATE = """
SELECT p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig,
       EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0),
       has_function_privilege('library_app', p.oid, 'EXECUTE'),
       has_function_privilege('library_system', p.oid, 'EXECUTE')
FROM pg_proc p WHERE p.proname = 'documents_matching'
"""


def test_0054_round_trip_adds_and_removes_documents_matching(admin_database_url: str) -> None:
    """0054 -> 0053 -> 0054, twice. The upgrade adds the one function, owned by
    the system role and callable by the runtime roles only; the downgrade
    removes it and nothing else of the schema's functions."""
    url = create_database(admin_database_url, "library_matching_roundtrip")
    config = alembic_config(url)
    functions = (
        "SELECT CAST(CAST(p.oid AS regprocedure) AS text) FROM pg_proc p "
        "WHERE p.pronamespace = CAST('public' AS regnamespace) ORDER BY 1"
    )
    command.upgrade(config, "0053")
    at_0053 = fetch_all(url, functions)
    assert fetch_all(url, _MATCHING_STATE) == []

    expected = [(True, SYSTEM_ROLE, ["search_path=pg_catalog, pg_temp"], False, True, True)]
    for _ in range(2):
        command.upgrade(config, "0054")
        assert fetch_all(url, _MATCHING_STATE) == expected
        assert sorted(fetch_all(url, functions)) == sorted(
            [*at_0053, ("documents_matching(tsquery,tsquery)",)]
        )
        command.downgrade(config, "0053")
        assert fetch_all(url, functions) == at_0053


def test_0054_refuses_a_documents_matching_it_did_not_create(admin_database_url: str) -> None:
    """A function of that name and signature already there may be anyone's:
    the upgrade refuses, names it, and leaves it as it was."""
    url = create_database(admin_database_url, "library_matching_guard")
    config = alembic_config(url)
    command.upgrade(config, "0053")
    asyncio.run(
        _execute(
            url,
            [
                "CREATE FUNCTION public.documents_matching(tsquery, tsquery) "
                "RETURNS SETOF bigint LANGUAGE sql AS 'SELECT id FROM documents'"
            ],
        )
    )

    with pytest.raises(
        RuntimeError, match=r"documents_matching\(tsquery, tsquery\) already exists"
    ):
        command.upgrade(config, "0054")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0053",)]
    assert fetch_all(url, "SELECT prosecdef FROM pg_proc WHERE proname = 'documents_matching'") == [
        (False,)
    ]


# --- Household invites (0055) -------------------------------------------------

#: ``household_invites`` as the catalog has it: row-level security, its policy,
#: and the token unique.
_INVITES_STATE = """
SELECT c.relrowsecurity, c.relforcerowsecurity,
       (SELECT array_agg(p.polname ORDER BY p.polname) FROM pg_policy p WHERE p.polrelid = c.oid),
       (SELECT array_agg(k.conname ORDER BY k.conname) FROM pg_constraint k
        WHERE k.conrelid = c.oid)
FROM pg_class c WHERE c.oid = to_regclass('public.household_invites')
"""

#: ``household_invite_by_token`` as the catalog has it, as ``_MATCHING_STATE``.
_INVITE_LOOKUP_STATE = """
SELECT p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig,
       EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0),
       has_function_privilege('library_app', p.oid, 'EXECUTE'),
       has_function_privilege('library_system', p.oid, 'EXECUTE')
FROM pg_proc p WHERE p.proname = 'household_invite_by_token'
"""


def test_0055_round_trip_adds_and_removes_household_invites(admin_database_url: str) -> None:
    """0055 -> 0054 -> 0055, twice. The upgrade adds the table, forced under
    the household policy, and the lookup function, owned by the system role
    and callable by the runtime roles only; the downgrade removes both."""
    url = create_database(admin_database_url, "library_invites_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0054")
    assert fetch_all(url, _INVITES_STATE) == []
    assert fetch_all(url, _INVITE_LOOKUP_STATE) == []

    table = [
        (
            True,
            True,
            ["household_isolation"],
            [
                "ck_household_invites_role",
                "fk_household_invites_accepted_by_user_id_users",
                "fk_household_invites_household_id_households",
                "fk_household_invites_invited_by_user_id_users",
                "pk_household_invites",
                "uq_household_invites_token_hash",
            ],
        )
    ]
    function = [(True, SYSTEM_ROLE, ["search_path=pg_catalog, pg_temp"], False, True, True)]
    for _ in range(2):
        command.upgrade(config, "0055")
        assert fetch_all(url, _INVITES_STATE) == table
        assert fetch_all(url, _INVITE_LOOKUP_STATE) == function
        grants = fetch_all(
            url,
            "SELECT has_table_privilege(:role, 'household_invites', 'SELECT, INSERT, UPDATE')",
            role=APP_ROLE,
        )
        assert grants == [(True,)]
        command.downgrade(config, "0054")
        assert fetch_all(url, _INVITES_STATE) == []
        assert fetch_all(url, _INVITE_LOOKUP_STATE) == []


def test_0055_refuses_a_lookup_function_it_did_not_create(admin_database_url: str) -> None:
    """A function of that name and signature already there may be anyone's:
    the upgrade refuses, names it, and creates nothing."""
    url = create_database(admin_database_url, "library_invites_guard")
    config = alembic_config(url)
    command.upgrade(config, "0054")
    asyncio.run(
        _execute(
            url,
            [
                "CREATE FUNCTION public.household_invite_by_token(text) "
                "RETURNS SETOF bigint LANGUAGE sql AS 'SELECT id FROM documents'"
            ],
        )
    )

    with pytest.raises(RuntimeError, match=r"household_invite_by_token\(text\) already exists"):
        command.upgrade(config, "0055")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0054",)]
    assert fetch_all(url, "SELECT to_regclass('public.household_invites')") == [(None,)]


# --- Household erasure and exports (0056) -------------------------------------

#: ``household_exports`` as the catalog has it, as ``_INVITES_STATE``.
_EXPORTS_STATE = """
SELECT c.relrowsecurity, c.relforcerowsecurity,
       (SELECT array_agg(p.polname ORDER BY p.polname) FROM pg_policy p WHERE p.polrelid = c.oid),
       (SELECT array_agg(k.conname ORDER BY k.conname) FROM pg_constraint k
        WHERE k.conrelid = c.oid)
FROM pg_class c WHERE c.oid = to_regclass('public.household_exports')
"""

#: Whether ``households.erasing_at`` exists, and what deleting a user does to their Ask threads.
_ERASURE_STATE = """
SELECT
  EXISTS (SELECT 1 FROM information_schema.columns
          WHERE table_name = 'households' AND column_name = 'erasing_at'),
  (SELECT CAST(confdeltype AS text) FROM pg_constraint
   WHERE conname = 'fk_ask_threads_user_id_users')
"""


def test_0056_round_trip_adds_and_removes_the_erasure_state_and_exports(
    admin_database_url: str,
) -> None:
    """0056 -> 0055 -> 0056, twice. The upgrade adds ``households.erasing_at``,
    the exports table forced under the household policy, and makes a user's
    Ask threads go with the user; the downgrade puts all three back."""
    url = create_database(admin_database_url, "library_erasure_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0055")
    assert fetch_all(url, _EXPORTS_STATE) == []
    assert fetch_all(url, _ERASURE_STATE) == [(False, "n")]

    table = [
        (
            True,
            True,
            ["household_isolation"],
            [
                "ck_household_exports_status",
                "fk_household_exports_household_id_households",
                "fk_household_exports_requested_by_user_id_users",
                "pk_household_exports",
            ],
        )
    ]
    for _ in range(2):
        command.upgrade(config, "0056")
        assert fetch_all(url, _EXPORTS_STATE) == table
        assert fetch_all(url, _ERASURE_STATE) == [(True, "c")]
        grants = fetch_all(
            url,
            "SELECT has_table_privilege(:role, 'household_exports', "
            "'SELECT, INSERT, UPDATE, DELETE')",
            role=APP_ROLE,
        )
        assert grants == [(True,)]
        command.downgrade(config, "0055")
        assert fetch_all(url, _EXPORTS_STATE) == []
        assert fetch_all(url, _ERASURE_STATE) == [(False, "n")]


def test_0056_refuses_an_exports_table_it_did_not_create(admin_database_url: str) -> None:
    """A table of that name already there may be anyone's: the upgrade refuses,
    names it, and changes nothing."""
    url = create_database(admin_database_url, "library_erasure_guard")
    config = alembic_config(url)
    command.upgrade(config, "0055")
    asyncio.run(_execute(url, ["CREATE TABLE household_exports (id bigint)"]))

    with pytest.raises(RuntimeError, match="the table household_exports already exists"):
        command.upgrade(config, "0056")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0055",)]
    assert fetch_all(url, _ERASURE_STATE) == [(False, "n")]


# --- The AI spend ledger and the monthly cap (0057) ---------------------------

#: ``llm_spend`` as the catalog has it, as ``_EXPORTS_STATE``, with its function and the cap.
_LEDGER_STATE = """
SELECT c.relrowsecurity, c.relforcerowsecurity,
       (SELECT array_agg(p.polname ORDER BY p.polname) FROM pg_policy p WHERE p.polrelid = c.oid),
       (SELECT array_agg(k.conname ORDER BY k.conname) FROM pg_constraint k
        WHERE k.conrelid = c.oid),
       (SELECT pg_get_userbyid(f.proowner) || ' ' || CAST(f.prosecdef AS text)
        FROM pg_proc f WHERE f.oid = to_regprocedure('public.llm_spend_today(text[])')),
       EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'households' AND column_name = 'monthly_ai_cap_usd')
FROM pg_class c WHERE c.oid = to_regclass('public.llm_spend')
"""

#: Spend from before the ledger, at 0056: this month's and last month's.
_SPEND_AT_0056: tuple[str, ...] = (
    "INSERT INTO users (id, username, password_hash, display_name) "
    "VALUES (901, 'probe-spender', 'x', '')",
    "INSERT INTO documents (id, sha256, mime_type, source) "
    "VALUES (911, 'probe-spend-sha', 'application/pdf', 'upload')",
    "INSERT INTO ingestion_events (document_id, event, detail) VALUES "
    "(911, 'extraction_completed', "
    """'{"cost_usd": 0.25, "model": "claude-haiku-4-5", "input_tokens": 900, """
    """"output_tokens": 80}'),"""
    " (911, 'markdown_completed', '{\"cost_usd\": 0.5}'),"
    " (911, 'received', '{}'),"
    " (911, 'extraction_skipped', '{\"reason\": \"budget\"}')",
    "INSERT INTO ingestion_events (document_id, event, detail, created_at) VALUES "
    "(911, 'extraction_completed', '{\"cost_usd\": 9.0}', now() - interval '40 days')",
    "INSERT INTO held_emails (id, verdict, imap_folder, trace) VALUES (912, 'llm_hold', 'INBOX', "
    """'{"label_usage": {"cost_usd": 0.01, "model": "claude-haiku-4-5"}}')""",
    "INSERT INTO ask_threads (id, user_id, title) VALUES (913, 901, 't')",
    "INSERT INTO ask_turns (id, thread_id, query, answer, model, input_tokens, output_tokens, "
    "cost_usd, backend) VALUES "
    "(914, 913, 'q', 'a', 'claude-sonnet-4-6', 100, 10, 0.02, 'subscription'), "
    "(915, 913, 'q', 'a', 'claude-sonnet-4-6', 100, 10, 0.0, 'api')",
)

#: What 0057 copies into the ledger, in a stable order.
_BACKFILLED = """
SELECT household_id, user_id, document_id, surface, model, backend, status,
       CAST(cost_usd AS text), backfilled
FROM llm_spend ORDER BY surface, cost_usd
"""


def test_0057_round_trip_adds_and_removes_the_ledger(admin_database_url: str) -> None:
    """0057 -> 0056 -> 0057, twice. The upgrade adds the ledger forced under the
    household policy, its daily-sum function owned by the system role, and the
    household cap; the downgrade removes all three."""
    url = create_database(admin_database_url, "library_ledger_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0056")
    assert fetch_all(url, _LEDGER_STATE) == []

    table = [
        (
            True,
            True,
            ["household_isolation"],
            [
                "ck_llm_spend_backend",
                "ck_llm_spend_household",
                "ck_llm_spend_status",
                "fk_llm_spend_document_id_documents",
                "fk_llm_spend_user_id_users",
                "pk_llm_spend",
            ],
            f"{SYSTEM_ROLE} true",
            True,
        )
    ]
    for _ in range(2):
        command.upgrade(config, "0057")
        assert fetch_all(url, _LEDGER_STATE) == table
        privileges = fetch_all(
            url,
            "SELECT has_table_privilege(:role, 'llm_spend', 'SELECT, INSERT, UPDATE'), "
            "has_function_privilege(:role, 'public.llm_spend_today(text[])', 'EXECUTE'), "
            "has_function_privilege('public', 'public.llm_spend_today(text[])', 'EXECUTE')",
            role=APP_ROLE,
        )
        assert privileges == [(True, True, False)]
        command.downgrade(config, "0056")
        assert fetch_all(url, _LEDGER_STATE) == []
        assert fetch_all(url, "SELECT to_regprocedure('public.llm_spend_today(text[])')") == [
            (None,)
        ]


def test_0057_backfills_this_months_spend(admin_database_url: str) -> None:
    """The month's costs from before the ledger become settled, backfilled rows;
    last month's, events without a cost and a zero-cost turn do not."""
    url = create_database(admin_database_url, "library_ledger_backfill")
    config = alembic_config(url)
    command.upgrade(config, "0056")
    asyncio.run(_execute(url, list(_SPEND_AT_0056)))

    command.upgrade(config, "0057")

    assert fetch_all(url, _BACKFILLED) == [
        (1, 901, None, "ask", "claude-sonnet-4-6", "subscription", "settled", "0.020000", True),
        (1, None, None, "email_label", "claude-haiku-4-5", "api", "settled", "0.010000", True),
        (1, None, 911, "extraction", "claude-haiku-4-5", "api", "settled", "0.250000", True),
        (1, None, 911, "markdown", "unknown", "api", "settled", "0.500000", True),
    ]
    assert fetch_all(
        url, "SELECT input_tokens, output_tokens FROM llm_spend WHERE surface = 'extraction'"
    ) == [(900, 80)]


def test_0057_refuses_a_ledger_it_did_not_create(admin_database_url: str) -> None:
    """A table, or a function, of that name already there may be anyone's: the
    upgrade refuses, names it, and changes nothing."""
    url = create_database(admin_database_url, "library_ledger_guard")
    config = alembic_config(url)
    command.upgrade(config, "0056")
    asyncio.run(
        _execute(
            url,
            [
                "CREATE TABLE llm_spend (id bigint)",
                "CREATE FUNCTION public.llm_spend_today(text[]) RETURNS numeric "
                "LANGUAGE sql AS 'SELECT 0'",
            ],
        )
    )

    with pytest.raises(RuntimeError) as refused:
        command.upgrade(config, "0057")

    assert "the table llm_spend already exists" in str(refused.value)
    assert r"public.llm_spend_today(text[]) already exists" in str(refused.value)
    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0056",)]
    assert fetch_all(
        url,
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'households' AND column_name = 'monthly_ai_cap_usd'",
    ) == [(0,)]


# --- Which households may run Ask on the subscription (0058) ------------------

#: Whether households.allow_subscription exists: 'present' or 'absent'.
_SUBSCRIPTION_FLAGS = """
SELECT CASE WHEN EXISTS (SELECT 1 FROM information_schema.columns
                         WHERE table_name = 'households'
                           AND column_name = 'allow_subscription')
            THEN 'present' ELSE 'absent' END
"""


def test_0058_round_trip_lets_household_1_alone_keep_the_subscription(
    admin_database_url: str,
) -> None:
    """0058 -> 0057 -> 0058, twice. The upgrade adds the flag, true for household 1
    only; the downgrade drops it."""
    url = create_database(admin_database_url, "library_subscription_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0057")
    asyncio.run(
        _execute(
            url, ["INSERT INTO households (id, name) OVERRIDING SYSTEM VALUE VALUES (7, 'Another')"]
        )
    )
    assert fetch_all(url, _SUBSCRIPTION_FLAGS) == [("absent",)]

    for _ in range(2):
        command.upgrade(config, "0058")
        assert fetch_all(url, _SUBSCRIPTION_FLAGS) == [("present",)]
        assert fetch_all(url, "SELECT id, allow_subscription FROM households ORDER BY id") == [
            (1, True),
            (7, False),
        ]
        command.downgrade(config, "0057")
        assert fetch_all(url, _SUBSCRIPTION_FLAGS) == [("absent",)]


def test_0058_refuses_a_column_it_did_not_create(admin_database_url: str) -> None:
    url = create_database(admin_database_url, "library_subscription_guard")
    config = alembic_config(url)
    command.upgrade(config, "0057")
    asyncio.run(_execute(url, ["ALTER TABLE households ADD COLUMN allow_subscription text"]))

    with pytest.raises(RuntimeError, match=r"households\.allow_subscription: the column already"):
        command.upgrade(config, "0058")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0057",)]


# --- Each household's PDF passwords (0059) ------------------------------------

_PDF_PASSWORDS_POLICY: str = (
    "SELECT c.relrowsecurity, c.relforcerowsecurity, "
    "(SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid "
    "AND p.polname = 'household_isolation') "
    "FROM pg_class c WHERE c.relname = 'household_pdf_passwords'"
)


def test_0059_round_trip_makes_the_table_under_its_policy(admin_database_url: str) -> None:
    """0059 -> 0058 -> 0059, twice: the table, its row-level security and its one
    policy come and go together."""
    url = create_database(admin_database_url, "library_pdf_passwords_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0058")
    assert fetch_all(url, _PDF_PASSWORDS_POLICY) == []

    for _ in range(2):
        command.upgrade(config, "0059")
        assert fetch_all(url, _PDF_PASSWORDS_POLICY) == [(True, True, 1)]
        asyncio.run(
            _execute(
                url,
                [
                    "INSERT INTO household_pdf_passwords (ciphertext, position) "
                    "VALUES ('fixture-ciphertext', 0)"
                ],
            )
        )
        assert fetch_all(url, "SELECT household_id FROM household_pdf_passwords") == [(1,)]
        command.downgrade(config, "0058")
        assert fetch_all(url, _PDF_PASSWORDS_POLICY) == []


def test_0059_refuses_a_table_it_did_not_create(admin_database_url: str) -> None:
    url = create_database(admin_database_url, "library_pdf_passwords_guard")
    config = alembic_config(url)
    command.upgrade(config, "0058")
    asyncio.run(_execute(url, ["CREATE TABLE household_pdf_passwords (id int)"]))

    with pytest.raises(RuntimeError, match="household_pdf_passwords: the table already exists"):
        command.upgrade(config, "0059")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0058",)]


# --- The operator's household's AI cap (0060) ---------------------------------

_HOUSEHOLD_1_CAP: str = "SELECT monthly_ai_cap_usd FROM households WHERE id = 1"


def test_0060_round_trip_sets_household_1_s_cap_and_takes_it_back(
    admin_database_url: str,
) -> None:
    """0060 -> 0059 -> 0060, twice: household 1's cap is $50, then NULL again;
    no other household's cap is touched."""
    url = create_database(admin_database_url, "library_household_1_cap_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0059")
    asyncio.run(_execute(url, ["INSERT INTO households (id, name) VALUES (2, 'Other')"]))
    assert fetch_all(url, _HOUSEHOLD_1_CAP) == [(None,)]

    for _ in range(2):
        command.upgrade(config, "0060")
        assert fetch_all(url, _HOUSEHOLD_1_CAP) == [(Decimal("50.00"),)]
        assert fetch_all(url, "SELECT monthly_ai_cap_usd FROM households WHERE id = 2") == [(None,)]
        command.downgrade(config, "0059")
        assert fetch_all(url, _HOUSEHOLD_1_CAP) == [(None,)]


def test_0060_keeps_a_cap_household_1_already_has(admin_database_url: str) -> None:
    """A cap someone chose survives the upgrade, and the downgrade too."""
    url = create_database(admin_database_url, "library_household_1_cap_kept")
    config = alembic_config(url)
    command.upgrade(config, "0059")
    asyncio.run(_execute(url, ["UPDATE households SET monthly_ai_cap_usd = 12.5 WHERE id = 1"]))

    command.upgrade(config, "0060")
    assert fetch_all(url, _HOUSEHOLD_1_CAP) == [(Decimal("12.50"),)]
    command.downgrade(config, "0059")
    assert fetch_all(url, _HOUSEHOLD_1_CAP) == [(Decimal("12.50"),)]


def test_0060_refuses_without_household_1(admin_database_url: str) -> None:
    url = create_database(admin_database_url, "library_household_1_cap_guard")
    config = alembic_config(url)
    command.upgrade(config, "0059")
    # Its seeded rows reference it; replica mode skips those foreign keys.
    asyncio.run(
        _execute(
            url,
            ["SET session_replication_role = replica", "DELETE FROM households WHERE id = 1"],
        )
    )

    with pytest.raises(RuntimeError, match="there is no household 1"):
        command.upgrade(config, "0060")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0059",)]


# --- Each household's mail-in token and allowed senders (0061) ----------------

_EMAIL_IN_POLICIES: str = (
    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
    "(SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid "
    "AND p.polname = 'household_isolation') "
    "FROM pg_class c WHERE c.relname IN ('household_email_tokens', 'household_email_senders') "
    "ORDER BY c.relname"
)


def test_0061_round_trip_makes_both_tables_under_their_policies(admin_database_url: str) -> None:
    """0061 -> 0081 -> 0061, twice: both tables, their row-level security and their
    policies come and go together, and the token constraints hold."""
    url = create_database(admin_database_url, "library_email_in_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0081")
    assert fetch_all(url, _EMAIL_IN_POLICIES) == []

    for _ in range(2):
        command.upgrade(config, "0061")
        assert fetch_all(url, _EMAIL_IN_POLICIES) == [
            ("household_email_senders", True, True, 1),
            ("household_email_tokens", True, True, 1),
        ]
        asyncio.run(
            _execute(
                url,
                [
                    "INSERT INTO household_email_tokens (token_hash, ciphertext, state) "
                    "VALUES ('h1', 'c1', 'active')",
                    "INSERT INTO household_email_tokens (token_hash, ciphertext, state, "
                    "grace_until) VALUES ('h0', 'c0', 'grace', now())",
                    "INSERT INTO household_email_senders (address) VALUES ('a@example.com')",
                ],
            )
        )
        assert fetch_all(url, "SELECT household_id FROM household_email_senders") == [(1,)]
        for statement in (
            # a second active token in one household
            "INSERT INTO household_email_tokens (token_hash, ciphertext, state) "
            "VALUES ('h2', 'c2', 'active')",
            # one token for two households
            "INSERT INTO household_email_tokens (token_hash, ciphertext, state, "
            "grace_until) VALUES ('h1', 'c3', 'grace', now())",
            # grace without its end, and an unknown state
            "INSERT INTO household_email_tokens (token_hash, ciphertext, state) "
            "VALUES ('h4', 'c4', 'grace')",
            "INSERT INTO household_email_tokens (token_hash, ciphertext, state) "
            "VALUES ('h5', 'c5', 'retired')",
            "INSERT INTO household_email_senders (address) VALUES ('a@example.com')",
        ):
            with pytest.raises(IntegrityError):
                asyncio.run(_execute(url, [statement]))
        command.downgrade(config, "0081")
        assert fetch_all(url, _EMAIL_IN_POLICIES) == []


@pytest.mark.parametrize("table", ["household_email_tokens", "household_email_senders"])
def test_0061_refuses_a_table_it_did_not_create(admin_database_url: str, table: str) -> None:
    url = create_database(admin_database_url, f"library_email_in_guard_{table[16:]}")
    config = alembic_config(url)
    command.upgrade(config, "0081")
    asyncio.run(_execute(url, [f"CREATE TABLE {table} (id int)"]))

    with pytest.raises(RuntimeError, match=f"{table}: the table already exists"):
        command.upgrade(config, "0061")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0081",)]


# --- The index on each household's waiting jobs (0062) -------------------------

_JOBS_INDEX: str = (
    "SELECT indexdef FROM pg_indexes WHERE tablename = 'procrastinate_jobs' "
    "AND indexname = 'ix_procrastinate_jobs_household_todo'"
)


def test_0062_round_trip_adds_and_drops_the_household_jobs_index(admin_database_url: str) -> None:
    """0062 -> 0061 -> 0062, twice: the partial index comes and goes, and the backlog
    count in ``library.jobs`` can read it."""
    url = create_database(admin_database_url, "library_jobs_index_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0061")
    assert fetch_all(url, _JOBS_INDEX) == []

    for _ in range(2):
        command.upgrade(config, "0062")
        [(definition,)] = fetch_all(url, _JOBS_INDEX)
        assert "((args ->> 'household_id'::text))::bigint" in definition
        assert "WHERE (status = 'todo'::procrastinate_job_status)" in definition
        # With sequential scans off, the planner looks the household up in the index when
        # library.jobs' backlog query matches the index expression.
        plan = asyncio.run(_explain_without_seqscan(url, "EXPLAIN " + _HOUSEHOLD_BACKLOG.text))
        assert "Index Scan using ix_procrastinate_jobs_household_todo" in plan
        # The household is the index condition, not a filter over the whole partial index.
        assert "Index Cond: (((args ->> 'household_id'::text))::bigint = " in plan
        command.downgrade(config, "0061")
        assert fetch_all(url, _JOBS_INDEX) == []


def test_0062_refuses_an_index_it_did_not_create(admin_database_url: str) -> None:
    url = create_database(admin_database_url, "library_jobs_index_guard")
    config = alembic_config(url)
    command.upgrade(config, "0061")
    asyncio.run(
        _execute(
            url, ["CREATE INDEX ix_procrastinate_jobs_household_todo ON procrastinate_jobs (id)"]
        )
    )

    with pytest.raises(RuntimeError, match="the index already exists"):
        command.upgrade(config, "0062")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0061",)]


async def _explain_without_seqscan(url: str, statement: str) -> str:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SET enable_seqscan = off"))
            rows = (
                (await connection.execute(text(statement), {"household_id": 2, "cap": 10}))
                .scalars()
                .all()
            )
    finally:
        await engine.dispose()
    return "\n".join(rows)


# --- Each document's size and each household's storage quota (0063) -----------

#: The three columns 0063 adds, in order, with their types.
_QUOTA_COLUMNS = """
SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns
WHERE (table_name, column_name) IN (('documents', 'size_bytes'),
                                    ('households', 'storage_quota_bytes'),
                                    ('households', 'document_quota'))
ORDER BY table_name, column_name
"""


def test_0063_round_trip_leaves_household_1_without_limits(admin_database_url: str) -> None:
    """0063 -> 0062 -> 0063, twice: three nullable columns; household 1's limits are
    0 (none) and every other household's NULL (the default)."""
    url = create_database(admin_database_url, "library_storage_quota_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0062")
    asyncio.run(
        _execute(
            url, ["INSERT INTO households (id, name) OVERRIDING SYSTEM VALUE VALUES (7, 'Another')"]
        )
    )
    assert fetch_all(url, _QUOTA_COLUMNS) == []

    for _ in range(2):
        command.upgrade(config, "0063")
        assert fetch_all(url, _QUOTA_COLUMNS) == [
            ("documents", "size_bytes", "bigint", "YES"),
            ("households", "document_quota", "integer", "YES"),
            ("households", "storage_quota_bytes", "bigint", "YES"),
        ]
        assert fetch_all(
            url, "SELECT id, storage_quota_bytes, document_quota FROM households ORDER BY id"
        ) == [(1, 0, 0), (7, None, None)]
        command.downgrade(config, "0062")
        assert fetch_all(url, _QUOTA_COLUMNS) == []


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("documents", "size_bytes"),
        ("households", "storage_quota_bytes"),
        ("households", "document_quota"),
    ],
)
def test_0063_refuses_a_column_it_did_not_create(
    admin_database_url: str, table: str, column: str
) -> None:
    url = create_database(admin_database_url, f"library_storage_quota_guard_{column}")
    config = alembic_config(url)
    command.upgrade(config, "0062")
    asyncio.run(_execute(url, [f"ALTER TABLE {table} ADD COLUMN {column} text"]))

    with pytest.raises(RuntimeError, match=rf"{table}\.{column}: the column already exists"):
        command.upgrade(config, "0063")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0062",)]
    assert fetch_all(url, _QUOTA_COLUMNS) == [(table, column, "text", "YES")]


# --- The tenancy contract (0082) ---------------------------------------------

#: The 28 single-column keys 0082 drops: ``(table, key)``. Written out, not read
#: from the migration, so the migration is checked against a list of its own.
_SUPERSEDED_KEYS: tuple[tuple[str, str], ...] = (
    ("ask_turns", "fk_ask_turns_thread_id_ask_threads"),
    ("document_chunks", "fk_document_chunks_comment_id_document_comments"),
    ("document_chunks", "fk_document_chunks_document_id_documents"),
    ("document_comments", "fk_document_comments_document_id_documents"),
    ("document_labels", "fk_document_labels_document_id_documents"),
    ("document_labels", "fk_document_labels_facet_id_facets"),
    ("document_matters", "fk_document_matters_document_id_documents"),
    ("document_matters", "fk_document_matters_matter_id_matters"),
    ("document_pages", "fk_document_pages_document_id_documents"),
    ("document_projects", "fk_document_projects_document_id_documents"),
    ("document_projects", "fk_document_projects_project_id_projects"),
    ("document_tags", "fk_document_tags_document_id_documents"),
    ("document_tags", "fk_document_tags_tag_id_tags"),
    ("documents", "fk_documents_kind_id_kinds"),
    ("documents", "fk_documents_recipient_id_recipients"),
    ("documents", "fk_documents_sender_id_senders"),
    ("facet_value_aliases", "fk_facet_value_aliases_facet_value_id_facet_values"),
    ("facet_value_suggestions", "fk_facet_value_suggestions_document_id_documents"),
    ("facet_value_suggestions", "fk_facet_value_suggestions_facet_id_facets"),
    ("facet_values", "fk_facet_values_facet_id_facets"),
    ("facet_values", "fk_facet_values_parent_id_facet_values"),
    ("ingestion_events", "fk_ingestion_events_document_id_documents"),
    ("line_labels", "fk_line_labels_facet_id_facets"),
    ("line_labels", "fk_line_labels_line_id_spend_lines"),
    ("note_versions", "fk_note_versions_document_id_documents"),
    ("payment_overrides", "fk_payment_overrides_doc_a_documents"),
    ("payment_overrides", "fk_payment_overrides_doc_b_documents"),
    ("spend_lines", "fk_spend_lines_document_id_documents"),
)

#: The 34 tables whose ``household_id`` defaults to 1 before 0082.
_DEFAULT_1_TABLES: tuple[str, ...] = (
    "ask_threads",
    "ask_turns",
    "charts",
    "document_chunks",
    "document_comments",
    "document_labels",
    "document_matters",
    "document_pages",
    "document_projects",
    "document_tags",
    "documents",
    "email_selection_traces",
    "facet_value_aliases",
    "facet_value_suggestions",
    "facet_values",
    "facets",
    "held_emails",
    "household_email_senders",
    "household_email_tokens",
    "household_exports",
    "household_invites",
    "household_pdf_passwords",
    "ingestion_events",
    "kinds",
    "line_labels",
    "matters",
    "note_versions",
    "payment_overrides",
    "projects",
    "recipients",
    "saved_views",
    "senders",
    "spend_lines",
    "tags",
)

#: Every foreign key, with its definition.
_ALL_FOREIGN_KEYS = """
SELECT rel.relname, con.conname, pg_get_constraintdef(con.oid)
FROM pg_constraint con JOIN pg_class rel ON rel.oid = con.conrelid
WHERE con.contype = 'f' AND con.connamespace = CAST(current_schema() AS regnamespace)
ORDER BY 1, 2
"""

#: Every ``household_id`` column's default, by table.
_HOUSEHOLD_DEFAULTS = """
SELECT table_name, column_default FROM information_schema.columns
WHERE table_schema = current_schema() AND column_name = 'household_id'
ORDER BY 1
"""


def _defaults(url: str) -> dict[str, object]:
    return {str(table): default for table, default in fetch_all(url, _HOUSEHOLD_DEFAULTS)}


def test_0082_round_trip_drops_the_single_column_keys_and_the_default_1(
    admin_database_url: str,
) -> None:
    """0082 -> 0063 -> 0082, twice. The 28 keys go and come back exactly as they
    were; every other key is untouched; the 34 defaults of 1 become the
    transaction's household and go back to 1."""
    url = create_database(admin_database_url, "library_contract_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0063")
    before = fetch_all(url, _ALL_FOREIGN_KEYS)
    defaults_before = _defaults(url)
    assert {table for table, default in defaults_before.items() if default == "1"} == set(
        _DEFAULT_1_TABLES
    )

    for _ in range(2):
        command.upgrade(config, "0082")
        after = fetch_all(url, _ALL_FOREIGN_KEYS)
        assert {(table, key) for table, key, _ in before} - {
            (table, key) for table, key, _ in after
        } == set(_SUPERSEDED_KEYS)
        assert set(after) <= set(before)
        defaults = _defaults(url)
        assert {t for t, d in defaults.items() if d == "app_household_id()"} == set(
            _DEFAULT_1_TABLES
        )
        assert "1" not in defaults.values()
        # The tables with no default keep none.
        assert {t: d for t, d in defaults.items() if t not in _DEFAULT_1_TABLES} == {
            t: d for t, d in defaults_before.items() if t not in _DEFAULT_1_TABLES
        }

        command.downgrade(config, "0063")
        assert fetch_all(url, _ALL_FOREIGN_KEYS) == before
        assert _defaults(url) == defaults_before


def test_0082_refuses_without_a_composite_twin(admin_database_url: str) -> None:
    """Dropping a single-column key with no composite one beside it would leave
    the reference checked nowhere: the upgrade refuses and changes nothing."""
    url = create_database(admin_database_url, "library_contract_guard")
    config = alembic_config(url)
    command.upgrade(config, "0063")
    twin = "fk_document_tags_household_id_tag_id_tags"
    asyncio.run(_execute(url, [f"ALTER TABLE document_tags DROP CONSTRAINT {twin}"]))
    before = fetch_all(url, _ALL_FOREIGN_KEYS)

    with pytest.raises(RuntimeError, match=twin):
        command.upgrade(config, "0082")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0063",)]
    assert fetch_all(url, _ALL_FOREIGN_KEYS) == before
    assert _defaults(url)["documents"] == "1"


#: The columns an INSERT must fill: ``NOT NULL``, no default, not generated or
#: an identity, with the SQL type to cast a placeholder to.
_REQUIRED_COLUMNS = """
SELECT a.attname, format_type(a.atttypid, a.atttypmod), t.typname, CAST(t.typcategory AS text)
FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
WHERE a.attrelid = CAST(:table AS regclass) AND a.attnum > 0 AND NOT a.attisdropped
  AND a.attnotnull AND a.attname <> 'household_id' AND a.attidentity = ''
  AND a.attgenerated = '' AND NOT a.atthasdef
ORDER BY a.attnum
"""

#: A placeholder by type category or name; foreign keys are off (replica).
_PLACEHOLDERS: dict[str, str] = {
    "N": "1",  # numeric
    "S": "'x'",  # string
    "B": "false",
    "D": "now()",  # date and time
    "A": "'{}'",  # array
    "U": "'{}'",  # user-defined: json and jsonb (the only ones required here)
    "E": "",  # an enum: its first label, filled in below
}


async def _context_free_inserts(url: str) -> dict[str, str]:
    """For each 0082 table: what an INSERT naming no household does, with no
    household set, then with household 2 set: ``refused``/``stamped`` or the error."""
    outcome: dict[str, str] = {}
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SET session_replication_role = replica"))
            for table in _DEFAULT_1_TABLES:
                # CHECK constraints would judge the placeholders; dropped in this
                # transaction, which is never committed.
                checks = (
                    await connection.execute(
                        text(
                            "SELECT conname FROM pg_constraint "
                            "WHERE conrelid = CAST(:table AS regclass) AND contype = 'c'"
                        ),
                        {"table": table},
                    )
                ).scalars()
                for check in list(checks):
                    await connection.execute(
                        text(f'ALTER TABLE "{table}" DROP CONSTRAINT "{check}"')
                    )
                columns = (
                    await connection.execute(text(_REQUIRED_COLUMNS), {"table": table})
                ).all()
                values = []
                for _, sql_type, type_name, category in columns:
                    if category == "E":
                        label = (
                            await connection.execute(
                                text(
                                    "SELECT enumlabel FROM pg_enum WHERE enumtypid = "
                                    "CAST(:t AS regtype) ORDER BY enumsortorder LIMIT 1"
                                ),
                                {"t": type_name},
                            )
                        ).scalar_one()
                        values.append(f"'{label}'")
                    elif type_name == "vector":
                        values.append(f"CAST(array_fill(0, ARRAY[1024]) AS {sql_type})")
                    else:
                        values.append(f"CAST({_PLACEHOLDERS[category]} AS {sql_type})")
                names = ", ".join(f'"{column[0]}"' for column in columns)
                # Identifiers and placeholders from the catalog, not input.
                insert = (
                    f'INSERT INTO "{table}" ({names}) VALUES ({", ".join(values)}) '
                    "RETURNING household_id"
                    if columns
                    else f'INSERT INTO "{table}" DEFAULT VALUES RETURNING household_id'
                )
                results = []
                for household in (None, 2):
                    savepoint = await connection.begin_nested()
                    try:
                        if household is not None:
                            await connection.execute(
                                text("SELECT set_config('app.household_id', :h, true)"),
                                {"h": str(household)},
                            )
                        stamped = (await connection.execute(text(insert))).scalar_one()
                        results.append(f"stamped {stamped}")
                    except IntegrityError as error:
                        # asyncpg's own error, under SQLAlchemy's adapter: its SQLSTATE
                        # (23502 is not_null_violation) and column.
                        cause = error.orig.__cause__ if error.orig is not None else None
                        state = getattr(cause, "sqlstate", None)
                        column = getattr(cause, "column_name", None)
                        results.append(f"refused {state} {column}")
                    finally:
                        await savepoint.rollback()
                outcome[table] = "; ".join(results)
    finally:
        await engine.dispose()
    return outcome


def test_0082_a_row_naming_no_household_lands_in_the_transactions_or_is_refused(
    admin_database_url: str,
) -> None:
    """Acceptance 2, on every table that had ``DEFAULT 1``.

    Each INSERT names every required column but ``household_id``. With no
    household set it fails ``NOT NULL`` on ``household_id`` (at 0063 it went
    into household 1); with household 2 set it is filed there. Run as the
    owner with foreign keys and CHECK constraints off, in a transaction that is
    rolled back, so nothing but the default decides.
    """
    url = create_database(admin_database_url, "library_contract_inserts")
    config = alembic_config(url)
    command.upgrade(config, "0063")
    asyncio.run(_execute(url, ["INSERT INTO households (id, name) VALUES (2, 'second')"]))
    assert set(asyncio.run(_context_free_inserts(url)).values()) == {"stamped 1; stamped 1"}

    command.upgrade(config, "0082")
    outcome = asyncio.run(_context_free_inserts(url))
    assert outcome == dict.fromkeys(_DEFAULT_1_TABLES, "refused 23502 household_id; stamped 2")


#: At 0063: household 2 with a document, a held email and an export, and the
#: jobs a worker may have waiting when 0082 runs.
_JOBS_AT_0063: tuple[str, ...] = (
    "INSERT INTO households (id, name) VALUES (2, 'second')",
    "INSERT INTO users (id, username, password_hash, display_name) "
    "VALUES (951, 'probe-jobs', 'x', '')",
    "INSERT INTO documents (id, household_id, sha256, mime_type, source) "
    "VALUES (961, 2, 'probe-jobs-sha', 'application/pdf', 'upload')",
    "INSERT INTO held_emails (id, household_id, verdict, imap_folder, owner_id) "
    "VALUES (962, 2, 'llm_hold', 'INBOX', 951)",
    "INSERT INTO household_exports (id, household_id, requested_by_user_id, expires_at) "
    "OVERRIDING SYSTEM VALUE VALUES (963, 2, 951, now())",
    # id, task, args, status: the household is read from the row it acts on.
    "INSERT INTO procrastinate_jobs (id, queue_name, task_name, args, status) VALUES "
    "(1, 'default', 'library.jobs.process_document', '{\"document_id\": 961}', 'todo'),"
    "(2, 'default', 'library.jobs.embed_document', '{\"document_id\": 961}', 'doing'),"
    "(3, 'default', 'library.jobs.ingest_held_email', "
    "'{\"held_email_id\": 962, \"resolved_by_id\": null}', 'todo'),"
    "(4, 'default', 'library.jobs.export_household', '{\"export_id\": 963}', 'todo'),"
    # Its document is gone: nothing to read the household from.
    "(5, 'default', 'library.jobs.extract_document', '{\"document_id\": 999999}', 'todo'),"
    "(6, 'default', 'library.jobs.markdown_document', '{\"document_id\": 999999}', 'doing'),"
    # Already names one: left as it is, even though it is not the document's.
    "(7, 'default', 'library.jobs.generate_thumbnail', "
    "'{\"document_id\": 961, \"household_id\": 1}', 'todo'),"
    # Finished, or not a household task: left alone.
    "(8, 'default', 'library.jobs.process_document', '{\"document_id\": 961}', 'succeeded'),"
    "(9, 'default', 'library.jobs.sweep_stalled_jobs', '{\"timestamp\": 1}', 'todo'),"
    "(10, 'default', 'library.accounts.tasks.send_account_email', '{\"user_id\": 951}', 'todo')",
)

_JOBS = "SELECT id, args, CAST(status AS text) FROM procrastinate_jobs ORDER BY id"


def test_0082_names_the_household_of_every_waiting_job_or_cancels_it(
    admin_database_url: str,
) -> None:
    """Condition for deploying without draining the queue: after 0082 a waiting
    household job names its household, taken from its row, or, when its row is
    gone, is cancelled rather than left to fail. The migration does not stop on
    either; a running job keeps its status."""
    url = create_database(admin_database_url, "library_contract_jobs")
    config = alembic_config(url)
    command.upgrade(config, "0063")
    asyncio.run(_execute(url, list(_JOBS_AT_0063)))
    before = {job_id: (args, status) for job_id, args, status in fetch_all(url, _JOBS)}

    command.upgrade(config, "0082")

    after = {job_id: (args, status) for job_id, args, status in fetch_all(url, _JOBS)}
    assert after[1] == ({"document_id": 961, "household_id": 2}, "todo")
    assert after[2] == ({"document_id": 961, "household_id": 2}, "doing")
    assert after[3] == (
        {"held_email_id": 962, "resolved_by_id": None, "household_id": 2},
        "todo",
    )
    assert after[4] == ({"export_id": 963, "household_id": 2}, "todo")
    assert after[5] == ({"document_id": 999999}, "cancelled")
    assert after[6] == ({"document_id": 999999}, "doing")
    for unchanged in (7, 8, 9, 10):
        assert after[unchanged] == before[unchanged]
    # Procrastinate records the cancellation as it does its own.
    assert fetch_all(
        url,
        "SELECT CAST(type AS text) FROM procrastinate_events WHERE job_id = 5 ORDER BY id",
    )[-1] == ("cancelled",)


def test_0082_downgrade_is_one_way_once_two_households_hold_the_same_names(
    admin_database_url: str,
) -> None:
    """The way back to before the instance-wide uniques closes once a second
    household holds data with the same names as the first: going back past 0052
    fails on ``uq_senders_name``, and, because the chain is one transaction,
    nothing of it is applied, 0082's own downgrade included. Back to 0063 alone
    still works."""
    url = create_database(admin_database_url, "library_contract_one_way")
    config = alembic_config(url)
    command.upgrade(config, "0082")
    asyncio.run(
        _execute(
            url,
            [
                "INSERT INTO households (id, name) VALUES (2, 'second')",
                "INSERT INTO senders (household_id, name) VALUES (1, 'Example Utility')",
                "INSERT INTO senders (household_id, name) VALUES (2, 'Example Utility')",
            ],
        )
    )
    keys = fetch_all(url, _ALL_FOREIGN_KEYS)
    defaults = _defaults(url)

    with pytest.raises(IntegrityError, match="uq_senders_name"):
        command.downgrade(config, "0049")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0082",)]
    assert fetch_all(url, _ALL_FOREIGN_KEYS) == keys
    assert _defaults(url) == defaults
    assert fetch_all(url, "SELECT household_id, name FROM senders ORDER BY household_id") == [
        (1, "Example Utility"),
        (2, "Example Utility"),
    ]

    command.downgrade(config, "0063")
    assert _defaults(url)["senders"] == "1"


def test_at_head_no_instance_wide_unique_is_left_and_signup_may_start(
    admin_database_url: str,
) -> None:
    """Acceptances 1 and 3 together: none of the 11 instance-wide uniques is in
    the catalog at head, as a constraint or an index, so the signup startup
    check finds nothing to refuse for; at 0049, before 0050, it finds all 11."""
    from library.accounts.signup import GLOBAL_UNIQUES, catalog_refusals

    async def refusals(url: str) -> list[str]:
        engine = create_async_engine(url)
        try:
            async with engine.connect() as connection:
                from sqlalchemy.ext.asyncio import AsyncSession

                async with AsyncSession(bind=connection) as session:
                    return await catalog_refusals(session)
        finally:
            await engine.dispose()

    assert len(GLOBAL_UNIQUES) == 11
    url = create_database(admin_database_url, "library_contract_uniques")
    config = alembic_config(url)
    command.upgrade(config, "0049")
    assert len(asyncio.run(refusals(url))) == 11
    command.upgrade(config, "head")
    names = list(GLOBAL_UNIQUES)
    assert (
        fetch_all(
            url,
            "SELECT conname FROM pg_constraint WHERE conname = ANY(:n) "
            "UNION SELECT relname FROM pg_class WHERE relname = ANY(:n)",
            n=names,
        )
        == []
    )
    assert asyncio.run(refusals(url)) == []


def test_0093_downgrade_refuses_while_demo_accounts_exist(admin_database_url: str) -> None:
    """The way back drops ``users.is_demo``, after which a demo account is an
    ordinary one no gate refuses: the downgrade refuses while any exists, names
    the command that removes them, and changes nothing."""
    url = create_database(admin_database_url, "library_demo_downgrade")
    config = alembic_config(url)
    command.upgrade(config, "0093")
    asyncio.run(
        _execute(
            url,
            [
                "INSERT INTO users (username, display_name, password_hash, is_demo) "
                "VALUES ('demo-visitor', 'Demo visitor', 'x', true)"
            ],
        )
    )

    with pytest.raises(RuntimeError, match="library demo remove"):
        command.downgrade(config, "0092")
    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0093",)]

    asyncio.run(_execute(url, ["DELETE FROM users WHERE is_demo"]))
    command.downgrade(config, "0092")
    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0092",)]


#: Rows for 0095: an import with its Paperless added date, one without, one
#: whose date is not an ISO timestamp, and an email that carries a Paperless
#: key it must not be moved by. Each was "created" on the import day.
_0095_DOCUMENTS: list[str] = [
    "INSERT INTO documents (id, household_id, sha256, mime_type, status, source, created_at, "
    "extra) VALUES "
    "(951, 1, 'sha-951', 'application/pdf', 'indexed', 'import', "
    "'2026-06-11 10:00:00+00', "
    '\'{"paperless": {"id": 7, "added": "2025-08-12T19:48:59.078892+02:00"}}\'), '
    "(952, 1, 'sha-952', 'application/pdf', 'indexed', 'import', "
    "'2026-06-11 10:00:01+00', '{\"paperless\": {\"id\": 8}}'), "
    "(953, 1, 'sha-953', 'application/pdf', 'indexed', 'import', "
    '\'2026-06-11 10:00:02+00\', \'{"paperless": {"id": 9, "added": "last tuesday"}}\'), '
    "(954, 1, 'sha-954', 'application/pdf', 'indexed', 'email', "
    '\'2026-07-01 08:00:00+00\', \'{"paperless": {"added": "2025-01-01T00:00:00+00:00"}}\'), '
    # Shaped like a timestamp, but no calendar has a month 13: casting it
    # raises, which must not abort the migration.
    "(955, 1, 'sha-955', 'application/pdf', 'indexed', 'import', "
    "'2026-06-11 10:00:03+00', "
    '\'{"paperless": {"id": 10, "added": "2024-13-01T00:00:00+00:00"}}\')',
    # The import day, as the first ingestion event of each row records it.
    "INSERT INTO ingestion_events (household_id, document_id, event, created_at) VALUES "
    "(1, 951, 'received', '2026-06-11 10:00:00.5+00'), "
    "(1, 951, 'indexed', '2026-06-11 10:05:00+00'), "
    "(1, 952, 'received', '2026-06-11 10:00:01.5+00'), "
    "(1, 953, 'received', '2026-06-11 10:00:02.5+00'), "
    "(1, 954, 'received', '2026-07-01 08:00:00.5+00'), "
    "(1, 955, 'received', '2026-06-11 10:00:03.5+00')",
]

_0095_CREATED_AT: str = (
    "SELECT id, to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US') "
    "FROM documents WHERE id BETWEEN 951 AND 955 ORDER BY id"
)


def test_0095_dates_paperless_imports_by_their_paperless_added_date(
    admin_database_url: str,
) -> None:
    """Upgrade moves an import's ``created_at`` to its Paperless ``added`` date,
    and only that: an import with no date, an unreadable one or an impossible
    one (month 13) keeps the import day, and a document from another source
    is never moved. Downgrade puts back the import day from the document's
    first ingestion event, and a second upgrade lands where the first did."""
    url = create_database(admin_database_url, "library_import_added")
    config = alembic_config(url)
    command.upgrade(config, "0094")
    asyncio.run(_execute(url, _0095_DOCUMENTS))
    before = fetch_all(url, _0095_CREATED_AT)

    command.upgrade(config, "0095")
    upgraded = fetch_all(url, _0095_CREATED_AT)
    assert upgraded == [
        (951, "2025-08-12 17:48:59.078892"),
        (952, "2026-06-11 10:00:01.000000"),
        (953, "2026-06-11 10:00:02.000000"),
        (954, "2026-07-01 08:00:00.000000"),
        (955, "2026-06-11 10:00:03.000000"),
    ]

    command.downgrade(config, "0094")
    assert fetch_all(url, _0095_CREATED_AT) == [
        (951, "2026-06-11 10:00:00.500000"),
        *before[1:],
    ]

    command.upgrade(config, "0095")
    assert fetch_all(url, _0095_CREATED_AT) == upgraded
    # The reader is the migration's own scaffolding, gone once it has run.
    assert (
        fetch_all(
            url, "SELECT proname FROM pg_proc WHERE proname = 'migration_0095_paperless_added'"
        )
        == []
    )


def _tax_kinds(url: str) -> dict[int, list[str]]:
    """Each household's ``tax`` kind names, by household id."""
    rows = fetch_all(url, "SELECT household_id, name FROM kinds WHERE slug = 'tax' ORDER BY id")
    by_household: dict[int, list[str]] = {}
    for household_id, name in rows:
        by_household.setdefault(int(str(household_id)), []).append(str(name))
    return by_household


def test_0096_seeds_a_tax_kind_into_every_household_once(admin_database_url: str) -> None:
    """Every household gets exactly one ``tax`` kind; a hand-made one is left alone.

    Adversarial fixture: three households at 0095 (the migrated first one, a
    bare second, and a third whose owner already made a ``tax`` kind by hand
    under another name). A second upgrade, after a downgrade, must add nothing
    and the downgrade must keep a ``tax`` kind a document uses.
    """
    url = create_database(admin_database_url, "library_0096")
    config = alembic_config(url)
    command.upgrade(config, "0095")
    asyncio.run(
        _execute(
            url,
            [
                "INSERT INTO households (id, name) VALUES (2, 'Second'), (3, 'Third')",
                "INSERT INTO kinds (household_id, slug, name) VALUES (3, 'tax', 'Belasting')",
                "INSERT INTO kinds (household_id, slug, name) VALUES (2, 'invoice', 'Invoice')",
            ],
        )
    )
    assert _tax_kinds(url) == {3: ["Belasting"]}

    command.upgrade(config, "head")

    # Exactly one per household; household 3 keeps its own name.
    assert _tax_kinds(url) == {1: ["Tax"], 2: ["Tax"], 3: ["Belasting"]}
    # Nothing else in household 2 was touched.
    assert fetch_all(
        url, "SELECT count(*) FROM kinds WHERE household_id = 2 AND slug = 'invoice'"
    ) == [(1,)]

    # A document uses household 2's tax kind; the downgrade must not delete it.
    asyncio.run(
        _execute(
            url,
            [
                "INSERT INTO documents (household_id, sha256, mime_type, status, source, language, "
                "kind_id) SELECT 2, 'sha-tax-0096', 'application/pdf', 'indexed', 'upload', 'eng', "
                "id FROM kinds WHERE household_id = 2 AND slug = 'tax'",
            ],
        )
    )
    command.downgrade(config, "0095")
    assert _tax_kinds(url) == {2: ["Tax"], 3: ["Belasting"]}

    # Upgrading again adds one for household 1 only; the others are not doubled.
    command.upgrade(config, "head")
    assert _tax_kinds(url) == {1: ["Tax"], 2: ["Tax"], 3: ["Belasting"]}


_0097_HINT_COLUMN: str = (
    "SELECT data_type, is_nullable FROM information_schema.columns "
    "WHERE table_name = 'kinds' AND column_name = 'hint'"
)


def test_0097_adds_a_nullable_kind_hint_and_the_downgrade_keeps_the_kinds(
    admin_database_url: str,
) -> None:
    """Every kind that exists gets no hint, a hint can be stored, and the
    downgrade drops only the column: the kinds, the hinted one included, stay."""
    url = create_database(admin_database_url, "library_0097")
    config = alembic_config(url)
    command.upgrade(config, "0096")
    assert fetch_all(url, _0097_HINT_COLUMN) == []
    kinds_before = fetch_all(url, "SELECT count(*) FROM kinds")

    command.upgrade(config, "0097")

    assert fetch_all(url, _0097_HINT_COLUMN) == [("text", "YES")]
    assert fetch_all(url, "SELECT count(*) FROM kinds WHERE hint IS NOT NULL") == [(0,)]
    asyncio.run(
        _execute(
            url,
            [
                "INSERT INTO kinds (household_id, slug, name, hint) "
                "VALUES (1, 'payslip', 'Payslip', 'Monthly salary statements.')",
            ],
        )
    )

    command.downgrade(config, "0096")
    assert fetch_all(url, _0097_HINT_COLUMN) == []
    assert fetch_all(url, "SELECT name FROM kinds WHERE slug = 'payslip'") == [("Payslip",)]
    assert fetch_all(url, "SELECT count(*) FROM kinds") == [(kinds_before[0][0] + 1,)]

    # The hint is gone with the column: upgrading again starts every kind without one.
    command.upgrade(config, "0097")
    assert fetch_all(url, "SELECT hint FROM kinds WHERE slug = 'payslip'") == [(None,)]


def test_0098_renames_the_consume_source_to_inbox_and_back(admin_database_url: str) -> None:
    """Every stored ``consume`` reads ``inbox`` after the upgrade, no other
    source moves, the old value is refused from then on, and the downgrade
    puts it back."""
    url = create_database(admin_database_url, "library_0098")
    config = alembic_config(url)
    command.upgrade(config, "0097")
    insert = (
        "INSERT INTO documents (id, household_id, sha256, mime_type, status, source) "
        "VALUES ({id}, 1, 'sha-{id}', 'application/pdf', 'indexed', '{source}')"
    )
    asyncio.run(
        _execute(
            url, [insert.format(id=981, source="consume"), insert.format(id=982, source="email")]
        )
    )
    sources = "SELECT id, source FROM documents ORDER BY id"

    command.upgrade(config, "0098")
    assert fetch_all(url, sources) == [(981, "inbox"), (982, "email")]
    with pytest.raises(IntegrityError, match="ck_documents_document_source"):
        asyncio.run(_execute(url, [insert.format(id=983, source="consume")]))
    asyncio.run(_execute(url, [insert.format(id=984, source="inbox")]))

    command.downgrade(config, "0097")
    assert fetch_all(url, sources) == [(981, "consume"), (982, "email"), (984, "consume")]
