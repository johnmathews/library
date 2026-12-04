"""Composite household keys and per-household uniques (migrations 0047 and 0050).

A household-owned row references its parent by ``(household_id, id)``, so the
database refuses a row that points into another household, and names are
unique per household. These tests make a second household directly, as the
owner, inside a transaction that is rolled back.

The old single-column foreign keys are still in the database until the
contract step. They mask some of what is tested here, so the tests that need
the new constraint alone drop the old one inside the rolled-back transaction.
Nothing outlives the test. The old instance-wide uniques are all gone at head:
migration 0050 dropped the three on the dedup keys (``DROPPED_BY_0050``): a
document's ``sha256`` and ``paperless_id``, and an open hold's Message-ID.
Migration 0051 dropped a chart's name (``DROPPED_BY_0051``), and 0052 the
seven on taxonomy names, slugs and keys (``DROPPED_BY_0052``).
"""

import asyncio
import re
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from alembic import command
from sqlalchemy import ForeignKeyConstraint, Index, UniqueConstraint, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine
from sqlalchemy.orm import RelationshipProperty
from sqlalchemy.pool import NullPool

from library.models import (
    TENANT_TABLES,
    Base,
    Document,
    DocumentSource,
    IngestionEvent,
    Kind,
    Recipient,
    Sender,
    Tag,
)
from tests.conftest import PROJECT_ROOT, alembic_config, create_database, fetch_all, migrate_to_head
from tests.test_migrations import (
    _REFERENCES,
    _dirty_database_at_0045,
    _execute,
    _row_counts,
)

pytestmark = pytest.mark.integration

#: ``(table, column, referred table)`` for every reference between two
#: household-owned tables. Each has a composite key named
#: ``fk_<table>_household_id_<column>_<referred>``.
COMPOSITE_KEYS: tuple[tuple[str, str, str], ...] = (
    ("documents", "sender_id", "senders"),
    ("documents", "recipient_id", "recipients"),
    ("documents", "kind_id", "kinds"),
    ("document_chunks", "document_id", "documents"),
    ("document_chunks", "comment_id", "document_comments"),
    ("document_pages", "document_id", "documents"),
    ("document_comments", "document_id", "documents"),
    ("ingestion_events", "document_id", "documents"),
    ("note_versions", "document_id", "documents"),
    ("spend_lines", "document_id", "documents"),
    ("document_tags", "document_id", "documents"),
    ("document_tags", "tag_id", "tags"),
    ("document_projects", "document_id", "documents"),
    ("document_projects", "project_id", "projects"),
    ("document_matters", "document_id", "documents"),
    ("document_matters", "matter_id", "matters"),
    ("document_labels", "document_id", "documents"),
    ("document_labels", "facet_id", "facets"),
    ("line_labels", "line_id", "spend_lines"),
    ("line_labels", "facet_id", "facets"),
    ("facet_values", "facet_id", "facets"),
    ("facet_values", "parent_id", "facet_values"),
    ("facet_value_aliases", "facet_value_id", "facet_values"),
    ("facet_value_suggestions", "facet_id", "facets"),
    ("facet_value_suggestions", "document_id", "documents"),
    ("payment_overrides", "doc_a", "documents"),
    ("payment_overrides", "doc_b", "documents"),
    ("ask_turns", "thread_id", "ask_threads"),
)

#: New per-household unique -> (table, the instance-wide unique it mirrors, column).
PER_HOUSEHOLD_UNIQUES: dict[str, tuple[str, str, str]] = {
    "uq_senders_household_id_name": ("senders", "uq_senders_name", "name"),
    "uq_recipients_household_id_name": ("recipients", "uq_recipients_name", "name"),
    "uq_tags_household_id_slug": ("tags", "uq_tags_slug", "slug"),
    "uq_kinds_household_id_slug": ("kinds", "uq_kinds_slug", "slug"),
    "uq_projects_household_id_slug": ("projects", "uq_projects_slug", "slug"),
    "uq_matters_household_id_slug": ("matters", "uq_matters_slug", "slug"),
    "uq_facets_household_id_key": ("facets", "facets_key", "key"),
    "uq_charts_household_id_name": ("charts", "uq_charts_name", "name"),
    "uq_documents_household_id_sha256": ("documents", "uq_documents_sha256", "sha256"),
    "uq_documents_household_id_paperless_id": (
        "documents",
        "uq_documents_paperless_id",
        "paperless_id",
    ),
    "ix_held_emails_household_id_message_id_held": (
        "held_emails",
        "ix_held_emails_message_id_held",
        "message_id",
    ),
}

#: The instance-wide uniques migration 0050 dropped, each beside its
#: per-household replacement in ``PER_HOUSEHOLD_UNIQUES``.
DROPPED_BY_0050: frozenset[str] = frozenset(
    {"uq_documents_sha256", "uq_documents_paperless_id", "ix_held_emails_message_id_held"}
)

#: The instance-wide unique migration 0051 dropped: a chart's name.
DROPPED_BY_0051: frozenset[str] = frozenset({"uq_charts_name"})

#: The instance-wide uniques migration 0052 dropped: taxonomy names, slugs and keys.
DROPPED_BY_0052: frozenset[str] = frozenset(
    {
        "uq_senders_name",
        "uq_recipients_name",
        "uq_tags_slug",
        "uq_kinds_slug",
        "uq_projects_slug",
        "uq_matters_slug",
        "facets_key",
    }
)

#: Every instance-wide unique of ``PER_HOUSEHOLD_UNIQUES`` gone at head.
DROPPED_AT_HEAD: frozenset[str] = DROPPED_BY_0050 | DROPPED_BY_0051 | DROPPED_BY_0052

#: Every relationship between two household-owned tables, by ``Class.attr``.
#: A new one has to be added here, and so has to be pinned like the rest.
PINNED_RELATIONSHIPS: frozenset[str] = frozenset(
    {
        "Document.sender",
        "Document.recipient",
        "Document.kind",
        "Document.tags",
        "Document.projects",
        "Document.matters",
        "Document.events",
        "Document.chunks",
        "Document.comments",
        "Document.pages",
        "DocumentChunk.document",
        "DocumentPage.document",
        "IngestionEvent.document",
        "DocumentComment.document",
        "AskThread.turns",
        "AskTurn.thread",
    }
)


def _fk_name(table: str, column: str, referred: str) -> str:
    return f"fk_{table}_household_id_{column}_{referred}"


@pytest.fixture(scope="module")
def tenancy_url(admin_database_url: str) -> str:
    """A database of this module's own, migrated to head.

    Not the shared API database: the tests here insert a second household and
    drop constraints, and although every test rolls back, a household row left
    by a failed test must never reach the API suite.
    """
    url = create_database(admin_database_url, "library_tenancy")
    migrate_to_head(url)
    return url


@pytest.fixture(scope="module")
def tenancy_url_at_0049(admin_database_url: str) -> str:
    """A database migrated to 0049, before migration 0050 dropped the dedup uniques."""
    url = create_database(admin_database_url, "library_tenancy_0049")
    command.upgrade(alembic_config(url), "0049")
    return url


@pytest.fixture
async def conn(tenancy_url: str) -> AsyncIterator[AsyncConnection]:
    """A connection inside a transaction that is always rolled back."""
    engine = create_async_engine(tenancy_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                yield connection
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def _scalar(conn: AsyncConnection, sql: str, **params: object) -> Any:
    return (await conn.execute(text(sql), params)).scalar_one()


async def _household(conn: AsyncConnection) -> int:
    return int(await _scalar(conn, "INSERT INTO households (name) VALUES ('second') RETURNING id"))


async def _document(conn: AsyncConnection, household_id: int, marker: str) -> int:
    return int(
        await _scalar(
            conn,
            "INSERT INTO documents (household_id, sha256, mime_type, source) "
            "VALUES (:h, :sha, 'application/pdf', 'upload') RETURNING id",
            h=household_id,
            sha=marker,
        )
    )


#: How to insert one row of each lookup or collection table, named ``:v``.
_PARENT_INSERTS: dict[str, str] = {
    "senders": "INSERT INTO senders (household_id, name) VALUES (:h, :v) RETURNING id",
    "recipients": "INSERT INTO recipients (household_id, name) VALUES (:h, :v) RETURNING id",
    "kinds": "INSERT INTO kinds (household_id, slug, name) VALUES (:h, :v, :v) RETURNING id",
    "tags": "INSERT INTO tags (household_id, slug, name) VALUES (:h, :v, :v) RETURNING id",
    "projects": "INSERT INTO projects (household_id, slug, name) VALUES (:h, :v, :v) RETURNING id",
    "matters": "INSERT INTO matters (household_id, slug, name) VALUES (:h, :v, :v) RETURNING id",
}


async def _parent(conn: AsyncConnection, table: str, household_id: int, value: str) -> int:
    return int(await _scalar(conn, _PARENT_INSERTS[table], h=household_id, v=value))


# --- The database refuses a pointer into another household ------------------

_DOCUMENT_LOOKUPS: tuple[tuple[str, str], ...] = (
    ("sender_id", "senders"),
    ("recipient_id", "recipients"),
    ("kind_id", "kinds"),
)


@pytest.mark.parametrize(("column", "parent"), _DOCUMENT_LOOKUPS)
async def test_a_document_cannot_point_at_another_households_lookup(
    conn: AsyncConnection, column: str, parent: str
) -> None:
    other = await _household(conn)
    document_id = await _document(conn, other, "cross-household-doc")
    own = await _parent(conn, parent, other, "own-lookup")
    foreign = await _parent(conn, parent, 1, "foreign-lookup")
    update = text(f"UPDATE documents SET {column} = :p WHERE id = :d")

    # The control: the same pointer within the household is fine.
    await conn.execute(update, {"p": own, "d": document_id})

    with pytest.raises(IntegrityError, match=_fk_name("documents", column, parent)):
        async with conn.begin_nested():
            await conn.execute(update, {"p": foreign, "d": document_id})


@pytest.mark.parametrize(
    ("link_table", "column", "parent"),
    [
        ("document_tags", "tag_id", "tags"),
        ("document_projects", "project_id", "projects"),
        ("document_matters", "matter_id", "matters"),
    ],
)
async def test_a_link_row_cannot_join_two_households(
    conn: AsyncConnection, link_table: str, column: str, parent: str
) -> None:
    other = await _household(conn)
    document_id = await _document(conn, other, "cross-household-link")
    own = await _parent(conn, parent, other, "own-collection")
    foreign = await _parent(conn, parent, 1, "foreign-collection")
    insert = text(
        f"INSERT INTO {link_table} (household_id, document_id, {column}) VALUES (:h, :d, :p)"
    )

    await conn.execute(insert, {"h": other, "d": document_id, "p": own})

    # Stamped with the document's household, the collection is the stranger...
    with pytest.raises(IntegrityError, match=_fk_name(link_table, column, parent)):
        async with conn.begin_nested():
            await conn.execute(insert, {"h": other, "d": document_id, "p": foreign})
    # ...and stamped with the collection's, the document is.
    with pytest.raises(IntegrityError, match=_fk_name(link_table, "document_id", "documents")):
        async with conn.begin_nested():
            await conn.execute(insert, {"h": 1, "d": document_id, "p": foreign})


# --- Deleting a lookup clears only its own column ----------------------------


@pytest.mark.parametrize(("column", "parent"), _DOCUMENT_LOOKUPS)
async def test_deleting_a_lookup_nulls_only_that_column(
    conn: AsyncConnection, column: str, parent: str
) -> None:
    """``ON DELETE SET NULL (col)``, not plain ``SET NULL``.

    A plain ``SET NULL`` on the composite key would null ``household_id`` too,
    which is ``NOT NULL``, so the delete would fail. The composite key is the
    only one (migration 0082 dropped the single-column key). The document is in
    household 2, so a household reset to 1 would show.
    """
    other = await _household(conn)
    document_id = await _document(conn, other, "lookup-delete")
    ids = {
        col: await _parent(conn, table, other, f"lookup-{table}")
        for col, table in _DOCUMENT_LOOKUPS
    }
    await conn.execute(
        text(
            "UPDATE documents SET sender_id = :sender_id, recipient_id = :recipient_id, "
            "kind_id = :kind_id WHERE id = :d"
        ),
        {**ids, "d": document_id},
    )

    await conn.execute(text(f"DELETE FROM {parent} WHERE id = :p"), {"p": ids[column]})

    row = (
        await conn.execute(
            text(
                "SELECT household_id, sender_id, recipient_id, kind_id FROM documents WHERE id = :d"
            ),
            {"d": document_id},
        )
    ).one()
    expected = {**ids, column: None}
    assert tuple(row) == (
        other,
        expected["sender_id"],
        expected["recipient_id"],
        expected["kind_id"],
    )


# --- Names are unique per household ------------------------------------------

#: Per new unique: the insert (``:h`` household, ``:v`` value), a value, and
#: rows that must still be allowed twice in one household, because the old
#: unique allowed them (NULLs, and held emails that are no longer open).
_UNIQUE_CASES: dict[str, tuple[str, object, tuple[str, ...]]] = {
    "uq_senders_household_id_name": (_PARENT_INSERTS["senders"], "Twin", ()),
    "uq_recipients_household_id_name": (_PARENT_INSERTS["recipients"], "Twin", ()),
    "uq_tags_household_id_slug": (_PARENT_INSERTS["tags"], "twin", ()),
    "uq_kinds_household_id_slug": (_PARENT_INSERTS["kinds"], "twin", ()),
    "uq_projects_household_id_slug": (_PARENT_INSERTS["projects"], "twin", ()),
    "uq_matters_household_id_slug": (_PARENT_INSERTS["matters"], "twin", ()),
    "uq_facets_household_id_key": (
        "INSERT INTO facets (household_id, key, label) VALUES (:h, :v, :v)",
        "twin",
        (),
    ),
    "uq_charts_household_id_name": (
        "INSERT INTO charts (household_id, name, question_text, rule, display_currency) "
        "VALUES (:h, :v, 'q', CAST('{}' AS jsonb), 'EUR')",
        "Twin",
        (),
    ),
    "uq_documents_household_id_sha256": (
        "INSERT INTO documents (household_id, sha256, mime_type, source) "
        "VALUES (:h, :v, 'application/pdf', 'upload')",
        "twin-sha",
        (),
    ),
    "uq_documents_household_id_paperless_id": (
        "INSERT INTO documents (household_id, sha256, mime_type, source, paperless_id) "
        "VALUES (:h, CAST(gen_random_uuid() AS text), 'application/pdf', 'upload', :v)",
        4242,
        (
            "INSERT INTO documents (household_id, sha256, mime_type, source) "
            "VALUES (:h, CAST(gen_random_uuid() AS text), 'application/pdf', 'upload')",
        ),
    ),
    "ix_held_emails_household_id_message_id_held": (
        "INSERT INTO held_emails (household_id, message_id, verdict, imap_folder) "
        "VALUES (:h, :v, 'llm_hold', 'INBOX')",
        "<twin@example.invalid>",
        (
            "INSERT INTO held_emails (household_id, message_id, verdict, imap_folder, status) "
            "VALUES (:h, '<twin@example.invalid>', 'llm_hold', 'INBOX', 'dismissed')",
            "INSERT INTO held_emails (household_id, message_id, verdict, imap_folder) "
            "VALUES (:h, NULL, 'llm_hold', 'INBOX')",
        ),
    ),
}


def test_every_per_household_unique_has_a_case() -> None:
    assert set(_UNIQUE_CASES) == set(PER_HOUSEHOLD_UNIQUES)


@pytest.mark.parametrize("name", sorted(PER_HOUSEHOLD_UNIQUES))
async def test_two_households_can_share_a_name_but_one_household_cannot_repeat_it(
    conn: AsyncConnection, name: str
) -> None:
    """At head the per-household unique is the only one: migrations 0050, 0051
    and 0052 dropped every instance-wide unique it mirrors."""
    _, old, _ = PER_HOUSEHOLD_UNIQUES[name]
    insert, value, allowed_twice = _UNIQUE_CASES[name]
    assert old in DROPPED_AT_HEAD, old
    other = await _household(conn)

    await conn.execute(text(insert), {"h": 1, "v": value})
    await conn.execute(text(insert), {"h": other, "v": value})
    for statement in allowed_twice:
        await conn.execute(text(statement), {"h": 1})
        await conn.execute(text(statement), {"h": 1})

    with pytest.raises(IntegrityError, match=name):
        async with conn.begin_nested():
            await conn.execute(text(insert), {"h": 1, "v": value})


def _index_definitions(url: str) -> dict[str, str]:
    return {
        str(name): str(definition)
        for name, definition in fetch_all(
            url, "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
        )
    }


def _constraint_kinds(url: str) -> dict[str, str]:
    return {
        str(name): str(kind)
        for name, kind in fetch_all(
            url,
            "SELECT conname, CAST(contype AS text) FROM pg_constraint "
            "WHERE connamespace = CAST('public' AS regnamespace)",
        )
    }


def test_each_per_household_unique_mirrors_the_instance_wide_one(
    tenancy_url_at_0049: str,
) -> None:
    """Same columns, predicate and kind (constraint or bare index), with
    ``household_id`` leading. Read at 0049, where every old one is still there
    beside its replacement."""
    definitions = _index_definitions(tenancy_url_at_0049)
    constraints = _constraint_kinds(tenancy_url_at_0049)
    for name, (_, old, column) in PER_HOUSEHOLD_UNIQUES.items():
        mirrored = (
            str(definitions[old])
            .replace(old, name)
            .replace(f"({column})", f"(household_id, {column})", 1)
        )
        assert definitions.get(name) == mirrored, name
        assert constraints.get(name) == constraints.get(old), name


def test_head_dropped_the_replaced_uniques_and_kept_their_replacements(
    tenancy_url: str, tenancy_url_at_0049: str
) -> None:
    """At head every instance-wide unique is gone: the three on the dedup keys
    (0050), the chart name's (0051) and the seven on taxonomy names, slugs and
    keys (0052). Every per-household unique is exactly what it was at 0049."""
    head_definitions = _index_definitions(tenancy_url)
    before = _index_definitions(tenancy_url_at_0049)
    for name, (_, old, _) in PER_HOUSEHOLD_UNIQUES.items():
        assert head_definitions.get(name) == before[name], name
        if old in DROPPED_AT_HEAD:
            assert old not in head_definitions, old
        else:
            assert head_definitions.get(old) == before[old], old


# --- Every reference has a composite key with the same ON DELETE -------------

_FOREIGN_KEYS = """
SELECT con.conname, rel.relname, ref.relname, CAST(con.confdeltype AS text),
       pg_get_constraintdef(con.oid),
       ARRAY(SELECT a.attname FROM unnest(con.conkey) WITH ORDINALITY k(n, i)
             JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.n ORDER BY k.i),
       ARRAY(SELECT a.attname FROM unnest(con.confkey) WITH ORDINALITY k(n, i)
             JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.n ORDER BY k.i)
FROM pg_constraint con
JOIN pg_class rel ON rel.oid = con.conrelid
JOIN pg_class ref ON ref.oid = con.confrelid
WHERE con.contype = 'f' AND con.connamespace = CAST('public' AS regnamespace)
"""


def _foreign_keys(url: str) -> list[tuple[Any, ...]]:
    return fetch_all(url, _FOREIGN_KEYS)


#: Each composite key's ``ON DELETE``: ``c`` CASCADE, ``r`` RESTRICT, ``n`` SET
#: NULL (of the column alone). What the single-column key it replaced had.
_SET_NULL_KEYS: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("documents", "sender_id", "senders"),
        ("documents", "recipient_id", "recipients"),
        ("documents", "kind_id", "kinds"),
    }
)
_RESTRICT_KEYS: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("document_labels", "facet_id", "facets"),
        ("facet_values", "facet_id", "facets"),
        ("facet_values", "parent_id", "facet_values"),
        ("line_labels", "facet_id", "facets"),
    }
)


def test_every_reference_between_household_tables_is_a_composite_key(tenancy_url: str) -> None:
    """Read from the catalog: every reference from one household table to
    another is a composite key on ``(household_id, <column>)``, with the
    ``ON DELETE`` its single-column key had, where ``SET NULL`` clears only the
    column; no single-column key between household tables is left (0082)."""
    rows = _foreign_keys(tenancy_url)
    single = {
        (str(table), str(cols[0]), str(referred))
        for _, table, referred, _, _, cols, _ in rows
        if len(cols) == 1 and {table, referred} <= TENANT_TABLES and cols[0] != "household_id"
    }
    composite = {
        (str(table), str(cols[1]), str(referred)): (str(name), str(action), str(definition))
        for name, table, referred, action, definition, cols, refcols in rows
        if list(cols)[:1] == ["household_id"]
        and len(cols) == 2
        and list(refcols) == ["household_id", "id"]
    }

    assert single == set()
    assert set(composite) == set(COMPOSITE_KEYS)
    for key, (name, action, definition) in composite.items():
        table, column, referred = key
        assert name == _fk_name(table, column, referred)
        expected = "n" if key in _SET_NULL_KEYS else "r" if key in _RESTRICT_KEYS else "c"
        assert action == expected, key
        if action == "n":
            assert definition.endswith(f"ON DELETE SET NULL ({column})"), definition


# --- The model says what the database has ------------------------------------


def _model_ondelete(definition: str) -> str | None:
    match = re.search(r"ON DELETE (.+)$", definition)
    return match.group(1) if match else None


def test_the_model_declares_the_same_composite_keys_and_uniques(tenancy_url: str) -> None:
    """No autogenerate check compares the model with the database, so this one
    does, for what migration 0047 adds.

    Neither has a single-column key between household tables (0082).
    """
    model_keys: dict[str, tuple[Any, ...]] = {}
    model_uniques: dict[str, tuple[str, tuple[str, ...]]] = {}
    model_single: set[tuple[str, str, str]] = set()
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            columns = tuple(column.name for column in constraint.columns)
            if isinstance(constraint, ForeignKeyConstraint):
                referred = constraint.referred_table.name
                if columns[:1] == ("household_id",) and len(columns) == 2:
                    model_keys[str(constraint.name)] = (
                        table.name,
                        columns,
                        referred,
                        tuple(element.column.name for element in constraint.elements),
                        constraint.ondelete,
                    )
                elif (
                    len(columns) == 1
                    and columns != ("household_id",)
                    and {table.name, referred} <= TENANT_TABLES
                ):
                    model_single.add((table.name, columns[0], referred))
            elif isinstance(constraint, UniqueConstraint) and str(constraint.name) in (
                PER_HOUSEHOLD_UNIQUES
            ):
                model_uniques[str(constraint.name)] = (table.name, columns)
        for index in table.indexes:
            if isinstance(index, Index) and str(index.name) in PER_HOUSEHOLD_UNIQUES:
                assert index.unique
                model_uniques[str(index.name)] = (
                    table.name,
                    tuple(str(getattr(expr, "name", expr)) for expr in index.expressions),
                )

    database_keys = {
        str(name): (
            str(table),
            tuple(cols),
            str(referred),
            tuple(refcols),
            _model_ondelete(str(definition)),
        )
        for name, table, referred, _, definition, cols, refcols in _foreign_keys(tenancy_url)
        if list(cols)[:1] == ["household_id"] and len(cols) == 2
    }
    assert model_keys == database_keys
    assert model_single == set(), "a single-column key between household tables is declared"
    assert model_uniques == {
        name: (table, ("household_id", column))
        for name, (table, _, column) in PER_HOUSEHOLD_UNIQUES.items()
    }


# --- The ORM writes only the reference column --------------------------------


def _tenant_relationships() -> Iterator[tuple[str, RelationshipProperty[Any]]]:
    for mapper in Base.registry.mappers:
        for relationship in mapper.relationships:
            tables = {mapper.local_table.name, relationship.mapper.local_table.name}
            if tables <= TENANT_TABLES:
                yield f"{mapper.class_.__name__}.{relationship.key}", relationship


def test_every_relationship_between_household_tables_is_pinned() -> None:
    """Each joins on household equality and synchronises only its reference
    column, never ``household_id``. Clearing a relationship then writes
    ``NULL`` to the reference column alone, and filling one never moves a row
    to another household."""
    found = dict(_tenant_relationships())
    assert set(found) == PINNED_RELATIONSHIPS

    for name, relationship in found.items():
        synchronised = [
            column.name
            for pair in (*relationship.synchronize_pairs, *relationship.secondary_synchronize_pairs)
            for column in pair
        ]
        assert "household_id" not in synchronised, name
        household_pairs = [
            (local, remote)
            for local, remote in relationship.local_remote_pairs
            if local.name == remote.name == "household_id"
        ]
        expected = 2 if relationship.secondary is not None else 1
        assert len(household_pairs) == expected, name


_CONFIGURE_MAPPERS = """
import warnings
from sqlalchemy.exc import SAWarning
warnings.simplefilter("error", SAWarning)
import library.models
from sqlalchemy.orm import configure_mappers
configure_mappers()
print("configured")
try:
    warnings.warn("probe", SAWarning)
except SAWarning:
    print("probe raised")
"""


def test_configuring_the_mappers_raises_no_sqlalchemy_warning() -> None:
    """In a fresh interpreter: in this one the mappers were configured long
    ago, and configuring them again does nothing. ``python -W error::...``
    would not work either, because it ignores a filter for a module that is
    not imported yet; the filter is set in code, and the probe proves it is
    on."""
    result = subprocess.run(
        [sys.executable, "-c", _CONFIGURE_MAPPERS],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split("\n")[:2] == ["configured", "probe raised"]


@pytest.fixture
async def orm_session(tenancy_url: str) -> AsyncIterator[tuple[AsyncSession, list[str]]]:
    """An ORM session inside a rolled-back transaction, and the SQL it sends."""
    engine = create_async_engine(tenancy_url, poolclass=NullPool)
    statements: list[str] = []

    def _record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _record)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                async with AsyncSession(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                    expire_on_commit=False,
                ) as session:
                    yield session, statements
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


def _only(statements: list[str], prefix: str) -> str:
    matching = [s for s in statements if s.lstrip().upper().startswith(prefix)]
    assert len(matching) == 1, statements
    return matching[0]


def _insert_columns(insert: str) -> list[str]:
    columns = re.search(r"\((.*?)\)", insert)
    assert columns is not None, insert
    return [column.strip() for column in columns.group(1).split(",")]


def _set_columns(update: str) -> set[str]:
    set_clause = re.search(r"\bSET (.*?) WHERE\b", update, re.S)
    assert set_clause is not None, update
    return {part.split("=")[0].strip() for part in set_clause.group(1).split(",")}


async def _loaded_document(session: AsyncSession, document_id: int) -> Document:
    session.expunge_all()
    return (await session.execute(select(Document).where(Document.id == document_id))).scalar_one()


@pytest.mark.parametrize("attribute", ["sender", "recipient", "kind"])
async def test_clearing_a_lookup_writes_only_its_column(
    orm_session: tuple[AsyncSession, list[str]], attribute: str
) -> None:
    session, statements = orm_session
    document = Document(
        sha256=f"orm-clear-{attribute}",
        mime_type="application/pdf",
        source=DocumentSource.UPLOAD,
        sender=Sender(name="ORM sender"),
        recipient=Recipient(name="ORM recipient"),
        kind=Kind(slug="orm-kind", name="ORM kind"),
    )
    session.add(document)
    await session.flush()
    # Loaded back through the pinned join, as a request would load it.
    document = await _loaded_document(session, document.id)
    assert getattr(document, attribute) is not None

    statements.clear()
    setattr(document, attribute, None)
    await session.flush()

    update = _only(statements, "UPDATE DOCUMENTS")
    assert _set_columns(update) == {f"{attribute}_id", "updated_at"}
    row = (
        await session.execute(
            select(Document.household_id, getattr(Document, f"{attribute}_id")).where(
                Document.id == document.id
            )
        )
    ).one()
    assert tuple(row) == (1, None)


async def test_tag_links_write_only_the_link_columns(
    orm_session: tuple[AsyncSession, list[str]],
) -> None:
    """Removing a tag deletes by the link's key alone, and adding one inserts
    the two references alone: ``household_id`` comes from the column's
    database default, the transaction's household (here the test's, 1). The
    relationship itself never writes ``household_id``."""
    session, statements = orm_session
    old, new = Tag(slug="orm-old", name="old"), Tag(slug="orm-new", name="new")
    document = Document(
        sha256="orm-tags", mime_type="application/pdf", source=DocumentSource.UPLOAD, tags=[old]
    )
    session.add_all([document, new])
    await session.flush()
    document = await _loaded_document(session, document.id)
    assert [tag.slug for tag in document.tags] == ["orm-old"]
    new = await session.get_one(Tag, new.id)

    statements.clear()
    document.tags.remove(document.tags[0])
    document.tags.append(new)
    await session.flush()

    delete = _only(statements, "DELETE FROM DOCUMENT_TAGS")
    assert re.findall(r"document_tags\.(\w+) =", delete) == ["document_id", "tag_id"]
    insert = _only(statements, "INSERT INTO DOCUMENT_TAGS")
    assert _insert_columns(insert) == ["document_id", "tag_id"]
    links = (
        await session.execute(
            text("SELECT household_id, tag_id FROM document_tags WHERE document_id = :d"),
            {"d": document.id},
        )
    ).all()
    assert [tuple(link) for link in links] == [(1, new.id)]


async def test_a_child_appended_to_a_document_takes_only_its_reference(
    orm_session: tuple[AsyncSession, list[str]],
) -> None:
    """The relationship writes ``document_id``; ``household_id`` is left to the
    column's database default and read back in the same ``INSERT``."""
    session, statements = orm_session
    document = Document(
        sha256="orm-events", mime_type="application/pdf", source=DocumentSource.UPLOAD
    )
    session.add(document)
    await session.flush()
    document = await _loaded_document(session, document.id)

    statements.clear()
    document.events.append(IngestionEvent(event="probe"))
    await session.flush()

    insert = _only(statements, "INSERT INTO INGESTION_EVENTS")
    columns = _insert_columns(insert)
    assert "document_id" in columns and "household_id" not in columns
    assert "RETURNING" in insert and "household_id" in insert.split("RETURNING")[1]


# --- The migration on a database with data -----------------------------------


def _new_constraints(url: str) -> set[str]:
    names = {str(name) for (name,) in fetch_all(url, "SELECT conname FROM pg_constraint")}
    names |= {str(name) for (name,) in fetch_all(url, "SELECT indexname FROM pg_indexes")}
    expected = {_fk_name(*key) for key in COMPOSITE_KEYS} | set(PER_HOUSEHOLD_UNIQUES)
    return names & expected


def test_0047_upgrade_downgrade_upgrade_keeps_every_row(admin_database_url: str) -> None:
    """0046 -> 0047 -> 0046 -> 0047 on a database holding a row in every
    household table, rows that point at each other included."""
    url = _dirty_database_at_0045(admin_database_url, "library_tenancy_cycle")
    config = alembic_config(url)
    command.upgrade(config, "0046")
    counts = _row_counts(url)
    references = fetch_all(url, _REFERENCES)
    assert all(count > 0 for count in counts.values()), counts
    every = {_fk_name(*key) for key in COMPOSITE_KEYS} | set(PER_HOUSEHOLD_UNIQUES)
    assert _new_constraints(url) == set()

    for _ in range(2):
        command.upgrade(config, "0047")
        assert _new_constraints(url) == every
        assert _row_counts(url) == counts
        assert fetch_all(url, _REFERENCES) == references

        command.downgrade(config, "0046")
        assert _new_constraints(url) == set()
        assert _row_counts(url) == counts
        assert fetch_all(url, _REFERENCES) == references


def test_0047_refuses_a_database_that_already_crosses_households(
    admin_database_url: str,
) -> None:
    """The keys are validated as they are added: a cross-household pointer
    already in the data fails the upgrade, and the upgrade changes nothing."""
    url = _dirty_database_at_0045(admin_database_url, "library_tenancy_crossed")
    config = alembic_config(url)
    command.upgrade(config, "0046")
    asyncio.run(
        _execute(
            url,
            [
                "INSERT INTO households (id, name) VALUES (2, 'second')",
                "UPDATE documents SET household_id = 2 WHERE id = 802",
            ],
        )
    )

    with pytest.raises(
        IntegrityError, match=r'violates foreign key constraint "fk_\w+_household_id_'
    ):
        command.upgrade(config, "0047")
    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0046",)]
    assert _new_constraints(url) == set()


# --- Migration 0050: the dedup keys become per household alone ----------------

#: Two households holding different files, paperless ids and open Message-IDs.
_DISTINCT_DEDUP_ROWS: tuple[str, ...] = (
    "INSERT INTO households (id, name) VALUES (2, 'second')",
    "INSERT INTO documents (household_id, sha256, mime_type, source, paperless_id) VALUES "
    "(1, 'sha-one', 'application/pdf', 'upload', 11), "
    "(2, 'sha-two', 'application/pdf', 'upload', 22)",
    "INSERT INTO held_emails (household_id, message_id, verdict, imap_folder) VALUES "
    "(1, '<one@example.invalid>', 'llm_hold', 'INBOX'), "
    "(2, '<two@example.invalid>', 'llm_hold', 'INBOX')",
)

_DEDUP_ROWS = (
    "SELECT household_id, sha256, paperless_id FROM documents ORDER BY id",
    "SELECT household_id, message_id FROM held_emails ORDER BY id",
)


def _dedup_state(url: str) -> tuple[list[tuple[Any, ...]], ...]:
    return tuple(fetch_all(url, query) for query in _DEDUP_ROWS)


def _dropped_present(url: str) -> set[str]:
    return set(_index_definitions(url)) & DROPPED_BY_0050


def test_0050_downgrade_recreates_the_instance_wide_uniques_when_nothing_is_shared(
    admin_database_url: str, tenancy_url_at_0049: str
) -> None:
    """0050 -> 0049 -> 0050, twice, on two households with distinct values: the
    downgrade puts the three uniques back exactly as 0049 had them, the upgrade
    drops them, and every row stays."""
    url = create_database(admin_database_url, "library_tenancy_0050_cycle")
    config = alembic_config(url)
    command.upgrade(config, "0050")
    asyncio.run(_execute(url, list(_DISTINCT_DEDUP_ROWS)))
    state = _dedup_state(url)
    assert _dropped_present(url) == set()
    as_at_0049 = {
        name: definition
        for name, definition in _index_definitions(tenancy_url_at_0049).items()
        if name in DROPPED_BY_0050
    }
    kinds_at_0049 = _constraint_kinds(tenancy_url_at_0049)

    for _ in range(2):
        command.downgrade(config, "0049")
        definitions = _index_definitions(url)
        assert {name: definitions[name] for name in DROPPED_BY_0050} == as_at_0049
        kinds = _constraint_kinds(url)
        assert {name: kinds.get(name) for name in DROPPED_BY_0050} == {
            name: kinds_at_0049.get(name) for name in DROPPED_BY_0050
        }
        assert _dedup_state(url) == state

        command.upgrade(config, "0050")
        assert _dropped_present(url) == set()
        assert _dedup_state(url) == state


@pytest.mark.parametrize(
    ("shared", "unique"),
    [
        (
            "INSERT INTO documents (household_id, sha256, mime_type, source) "
            "VALUES (2, 'sha-one', 'application/pdf', 'upload')",
            "uq_documents_sha256",
        ),
        (
            "INSERT INTO documents (household_id, sha256, mime_type, source, paperless_id) "
            "VALUES (2, 'sha-three', 'application/pdf', 'upload', 11)",
            "uq_documents_paperless_id",
        ),
        (
            "INSERT INTO held_emails (household_id, message_id, verdict, imap_folder) "
            "VALUES (2, '<one@example.invalid>', 'llm_hold', 'INBOX')",
            "ix_held_emails_message_id_held",
        ),
    ],
)
def test_0050_downgrade_fails_once_two_households_share_a_value(
    admin_database_url: str, shared: str, unique: str
) -> None:
    """The way back is closed once a second household holds the same file,
    paperless id or open Message-ID: the downgrade fails and changes nothing."""
    url = create_database(admin_database_url, "library_tenancy_0050_shared")
    config = alembic_config(url)
    command.upgrade(config, "0050")
    asyncio.run(_execute(url, [*_DISTINCT_DEDUP_ROWS, shared]))
    state = _dedup_state(url)

    with pytest.raises(IntegrityError, match=unique):
        command.downgrade(config, "0049")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0050",)]
    assert _dropped_present(url) == set()
    assert _dedup_state(url) == state


def test_0050_refuses_to_drop_a_unique_whose_replacement_is_missing(
    admin_database_url: str,
) -> None:
    """Dropping an instance-wide unique with no per-household one beside it would
    leave the key unique nowhere, so the upgrade refuses and changes nothing."""
    url = create_database(admin_database_url, "library_tenancy_0050_guard")
    config = alembic_config(url)
    command.upgrade(config, "0049")
    asyncio.run(
        _execute(
            url, ["ALTER TABLE documents DROP CONSTRAINT uq_documents_household_id_paperless_id"]
        )
    )

    with pytest.raises(RuntimeError, match="uq_documents_household_id_paperless_id"):
        command.upgrade(config, "0050")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0049",)]
    assert _dropped_present(url) == DROPPED_BY_0050
