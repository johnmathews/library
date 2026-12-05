"""The AI spend day starts at midnight in Amsterdam

Revision ID: 0092
Revises: 0090

The instance's daily AI budgets read ``llm_spend_today(text[])`` (0057), which
counted from midnight UTC, so in Amsterdam the day rolled over at 01:00 in
winter and 02:00 in summer. It now counts from midnight in
``Europe/Amsterdam``, for the whole instance (#267, decision D3 of the
household follow-ups plan). The household's monthly cap counts the Amsterdam
month too, from the same image: its start is computed in Python
(``library.llm.metering.month_start``) and needs no migration.

* **``llm_spend_day_start(timestamptz)``**, new: the start of the Amsterdam
  day a moment falls in, as a ``timestamptz``. ``date_trunc`` with a time
  zone handles the 23- and 25-hour days at the clock changes. Its own
  function so that the boundary can be tested at fixed moments; ``now()``
  cannot be. ``STABLE`` (the time zone rules are data), ``EXECUTE`` for
  ``PUBLIC`` as any function, and a pinned search path.
* **``llm_spend_today(text[])``**, replaced in place: the same sum from
  ``public.llm_spend_day_start(now())``. ``CREATE OR REPLACE`` keeps the
  function's owner (``library_system``), ``SECURITY DEFINER``, its grants and
  its search path, which the body restates. The ``(surface, created_at)``
  index still serves it: a ``STABLE`` bound can be an index condition.

The upgrade refuses, and changes nothing, when the server does not know the
time zone (``pg_timezone_names``) or when ``llm_spend_day_start`` already
exists. The previous image runs against the result: it calls
``llm_spend_today`` by the same signature.

``downgrade`` restores the UTC body and drops the helper.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0092"
down_revision: str | None = "0090"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The instance's day for its AI budgets.
TIME_ZONE: str = "Europe/Amsterdam"

HELPER: str = "public.llm_spend_day_start(timestamptz)"

_CREATE_HELPER = f"""
CREATE FUNCTION public.llm_spend_day_start(at timestamptz)
RETURNS timestamptz
LANGUAGE sql STABLE STRICT
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT date_trunc('day', $1, '{TIME_ZONE}')
$$
"""

_SUM = """
  SELECT coalesce(sum(CASE s.status
                        WHEN 'settled' THEN s.cost_usd
                        WHEN 'reserved' THEN s.reserved_usd
                        ELSE 0
                      END), 0)
  FROM public.llm_spend s
  WHERE s.surface = ANY ($1)
    AND s.created_at >= {day_start}
"""

_REPLACE_TODAY = """
CREATE OR REPLACE FUNCTION public.llm_spend_today(surfaces text[])
RETURNS numeric
LANGUAGE sql STABLE STRICT SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
{body}
$$
"""

#: 0057's bound, for the downgrade.
_UTC_DAY_START = "date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"


def upgrade() -> None:
    bind = op.get_bind()
    known = bind.execute(
        text("SELECT EXISTS (SELECT 1 FROM pg_timezone_names WHERE name = :zone)"),
        {"zone": TIME_ZONE},
    ).scalar_one()
    if not known:
        raise RuntimeError(
            f"0092 cannot count the AI spend day in {TIME_ZONE}: this server does not know "
            "the time zone (pg_timezone_names). Install the time zone data and run it again."
        )
    if bind.execute(text("SELECT to_regprocedure(:f) IS NOT NULL"), {"f": HELPER}).scalar_one():
        raise RuntimeError(f"0092 cannot create {HELPER}: the function already exists.")
    op.execute(_CREATE_HELPER)
    day_start = "public.llm_spend_day_start(now())"
    op.execute(_REPLACE_TODAY.format(body=_SUM.format(day_start=day_start)))


def downgrade() -> None:
    op.execute(_REPLACE_TODAY.format(body=_SUM.format(day_start=_UTC_DAY_START)))
    op.execute(f"DROP FUNCTION {HELPER}")
