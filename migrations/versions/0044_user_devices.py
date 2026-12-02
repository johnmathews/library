"""user_devices: browsers a user has signed in on, for login lockout

Revision ID: 0044
Revises: 0043

Login lockout follows OWASP's device-cookie pattern: a successful login hands
the browser an opaque ``library_device`` cookie, and failed logins from a
browser holding one for that username count in their own bucket instead of the
username's shared one. This table remembers those browsers. Only the token's
SHA-256 hex digest is stored, as for sessions and API tokens.

Additive: no existing row changes. ``downgrade`` drops the table, which only
makes every browser an unknown device again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("token_hash", name="uq_user_devices_token_hash"),
    )
    op.create_index("ix_user_devices_user_id", "user_devices", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_user_devices_user_id", table_name="user_devices")
    op.drop_table("user_devices")
