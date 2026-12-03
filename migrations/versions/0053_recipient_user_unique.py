"""A user's recipient per household: at most one recipient per user in each household

Revision ID: 0053
Revises: 0052

A user may belong to several households, and is a recipient in each one
(docs/ingestion.md, "Applying results"). The app looks a member's recipient
up by ``(household_id, user_id)`` and expects at most one. Nothing in the
schema said so: ``recipients.user_id`` had only a plain index (0020). This
adds ``uq_recipients_household_id_user_id``: ``UNIQUE (household_id,
user_id)``. Recipients linked to no one (``user_id`` NULL) are not limited,
since NULLs are distinct.

The upgrade checks first that no user already has two recipients in one
household, and refuses otherwise, naming each such user, household and
recipient ids: which recipient should keep the link is a decision for the
operator (merge them in the admin view, or unlink one), not for a migration.
It changes nothing when it refuses.

The previous image runs against the result: it links a user to a recipient
only when the user has none, so it never writes a second one.

``downgrade`` drops the unique. It always succeeds, and the app keeps working
without it, the lookups then trusting the app alone again.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0053"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The unique this migration adds, and its columns.
NAME: str = "uq_recipients_household_id_user_id"
COLUMNS: list[str] = ["household_id", "user_id"]


def _users_with_two_recipients() -> list[str]:
    """Each user with more than one recipient in one household, described for the operator."""
    rows = op.get_bind().execute(
        text(
            "SELECT user_id, household_id, array_agg(id ORDER BY id) FROM recipients "
            "WHERE user_id IS NOT NULL GROUP BY household_id, user_id HAVING count(*) > 1 "
            "ORDER BY household_id, user_id"
        )
    )
    return [
        f"user {user_id} in household {household_id}: recipients "
        f"{', '.join(str(recipient_id) for recipient_id in recipient_ids)}"
        for user_id, household_id, recipient_ids in rows
    ]


def upgrade() -> None:
    duplicates = _users_with_two_recipients()
    if duplicates:
        raise RuntimeError(
            "0053 allows one recipient per user in each household, and these users "
            f"have more: {'; '.join(duplicates)}. Merge each set into one recipient "
            "(or unlink all but one) before upgrading."
        )
    op.create_unique_constraint(NAME, "recipients", COLUMNS)


def downgrade() -> None:
    op.drop_constraint(NAME, "recipients", type_="unique")
