"""seed the tax kind into every household

Adds a ``tax`` document kind ("Tax") beside the seeded set, as 0017 added
``quote``: an assessment, demand, refund decision, return request or other
letter from a tax authority about tax. Municipal levies used to be filed as
``utility-bill``; the extraction prompt now sends them here.

Kinds belong to a household (0052), so the row is inserted once per existing
household. The upgrade is idempotent by ``(household_id, slug)``: a household
that already has a ``tax`` kind (one a user made by hand, under any name) is
left alone, and a second run adds nothing. A household created later gets the
kind from ``households.seed.DEFAULT_KINDS``. The migration runs as the table
owner, which row-level security does not filter, and names ``household_id``
on every row it writes.

The downgrade removes only the seeded row (name "Tax") of a household whose
documents do not use it; the foreign key is ON DELETE SET NULL, so deleting a
used kind would silently null those documents' kind.

Revision ID: 0096
Revises: 0095
Create Date: 2026-12-11 22:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0096"
down_revision: str | None = "0095"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TAX_SLUG: str = "tax"
TAX_NAME: str = "Tax"


def upgrade() -> None:
    op.execute(
        f"""
        INSERT INTO kinds (household_id, slug, name)
        SELECT h.id, '{TAX_SLUG}', '{TAX_NAME}'
        FROM households h
        WHERE NOT EXISTS (
            SELECT 1 FROM kinds k WHERE k.household_id = h.id AND k.slug = '{TAX_SLUG}'
        )
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        DELETE FROM kinds k
        WHERE k.slug = '{TAX_SLUG}' AND k.name = '{TAX_NAME}'
        AND NOT EXISTS (
            SELECT 1 FROM documents d WHERE d.kind_id = k.id
        )
        """
    )
