"""Each household's own PDF passwords, encrypted

Revision ID: 0059
Revises: 0058

Ingest tries a list of passwords on an encrypted PDF (``library.pdf_unlock``).
Until now it was one instance-wide list, ``LIBRARY_PDF_UNLOCK_PASSWORDS``, so
one household's password would open another household's upload. This adds:

* **The table** ``household_pdf_passwords``: one row per password, with
  ``household_id`` (``NOT NULL DEFAULT 1``, ``ON DELETE RESTRICT``, as every
  tenant table's), ``ciphertext`` (the password, Fernet-encrypted with
  ``LIBRARY_SECRET_KEY``; ``library.secret_box``), ``position`` (the order to
  try them in) and ``created_at``. Unique on ``(household_id, position)``,
  whose index also serves the policy and the household's read.
* **Row-level security** on it, as 0049 put on every tenant table: ``ENABLE``,
  ``FORCE`` and the one policy ``household_isolation`` for every command. The
  runtime roles' privileges come from 0045's default privileges.

The upgrade refuses when the table already exists, and changes nothing. The
previous image runs against the result: it never touches the table.

``downgrade`` drops the table with its policy.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0059"
down_revision: str | None = "0058"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE: str = "household_pdf_passwords"
POLICY: str = "household_isolation"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": TABLE}).scalar_one():
        raise RuntimeError(
            f"0059 cannot create {TABLE}: the table already exists, and this migration "
            "does not replace it."
        )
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
        sa.Column("ciphertext", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_household_pdf_passwords"),
        sa.UniqueConstraint(
            "household_id", "position", name="uq_household_pdf_passwords_household_id"
        ),
    )
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON {TABLE} FOR ALL "
        "USING (household_id = app_household_id()) "
        "WITH CHECK (household_id = app_household_id())"
    )


def downgrade() -> None:
    op.drop_table(TABLE)
