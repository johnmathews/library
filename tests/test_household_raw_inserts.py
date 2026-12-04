"""No raw SQL ``INSERT`` into a household table leaves out ``household_id``.

A row written without a ``household_id`` takes its household from the
column's database default, the Postgres setting (migration 0082). A session
with no household of its own (a system session inside ``household_context``)
hands that setting to Postgres before a flush or an ORM ``INSERT``, but not
before a ``text()`` statement, which the ORM cannot read. So a ``text()``
``INSERT`` into a household table must name ``household_id`` itself. No such
statement exists in ``src/`` today; this keeps it so. A pure source scan: no
database.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from library.models import TENANT_TABLES
from tests.conftest import PROJECT_ROOT

_INSERT = re.compile(r"\binsert\s+into\s+([a-z_][a-z0-9_]*)", re.IGNORECASE)


def _strings(tree: ast.AST) -> list[tuple[int, str]]:
    """Every string literal, with an f-string's literal parts joined."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.append((node.lineno, node.value))
        elif isinstance(node, ast.JoinedStr):
            parts = [
                value.value
                for value in node.values
                if isinstance(value, ast.Constant) and isinstance(value.value, str)
            ]
            found.append((node.lineno, "{}".join(parts)))
    return found


def household_inserts_without_household(source: str) -> list[tuple[int, str]]:
    """``(line, table)`` for each SQL ``INSERT`` into a household table not naming it."""
    found: list[tuple[int, str]] = []
    for line, value in _strings(ast.parse(source)):
        for match in _INSERT.finditer(value):
            table = match.group(1).lower()
            if table in TENANT_TABLES and "household_id" not in value:
                found.append((line, table))
    # An f-string is seen whole and through its literal parts: report it once.
    return sorted(set(found))


def test_the_scan_finds_an_insert_that_names_no_household() -> None:
    """Pin: the scan can fail, across implicit concatenation and f-strings."""
    source = (
        "from sqlalchemy import text\n"
        'A = text("INSERT INTO tags (slug, name) " "VALUES (:s, :n)")\n'
        'B = text(f"insert into ingestion_events (document_id) VALUES ({1})")\n'
        'C = text("INSERT INTO tags (household_id, slug) VALUES (:h, :s)")\n'
        'D = text("INSERT INTO users (username) VALUES (:u)")\n'
    )
    assert household_inserts_without_household(source) == [
        (2, "tags"),
        (3, "ingestion_events"),
    ]


def test_no_raw_insert_into_a_household_table_leaves_out_its_household() -> None:
    offenders = [
        f"{path.relative_to(PROJECT_ROOT)}:{line} ({table})"
        for path in sorted((PROJECT_ROOT / "src" / "library").rglob("*.py"))
        for line, table in household_inserts_without_household(Path(path).read_text())
    ]
    assert offenders == [], (
        "name household_id in these INSERTs: a text() statement does not hand "
        "Postgres the context's household (tests/test_household_raw_inserts.py)"
    )
