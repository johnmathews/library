"""Account email: an address per account, and single-use tokens mailed to it

Revision ID: 0080
Revises: 0060

Accounts get an email they prove they receive, and the tokens that prove it
or reset a password (``library.accounts``, docs/accounts.md). This adds:

* **Four ``users`` columns**, all ``NULL`` for every existing account:
  ``email`` (``varchar(254)``, stored lowercased), ``email_verified_at``,
  ``terms_version`` (``varchar(32)``) and ``terms_accepted_at``. The unique
  index ``uq_users_email_lower`` on ``lower(email)`` lets one address belong
  to one account, whatever its case; accounts with no email do not collide.
* **The table** ``account_tokens``: one row per mailed token, holding its
  SHA-256 hex digest (``uq_account_tokens_token_hash``), never the token. The
  purpose (``ck_account_tokens_purpose``: ``verify_email`` or
  ``reset_password``), the address it went to, when it expires and when it
  was used. ``ON DELETE CASCADE`` from ``users``: deleting an account deletes
  its tokens. Not a household table, so no row-level security: a token
  belongs to an account, which may be in no household. The runtime roles'
  privileges come from 0045's default privileges.

The upgrade refuses when ``users`` lacks its ``id``, or when a column, the
index or the table already exists, and changes nothing. The previous image
runs against the result: it never reads the columns or the table.

``downgrade`` drops the table with its rows, the index and the four columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0080"
down_revision: str | None = "0060"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE: str = "account_tokens"
EMAIL_INDEX: str = "uq_users_email_lower"
USER_COLUMNS: tuple[str, ...] = ("email", "email_verified_at", "terms_version", "terms_accepted_at")
PURPOSES: tuple[str, ...] = ("verify_email", "reset_password")


def _refusals() -> list[str]:
    bind = op.get_bind()
    refusals: list[str] = []
    has_users_id = bind.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'users' "
            "AND column_name = 'id')"
        )
    ).scalar_one()
    if not has_users_id:
        refusals.append("the table users with its id is missing")
    existing = bind.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'users' "
            "AND column_name = ANY(:columns) ORDER BY column_name"
        ),
        {"columns": list(USER_COLUMNS)},
    ).scalars()
    refusals.extend(f"the column users.{column} already exists" for column in existing)
    for name in (TABLE, EMAIL_INDEX):
        if bind.execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": name}).scalar_one():
            refusals.append(f"{name} already exists")
    return refusals


def upgrade() -> None:
    refusals = _refusals()
    if refusals:
        raise RuntimeError(f"0080 cannot add account email: {'; '.join(refusals)}.")
    op.add_column("users", sa.Column("email", sa.String(254), nullable=True))
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True)))
    op.add_column("users", sa.Column("terms_version", sa.String(32), nullable=True))
    op.add_column("users", sa.Column("terms_accepted_at", sa.DateTime(timezone=True)))
    op.create_index(EMAIL_INDEX, "users", [sa.text("lower(email)")], unique=True)
    purposes = ", ".join(f"'{purpose}'" for purpose in PURPOSES)
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(f"purpose IN ({purposes})", name="purpose"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_account_tokens_user_id_purpose", TABLE, ["user_id", "purpose"])


def downgrade() -> None:
    op.drop_table(TABLE)
    op.drop_index(EMAIL_INDEX, table_name="users")
    for column in reversed(USER_COLUMNS):
        op.drop_column("users", column)
