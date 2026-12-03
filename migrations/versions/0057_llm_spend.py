"""The AI spend ledger and each household's monthly AI cap

Revision ID: 0057
Revises: 0056

Every model call is reserved, settled or released in one ledger, and each
household's month is capped (``library.llm.metering``, docs/llm-backends.md §9).
This adds:

* **``households.monthly_ai_cap_usd``**, ``numeric(12, 2) NULL``: the
  household's cap in USD per calendar month. ``NULL`` means the setting
  ``LIBRARY_HOUSEHOLD_MONTHLY_AI_CAP_USD``.
* **The table** ``llm_spend``: one row per model call. ``household_id`` is a
  plain ``bigint`` with **no foreign key** to ``households``, so a household's
  rows outlive its erasure; it is ``NULL`` only for the surface ``eval`` (the
  check ``household``). The user and the document are ``ON DELETE SET NULL``.
  The surface, model and backend (``api`` or ``subscription``), four token
  counts, ``reserved_usd``, ``cost_usd``, the status (``reserved``,
  ``settled`` or ``released``), ``backfilled``, ``estimated`` (the
  ``cost_usd`` is the reservation's estimate, not an answer's usage), and when
  it was made and finished. No content: no prompt, question, answer, title or
  filename. ``ix_llm_spend_household_id_created_at`` serves the cap's
  month-to-date sum and the policy; ``ix_llm_spend_surface_created_at`` the
  daily sum ``llm_spend_today`` (its ``WHERE`` is a surface and a day); the
  partial ``ix_llm_spend_reserved_created_at`` the sweep of stale
  reservations.
* **The current month's spend from before the ledger**, copied as ``settled``
  rows with ``backfilled = true``: the ``cost_usd`` of each completion event in
  ``ingestion_events`` (extraction, its repair, markdown, the email label and
  matter classification), the label usage in ``held_emails.trace``, and
  ``ask_turns.cost_usd`` (whose figure includes the thread's title call); a
  cost of 0 copies nothing. Each
  row keeps the household, document and user its source names. Copied before
  row-level security is turned on, so the owner's insert is not checked
  against a household.
* **Row-level security** on it, as 0049 put on every tenant table:
  ``ENABLE``, ``FORCE`` and the one policy ``household_isolation``. A row with
  no household (``eval``) matches no session's household, so only the system
  role, which bypasses row-level security, writes or reads it. The runtime
  roles' privileges come from 0045's default privileges.
* **One sum across households**, the function ``llm_spend_today(text[])``:
  today's (UTC) spend on the named surfaces, settled cost plus open
  reservations, in every household. The instance's daily budgets read it from a
  household's session, which row-level security otherwise limits to its own
  rows; it returns one number and no row. Built as 0055's
  ``household_invite_by_token``: ``SECURITY DEFINER``, owned by
  ``library_system`` (``BYPASSRLS``, not a superuser), ``EXECUTE`` revoked from
  ``PUBLIC`` and granted to ``library_app``, and a search path of
  ``pg_catalog, pg_temp`` with every object of ``public`` named in full.

The upgrade refuses when ``library_system`` is missing, a superuser or not
``BYPASSRLS``, or when the table, the function or the column already exists,
and changes nothing. The previous image runs against the result: it never
reads the column, the table or the function.

``downgrade`` drops the function, the table with its policy and its rows, and
the column.
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0057"
down_revision: str | None = "0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE: str = "llm_spend"

#: A call's states, in order.
STATUSES: tuple[str, ...] = ("reserved", "settled", "released")

#: The backends a call can be made on.
BACKENDS: tuple[str, ...] = ("api", "subscription")

POLICY: str = "household_isolation"

#: The daily sum, by its signature.
FUNCTION: str = "public.llm_spend_today(text[])"

#: Its owner: bypasses row-level security, not a superuser.
OWNER: str = "library_system"

#: The one role, besides the owner, that may call it.
CALLER: str = "library_app"

#: Each completion event that recorded a cost, and the surface it was.
EVENT_SURFACES: dict[str, str] = {
    "extraction_completed": "extraction",
    "extraction_repair_completed": "extraction_repair",
    "markdown_completed": "markdown",
    "email_label_completed": "email_label",
    "matter_classification_completed": "matter_classifier",
}

_CREATE_FUNCTION = """
CREATE FUNCTION public.llm_spend_today(surfaces text[])
RETURNS numeric
LANGUAGE sql STABLE STRICT SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT coalesce(sum(CASE s.status
                        WHEN 'settled' THEN s.cost_usd
                        WHEN 'reserved' THEN s.reserved_usd
                        ELSE 0
                      END), 0)
  FROM public.llm_spend s
  WHERE s.surface = ANY ($1)
    AND s.created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
$$
"""

#: The start of the current month, UTC.
_MONTH_START = "date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"

#: ``CAST``, not ``::type``, throughout: the house style for SQL in this repo.
_BACKFILL_EVENTS = f"""
INSERT INTO llm_spend (household_id, document_id, surface, model, backend, status,
                       input_tokens, output_tokens, cost_usd, backfilled,
                       created_at, finished_at)
SELECT e.household_id, e.document_id, s.surface,
       coalesce(e.detail ->> 'model', 'unknown'), 'api', 'settled',
       coalesce(CAST(e.detail ->> 'input_tokens' AS integer), 0),
       coalesce(CAST(e.detail ->> 'output_tokens' AS integer), 0),
       CAST(e.detail ->> 'cost_usd' AS numeric), true, e.created_at, e.created_at
FROM ingestion_events e
JOIN (SELECT * FROM jsonb_each_text(CAST(:surfaces AS jsonb))) AS s(event, surface)
  ON s.event = e.event
WHERE CAST(e.detail ->> 'cost_usd' AS numeric) > 0 AND e.created_at >= {_MONTH_START}
"""

_BACKFILL_HELD = f"""
INSERT INTO llm_spend (household_id, surface, model, backend, status,
                       input_tokens, output_tokens, cost_usd, backfilled,
                       created_at, finished_at)
SELECT h.household_id, 'email_label',
       coalesce(h.trace -> 'label_usage' ->> 'model', 'unknown'), 'api', 'settled',
       coalesce(CAST(h.trace -> 'label_usage' ->> 'input_tokens' AS integer), 0),
       coalesce(CAST(h.trace -> 'label_usage' ->> 'output_tokens' AS integer), 0),
       CAST(h.trace -> 'label_usage' ->> 'cost_usd' AS numeric), true, h.created_at, h.created_at
FROM held_emails h
WHERE CAST(h.trace -> 'label_usage' ->> 'cost_usd' AS numeric) > 0
  AND h.created_at >= {_MONTH_START}
"""

_BACKFILL_ASK = f"""
INSERT INTO llm_spend (household_id, user_id, surface, model, backend, status,
                       input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                       cost_usd, backfilled, created_at, finished_at)
SELECT t.household_id, th.user_id, 'ask', t.model,
       CASE WHEN t.backend = 'subscription' THEN 'subscription' ELSE 'api' END, 'settled',
       coalesce(t.fresh_input_tokens, t.input_tokens, 0), coalesce(t.output_tokens, 0),
       coalesce(t.cache_read_tokens, 0), coalesce(t.cache_write_tokens, 0),
       t.cost_usd, true, t.created_at, t.created_at
FROM ask_turns t
LEFT JOIN ask_threads th ON th.id = t.thread_id
WHERE t.cost_usd > 0 AND t.created_at >= {_MONTH_START}
"""


def _refusals() -> list[str]:
    """What stops the upgrade, described for the operator; empty when it may run."""
    refusals: list[str] = []
    bind = op.get_bind()
    owner = bind.execute(
        text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :name"),
        {"name": OWNER},
    ).one_or_none()
    if owner is None:
        refusals.append(f"the role {OWNER} does not exist (migration 0045 creates it)")
    elif owner.rolsuper or not owner.rolbypassrls:
        refusals.append(f"the role {OWNER} must have BYPASSRLS and must not be a superuser")
    if bind.execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": TABLE}).scalar_one():
        refusals.append(f"the table {TABLE} already exists, and this migration does not replace it")
    if bind.execute(
        text("SELECT to_regprocedure(:signature) IS NOT NULL"), {"signature": FUNCTION}
    ).scalar_one():
        refusals.append(f"{FUNCTION} already exists, and this migration does not replace it")
    has_column = bind.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'households' "
            "AND column_name = 'monthly_ai_cap_usd')"
        )
    ).scalar_one()
    if has_column:
        refusals.append("households already has a column monthly_ai_cap_usd")
    return refusals


def upgrade() -> None:
    refusals = _refusals()
    if refusals:
        raise RuntimeError(f"0057 cannot add the AI spend ledger: {'; '.join(refusals)}.")
    op.add_column("households", sa.Column("monthly_ai_cap_usd", sa.Numeric(12, 2), nullable=True))
    statuses = ", ".join(f"'{status}'" for status in STATUSES)
    backends = ", ".join(f"'{backend}'" for backend in BACKENDS)
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("household_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "document_id",
            sa.BigInteger(),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("surface", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("backend", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'reserved'")),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cache_write_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("reserved_usd", sa.Numeric(12, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("backfilled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("estimated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"status IN ({statuses})", name="status"),
        sa.CheckConstraint(f"backend IN ({backends})", name="backend"),
        sa.CheckConstraint("household_id IS NOT NULL OR surface = 'eval'", name="household"),
        sa.PrimaryKeyConstraint("id", name="pk_llm_spend"),
    )
    op.create_index("ix_llm_spend_household_id_created_at", TABLE, ["household_id", "created_at"])
    op.create_index("ix_llm_spend_surface_created_at", TABLE, ["surface", "created_at"])
    op.create_index(
        "ix_llm_spend_reserved_created_at",
        TABLE,
        ["created_at"],
        postgresql_where=sa.text("status = 'reserved'"),
    )
    bind = op.get_bind()
    bind.execute(text(_BACKFILL_EVENTS), {"surfaces": json.dumps(EVENT_SURFACES)})
    bind.execute(text(_BACKFILL_HELD))
    bind.execute(text(_BACKFILL_ASK))
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON {TABLE} FOR ALL "
        "USING (household_id = app_household_id()) "
        "WITH CHECK (household_id = app_household_id())"
    )
    op.execute(_CREATE_FUNCTION)
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO {OWNER}")
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {CALLER}")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCTION}")
    op.drop_table(TABLE)
    op.drop_column("households", "monthly_ai_cap_usd")
