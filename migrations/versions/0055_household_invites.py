"""Household invites: a hashed, expiring token that lets one user join one household

Revision ID: 0055
Revises: 0054

A household admin invites someone by email and role; the invite carries a
256-bit random token, of which only the SHA-256 hex digest is stored, and an
expiry (``library.households.invites``, docs/admin.md §1.1.4). This adds:

* **The table** ``household_invites``: ``household_id`` (``NOT NULL DEFAULT
  1``, ``ON DELETE RESTRICT``, as every tenant table's), ``email``, ``role``
  (``admin``, ``member`` or ``viewer``: an owner is made by an owner, after
  joining), ``token_hash`` (unique), who invited and who accepted (each
  ``ON DELETE SET NULL``), and the created, expiry, accepted and revoked
  times. ``ix_household_invites_household_id`` serves the policy and the
  household's list.
* **Row-level security** on it, as 0049 put on every tenant table: ``ENABLE``,
  ``FORCE`` and the one policy ``household_isolation`` for every command. The
  runtime roles' privileges come from 0045's default privileges, as for every
  table this owner creates.
* **One lookup across households**, the function
  ``household_invite_by_token(token_hash text)``. Whoever accepts an invite is
  not yet a member of its household, so under row-level security their
  session cannot see the invite at all, and the app would have no way from a
  token to the household it belongs to. The function answers exactly that
  question and nothing wider: given the digest of a token, the one invite
  with that digest (its id, household, role, expiry, and whether it was
  accepted or revoked), never its email or inviter, and nothing for any other
  digest. Knowing the digest means holding the token. The app then works in
  that household for the accept itself, under the policy
  (``library.tenancy.transaction_in_household``). It is built as 0054's
  ``documents_matching`` is: ``SECURITY DEFINER``, owned by
  ``library_system`` (``BYPASSRLS``, not a superuser), ``EXECUTE`` revoked
  from ``PUBLIC`` and granted to ``library_app``, and a search path of
  ``pg_catalog, pg_temp`` with every object of ``public`` named in full.
  Rejected: a system-role session in the request, which would hand the
  request a connection that bypasses row-level security for every table.

The upgrade refuses when ``library_system`` is missing, a superuser or not
``BYPASSRLS``, or when the table or the function already exists, and changes
nothing. The previous image runs against the result: it never touches the table.

``downgrade`` drops the function, then the table with its policy.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE: str = "household_invites"

#: The roles an invite may carry.
INVITE_ROLES: tuple[str, ...] = ("admin", "member", "viewer")

POLICY: str = "household_isolation"

#: The lookup, by its signature.
FUNCTION: str = "public.household_invite_by_token(text)"

#: Its owner: bypasses row-level security, not a superuser.
OWNER: str = "library_system"

#: The one role, besides the owner, that may call it.
CALLER: str = "library_app"

_CREATE_FUNCTION = """
CREATE FUNCTION public.household_invite_by_token(token_hash text)
RETURNS TABLE (
  id bigint,
  household_id bigint,
  role text,
  expires_at timestamptz,
  accepted_at timestamptz,
  revoked_at timestamptz
)
LANGUAGE sql STABLE STRICT SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT i.id, i.household_id, i.role, i.expires_at, i.accepted_at, i.revoked_at
  FROM public.household_invites i
  WHERE i.token_hash = $1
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
    if bind.execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": TABLE}).scalar_one():
        refusals.append(f"the table {TABLE} already exists, and this migration does not replace it")
    if bind.execute(
        text("SELECT to_regprocedure(:signature) IS NOT NULL"), {"signature": FUNCTION}
    ).scalar_one():
        refusals.append(f"{FUNCTION} already exists, and this migration does not replace it")
    return refusals


def upgrade() -> None:
    refusals = _refusals()
    if refusals:
        raise RuntimeError(f"0055 cannot create the household invites: {'; '.join(refusals)}.")
    roles = ", ".join(f"'{role}'" for role in INVITE_ROLES)
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "household_id",
            sa.BigInteger(),
            sa.ForeignKey("households.id", ondelete="RESTRICT"),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column(
            "invited_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "accepted_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"role IN ({roles})", name="role"),
        sa.PrimaryKeyConstraint("id", name="pk_household_invites"),
        sa.UniqueConstraint("token_hash", name="uq_household_invites_token_hash"),
    )
    op.create_index("ix_household_invites_household_id", TABLE, ["household_id"])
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
