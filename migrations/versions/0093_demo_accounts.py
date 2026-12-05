"""Demo accounts: the demo household, its throwaway accounts, and a daily AI cap

Revision ID: 0093
Revises: 0092

The public demo (#252) gives each visitor a throwaway viewer account in one
shared demo household, and caps its AI spend per day:

* **``users.is_demo``**, ``NOT NULL DEFAULT false``: a throwaway account made
  for one visit. The route gate refuses it the routes in
  ``library.auth.route_policy.DEMO_DENIED``, and the nightly reset deletes it.
* **``households.is_demo``**, ``NOT NULL DEFAULT false``: the demo household,
  so no setting has to carry a production household id. It gets no mail-in
  address, and its throwaway members no recipient. The partial unique index
  ``uq_households_one_demo`` (on ``is_demo``, where it is true) keeps it to
  one household.
* **``households.daily_ai_cap_usd``**, ``numeric(10,2)`` and nullable: the
  household's AI spend cap per Amsterdam day, beside its monthly cap.
  ``NULL``, every household today: no daily cap.

``households`` and ``users`` are not household tables, so no row-level
security changes. The upgrade refuses when a table lacks its ``id``, or when
a column or the index already exists, and changes nothing. The previous image
runs against the result: it never reads the columns, and their defaults fill
the rows it writes.

``downgrade`` drops the index and the three columns, with their values. It
refuses while any demo account exists: without ``users.is_demo`` one would be
an ordinary account. For the same reason, before rolling the image back past
this revision, remove the demo (docs/runbooks/deploy.md §1.6).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0093"
down_revision: str | None = "0092"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ONE_DEMO_INDEX: str = "uq_households_one_demo"

#: Each table and the columns this adds to it.
_NEW_COLUMNS: dict[str, tuple[str, ...]] = {
    "users": ("is_demo",),
    "households": ("is_demo", "daily_ai_cap_usd"),
}


def _refusals() -> list[str]:
    bind = op.get_bind()
    refusals: list[str] = []
    for table, new in _NEW_COLUMNS.items():
        columns = set(
            bind.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = :t"
                ),
                {"t": table},
            ).scalars()
        )
        if "id" not in columns:
            refusals.append(f"the table {table} with its id is missing")
        refusals.extend(
            f"the column {table}.{column} already exists" for column in new if column in columns
        )
    if bind.execute(
        text("SELECT to_regclass(:name) IS NOT NULL"), {"name": ONE_DEMO_INDEX}
    ).scalar_one():
        refusals.append(f"{ONE_DEMO_INDEX} already exists")
    return refusals


def upgrade() -> None:
    refusals = _refusals()
    if refusals:
        raise RuntimeError(f"0093 cannot add demo accounts: {'; '.join(refusals)}.")
    op.add_column(
        "users",
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "households",
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("households", sa.Column("daily_ai_cap_usd", sa.Numeric(10, 2)))
    op.create_index(
        ONE_DEMO_INDEX,
        "households",
        ["is_demo"],
        unique=True,
        postgresql_where=sa.text("is_demo"),
    )


def downgrade() -> None:
    # Without ``users.is_demo`` a demo account is an ordinary signed-in account
    # that no gate refuses and no reset deletes: refuse while any is left.
    demo_accounts = op.get_bind().scalar(sa.text("SELECT count(*) FROM users WHERE is_demo"))
    if demo_accounts:
        raise RuntimeError(
            f"{demo_accounts} demo account(s) still exist, and this downgrade would "
            "make them ordinary accounts. Run `library demo remove --confirm "
            '"Demo library"` in the worker first, then downgrade again.'
        )
    op.drop_index(ONE_DEMO_INDEX, table_name="households")
    op.drop_column("households", "daily_ai_cap_usd")
    op.drop_column("households", "is_demo")
    op.drop_column("users", "is_demo")
