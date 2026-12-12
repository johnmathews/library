"""Taxonomy and vocabulary per household: one name, slug or key in two households is two rows.

Household 1 and a second household (seeded as a new household is, so both
have every default kind) each hold a sender, recipient, tag, project, matter
and facet of the same name, slug or key. Every lookup, list, get-or-create
and rename must find the household's own row and never the other's.

There is no in-process cache of the taxonomy to key by household: every
lookup here is a query. These tests are what a cache keyed by slug alone
would fail, should one be added.

The tests run on the owner's connection, which row-level security does not
bind, and switch households through ``session.info["household_id"]`` while
the context stays household 1: what keeps the households apart here is the
app's own predicate, and every row written in the second household got there
because the code named it.

The lock tests read ``pg_locks``: the taxonomy and currency locks are the
two-key form ``(key, household)``, which Postgres lists with ``objsubid = 2``.
"""

import contextlib
import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library import matters, projects, taxonomy
from library.api.admin._base import (
    _ADMIN_MUTATION_LOCK_KEY,
    _CURRENCY_MUTATION_LOCK_KEY,
    _acquire_admin_lock,
)
from library.api.admin.fx import CurrencyNormalizeIn, normalize_currency_route
from library.extraction.apply import get_or_create_tag, upsert_recipient, upsert_sender
from library.facets import vocabulary
from library.models import Facet, Matter, Project, Recipient, Sender, Tag

pytestmark = pytest.mark.integration


def _in(session: AsyncSession, household_id: int) -> AsyncSession:
    """``session``, now working in ``household_id`` (its app filters only)."""
    session.info["household_id"] = household_id
    return session


@pytest.fixture
def name() -> str:
    """A name no other test uses."""
    return f"Twin {uuid.uuid4().hex[:10]}"


async def _twin(session: AsyncSession, second: int, name: str) -> dict[str, tuple[int, int]]:
    """The same sender and recipient name, and tag, project and matter slug, and
    facet key, in household 1 and ``second``. ``{kind: (id in 1, id in second)}``."""
    slug = name.lower().replace(" ", "-")
    rows: dict[str, tuple[int, int]] = {}
    for label, make in (
        ("sender", lambda h: Sender(household_id=h, name=name)),
        ("recipient", lambda h: Recipient(household_id=h, name=name)),
        ("tag", lambda h: Tag(household_id=h, slug=slug, name=name)),
        ("project", lambda h: Project(household_id=h, slug=slug, name=name)),
        ("matter", lambda h: Matter(household_id=h, slug=slug, name=name)),
        ("facet", lambda h: Facet(household_id=h, key=slug, label=name, ordinal=0)),
    ):
        first, other = make(1), make(second)
        session.add_all([first, other])
        await session.flush()
        rows[label] = (first.id, other.id)
    await session.commit()
    return rows


async def test_the_same_slug_in_two_households_is_two_rows(
    session: AsyncSession, second_household: int, name: str
) -> None:
    """Each household's list holds its own row of the shared name, and only that."""
    rows = await _twin(session, second_household, name)
    slug = name.lower().replace(" ", "-")

    for household, index in ((1, 0), (second_household, 1)):
        _in(session, household)
        senders = {s.id for s in await taxonomy.list_senders(session) if s.name == name}
        recipients = {r.id for r in await taxonomy.list_recipients(session) if r.name == name}
        assert senders == {rows["sender"][index]}, household
        assert recipients == {rows["recipient"][index]}, household
        assert [t.slug for t in await taxonomy.list_tags(session)].count(slug) == 1
        assert {p.id for p in await projects.list_projects(session) if p.slug == slug} == {
            rows["project"][index]
        }
        assert {m.id for m in await matters.list_matters(session) if m.slug == slug} == {
            rows["matter"][index]
        }
        assert [f.id for f in await vocabulary.load_vocabulary(session) if f.key == slug] == [
            rows["facet"][index]
        ]
        kinds = [k.slug for k in await taxonomy.list_kinds(session)]
        assert kinds.count("invoice") == 1, household


async def test_a_kind_renamed_in_one_household_keeps_its_name_in_the_other(
    session: AsyncSession, second_household: int
) -> None:
    """Same slug, separate rows: the rename and the lookup by slug find the household's own."""
    result = await taxonomy.update_kind(_in(session, second_household), "invoice", name="Bill")

    assert result.status == "updated"
    assert result.kind is not None and result.kind.household_id == second_household
    names = {k.slug: k.name for k in await taxonomy.list_kinds(_in(session, second_household))}
    assert names["invoice"] == "Bill"
    household_1 = {k.slug: k.name for k in await taxonomy.list_kinds(_in(session, 1))}
    assert household_1["invoice"] == "Invoice"


async def test_get_or_create_finds_or_makes_the_households_own_row(
    session: AsyncSession, second_household: int, name: str
) -> None:
    """A name only household 1 has: in the second household, each get-or-create
    makes the second household's own row rather than returning household 1's."""
    slug = name.lower().replace(" ", "-")
    session.add_all(
        [
            Sender(household_id=1, name=name),
            Recipient(household_id=1, name=name),
            Tag(household_id=1, slug=slug, name=name),
            Project(household_id=1, slug=slug, name=name),
            Matter(household_id=1, slug=slug, name=name),
        ]
    )
    await session.commit()
    _in(session, second_household)

    made = [
        await upsert_sender(session, name),
        await upsert_recipient(session, name),
        await get_or_create_tag(session, slug),
        await projects.get_or_create_project(session, slug),
        await matters.get_or_create_matter(session, slug),
    ]
    await session.commit()

    assert [row.household_id for row in made] == [second_household] * len(made)
    # And again: now each finds the row it made, not household 1's.
    again = [
        await upsert_sender(session, name),
        await upsert_recipient(session, name),
        await get_or_create_tag(session, slug),
        await projects.get_or_create_project(session, slug),
        await matters.get_or_create_matter(session, slug),
    ]
    assert [row.id for row in again] == [row.id for row in made]


async def test_creating_a_name_another_household_has_creates_it(
    session: AsyncSession, second_household: int, name: str
) -> None:
    """The admin creates: a name only household 1 has is new to the second."""
    session.add_all([Sender(household_id=1, name=name), Recipient(household_id=1, name=name)])
    await session.commit()
    _in(session, second_household)

    sender = await taxonomy.create_sender(session, name)
    recipient = await taxonomy.create_recipient(session, name)
    kind = await taxonomy.create_kind(session, "Invoice")

    assert sender.status == "created" and sender.entity is not None
    assert sender.entity.household_id == second_household
    assert recipient.status == "created" and recipient.entity is not None
    assert recipient.entity.household_id == second_household
    # Its own seeded kind, not household 1's.
    assert kind.status == "exists" and kind.kind is not None
    assert kind.kind.household_id == second_household


async def test_renaming_onto_a_name_only_another_household_has_is_no_collision(
    session: AsyncSession, second_household: int, name: str
) -> None:
    theirs = Sender(household_id=1, name=name)
    own = Sender(household_id=second_household, name=f"{name} own")
    session.add_all([theirs, own])
    await session.commit()

    result = await taxonomy.rename_sender(_in(session, second_household), own.id, name, False)

    assert result.status == "renamed"
    assert result.sender is not None and result.sender.id == own.id
    rows = await session.execute(
        select(Sender.id, Sender.household_id).where(Sender.name == name).order_by(Sender.id)
    )
    assert sorted(rows.tuples().all()) == sorted([(theirs.id, 1), (own.id, second_household)])


async def test_another_households_row_by_id_is_not_found(
    session: AsyncSession, second_household: int, name: str
) -> None:
    rows = await _twin(session, second_household, name)
    first_sender, _ = rows["sender"]
    first_recipient, _ = rows["recipient"]
    _in(session, second_household)

    assert (await taxonomy.rename_sender(session, first_sender, "x", False)).status == "not_found"
    assert (
        await taxonomy.rename_recipient(session, first_recipient, "x", False)
    ).status == "not_found"
    assert (await taxonomy.reassign_and_delete_sender(session, first_sender)).status == "not_found"
    assert (
        await taxonomy.reassign_and_delete_recipient(session, first_recipient)
    ).status == "not_found"
    assert await session.get(Sender, first_sender) is not None


async def test_a_facet_key_is_unique_in_its_household_only(
    session: AsyncSession, second_household: int, name: str
) -> None:
    """The second household's ``category`` is seeded, so household 1 may have one
    too; a second ``category`` in the second household is refused by the
    per-household unique."""
    key = name.lower().replace(" ", "-")
    await vocabulary.create_facet(_in(session, 1), key, "One")
    await vocabulary.create_facet(_in(session, second_household), key, "Two")
    await session.commit()

    with pytest.raises(IntegrityError, match="uq_facets_household_id_key"):
        await vocabulary.create_facet(_in(session, second_household), key, "Again")
    await session.rollback()


# --- Locks -------------------------------------------------------------------

_HELD = text(
    "SELECT CAST(classid AS bigint), CAST(objid AS bigint), objsubid FROM pg_locks "
    "WHERE locktype = 'advisory' AND pid = CAST(:pid AS integer) AND granted"
)


@pytest.fixture
async def two_sessions(api_database_url: str) -> AsyncIterator[tuple[AsyncSession, AsyncSession]]:
    engine = create_async_engine(api_database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as holder, AsyncSession(engine) as other:
            yield holder, other
            await holder.rollback()
            await other.rollback()
    finally:
        await engine.dispose()


async def _held(holder: AsyncSession, other: AsyncSession) -> list[tuple[int, int, int]]:
    pid = await holder.scalar(text("SELECT pg_backend_pid()"))
    rows = await other.execute(_HELD, {"pid": pid})
    await other.rollback()
    return [(int(a), int(b), int(c)) for a, b, c in rows.tuples().all()]


async def _try(session: AsyncSession, sql: str, **params: int) -> bool:
    got = bool(await session.scalar(text(sql), params))
    await session.rollback()
    return got


@pytest.mark.parametrize(
    ("key", "take"),
    [
        (_ADMIN_MUTATION_LOCK_KEY, _acquire_admin_lock),
        (
            _CURRENCY_MUTATION_LOCK_KEY,
            # The route takes the lock first; the same code makes it stop there.
            lambda session: normalize_currency_route(
                CurrencyNormalizeIn(from_code="EUR", to_code="EUR"), session
            ),
        ),
    ],
    ids=["taxonomy", "currency"],
)
async def test_the_lock_is_the_households_own(
    two_sessions: tuple[AsyncSession, AsyncSession],
    second_household: int,
    key: int,
    take: Callable[[AsyncSession], object],
) -> None:
    """``(key, household)``: it holds up the same household, not another, and not
    the one-key lock the user-role mutations take."""
    holder, other = two_sessions
    _in(holder, second_household)
    with contextlib.suppress(HTTPException):
        await take(holder)  # type: ignore[misc]

    assert await _held(holder, other) == [(key, second_household, 2)]
    lock_two = "SELECT pg_try_advisory_xact_lock(CAST(:k AS integer), CAST(:h AS integer))"
    assert not await _try(other, lock_two, k=key, h=second_household)
    assert await _try(other, lock_two, k=key, h=1)
    assert await _try(other, "SELECT pg_try_advisory_xact_lock(CAST(:k AS bigint))", k=key)
