"""The app role's abandoned transactions end after 30 minutes

Revision ID: 0094
Revises: 0093

On 2026-12-06 a ``library_app`` connection had sat ``idle in transaction`` for
14 hours, holding ``AccessShareLock`` on ``households``. Migration 0093's
``ALTER TABLE households`` queued behind it for ``ACCESS EXCLUSIVE``, and every
signed-in request's session lookup queued behind the ``ALTER``, so the app hung
for 19 minutes (#287). The transaction was an open ``/api/events`` stream's
request session, fixed in the same change.

So ``library_app``, the role the api and worker run as, gets
``idle_in_transaction_session_timeout = 30min`` in this database: Postgres
ends a session whose transaction has been idle that long, which releases its
locks. It takes effect on each new connection.

Why 30 minutes and not 5: some worker stages and api routes still keep a
transaction open while they wait on an LLM, embedding, OCR or zip call (#289).
One LLM attempt may take 600 s, and a production document has taken 10
minutes. At 30 minutes the timeout ends a leak like #287's without killing
that work. #289 moves the slow calls out of the transactions, then lowers the
setting to 5 minutes. The deploy itself no longer waits on any of this: a
migration gives up on a lock after 5 seconds (``migrations/env.py``).

The system role (the worker's and the CLI's cross-household work) and the
owner (migrations) keep the server default, no timeout.
``tests/test_db_timeouts.py`` fails if the setting goes.

``ALTER ROLE ... SET`` needs a superuser; the migrations run as the owner,
which is one (0045). The setting is scoped to this database, like 0090's
``jit = off``.

``downgrade`` resets the setting in this database.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0094"
down_revision: str | None = "0093"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE: str = "library_app"

#: How long a ``library_app`` transaction may sit idle before Postgres ends it.
IDLE_IN_TRANSACTION_TIMEOUT: str = "30min"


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
    op.execute(
        _for_this_database(
            f"SET idle_in_transaction_session_timeout = ''{IDLE_IN_TRANSACTION_TIMEOUT}''"
        )
    )


def downgrade() -> None:
    op.execute(_for_this_database("RESET idle_in_transaction_session_timeout"))
