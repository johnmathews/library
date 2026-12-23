"""the consume folder is called the inbox

Renames the stored source of every document that came in through the watched
folder, from ``consume`` to ``inbox``, and the value the CHECK constraint on
``documents.source`` allows. The folder's settings and code were renamed in
the same change (docs/ingestion.md, "Inbox folder").

Ingestion events keep the source they recorded: they are the history of what
happened, and nothing reads that value back.

The downgrade renames both back.

Revision ID: 0098
Revises: 0097
Create Date: 2026-12-23 12:30:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0098"
down_revision: str | None = "0097"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOURCE_CHECK: str = "ck_documents_document_source"
_OTHER_SOURCES: tuple[str, ...] = ("upload", "email", "api", "mcp", "import", "note")


def _rename_source(old: str, new: str) -> None:
    allowed = ", ".join(f"'{value}'" for value in (*_OTHER_SOURCES, new))
    op.execute(f"ALTER TABLE documents DROP CONSTRAINT IF EXISTS {_SOURCE_CHECK}")
    op.execute(f"UPDATE documents SET source = '{new}' WHERE source = '{old}'")
    op.execute(
        f"ALTER TABLE documents ADD CONSTRAINT {_SOURCE_CHECK} CHECK (source IN ({allowed}))"
    )


def upgrade() -> None:
    _rename_source("consume", "inbox")


def downgrade() -> None:
    _rename_source("inbox", "consume")
