"""Full-text search per household: documents_matching keeps the GIN index under row-level security

Revision ID: 0054
Revises: 0053

Under row-level security a full-text search lost its index. The match
operator ``@@`` (``ts_match_vq``) is not ``LEAKPROOF``, so Postgres will not
evaluate it in an index scan ahead of the ``household_isolation`` policy: it
reads every row of the household and tests each one. Measured on a
2,000-document household that is about 6 ms for a search's count where the
index takes 0.1 ms, and the cost grows with the household
(docs/architecture.md §1.5.3).

This adds one function, and changes no table, index or policy::

    documents_matching(query_nl tsquery, query_en tsquery) RETURNS SETOF bigint

It returns the ids of the documents of the household the session works in
(``app_household_id()``) whose Dutch or English search vector matches. The
app's search asks it for the matches and computes rank and snippet itself
(``library.search``). It is ``SECURITY DEFINER``, so its own query runs as its
owner, which bypasses row-level security, and the planner may use the two GIN
indexes. It applies the policy's own condition itself, on the same setting,
so it can return no row the policy would hide:

* **Owner** ``library_system``: ``BYPASSRLS``, not a superuser. It cannot
  replace the function: it has no ``CREATE`` on the schema.
* **Callers**: ``EXECUTE`` is revoked from ``PUBLIC`` and granted to
  ``library_app``; the owner may call it too.
* **Search path** ``pg_catalog, pg_temp``, and every object of the schema
  ``public`` is named with it, so no object a caller creates can stand in.
* **Inputs** are two ``tsquery`` values, so the function holds no copy of
  how the app builds them. A query of more than ``MAX_QUERY_NODES`` nodes is
  refused with ``statement_too_complex`` before any row is read. A query's
  evaluation recurses once per level of its tree, and the recursion stops on
  ``stack depth limit exceeded``; inside the GIN scan that happens on other
  households' rows, and whether it happens can depend on what they hold. The
  cap keeps every query far below that depth, so no error can depend on
  another household's data.

Marking ``ts_match_vq`` itself ``LEAKPROOF`` was rejected: it is a promise
about every query on every table, which that recursion does not keep, and
``pg_dump`` and ``pg_upgrade`` do not carry an attribute changed on a catalog
function, so a restore would silently drop it.

The upgrade refuses when ``library_system`` is missing, a superuser or not
``BYPASSRLS`` (migration 0045 creates it so), or when a function of this name
and signature already exists, and changes nothing. The previous image runs
against the result: it does not call the function.

``downgrade`` drops the function. Search then works as before, under row-level
security without its index.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0054"
down_revision: str | None = "0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The function, by its signature.
FUNCTION: str = "public.documents_matching(tsquery, tsquery)"

#: Its owner: bypasses row-level security, not a superuser.
OWNER: str = "library_system"

#: The one role, besides the owner, that may call it.
CALLER: str = "library_app"

#: The most nodes (lexemes and operators) either query may have. A web search
#: of N words has about 2N; 4,000 is far beyond any real search and far below
#: the depth at which evaluating a query exhausts the stack.
MAX_QUERY_NODES: int = 4000

_CREATE = f"""
CREATE FUNCTION {FUNCTION.replace("tsquery, tsquery", "query_nl tsquery, query_en tsquery")}
RETURNS SETOF bigint
LANGUAGE plpgsql STABLE STRICT SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
  IF numnode(query_nl) > {MAX_QUERY_NODES} OR numnode(query_en) > {MAX_QUERY_NODES} THEN
    RAISE EXCEPTION 'the search query is too complex: more than {MAX_QUERY_NODES} terms'
      USING ERRCODE = 'statement_too_complex';
  END IF;
  RETURN QUERY
    SELECT d.id FROM public.documents d
    WHERE d.household_id = public.app_household_id()
      AND (d.search_vector_nl @@ query_nl OR d.search_vector_en @@ query_en);
END
$$
"""


def _refusals() -> list[str]:
    """What stops the upgrade, described for the operator; empty when it may run."""
    refusals = []
    owner = (
        op.get_bind()
        .execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :name"),
            {"name": OWNER},
        )
        .one_or_none()
    )
    if owner is None:
        refusals.append(f"the role {OWNER} does not exist (migration 0045 creates it)")
    elif owner.rolsuper or not owner.rolbypassrls:
        refusals.append(f"the role {OWNER} must have BYPASSRLS and must not be a superuser")
    existing = op.get_bind().execute(
        text("SELECT to_regprocedure(:signature) IS NOT NULL"), {"signature": FUNCTION}
    )
    if existing.scalar_one():
        refusals.append(f"{FUNCTION} already exists, and this migration does not replace it")
    return refusals


def upgrade() -> None:
    refusals = _refusals()
    if refusals:
        raise RuntimeError(f"0054 cannot create documents_matching: {'; '.join(refusals)}.")
    op.execute(_CREATE)
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO {OWNER}")
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {CALLER}")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCTION}")
