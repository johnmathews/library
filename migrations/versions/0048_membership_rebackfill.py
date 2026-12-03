"""Membership re-backfill: every user without a household joins household 1

Revision ID: 0048
Revises: 0047

0046 gave every user that existed then a membership of household 1. A user
created after it, by a path that did not yet add one, would have none, and
with no household every request and tool call is refused. This runs the same
backfill again for exactly those users: ``owner`` if ``users.is_admin``,
otherwise ``member``, as 0046 did. A user who already belongs to any household
is left alone.

Idempotent: a second run finds no user without a membership and inserts
nothing. ``downgrade`` changes nothing, because the memberships it added are
indistinguishable from ones made since, and removing them would lock those
users out.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0048"
down_revision: str | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO household_memberships (household_id, user_id, role) "
        "SELECT 1, u.id, CASE WHEN u.is_admin THEN 'owner' ELSE 'member' END "
        "FROM users u "
        "WHERE NOT EXISTS (SELECT 1 FROM household_memberships m WHERE m.user_id = u.id)"
    )


def downgrade() -> None:
    pass
