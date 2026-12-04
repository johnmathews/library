"""The app role runs without JIT: money queries stop paying for compilation

Revision ID: 0090
Revises: 0082

Postgres compiles a statement with LLVM when its estimated cost passes
``jit_above_cost`` (100,000 by default). The money views' recursive payment
grouping puts ``structured_query.sum_amount``'s two statements over that line
at a household of a few thousand documents. JIT then costs more than it saves:
on a 4,000-document synthetic household, as ``library_app``, the rows statement
took 899 ms with JIT (484 ms of it compiling) and 417 ms without, and the
coverage statement 506 ms against 213 ms (docs/money-facts.md §4.4, #269). The
estimates sit close to the threshold, so whether a money query pays depends on
which side of it the statistics land.

So ``library_app``, the role the api and worker run as, gets ``jit = off`` in
this database: ``ALTER ROLE library_app IN DATABASE <this database> SET jit =
off``. One setting covers every reader of the views (the money routes,
charts, MCP's ``money_query`` and Ask), including readers added later, where
``SET LOCAL`` in each reader would have to be repeated in every one. It takes
effect on each new connection. The system role and the owner keep the server
default. ``tests/test_money_jit.py`` fails if the setting goes.

``ALTER ROLE ... SET`` needs a superuser (or a role holding ``CREATEROLE`` with
the ``ADMIN`` option on ``library_app``); the migrations run as the owner,
which is one (0045). The setting is scoped to this database, so another
database in the cluster that uses the same role is not affected.

``downgrade`` resets the setting in this database.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0090"
down_revision: str | None = "0082"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE: str = "library_app"


def _for_this_database(action: str) -> str:
    # ALTER ROLE takes no bind parameters, and the database's name is only
    # known at run time.
    return f"""
DO $$
BEGIN
  EXECUTE format('ALTER ROLE {APP_ROLE} IN DATABASE %I {action}', current_database());
END
$$
"""


def upgrade() -> None:
    op.execute(_for_this_database("SET jit = off"))


def downgrade() -> None:
    op.execute(_for_this_database("RESET jit"))
