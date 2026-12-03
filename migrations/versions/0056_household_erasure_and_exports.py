"""Household erasure and exports: the erasing state, the exports table, Ask threads go with a user

Revision ID: 0056
Revises: 0055

An owner can export a household and erase it, and a user can delete their own
account (``library.households.export`` and ``library.households.erase``,
docs/admin.md §1.1.5, docs/architecture.md §1.3.3). This adds:

* **``households.erasing_at``**, ``timestamptz NULL``: set when the household is
  marked for erasure. From then on it is no household anyone works in, and the
  erasure job deletes it.
* **The table** ``household_exports``: one export of one household by one of
  its owners. ``household_id`` (``NOT NULL DEFAULT 1``, ``ON DELETE RESTRICT``,
  as every tenant table's), who asked (``ON DELETE CASCADE``: an export is its
  exporter's alone), its status (``pending``, ``running``, ``ready`` or
  ``failed``), when it was asked for, finished and expires, its size and, on
  failure, the kind of error. ``ix_household_exports_household_id`` serves the
  policy and the household's list. Row-level security on it, as 0049 put on
  every tenant table: ``ENABLE``, ``FORCE`` and the one policy
  ``household_isolation``. The runtime roles' privileges come from 0045's
  default privileges.
* **``fk_ask_threads_user_id_users`` becomes ``ON DELETE CASCADE``** (it was
  ``SET NULL``): a user's Ask conversations are theirs alone, so they go with
  the account instead of staying in the household with no one who can read
  them. The household's content (documents, comments, held mail) keeps its
  ``SET NULL`` foreign keys and stays, with no author.

The upgrade refuses when the table already exists or ``households`` already
has the column, and changes nothing. The previous image runs against the
result: it never reads the column or the table, and its deletes of users
never relied on the threads staying.

``downgrade`` drops the table with its policy and the column, and puts the
thread foreign key back to ``SET NULL``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE: str = "household_exports"

#: An export's states, in order.
STATUSES: tuple[str, ...] = ("pending", "running", "ready", "failed")

POLICY: str = "household_isolation"

#: The Ask threads' foreign key to their user.
THREAD_USER_KEY: str = "fk_ask_threads_user_id_users"


def _refusals() -> list[str]:
    """What stops the upgrade, described for the operator; empty when it may run."""
    refusals = []
    bind = op.get_bind()
    if bind.execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": TABLE}).scalar_one():
        refusals.append(f"the table {TABLE} already exists, and this migration does not replace it")
    has_column = bind.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'households' "
            "AND column_name = 'erasing_at')"
        )
    ).scalar_one()
    if has_column:
        refusals.append("households already has a column erasing_at")
    has_key = bind.execute(
        text("SELECT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = :name)"),
        {"name": THREAD_USER_KEY},
    ).scalar_one()
    if not has_key:
        refusals.append(f"the foreign key {THREAD_USER_KEY} is missing")
    return refusals


def _thread_user_key(on_delete: str) -> None:
    op.drop_constraint(THREAD_USER_KEY, "ask_threads", type_="foreignkey")
    op.create_foreign_key(
        THREAD_USER_KEY, "ask_threads", "users", ["user_id"], ["id"], ondelete=on_delete
    )


def upgrade() -> None:
    refusals = _refusals()
    if refusals:
        raise RuntimeError(f"0056 cannot add household erasure and exports: {'; '.join(refusals)}.")
    op.add_column("households", sa.Column("erasing_at", sa.DateTime(timezone=True), nullable=True))
    statuses = ", ".join(f"'{status}'" for status in STATUSES)
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "household_id",
            sa.BigInteger(),
            sa.ForeignKey("households.id", ondelete="RESTRICT"),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column(
            "requested_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint(f"status IN ({statuses})", name="status"),
        sa.PrimaryKeyConstraint("id", name="pk_household_exports"),
    )
    op.create_index("ix_household_exports_household_id", TABLE, ["household_id"])
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON {TABLE} FOR ALL "
        "USING (household_id = app_household_id()) "
        "WITH CHECK (household_id = app_household_id())"
    )
    _thread_user_key("CASCADE")


def downgrade() -> None:
    _thread_user_key("SET NULL")
    op.drop_table(TABLE)
    op.drop_column("households", "erasing_at")
