"""Households: the tenancy tables and a household_id on every household-owned table

Revision ID: 0046
Revises: 0045

The first half of the expand step towards many households (docs/adr/0001).
Additive: nothing existing is renamed or dropped, so the previous image runs
against the result, and every row lands in household 1.

* ``households``: identity ``id``. Household 1 is inserted with its id and
  the identity moved on, so the next household is 2. Its name is neutral; the
  operator renames it.
* ``household_memberships``: ``(household_id, user_id)`` with a role, one of
  ``owner``, ``admin``, ``member`` or ``viewer``. Every existing user joins
  household 1, as ``owner`` if ``users.is_admin``, otherwise ``member``.
* ``household_settings``: one row per household, keyed by ``household_id``.
  No setting columns yet, and no row: a missing row means the defaults.
* ``household_id bigint NOT NULL DEFAULT 1`` on each table in
  ``TENANT_COLUMN_TABLES``. A constant default is a catalog change in Postgres
  11 and later, so no table is rewritten. Each gets a foreign key to
  ``households`` with ``ON DELETE RESTRICT``: a household with rows left in
  any table cannot be deleted.
* ``UNIQUE (household_id, id)`` on the twelve parents in ``PARENT_TABLES``,
  for composite foreign keys to reference, and a btree index on
  ``document_chunks (household_id, document_id)`` for the vector prefetch.
* ``sessions.active_household_id`` (``ON DELETE SET NULL``) and
  ``api_tokens.household_id`` and ``oauth_grants.household_id``
  (``ON DELETE CASCADE``), nullable and set to 1 on existing rows.

Every constraint and index is named here rather than left to the naming
convention, because later migrations refer to them by name. The names match
what ``library.models`` produces, so the metadata and the database agree.

The table lists are copies of ``library.models.TENANT_TABLES`` at this
revision, so the migration does not change with the module;
``tests/test_migrations.py`` checks the module against the database.

The whole upgrade chain runs in one transaction (``migrations/env.py``), so a
failure anywhere leaves the database as it was.

``downgrade`` drops everything 0046 added, in reverse. It loses nothing while
household 1 is the only household, because every row's ``household_id`` is
then 1.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The name household 1 starts with. Neutral on purpose: the operator renames it.
FIRST_HOUSEHOLD_NAME: str = "Household"

#: Every table holding a household's data; each gets ``household_id``.
TENANT_COLUMN_TABLES: tuple[str, ...] = (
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

#: The tables other rows point at, each with ``UNIQUE (household_id, id)``.
PARENT_TABLES: tuple[str, ...] = (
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

#: ``(table, column, ON DELETE)`` for the nullable household columns on the
#: tables that tie a browser or a credential to a household.
BOUND_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("sessions", "active_household_id", "SET NULL"),
    ("api_tokens", "household_id", "CASCADE"),
    ("oauth_grants", "household_id", "CASCADE"),
)

ROLES: tuple[str, ...] = ("owner", "admin", "member", "viewer")

CHUNKS_INDEX: str = "ix_document_chunks_household_id_document_id"


def _fk_name(table: str, column: str) -> str:
    return f"fk_{table}_{column}_households"


def _unique_name(table: str) -> str:
    return f"uq_{table}_household_id_id"


def _created_at() -> sa.Column[sa.DateTime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def upgrade() -> None:
    op.create_table(
        "households",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_households"),
    )
    op.execute(
        sa.text("INSERT INTO households (id, name) VALUES (1, :name)").bindparams(
            name=FIRST_HOUSEHOLD_NAME
        )
    )
    # The next identity value is 2: is_called makes 1 count as handed out.
    op.execute(
        "SELECT setval(pg_get_serial_sequence('households', 'id'), "
        "(SELECT max(id) FROM households), true)"
    )

    roles = ", ".join(f"'{role}'" for role in ROLES)
    op.create_table(
        "household_memberships",
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("household_id", "user_id", name="pk_household_memberships"),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=_fk_name("household_memberships", "household_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_household_memberships_user_id_users",
            ondelete="CASCADE",
        ),
        # Convention-relative (see 0036): the live name is ck_household_memberships_role.
        sa.CheckConstraint(f"role IN ({roles})", name="role"),
    )
    op.create_index("ix_household_memberships_user_id", "household_memberships", ["user_id"])
    op.execute(
        "INSERT INTO household_memberships (household_id, user_id, role) "
        "SELECT 1, id, CASE WHEN is_admin THEN 'owner' ELSE 'member' END FROM users"
    )

    op.create_table(
        "household_settings",
        sa.Column("household_id", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("household_id", name="pk_household_settings"),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["households.id"],
            name=_fk_name("household_settings", "household_id"),
            ondelete="CASCADE",
        ),
    )

    for table in TENANT_COLUMN_TABLES:
        op.add_column(
            table,
            sa.Column("household_id", sa.BigInteger(), nullable=False, server_default=sa.text("1")),
        )
        op.create_foreign_key(
            _fk_name(table, "household_id"),
            table,
            "households",
            ["household_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    for table in PARENT_TABLES:
        op.create_unique_constraint(_unique_name(table), table, ["household_id", "id"])
    op.create_index(CHUNKS_INDEX, "document_chunks", ["household_id", "document_id"])

    for table, column, on_delete in BOUND_COLUMNS:
        op.add_column(table, sa.Column(column, sa.BigInteger(), nullable=True))
        op.execute(f"UPDATE {table} SET {column} = 1")
        op.create_foreign_key(
            _fk_name(table, column), table, "households", [column], ["id"], ondelete=on_delete
        )


def downgrade() -> None:
    for table, column, _ in reversed(BOUND_COLUMNS):
        op.drop_constraint(_fk_name(table, column), table, type_="foreignkey")
        op.drop_column(table, column)

    op.drop_index(CHUNKS_INDEX, table_name="document_chunks")
    for table in reversed(PARENT_TABLES):
        op.drop_constraint(_unique_name(table), table, type_="unique")
    for table in reversed(TENANT_COLUMN_TABLES):
        op.drop_constraint(_fk_name(table, "household_id"), table, type_="foreignkey")
        op.drop_column(table, "household_id")

    op.drop_table("household_settings")
    op.drop_index("ix_household_memberships_user_id", table_name="household_memberships")
    op.drop_table("household_memberships")
    op.drop_table("households")
