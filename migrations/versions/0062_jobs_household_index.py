"""An index on each household's waiting jobs, for fair job scheduling

Revision ID: 0062
Revises: 0061

Procrastinate runs the highest priority first, and the oldest job first within
one priority. A household's job is now queued at minus the number of that
household's jobs already waiting (``library.jobs.job_priority``), so one
household's backlog cannot hold up another's work. Counting that backlog on
every queueing needs an index, so this adds a partial expression index on
``procrastinate_jobs`` over the job's household argument, for waiting jobs only:
``ix_procrastinate_jobs_household_todo`` on
``(CAST(args ->> 'household_id' AS bigint)) WHERE status = 'todo'``.

``procrastinate_jobs`` is Procrastinate's own table (0002). The index is
Library's and Procrastinate never reads it. The migration runs as the owner,
which owns the table, so no grant changes.

The upgrade refuses when the index already exists, and changes nothing. The
previous image runs against the result: an extra index changes no query.

``downgrade`` drops the index.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0062"
down_revision: str | None = "0061"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX: str = "ix_procrastinate_jobs_household_todo"


def upgrade() -> None:
    exists = op.get_bind().execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": INDEX})
    if exists.scalar_one():
        raise RuntimeError(
            f"0062 cannot create {INDEX}: the index already exists, and this migration "
            "does not replace it."
        )
    op.execute(
        f"CREATE INDEX {INDEX} ON procrastinate_jobs "
        "((CAST(args ->> 'household_id' AS bigint))) WHERE status = 'todo'"
    )


def downgrade() -> None:
    op.execute(f"DROP INDEX {INDEX}")
