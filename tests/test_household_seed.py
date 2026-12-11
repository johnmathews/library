"""``households.seed.seed_household``: what a new household starts with.

A new household gets the default kinds and the facet vocabulary, and its
founding member, when it is given one, their recipient; seeding again adds
nothing; household 1, which has its kinds from the migrations, is
given only what it lacks and nothing of it changes.

On the owner's connection, which row-level security does not bind, and with
the context set to household 1 (the suite's default): so every row seeded into
another household got there because the seed named that household itself.
"""

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from library.extraction.schema import KIND_SLUGS
from library.facets.seed import SEED_VOCABULARY
from library.households.seed import DEFAULT_KINDS, SeedResult, seed_household
from library.models import (
    TENANT_TABLES,
    Base,
    Facet,
    FacetValue,
    FacetValueAlias,
    HouseholdMembership,
    HouseholdRole,
    Kind,
    Recipient,
    User,
)
from tests.conftest import fetch_all

pytestmark = pytest.mark.integration

#: Every value and alias the shipped vocabulary has.
SEED_VALUES: int = sum(len(facet.values) for facet in SEED_VOCABULARY)
SEED_ALIASES: int = sum(len(value.aliases) for facet in SEED_VOCABULARY for value in facet.values)


@pytest.fixture
def bare_household(api_database_url: str, _api_truncate_connection: Any) -> Iterator[int]:
    """A household with nothing in it, not even what a new household is seeded with.

    Removes its own rows and itself afterwards, and nothing else.
    """
    with _api_truncate_connection.cursor() as cursor:
        cursor.execute("INSERT INTO households (name) VALUES ('Bare') RETURNING id")
        row = cursor.fetchone()
    assert row is not None
    household_id = int(row[0])
    yield household_id
    tenant = [
        table.name for table in reversed(Base.metadata.sorted_tables) if table.name in TENANT_TABLES
    ]
    with _api_truncate_connection.cursor() as cursor:
        for table in tenant:
            cursor.execute(f"DELETE FROM {table} WHERE household_id = %s", (household_id,))
        cursor.execute("DELETE FROM households WHERE id = %s", (household_id,))


async def _kinds(session: AsyncSession, household_id: int) -> set[tuple[str, str]]:
    rows = await session.execute(
        select(Kind.slug, Kind.name).where(Kind.household_id == household_id)
    )
    return set(rows.tuples().all())


async def _count(session: AsyncSession, model: Any, household_id: int) -> int:
    return int(
        await session.scalar(
            select(func.count()).select_from(model).where(model.household_id == household_id)
        )
        or 0
    )


def test_the_default_kinds_are_the_kinds_extraction_assigns() -> None:
    assert [slug for slug, _ in DEFAULT_KINDS] == list(dict.fromkeys(s for s, _ in DEFAULT_KINDS))
    assert {slug for slug, _ in DEFAULT_KINDS} == set(KIND_SLUGS)


def test_tax_is_a_default_kind() -> None:
    assert ("tax", "Tax") in DEFAULT_KINDS


def test_the_default_kinds_are_what_the_migrations_seed_household_1_with(
    migrated_database_url: str,
) -> None:
    """Same slugs and names: a second household's ``Invoice`` is household 1's."""
    slugs = ", ".join(f"'{slug}'" for slug, _ in DEFAULT_KINDS)
    rows = fetch_all(
        migrated_database_url,
        f"SELECT slug, name FROM kinds WHERE household_id = 1 AND slug IN ({slugs})",
    )
    assert {(str(slug), str(name)) for slug, name in rows} == set(DEFAULT_KINDS)


async def test_a_new_household_gets_the_default_kinds_and_the_vocabulary(
    session: AsyncSession, bare_household: int
) -> None:
    household_1_kinds = await _kinds(session, 1)
    household_1_facets = await _count(session, Facet, 1)

    result = await seed_household(session, bare_household)
    await session.commit()

    assert result == SeedResult(kinds=len(DEFAULT_KINDS), facet_values=SEED_VALUES)
    assert await _kinds(session, bare_household) == set(DEFAULT_KINDS)
    facet_keys = set(
        (await session.scalars(select(Facet.key).where(Facet.household_id == bare_household))).all()
    )
    assert facet_keys == {facet.key for facet in SEED_VOCABULARY}
    assert await _count(session, FacetValue, bare_household) == SEED_VALUES
    assert await _count(session, FacetValueAlias, bare_household) == SEED_ALIASES
    # The context is household 1, and nothing landed there.
    assert await _kinds(session, 1) == household_1_kinds
    assert await _count(session, Facet, 1) == household_1_facets


async def test_seeding_twice_adds_nothing(session: AsyncSession, bare_household: int) -> None:
    await seed_household(session, bare_household)
    await session.commit()
    counts = [
        await _count(session, model, bare_household)
        for model in (Kind, Facet, FacetValue, FacetValueAlias)
    ]

    again = await seed_household(session, bare_household)
    await session.commit()

    assert again == SeedResult(kinds=0, facet_values=0)
    assert [
        await _count(session, model, bare_household)
        for model in (Kind, Facet, FacetValue, FacetValueAlias)
    ] == counts


async def test_seeding_keeps_what_the_household_changed(
    session: AsyncSession, bare_household: int
) -> None:
    """Additive: a renamed kind and a relabelled value keep their new names, and a
    kind or value the household deleted comes back, and nothing else."""
    await seed_household(session, bare_household)
    await session.execute(
        update(Kind)
        .where(Kind.household_id == bare_household, Kind.slug == "invoice")
        .values(name="Bills")
    )
    await session.execute(
        update(FacetValue)
        .where(FacetValue.household_id == bare_household, FacetValue.key == "business")
        .values(label="Work")
    )
    quote = await session.scalar(
        select(Kind).where(Kind.household_id == bare_household, Kind.slug == "quote")
    )
    assert quote is not None
    await session.delete(quote)
    await session.commit()

    result = await seed_household(session, bare_household)
    await session.commit()

    assert result == SeedResult(kinds=1, facet_values=0)
    kinds = dict(await _kinds(session, bare_household))
    assert kinds["invoice"] == "Bills"
    assert kinds["quote"] == "Quote"
    label = await session.scalar(
        select(FacetValue.label).where(
            FacetValue.household_id == bare_household, FacetValue.key == "business"
        )
    )
    assert label == "Work"


async def test_household_1_is_given_only_what_it_lacks(session: AsyncSession) -> None:
    """Household 1 has every default kind from its migrations: seeding it creates
    no kind and changes none, a renamed one included. Rolled back, so household
    1 is left as it was."""
    before = {
        row.slug: (row.id, row.name)
        for row in (await session.scalars(select(Kind).where(Kind.household_id == 1))).all()
    }
    assert {slug for slug, _ in DEFAULT_KINDS} <= before.keys()
    try:
        await session.execute(
            update(Kind).where(Kind.household_id == 1, Kind.slug == "letter").values(name="Post")
        )
        result = await seed_household(session, 1)

        assert result.kinds == 0
        after = {
            row.slug: (row.id, row.name)
            for row in (await session.execute(select(Kind).where(Kind.household_id == 1))).scalars()
        }
        assert after == {**before, "letter": (before["letter"][0], "Post")}
    finally:
        await session.rollback()


def test_two_seeds_of_one_household_at_once_make_one_set(
    api_database_url: str, bare_household: int
) -> None:
    """The per-household lock: two seeds racing each find a kind missing only
    once, so neither fails on the unique and the household has one of each."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    async def race() -> list[SeedResult]:
        engine = create_async_engine(api_database_url, poolclass=NullPool)
        try:

            async def one() -> SeedResult:
                async with AsyncSession(engine) as session, session.begin():
                    return await seed_household(session, bare_household)

            return list(await asyncio.gather(one(), one()))
        finally:
            await engine.dispose()

    results = asyncio.run(race())

    assert sorted(result.kinds for result in results) == [0, len(DEFAULT_KINDS)]
    rows = fetch_all(
        api_database_url,
        f"SELECT count(*), count(DISTINCT slug) FROM kinds WHERE household_id = {bare_household}",
    )
    assert rows == [(len(DEFAULT_KINDS), len(DEFAULT_KINDS))]


# --- The founder's recipient ---------------------------------------------------


async def _founder(session: AsyncSession, *households: int, display_name: str) -> int:
    """A user who is a member of ``households``."""
    user = User(username=f"founder-{uuid.uuid4().hex[:12]}", password_hash="x")
    user.display_name = display_name
    session.add(user)
    await session.flush()
    session.add_all(
        HouseholdMembership(household_id=h, user_id=user.id, role=HouseholdRole.OWNER)
        for h in households
    )
    await session.commit()
    return user.id


async def _recipients_of(session: AsyncSession, user_id: int) -> list[tuple[int, int, str]]:
    rows = await session.execute(
        select(Recipient.household_id, Recipient.id, Recipient.name)
        .where(Recipient.user_id == user_id)
        .order_by(Recipient.household_id)
    )
    return [(int(h), int(r), str(n)) for h, r, n in rows.tuples().all()]


async def test_the_founder_gets_a_recipient_in_the_new_household_once(
    session: AsyncSession, bare_household: int
) -> None:
    """The founder already has a recipient in household 1, made first, so its
    id is lower. Seeding the new household gives them one there too, named
    after them; seeding again finds it and makes no second one."""
    name = f"Founder {uuid.uuid4().hex[:8]}"
    founder = await _founder(session, 1, bare_household, display_name=name)
    in_1 = Recipient(household_id=1, name=name, user_id=founder)
    session.add(in_1)
    await session.commit()

    result = await seed_household(session, bare_household, founder_user_id=founder)
    await session.commit()
    again = await seed_household(session, bare_household, founder_user_id=founder)
    await session.commit()

    assert result.founder_recipient_id is not None
    assert result.founder_recipient_id != in_1.id
    assert again == SeedResult(
        kinds=0, facet_values=0, founder_recipient_id=result.founder_recipient_id
    )
    assert await _recipients_of(session, founder) == [
        (1, in_1.id, name),
        (bare_household, result.founder_recipient_id, name),
    ]


async def test_a_founder_who_is_not_a_member_gets_no_recipient(
    session: AsyncSession, bare_household: int
) -> None:
    """A user of household 1 only, named as the new household's founder: the
    household is seeded, and no recipient is made for them in it."""
    outsider = await _founder(session, 1, display_name=f"Outsider {uuid.uuid4().hex[:8]}")

    result = await seed_household(session, bare_household, founder_user_id=outsider)
    await session.commit()

    assert result == SeedResult(
        kinds=len(DEFAULT_KINDS), facet_values=SEED_VALUES, founder_recipient_id=None
    )
    assert await _recipients_of(session, outsider) == []
    assert await _count(session, Recipient, bare_household) == 0


@pytest.mark.no_test_household
async def test_the_founder_recipient_names_its_household_with_none_set(
    session: AsyncSession, bare_household: int
) -> None:
    """With no household set, a row that did not name its household would be
    refused: the recipient lands in the household seeded."""
    founder = await _founder(session, bare_household, display_name="")

    result = await seed_household(session, bare_household, founder_user_id=founder)
    await session.commit()

    rows = await _recipients_of(session, founder)
    assert [(h, r) for h, r, _ in rows] == [(bare_household, result.founder_recipient_id)]
    # No display name: named by the username, as every user's recipient is.
    assert rows[0][2].startswith("founder-")
