"""Dedup keys per household: drop the instance-wide uniques on hash, paperless id, Message-ID

Revision ID: 0050
Revises: 0049

Two households may hold the same file, import the same paperless id and hold
the same email for review (docs/architecture.md §1.3.2). Three instance-wide
uniques forbade that, and each one leaked: another household's upload, import
or held message was refused, or answered with the other household's row.
This migration drops them:

* ``uq_documents_sha256``: ``UNIQUE (sha256)`` on ``documents``;
* ``uq_documents_paperless_id``: ``UNIQUE (paperless_id)`` on ``documents``;
* ``ix_held_emails_message_id_held``: the partial unique index on
  ``held_emails (message_id) WHERE status = 'held' AND message_id IS NOT
  NULL``.

Migration 0047 added the per-household unique beside each, and they stay:
``uq_documents_household_id_sha256``, ``uq_documents_household_id_paperless_id``
and ``ix_held_emails_household_id_message_id_held``. The upgrade checks that
each is there before dropping the one it replaces, and refuses otherwise: a key
unique nowhere would let ingest file the same file twice in one household.

Nothing names the three in an ``ON CONFLICT``, so the previous image runs
against the result. With one household it dedups exactly as before, the
per-household uniques now doing the work. The contract migration drops the
instance-wide uniques that remain.

``downgrade`` recreates the three, as they were. **It fails once two
households hold the same file, paperless id or open Message-ID**, which this
migration exists to allow: the downgrade then raises a unique violation and
changes nothing. Past that point the way back is a restore from backup.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: ``(instance-wide unique, its per-household replacement from 0047)``.
REPLACED: tuple[tuple[str, str], ...] = (
    ("uq_documents_sha256", "uq_documents_household_id_sha256"),
    ("uq_documents_paperless_id", "uq_documents_household_id_paperless_id"),
    ("ix_held_emails_message_id_held", "ix_held_emails_household_id_message_id_held"),
)

#: The partial predicate both held-mail indexes share.
HELD_PREDICATE: str = "status = 'held' AND message_id IS NOT NULL"


def _missing_replacements() -> list[str]:
    """The per-household uniques of ``REPLACED`` that are not in the database."""
    present = {
        str(name)
        for (name,) in op.get_bind().execute(
            text("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")
        )
    }
    return [replacement for _, replacement in REPLACED if replacement not in present]


def upgrade() -> None:
    missing = _missing_replacements()
    if missing:
        raise RuntimeError(
            "0050 drops instance-wide uniques only beside their per-household "
            f"replacement, and these are missing: {', '.join(missing)}. "
            "Restore them (migration 0047) before upgrading."
        )
    op.drop_constraint("uq_documents_sha256", "documents", type_="unique")
    op.drop_constraint("uq_documents_paperless_id", "documents", type_="unique")
    op.drop_index("ix_held_emails_message_id_held", table_name="held_emails")


def downgrade() -> None:
    op.execute(
        f"CREATE UNIQUE INDEX ix_held_emails_message_id_held ON held_emails (message_id) "
        f"WHERE {HELD_PREDICATE}"
    )
    op.create_unique_constraint("uq_documents_paperless_id", "documents", ["paperless_id"])
    op.create_unique_constraint("uq_documents_sha256", "documents", ["sha256"])
