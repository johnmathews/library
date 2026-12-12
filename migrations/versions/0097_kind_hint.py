"""a kind carries a hint for extraction

Adds ``kinds.hint``: what the household says belongs under a kind. Extraction
reads it when it picks a kind for a document (``extraction.kinds``), the way
the matter classifier reads ``matters.hint`` (0028).

The column is nullable with no default and no backfill, so every existing
kind keeps behaving as it did: no hint, and a household with only the built-in
kinds gets the same extraction prompt as before. Adding a nullable column
without a default does not rewrite the table.

The downgrade drops the column and the hints in it. Nothing else reads them.

Revision ID: 0097
Revises: 0096
Create Date: 2026-12-12 11:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0097"
down_revision: str | None = "0096"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("kinds", sa.Column("hint", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("kinds", "hint")
