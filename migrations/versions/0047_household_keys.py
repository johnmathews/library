"""Household keys: composite foreign keys and per-household uniques

Revision ID: 0047
Revises: 0046

The second half of the expand step towards many households (docs/adr/0001).
Additive like 0046: nothing existing is dropped, renamed or reused, so the
previous image runs against the result. ``ON CONFLICT`` clauses name some of
the old constraints, which is why the old names stay untouched.

* A composite foreign key ``(household_id, <col>) REFERENCES
  <parent> (household_id, id)`` beside each of the 28 single-column keys from
  one household-owned table to another (``COMPOSITE_KEYS``). The parent side is
  the ``UNIQUE (household_id, id)`` 0046 added. A row can then only point at a
  parent in its own household. Each keeps the ``ON DELETE`` of the key it
  shadows; where that is ``SET NULL``, it is the Postgres 15 column-list form,
  ``SET NULL (<col>)``, because a plain ``SET NULL`` would also null
  ``household_id``, which is ``NOT NULL``, and the delete would fail.
* A per-household unique beside each of the 11 instance-wide ones
  (``PER_HOUSEHOLD_UNIQUES``): the same definition with ``household_id``
  leading, including the partial predicate on ``held_emails``.

The old single-column keys and the instance-wide uniques stay until the
contract migration, which drops them.

Names are explicit: the naming convention takes the first column, which is
``household_id`` in every composite key, so it would give
``payment_overrides``' two keys to ``documents`` the same name.

The keys are added validated, not ``NOT VALID`` then ``VALIDATE``. The whole
upgrade chain runs in one transaction (``migrations/env.py``), so the split
would hold the same locks until the same commit and buy nothing. An existing
row that already crosses households fails the upgrade, which then changes
nothing.

``downgrade`` drops what 0047 added, in reverse.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: ``(table, column, referred table, ON DELETE)`` for every single-column key
#: from one household-owned table to another, with the action it has today.
#: ``SET NULL`` becomes ``SET NULL (<column>)``.
COMPOSITE_KEYS: tuple[tuple[str, str, str, str], ...] = (
    ("documents", "sender_id", "senders", "SET NULL"),
    ("documents", "recipient_id", "recipients", "SET NULL"),
    ("documents", "kind_id", "kinds", "SET NULL"),
    ("document_chunks", "document_id", "documents", "CASCADE"),
    ("document_chunks", "comment_id", "document_comments", "CASCADE"),
    ("document_pages", "document_id", "documents", "CASCADE"),
    ("document_comments", "document_id", "documents", "CASCADE"),
    ("ingestion_events", "document_id", "documents", "CASCADE"),
    ("note_versions", "document_id", "documents", "CASCADE"),
    ("spend_lines", "document_id", "documents", "CASCADE"),
    ("document_tags", "document_id", "documents", "CASCADE"),
    ("document_tags", "tag_id", "tags", "CASCADE"),
    ("document_projects", "document_id", "documents", "CASCADE"),
    ("document_projects", "project_id", "projects", "CASCADE"),
    ("document_matters", "document_id", "documents", "CASCADE"),
    ("document_matters", "matter_id", "matters", "CASCADE"),
    ("document_labels", "document_id", "documents", "CASCADE"),
    ("document_labels", "facet_id", "facets", "RESTRICT"),
    ("line_labels", "line_id", "spend_lines", "CASCADE"),
    ("line_labels", "facet_id", "facets", "RESTRICT"),
    ("facet_values", "facet_id", "facets", "RESTRICT"),
    ("facet_values", "parent_id", "facet_values", "RESTRICT"),
    ("facet_value_aliases", "facet_value_id", "facet_values", "CASCADE"),
    ("facet_value_suggestions", "facet_id", "facets", "CASCADE"),
    ("facet_value_suggestions", "document_id", "documents", "CASCADE"),
    ("payment_overrides", "doc_a", "documents", "CASCADE"),
    ("payment_overrides", "doc_b", "documents", "CASCADE"),
    ("ask_turns", "thread_id", "ask_threads", "CASCADE"),
)

#: ``(name, table, column)`` for the per-household unique constraints, each
#: beside an instance-wide ``UNIQUE (<column>)``. ``documents.paperless_id``
#: is nullable and the old unique lets NULLs repeat; so does this one.
PER_HOUSEHOLD_UNIQUES: tuple[tuple[str, str, str], ...] = (
    ("uq_senders_household_id_name", "senders", "name"),
    ("uq_recipients_household_id_name", "recipients", "name"),
    ("uq_tags_household_id_slug", "tags", "slug"),
    ("uq_kinds_household_id_slug", "kinds", "slug"),
    ("uq_projects_household_id_slug", "projects", "slug"),
    ("uq_matters_household_id_slug", "matters", "slug"),
    ("uq_facets_household_id_key", "facets", "key"),
    ("uq_charts_household_id_name", "charts", "name"),
    ("uq_documents_household_id_sha256", "documents", "sha256"),
    ("uq_documents_household_id_paperless_id", "documents", "paperless_id"),
)

#: One open held email per Message-ID, now per household. A partial unique
#: index, like ``ix_held_emails_message_id_held`` beside it, with its predicate.
HELD_EMAILS_INDEX: str = "ix_held_emails_household_id_message_id_held"
HELD_EMAILS_PREDICATE: str = "status = 'held' AND message_id IS NOT NULL"


def _fk_name(table: str, column: str, referred: str) -> str:
    return f"fk_{table}_household_id_{column}_{referred}"


def upgrade() -> None:
    for table, column, referred, on_delete in COMPOSITE_KEYS:
        op.create_foreign_key(
            _fk_name(table, column, referred),
            table,
            referred,
            ["household_id", column],
            ["household_id", "id"],
            # SQLAlchemy renders the action verbatim, column list included.
            ondelete=f"SET NULL ({column})" if on_delete == "SET NULL" else on_delete,
        )
    for name, table, column in PER_HOUSEHOLD_UNIQUES:
        op.create_unique_constraint(name, table, ["household_id", column])
    op.execute(
        f"CREATE UNIQUE INDEX {HELD_EMAILS_INDEX} ON held_emails (household_id, message_id) "
        f"WHERE {HELD_EMAILS_PREDICATE}"
    )


def downgrade() -> None:
    op.execute(f"DROP INDEX {HELD_EMAILS_INDEX}")
    for name, table, _ in reversed(PER_HOUSEHOLD_UNIQUES):
        op.drop_constraint(name, table, type_="unique")
    for table, column, referred, _ in reversed(COMPOSITE_KEYS):
        op.drop_constraint(_fk_name(table, column, referred), table, type_="foreignkey")
