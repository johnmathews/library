"""Public signup: when an account signed itself up, and what limits signup

Revision ID: 0081
Revises: 0080

Public signup (``library.accounts.signup``, docs/accounts.md §1.7) needs:

* **The column** ``users.signed_up_at``, ``NULL`` for every existing account
  and for any account the operator makes. An account from signup cannot sign
  in before its email is verified, and the purge deletes one left unverified
  for 7 days. The partial index ``ix_users_pending_signup`` on
  ``signed_up_at`` (where ``email_verified_at IS NULL``) is what the purge
  reads.
* **The table** ``signup_attempts``: one row per signup that passed its proof
  of work, holding an HMAC of the client's address (never the address) and
  the email's domain, for the daily limits. The purge deletes rows older than
  two days.
* **The table** ``altcha_used_challenges``: each proof-of-work challenge spent
  on a signup, until it expires, so a replay is refused.

Neither table is a household table, so no row-level security. The runtime
roles' privileges come from 0045's default privileges.

The upgrade refuses when ``users`` lacks its ``id``, or when the column, the
index or a table already exists, and changes nothing. The previous image runs
against the result: it never reads the column or the tables.

``downgrade`` drops both tables with their rows, the index and the column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0081"
down_revision: str | None = "0080"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ATTEMPTS: str = "signup_attempts"
CHALLENGES: str = "altcha_used_challenges"
PENDING_INDEX: str = "ix_users_pending_signup"


def _refusals() -> list[str]:
    bind = op.get_bind()
    refusals: list[str] = []
    columns = set(
        bind.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'users'"
            )
        ).scalars()
    )
    if "id" not in columns:
        refusals.append("the table users with its id is missing")
    if "signed_up_at" in columns:
        refusals.append("the column users.signed_up_at already exists")
    for name in (ATTEMPTS, CHALLENGES, PENDING_INDEX):
        if bind.execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": name}).scalar_one():
            refusals.append(f"{name} already exists")
    return refusals


def upgrade() -> None:
    refusals = _refusals()
    if refusals:
        raise RuntimeError(f"0081 cannot add public signup: {'; '.join(refusals)}.")
    op.add_column("users", sa.Column("signed_up_at", sa.DateTime(timezone=True)))
    op.create_index(
        PENDING_INDEX,
        "users",
        ["signed_up_at"],
        postgresql_where=sa.text("signed_up_at IS NOT NULL AND email_verified_at IS NULL"),
    )
    op.create_table(
        ATTEMPTS,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("client_hash", sa.String(64), nullable=False),
        sa.Column("email_domain", sa.String(253), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_signup_attempts_created_at", ATTEMPTS, ["created_at"])
    op.create_index(
        "ix_signup_attempts_client_hash_created_at", ATTEMPTS, ["client_hash", "created_at"]
    )
    op.create_index(
        "ix_signup_attempts_email_domain_created_at", ATTEMPTS, ["email_domain", "created_at"]
    )
    op.create_table(
        CHALLENGES,
        sa.Column("challenge", sa.String(128), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table(CHALLENGES)
    op.drop_table(ATTEMPTS)
    op.drop_index(PENDING_INDEX, table_name="users")
    op.drop_column("users", "signed_up_at")
