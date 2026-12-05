"""Operator totals: each household's AI spend and storage, through two narrow functions

Revision ID: 0083
Revises: 0082

The api no longer connects as the system role (docs/adr/0002). Its operator
pages list every household's AI spend this month and every household's
storage, and row-level security hides other households' ``llm_spend`` and
``documents`` rows from the app role. Two functions answer exactly those
questions and nothing wider:

* ``llm_spend_by_household(since timestamptz)``: for each household (and
  ``NULL``, the evaluation commands' rows) and each surface, the calls that
  were not released, the settled cost and the open reservations since
  ``since``. The caller passes the month's start (``metering.month_start``).
* ``document_storage_by_household()``: for each household, the bytes of its
  stored originals and how many documents it holds, the trash included.

Each returns a household id and sums, never a row's own columns. They are
built as ``household_invite_by_token`` (0055) and ``llm_spend_today`` (0057)
are: ``SECURITY DEFINER``, owned by ``library_system`` (``BYPASSRLS``, not a
superuser), ``EXECUTE`` revoked from ``PUBLIC`` and granted to ``library_app``,
and a search path of ``pg_catalog, pg_temp`` with every object of ``public``
named in full. Only operator routes call them (``auth/route_policy.py``).
Rejected: a system-role session in the api, which would hand the request path
a connection that bypasses row-level security for every table.

The upgrade refuses when ``library_system`` is missing, a superuser or not
``BYPASSRLS``, or when either function already exists, and changes nothing.
The previous image runs against the result: it never calls them.

``downgrade`` drops both functions.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0083"
down_revision: str | None = "0082"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The AI spend totals, by signature.
SPEND_FUNCTION: str = "public.llm_spend_by_household(timestamp with time zone)"

#: The storage totals, by signature.
STORAGE_FUNCTION: str = "public.document_storage_by_household()"

FUNCTIONS: tuple[str, ...] = (SPEND_FUNCTION, STORAGE_FUNCTION)

#: Their owner: bypasses row-level security, not a superuser.
OWNER: str = "library_system"

#: The one role, besides the owner, that may call them.
CALLER: str = "library_app"

_CREATE_SPEND = """
CREATE FUNCTION public.llm_spend_by_household(since timestamptz)
RETURNS TABLE (
  household_id bigint,
  surface text,
  calls bigint,
  settled_usd numeric,
  reserved_usd numeric
)
LANGUAGE sql STABLE STRICT SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT s.household_id,
         s.surface,
         count(*) FILTER (WHERE s.status <> 'released'),
         coalesce(sum(s.cost_usd) FILTER (WHERE s.status = 'settled'), 0),
         coalesce(sum(s.reserved_usd) FILTER (WHERE s.status = 'reserved'), 0)
  FROM public.llm_spend s
  WHERE s.created_at >= $1
  GROUP BY s.household_id, s.surface
$$
"""

_CREATE_STORAGE = """
CREATE FUNCTION public.document_storage_by_household()
RETURNS TABLE (
  household_id bigint,
  used_bytes bigint,
  documents bigint
)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT d.household_id,
         CAST(coalesce(sum(d.size_bytes), 0) AS bigint),
         count(*)
  FROM public.documents d
  GROUP BY d.household_id
$$
"""


def _refusals() -> list[str]:
    """What stops the upgrade, described for the operator; empty when it may run."""
    refusals = []
    bind = op.get_bind()
    owner = bind.execute(
        text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :name"),
        {"name": OWNER},
    ).one_or_none()
    if owner is None:
        refusals.append(f"the role {OWNER} does not exist (migration 0045 creates it)")
    elif owner.rolsuper or not owner.rolbypassrls:
        refusals.append(f"the role {OWNER} must have BYPASSRLS and must not be a superuser")
    for signature in FUNCTIONS:
        if bind.execute(
            text("SELECT to_regprocedure(:signature) IS NOT NULL"), {"signature": signature}
        ).scalar_one():
            refusals.append(f"{signature} already exists, and this migration does not replace it")
    return refusals


def upgrade() -> None:
    refusals = _refusals()
    if refusals:
        raise RuntimeError(f"0083 cannot add the operator totals: {'; '.join(refusals)}.")
    op.execute(_CREATE_SPEND)
    op.execute(_CREATE_STORAGE)
    for signature in FUNCTIONS:
        op.execute(f"ALTER FUNCTION {signature} OWNER TO {OWNER}")
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {CALLER}")


def downgrade() -> None:
    for signature in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION {signature}")
