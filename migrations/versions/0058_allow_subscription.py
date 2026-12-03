"""Which households may run Ask on the operator's Claude subscription

Revision ID: 0058
Revises: 0057

Anthropic's terms let the subscription login serve its owner, not other
people (docs/llm-backends.md §1). Every other household runs Ask on the API
key, whatever the instance's backend setting says
(``library.llm.backends.resolve_backend``). This adds:

* **``households.allow_subscription``**, ``boolean NOT NULL DEFAULT false``:
  whether the household may use the subscription. Set by the operator with
  ``library household subscription``.
* **Household 1, the operator's own, keeps it**: ``true`` there, so the
  deployment that ran Ask on the subscription before this goes on doing so.
  On a database without household 1 the flag is set nowhere, so no household
  gets the subscription until the operator allows one: it fails closed.

The upgrade refuses when the column already exists, and changes nothing.
Adding a column with a constant default rewrites no table, and the previous
image never reads it.

``downgrade`` drops the column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0058"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMN: str = "allow_subscription"

#: The operator's own household, made by 0046.
FOUNDING_HOUSEHOLD_ID: int = 1


def upgrade() -> None:
    bind = op.get_bind()
    exists = bind.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'households' "
            "AND column_name = :column)"
        ),
        {"column": COLUMN},
    ).scalar_one()
    if exists:
        raise RuntimeError(
            f"0058 cannot add households.{COLUMN}: the column already exists, and this "
            "migration does not replace it."
        )
    op.add_column(
        "households",
        sa.Column(COLUMN, sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    bind.execute(
        text(f"UPDATE households SET {COLUMN} = true WHERE id = :id"),
        {"id": FOUNDING_HOUSEHOLD_ID},
    )


def downgrade() -> None:
    op.drop_column("households", COLUMN)
