"""Row-level security: every household-owned table shows a session only its household's rows

Revision ID: 0049
Revises: 0048

The floor under the app's own household filters (docs/architecture.md §1.5.3).

* ``app_household_id()`` reads the household the session works in from the
  transaction-local setting ``app.household_id``. ``nullif`` is not optional:
  once a transaction that set it commits, the same pooled connection reads the
  setting back as ``''``, and a bare ``''::bigint`` raises
  ``invalid input syntax for type bigint``. With ``nullif`` no household is
  ``NULL``, which no row's ``household_id`` equals, so a session without one
  sees nothing instead of failing. ``STABLE`` and with no ``SET`` clause, so
  the planner inlines it.
* Every table in ``TENANT_TABLES`` gets ``ENABLE`` and ``FORCE ROW LEVEL
  SECURITY`` and one policy, ``household_isolation``, for every command:
  ``USING`` hides other households' rows from reads, updates and deletes, and
  ``WITH CHECK`` refuses to write a row into any household but the session's.
  ``FORCE`` makes the policy bind the table's owner too, for any owner that is
  not a superuser. Superusers and ``BYPASSRLS`` roles (``library``,
  ``library_system``) are never filtered.
* The three money views become ``security_invoker``. A view otherwise reads
  its tables with its owner's rights, and the owner is the superuser
  ``library``, so every household's rows would come through the view to the
  app role. Their bodies are unchanged; filtering them per household inside is
  a later migration.

Foreign-key checks are not filtered by row-level security, and Procrastinate's
tables and the account tables (``users``, ``sessions``, ``households``,
``household_memberships`` and the token tables) get no policy.

The table list is a copy of ``library.models.TENANT_TABLES`` at this revision,
so the migration does not change with the module; ``tests/test_rls.py`` checks
the catalog against the module.

``downgrade`` drops the policies, disables row-level security on the tables,
resets ``security_invoker`` and drops the function, in that order.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0049"
down_revision: str | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: ``library.models.TENANT_TABLES`` at this revision.
RLS_TABLES: tuple[str, ...] = (
    "documents",
    "document_chunks",
    "document_pages",
    "document_comments",
    "ingestion_events",
    "note_versions",
    "document_tags",
    "document_projects",
    "document_matters",
    "document_labels",
    "spend_lines",
    "line_labels",
    "payment_overrides",
    "facet_value_suggestions",
    "senders",
    "recipients",
    "kinds",
    "tags",
    "projects",
    "matters",
    "facets",
    "facet_values",
    "facet_value_aliases",
    "charts",
    "held_emails",
    "email_selection_traces",
    "ask_threads",
    "ask_turns",
    "saved_views",
    "household_settings",
)

#: The views that read tenant tables. ``spend_facts`` reads ``payments``,
#: which reads ``payment_edges``.
INVOKER_VIEWS: tuple[str, ...] = ("payment_edges", "payments", "spend_facts")

POLICY: str = "household_isolation"

_FUNCTION = """
CREATE FUNCTION app_household_id() RETURNS bigint
LANGUAGE sql STABLE PARALLEL SAFE
AS $$ SELECT nullif(current_setting('app.household_id', true), '')::bigint $$
"""


def upgrade() -> None:
    op.execute(_FUNCTION)
    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {POLICY} ON {table} FOR ALL "
            "USING (household_id = app_household_id()) "
            "WITH CHECK (household_id = app_household_id())"
        )
    for view in INVOKER_VIEWS:
        op.execute(f"ALTER VIEW {view} SET (security_invoker = true)")


def downgrade() -> None:
    for view in reversed(INVOKER_VIEWS):
        op.execute(f"ALTER VIEW {view} RESET (security_invoker)")
    for table in reversed(RLS_TABLES):
        op.execute(f"DROP POLICY {POLICY} ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION app_household_id()")
