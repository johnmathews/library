"""Taxonomy per household: drop the instance-wide name, slug and key uniques

Revision ID: 0052
Revises: 0051

Two households may each have a sender or recipient of the same name, and a
tag, kind, project or matter of the same slug, and a facet of the same key
(docs/architecture.md §1.3). Seven instance-wide uniques forbade that, and
each one leaked: another household's create, rename or document edit naming a
value only one household held was refused with a ``409`` or a ``500``, which
told it the value existed. This migration drops them:

* ``uq_senders_name``: ``UNIQUE (name)`` on ``senders`` (0001);
* ``uq_recipients_name``: ``UNIQUE (name)`` on ``recipients`` (0016);
* ``uq_tags_slug``: ``UNIQUE (slug)`` on ``tags`` (0001);
* ``uq_kinds_slug``: ``UNIQUE (slug)`` on ``kinds`` (0001);
* ``uq_projects_slug``: ``UNIQUE (slug)`` on ``projects`` (0011);
* ``uq_matters_slug``: ``UNIQUE (slug)`` on ``matters`` (0028);
* ``facets_key``: ``UNIQUE (key)`` on ``facets`` (0032).

Migration 0047 added the per-household unique beside each, and they stay:
``uq_<table>_household_id_<column>``. The upgrade checks that each is there
before dropping anything, and refuses otherwise: a name unique nowhere would
let the app file one sender twice in a household. The app's only handler of
a violation of these keys, ``POST /api/facets``, catches any
``IntegrityError``, so within one household a duplicate key is still a
``409`` with the same message. Nothing names the seven in an ``ON
CONFLICT``, so the previous image runs against the result: with one
household it behaves exactly as before, the per-household uniques now doing
the work.

No household is seeded here. Only household 1 can exist when this runs (no
code path creates another yet), and it has its kinds from 0001, 0010 and
0017. A household created later gets its starting set from
``library.households.seed.seed_household`` when it is created; copying that
set into a migration would be a second copy to drift from it.

``downgrade`` recreates the seven, as they were. **It fails once two
households hold the same sender or recipient name, tag, kind, project or
matter slug, or facet key**, which this migration exists to allow, and every
household created after this one has the default kinds: the downgrade then
raises a unique violation and changes nothing. Past that point the way back
is a restore from backup.
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: ``(instance-wide unique, table, column, its per-household replacement from 0047)``.
REPLACED: tuple[tuple[str, str, str, str], ...] = (
    ("uq_senders_name", "senders", "name", "uq_senders_household_id_name"),
    ("uq_recipients_name", "recipients", "name", "uq_recipients_household_id_name"),
    ("uq_tags_slug", "tags", "slug", "uq_tags_household_id_slug"),
    ("uq_kinds_slug", "kinds", "slug", "uq_kinds_household_id_slug"),
    ("uq_projects_slug", "projects", "slug", "uq_projects_household_id_slug"),
    ("uq_matters_slug", "matters", "slug", "uq_matters_household_id_slug"),
    ("facets_key", "facets", "key", "uq_facets_household_id_key"),
)


def _missing_replacements() -> list[str]:
    """The per-household uniques of ``REPLACED`` missing, or not ``(household_id, column)``."""
    missing = []
    for _, table, column, replacement in REPLACED:
        found = op.get_bind().execute(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = :name AND conrelid = CAST(:table AS regclass) AND contype = 'u'"
            ),
            {"name": replacement, "table": table},
        )
        definition = found.scalar_one_or_none()
        if definition != f"UNIQUE (household_id, {column})":
            missing.append(replacement)
    return missing


def upgrade() -> None:
    missing = _missing_replacements()
    if missing:
        raise RuntimeError(
            "0052 drops instance-wide uniques only beside their per-household "
            f"replacement, and these are missing: {', '.join(missing)}. "
            "Restore them (migration 0047) before upgrading."
        )
    for name, table, _, _ in REPLACED:
        op.drop_constraint(name, table, type_="unique")


def downgrade() -> None:
    for name, table, column, _ in reversed(REPLACED):
        op.create_unique_constraint(name, table, [column])
