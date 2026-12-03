"""The operator's household gets a monthly AI cap of $50

Revision ID: 0060
Revises: 0059

0057 capped every household's month at ``LIBRARY_HOUSEHOLD_MONTHLY_AI_CAP_USD``
(default $5) unless ``households.monthly_ai_cap_usd`` says otherwise, and
backfilled the current month's spend into the ledger. Household 1, the
operator's, is the one household that already has a month of real use, so on
the first deploy it could start over its cap and have extraction and Ask
refused straight away. The operator chose a cap of :data:`HOUSEHOLD_1_CAP_USD`
for it; every other household keeps the default.

The upgrade sets household 1's cap to that figure only when it has none of its
own (``NULL``): a cap someone already chose is kept. It refuses when there is
no household 1.

``downgrade`` puts the cap back to ``NULL`` only while it is still exactly
this figure, so a cap changed since is kept.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0060"
down_revision: str | None = "0059"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The operator's household's monthly AI cap in USD, the operator's choice
#: (2026-12-03). Every other household keeps the setting's default.
HOUSEHOLD_1_CAP_USD: int = 50


def upgrade() -> None:
    bind = op.get_bind()
    if bind.execute(text("SELECT count(*) FROM households WHERE id = 1")).scalar_one() == 0:
        raise RuntimeError("0060 cannot set household 1's AI cap: there is no household 1.")
    bind.execute(
        text(
            "UPDATE households SET monthly_ai_cap_usd = :cap "
            "WHERE id = 1 AND monthly_ai_cap_usd IS NULL"
        ),
        {"cap": HOUSEHOLD_1_CAP_USD},
    )


def downgrade() -> None:
    op.get_bind().execute(
        text(
            "UPDATE households SET monthly_ai_cap_usd = NULL "
            "WHERE id = 1 AND monthly_ai_cap_usd = :cap"
        ),
        {"cap": HOUSEHOLD_1_CAP_USD},
    )
