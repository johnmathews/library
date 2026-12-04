"""Each household's mail-in address token and its allowed senders

Revision ID: 0061
Revises: 0081

Until now the mail poll filed every message into the one household
``LIBRARY_EMAIL_HOUSEHOLD_ID`` names, whatever it was addressed to, and the
sender allowlist was one instance-wide list. A household now has an address
of its own, the dropbox's with the household's token as its ``+tag``
(``library.email_routing``), and an allowlist of its own. This adds:

* **``household_email_tokens``**: ``token_hash`` (the SHA-256 an incoming tag
  is looked up by; unique across households), ``ciphertext`` (the token
  encrypted with ``LIBRARY_SECRET_KEY``), ``state`` (``active`` or ``grace``)
  and ``grace_until`` (set exactly when in grace). A partial unique index
  allows one ``active`` token per household.
* **``household_email_senders``**: ``address``, lowercased, unique within a
  household.

Both carry ``household_id`` (``NOT NULL DEFAULT 1``, ``ON DELETE RESTRICT``,
as every tenant table's) and get row-level security as 0049 put on every
tenant table: ``ENABLE``, ``FORCE`` and the one policy ``household_isolation``
for every command. The runtime roles' privileges come from 0045's default
privileges.

No token is made here: making one needs the key, which a migration does not
read. ``library household email-token`` makes or adopts one, and a
household's first read of its mail-in settings makes one.

The upgrade refuses when either table already exists, and changes nothing.
The previous image runs against the result: it never touches the tables.

``downgrade`` drops both tables with their policies.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0061"
down_revision: str | None = "0081"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TOKENS: str = "household_email_tokens"
SENDERS: str = "household_email_senders"
POLICY: str = "household_isolation"


def _household_id() -> sa.Column:
    return sa.Column(
        "household_id",
        sa.BigInteger(),
        sa.ForeignKey("households.id", ondelete="RESTRICT"),
        nullable=False,
        server_default=sa.text("1"),
    )


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _isolate(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON {table} FOR ALL "
        "USING (household_id = app_household_id()) "
        "WITH CHECK (household_id = app_household_id())"
    )


def upgrade() -> None:
    bind = op.get_bind()
    for table in (TOKENS, SENDERS):
        exists = bind.execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": table})
        if exists.scalar_one():
            raise RuntimeError(
                f"0061 cannot create {table}: the table already exists, and this migration "
                "does not replace it."
            )
    op.create_table(
        TOKENS,
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        _household_id(),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("ciphertext", sa.Text(), nullable=False),
        sa.Column("state", sa.String(8), nullable=False),
        sa.Column("grace_until", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_household_email_tokens"),
        sa.UniqueConstraint("token_hash", name="uq_household_email_tokens_token_hash"),
        sa.CheckConstraint("state IN ('active', 'grace')", name="ck_household_email_tokens_state"),
        sa.CheckConstraint(
            "(state = 'grace') = (grace_until IS NOT NULL)",
            name="ck_household_email_tokens_grace_until",
        ),
    )
    op.create_index(
        "uq_household_email_tokens_active",
        TOKENS,
        ["household_id"],
        unique=True,
        postgresql_where=sa.text("state = 'active'"),
    )
    op.create_table(
        SENDERS,
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        _household_id(),
        sa.Column("address", sa.String(254), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_household_email_senders"),
        sa.UniqueConstraint(
            "household_id", "address", name="uq_household_email_senders_household_id"
        ),
    )
    for table in (TOKENS, SENDERS):
        _isolate(table)


def downgrade() -> None:
    op.drop_table(SENDERS)
    op.drop_table(TOKENS)
