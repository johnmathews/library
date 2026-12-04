"""Each document's size, and each household's storage quota

Revision ID: 0063
Revises: 0062

A household may hold at most so many bytes and so many documents
(``library.households.quota``, docs/admin.md §1.1.7). This adds:

* **``documents.size_bytes``**, ``bigint NULL``: the size of the document's
  stored original, set when it is filed. ``NULL`` for a document stored before
  this, until ``library storage backfill-sizes`` reads its file; such a
  document counts as 0 bytes meanwhile.
* **``households.storage_quota_bytes``** and **``households.document_quota``**,
  ``bigint NULL`` and ``integer NULL``: the operator's overrides of the
  instance's defaults (``LIBRARY_HOUSEHOLD_STORAGE_QUOTA_BYTES`` and
  ``LIBRARY_HOUSEHOLD_DOCUMENT_QUOTA``). ``NULL`` means the default and ``0``
  no limit.
* **Household 1, the operator's own, has no limit**: both ``0`` there, so the
  archive that was there before quotas existed is never refused, as 0058 kept
  the subscription there. On a database without household 1 nothing is set.

The upgrade refuses when any of the three columns already exists, and changes
nothing. Adding a nullable column rewrites no table, and the previous image
never reads them.

``downgrade`` drops the three columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0063"
down_revision: str | None = "0062"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: (table, column, type) in the order they are added.
COLUMNS: tuple[tuple[str, str, sa.types.TypeEngine[int]], ...] = (
    ("documents", "size_bytes", sa.BigInteger()),
    ("households", "storage_quota_bytes", sa.BigInteger()),
    ("households", "document_quota", sa.Integer()),
)

#: The operator's own household, made by 0046.
FOUNDING_HOUSEHOLD_ID: int = 1


def upgrade() -> None:
    bind = op.get_bind()
    for table, column, _ in COLUMNS:
        exists = bind.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :table "
                "AND column_name = :column)"
            ),
            {"table": table, "column": column},
        ).scalar_one()
        if exists:
            raise RuntimeError(
                f"0063 cannot add {table}.{column}: the column already exists, and this "
                "migration does not replace it."
            )
    for table, column, column_type in COLUMNS:
        op.add_column(table, sa.Column(column, column_type, nullable=True))
    bind.execute(
        text("UPDATE households SET storage_quota_bytes = 0, document_quota = 0 WHERE id = :id"),
        {"id": FOUNDING_HOUSEHOLD_ID},
    )


def downgrade() -> None:
    for table, column, _ in reversed(COLUMNS):
        op.drop_column(table, column)
