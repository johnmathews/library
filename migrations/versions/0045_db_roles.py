"""Runtime database roles: library_app and library_system

Revision ID: 0045
Revises: 0044

Row-level security never applies to a superuser or a ``BYPASSRLS`` role, and
the owner ``library`` is the cluster's bootstrap superuser, which cannot be
reassigned. So the api and worker need a role of their own before any policy
can bind them (docs/deployment.md §1.1.1):

* ``library_app``: no superuser, no ``BYPASSRLS``. The api and worker.
* ``library_system``: ``BYPASSRLS``. Work that must see every household.

Both are created without a login when missing. A login and a password are the
operator's to set: compose's ``db-roles`` one-shot (``docker/db-roles.sql``)
does it on every ``up``, and a deployment without it runs the same two
``ALTER ROLE`` statements. The attributes that matter for row-level security
are enforced on every upgrade, whoever created the role; ``LOGIN`` is never
touched.

Both get ``CONNECT``, schema ``USAGE``, ``SELECT, INSERT, UPDATE, DELETE`` on
every table and view (no ``TRUNCATE``), ``USAGE, SELECT`` on every sequence,
and the same on tables and sequences created later, through default
privileges. Everything is granted as whoever runs the migration, never
``FOR ROLE``: that is the owner, and default privileges apply to the objects
their grantor creates. ``alembic_version`` is read-only to both. The
procrastinate functions need nothing: ``EXECUTE`` belongs to ``PUBLIC``.

``MAINTAIN`` on the tables the money views read, because
``library.money.statistics.analyze_money_tables`` runs ``ANALYZE`` on them, and
for a role that neither owns a table nor holds ``MAINTAIN`` that is a silent
no-op: a ``WARNING`` and no error. The list is a copy of ``MONEY_TABLES`` as it
stands at this revision, so the migration does not change with the module;
``tests/test_db_roles.py`` fails when the module grows past it.

The migration must run as a role allowed to create a ``BYPASSRLS`` role, which
in practice means a superuser, as ``library`` is.

``downgrade`` revokes every grant and default privilege and leaves the roles,
because roles belong to the whole cluster and another database may use them.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE: str = "library_app"
SYSTEM_ROLE: str = "library_system"
_ROLES: str = f"{APP_ROLE}, {SYSTEM_ROLE}"

#: ``library.money.statistics.MONEY_TABLES`` at this revision.
_MAINTAINED_TABLES: tuple[str, ...] = (
    "documents",
    "document_labels",
    "facet_values",
    "facets",
    "line_labels",
    "payment_overrides",
    "senders",
    "spend_lines",
)

_TABLE_PRIVILEGES: str = "SELECT, INSERT, UPDATE, DELETE"
_SEQUENCE_PRIVILEGES: str = "USAGE, SELECT"


def _create_role_if_missing(role: str) -> str:
    # duplicate_object/unique_violation: two migrations of different databases
    # in one cluster can race to create the same role.
    return f"""
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
    CREATE ROLE {role} NOLOGIN;
  END IF;
EXCEPTION WHEN duplicate_object OR unique_violation THEN
  NULL;
END
$$
"""


def upgrade() -> None:
    op.execute(_create_role_if_missing(APP_ROLE))
    op.execute(_create_role_if_missing(SYSTEM_ROLE))
    op.execute(f"ALTER ROLE {APP_ROLE} NOSUPERUSER NOBYPASSRLS")
    op.execute(f"ALTER ROLE {SYSTEM_ROLE} NOSUPERUSER BYPASSRLS")

    op.execute(
        f"""
DO $$
BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO {_ROLES}', current_database());
END
$$
"""
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {_ROLES}")
    op.execute(f"GRANT {_TABLE_PRIVILEGES} ON ALL TABLES IN SCHEMA public TO {_ROLES}")
    op.execute(f"GRANT {_SEQUENCE_PRIVILEGES} ON ALL SEQUENCES IN SCHEMA public TO {_ROLES}")
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT {_TABLE_PRIVILEGES} ON TABLES TO {_ROLES}"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT {_SEQUENCE_PRIVILEGES} ON SEQUENCES TO {_ROLES}"
    )
    op.execute(f"REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {_ROLES}")
    op.execute(f"GRANT MAINTAIN ON {', '.join(_MAINTAINED_TABLES)} TO {_ROLES}")


def downgrade() -> None:
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"REVOKE {_SEQUENCE_PRIVILEGES} ON SEQUENCES FROM {_ROLES}"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"REVOKE {_TABLE_PRIVILEGES} ON TABLES FROM {_ROLES}"
    )
    op.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {_ROLES}")
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {_ROLES}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {_ROLES}")
    op.execute(
        f"""
DO $$
BEGIN
  EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM {_ROLES}', current_database());
END
$$
"""
    )
