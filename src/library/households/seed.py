"""What a new household starts with: the default document kinds and the facet vocabulary.

Kinds and facets belong to a household (docs/architecture.md §1.3), so a
household created after the migrations ran has none of the rows they seeded
into household 1. :func:`seed_household` gives it the same starting set:

* :data:`DEFAULT_KINDS`, the fifteen kinds the migrations seed (0001, 0010
  and 0017), which are also every slug extraction may assign
  (``extraction.schema.KIND_SLUGS``);
* the shipped facet vocabulary (``facets.seed.SEED_VOCABULARY``).

It does not create the founder's recipient. Linking a user to a recipient is
identity matching, and ``extraction.apply.get_or_create_user_recipient`` does
it, once it looks only in the household it works in.

Seeding is additive and idempotent: it creates only what the household is
missing, by slug or key, and never renames or deletes. Household 1 already
has everything from its migrations, so seeding it changes nothing there.
Every row it reads or writes names ``household_id`` explicitly, so it seeds
the household it is given on any role and in any context, the system role
and a context set to another household included.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from library.facets.seed import seed_vocabulary
from library.models import Kind
from library.tenancy import lock_in_household

#: ``(slug, name)`` of each kind a household starts with, in the order the
#: migrations seeded them into household 1. ``tests/test_household_seed.py``
#: pins it to those migrations and to ``extraction.schema.KIND_SLUGS``.
DEFAULT_KINDS: tuple[tuple[str, str], ...] = (
    ("invoice", "Invoice"),
    ("receipt", "Receipt"),
    ("certificate", "Certificate"),
    ("utility-bill", "Utility bill"),
    ("parking-ticket", "Parking ticket"),
    ("warranty", "Warranty"),
    ("manual", "Manual"),
    ("letter", "Letter"),
    ("contract", "Contract"),
    ("ticket", "Ticket"),
    ("other", "Other"),
    ("reference", "Reference"),
    ("research", "Research paper"),
    ("note", "Note"),
    ("quote", "Quote"),
)

#: The advisory-lock key seeding takes, with the household, so two seeds of
#: one household cannot both find a kind missing and both insert it.
SEED_LOCK_KEY: int = 0x4C49_4253  # "LIBS"


@dataclass(frozen=True)
class SeedResult:
    """How many rows :func:`seed_household` created."""

    kinds: int
    facet_values: int


async def seed_kinds(session: AsyncSession, household_id: int) -> int:
    """Create the :data:`DEFAULT_KINDS` ``household_id`` lacks, by slug. Returns how many.

    A kind the household already has under a default slug keeps its own name.
    """
    present = set(
        (await session.scalars(select(Kind.slug).where(Kind.household_id == household_id))).all()
    )
    missing = [
        Kind(household_id=household_id, slug=slug, name=name)
        for slug, name in DEFAULT_KINDS
        if slug not in present
    ]
    session.add_all(missing)
    await session.flush()
    return len(missing)


async def seed_household(session: AsyncSession, household_id: int) -> SeedResult:
    """Give ``household_id`` the default kinds and facet vocabulary it lacks.

    Flushes and does not commit: the caller decides the transaction, so a
    household and its starting set can be created together. Serialised per
    household by a transaction-scoped advisory lock.
    """
    await lock_in_household(session, SEED_LOCK_KEY, household_id=household_id)
    kinds = await seed_kinds(session, household_id)
    facet_values = await seed_vocabulary(session, household_id=household_id)
    return SeedResult(kinds=kinds, facet_values=facet_values)
