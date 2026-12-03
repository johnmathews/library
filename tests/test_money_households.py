"""Money is per household: the money views pair, rank and sum one household's documents.

The views filter every table they read on ``household_id = app_household_id()``
and match ``household_id`` on every join (migration 0051, docs/money-facts.md
§4.4). Row-level security limits them for the app role too, so these tests
read them on the roles it does not bind, the system role (``BYPASSRLS``) and
the owner, as well as on the app role: what holds there is the views' own
doing.

The fixture is adversarial on purpose:

- **Twins.** Household 1 and a second household each hold a payment due and
  a payment made with the same amount, date and reference, so the only thing
  between them is the household.
- **A February date**, the 29th of a leap year.
- **A soft-deleted twin** of each payment made, identical but in the trash.
- **The composite household keys dropped**, so a document of one household
  can point at the other's sender, and the rules would pair the four.
- **A reversible operation**: merge, split and merge again, in one household,
  on a session whose own household differs from the test's.

Amounts, names and references are synthetic.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.models import PaymentOverride
from library.money.payments import OverrideKind, add_override, payment_group
from library.search import DocumentFilters
from library.structured_query import sum_amount

pytestmark = pytest.mark.integration

#: One amount, date and reference for both households' twins.
AMOUNT: Decimal = Decimal("48.00")
FEBRUARY: date = date(2024, 2, 29)

_SET_HOUSEHOLD = "SELECT set_config('app.household_id', CAST(:h AS text), true)"


@dataclass(frozen=True)
class Twins:
    """One household's twin payment: its sender, its two live documents and a trashed one."""

    household_id: int
    sender_id: int
    due: int
    made: int
    deleted: int

    @property
    def live(self) -> set[int]:
        return {self.due, self.made}


async def _with_connection[T](url: str, work: Callable[[AsyncConnection], Awaitable[T]]) -> T:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await work(connection)
    finally:
        await engine.dispose()


async def _insert_twins(connection: AsyncConnection, household_id: int, reference: str) -> Twins:
    marker = uuid.uuid4().hex
    sender_id = (
        await connection.execute(
            text("INSERT INTO senders (household_id, name) VALUES (:h, :name) RETURNING id"),
            {"h": household_id, "name": f"Twin vendor {marker}"},
        )
    ).scalar_one()
    ids: dict[str, int] = {}
    for label, kind, deleted in (
        ("due", "payment_due", False),
        ("made", "payment_made", False),
        ("deleted", "payment_made", True),
    ):
        ids[label] = (
            await connection.execute(
                text(
                    "INSERT INTO documents (household_id, sha256, mime_type, source, status, "
                    "title, sender_id, document_date, amount_total, currency, amount_kind, "
                    "reference, deleted_at) "
                    "VALUES (:h, :sha, 'application/pdf', 'upload', 'indexed', :title, :sender, "
                    ":day, :amount, 'EUR', :kind, :reference, "
                    "CASE WHEN :deleted THEN now() END) RETURNING id"
                ),
                {
                    "h": household_id,
                    "sha": f"{marker}-{label}".ljust(64, "0"),
                    "title": f"Twin {label} {marker}",
                    "sender": sender_id,
                    "day": FEBRUARY,
                    "amount": AMOUNT,
                    "kind": kind,
                    "reference": reference,
                    "deleted": deleted,
                },
            )
        ).scalar_one()
    return Twins(household_id, int(sender_id), ids["due"], ids["made"], ids["deleted"])


@pytest.fixture
def twins(api_database_url: str, second_household: int) -> tuple[Twins, Twins]:
    """The same twin payment in household 1 and in the second household.

    The second household's are inserted first, so their ids are the lower: a
    payment pairing across households would make the second household's
    payment made the canonical one and drop household 1's from its totals.
    """
    reference = f"INV-{uuid.uuid4().hex[:8]}"

    async def work(connection: AsyncConnection) -> tuple[Twins, Twins]:
        async with connection.begin():
            second = await _insert_twins(connection, second_household, reference)
            first = await _insert_twins(connection, 1, reference)
        return first, second

    return asyncio.run(_with_connection(api_database_url, work))


@dataclass(frozen=True)
class MoneyView:
    """What one household sees of a set of documents through the three views."""

    payment_of: dict[int, int]
    canonical: set[int]
    canonical_sum: Decimal | None
    edges: list[tuple[int, int]]


async def _read(connection: AsyncConnection, household: int | None, ids: list[int]) -> MoneyView:
    """The views, read on ``connection`` inside its open transaction, in ``household``."""
    if household is not None:
        await connection.execute(text(_SET_HOUSEHOLD), {"h": str(household)})

    async def rows(sql: str) -> list[Any]:
        return list((await connection.execute(text(sql), {"ids": ids})).all())

    payment_of = {
        int(document): int(payment)
        for document, payment in await rows(
            "SELECT document_id, payment_id FROM payments WHERE document_id = ANY(:ids)"
        )
    }
    canonical = {
        int(row[0])
        for row in await rows(
            "SELECT document_id FROM spend_facts WHERE is_canonical AND document_id = ANY(:ids)"
        )
    }
    total = (
        await rows(
            "SELECT sum(amount) FROM spend_facts WHERE is_canonical AND document_id = ANY(:ids)"
        )
    )[0][0]
    edges = [
        (int(a), int(b))
        for a, b in await rows(
            "SELECT a, b FROM payment_edges WHERE a = ANY(:ids) OR b = ANY(:ids) ORDER BY a, b"
        )
    ]
    return MoneyView(payment_of, canonical, total, edges)


def _read_each(url: str, households: list[int | None], ids: list[int]) -> list[MoneyView]:
    async def work(connection: AsyncConnection) -> list[MoneyView]:
        views = []
        for household in households:
            async with connection.begin():
                views.append(await _read(connection, household, ids))
        return views

    return asyncio.run(_with_connection(url, work))


def _assert_own_payment(view: MoneyView, own: Twins) -> None:
    """``own``'s live twins, alone: one payment, its payment made canonical, the amount once."""
    assert set(view.payment_of) == own.live, view
    assert view.payment_of[own.due] == view.payment_of[own.made], view
    assert view.canonical == {own.made}, view
    assert view.canonical_sum == AMOUNT, view
    assert view.edges == [(own.due, own.made)], view


@pytest.fixture(params=["app", "system", "owner"])
def role_url(
    request: pytest.FixtureRequest,
    app_database_url: str,
    system_database_url: str,
    api_database_url: str,
) -> str:
    """The API database as each role: row-level security binds only the first."""
    return {"app": app_database_url, "system": system_database_url, "owner": api_database_url}[
        request.param
    ]


def test_twin_payments_stay_canonical_in_each_household(
    role_url: str, twins: tuple[Twins, Twins]
) -> None:
    """Each household sees its own twin pair as one payment with one canonical
    document, its February twins counted once, and its trashed twin not at all,
    whichever role reads."""
    first, second = twins
    ids = sorted(first.live | second.live | {first.deleted, second.deleted})
    in_first, in_second = _read_each(role_url, [first.household_id, second.household_id], ids)
    _assert_own_payment(in_first, first)
    _assert_own_payment(in_second, second)


def test_with_no_household_the_money_views_return_nothing(
    role_url: str, twins: tuple[Twins, Twins]
) -> None:
    """No household set: no rows from any view, on any role, the system role and
    the owner included, which row-level security does not bind."""
    first, second = twins
    ids = sorted(first.live | second.live)
    (view,) = _read_each(role_url, [None], ids)
    assert view == MoneyView({}, set(), None, [])


def test_twins_never_pair_across_households_even_without_the_composite_keys(
    api_database_url: str, twins: tuple[Twins, Twins]
) -> None:
    """With the composite sender key dropped, the second household's twins point
    at household 1's sender: same sender, amount, date and reference, so the
    rules alone would make the four documents one payment. The views' household
    equality keeps two. Read as the owner, inside a transaction rolled back."""
    first, second = twins
    ids = sorted(first.live | second.live)

    async def work(connection: AsyncConnection) -> list[MoneyView]:
        transaction = await connection.begin()
        try:
            await connection.execute(
                text(
                    "ALTER TABLE documents DROP CONSTRAINT "
                    "fk_documents_household_id_sender_id_senders"
                )
            )
            await connection.execute(
                text("UPDATE documents SET sender_id = :s WHERE id IN (:due, :made)"),
                {"s": first.sender_id, "due": second.due, "made": second.made},
            )
            return [
                await _read(connection, household, ids)
                for household in (first.household_id, second.household_id)
            ]
        finally:
            await transaction.rollback()

    in_first, in_second = asyncio.run(_with_connection(api_database_url, work))
    _assert_own_payment(in_first, first)
    _assert_own_payment(in_second, second)


def test_sum_amount_counts_only_the_household_on_a_role_that_bypasses_rls(
    system_database_url: str, twins: tuple[Twins, Twins]
) -> None:
    """``sum_amount`` in household 1, on the system role: household 1's payment,
    once, and coverage over household 1's documents alone. Its own documents
    are filtered by household as well as the view's rows."""
    first, _ = twins

    async def work() -> Any:
        engine = create_async_engine(system_database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, info={"household_id": first.household_id}) as session:
                return await sum_amount(session, filters=DocumentFilters())
        finally:
            await engine.dispose()

    result = asyncio.run(work())
    assert [(row.total, row.currency, row.document_ids) for row in result.rows] == [
        (str(AMOUNT), "EUR", [first.made])
    ]
    assert result.coverage.matched == 2, result.coverage
    assert result.coverage.included == 1, result.coverage
    assert result.coverage.excluded == {"duplicate_payment": 1}, result.coverage


def test_merge_split_merge_stays_in_its_household(
    system_database_url: str, api_database_url: str, twins: tuple[Twins, Twins]
) -> None:
    """Merge, split and merge again two of the second household's documents that
    no rule pairs, on the system role, in a session working in the second
    household while the test's own context is household 1. Each step lands in
    the second household's overrides and payments, and household 1 sees the
    same payment throughout."""
    first, second = twins
    household = second.household_id

    async def setup(connection: AsyncConnection) -> tuple[int, int]:
        async with connection.begin():
            pair = await _insert_twins(connection, household, f"OTHER-{uuid.uuid4().hex[:8]}")
            # A different amount, so no rule pairs the two: only an override can.
            await connection.execute(
                text("UPDATE documents SET amount_total = 9.99 WHERE id = :id"), {"id": pair.made}
            )
        return pair.due, pair.made

    x, y = asyncio.run(_with_connection(api_database_url, setup))

    async def step(kind: OverrideKind) -> list[int]:
        engine = create_async_engine(system_database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, info={"household_id": household}) as session:
                await add_override(session, kind, y, x)
                await session.commit()
                return await payment_group(session, x)
        finally:
            await engine.dispose()

    async def overrides() -> list[tuple[str, int]]:
        engine = create_async_engine(api_database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine) as session:
                rows = await session.execute(
                    select(PaymentOverride.kind, PaymentOverride.household_id)
                    .where(PaymentOverride.doc_a == x, PaymentOverride.doc_b == y)
                    .order_by(PaymentOverride.kind)
                )
                return [(str(kind), int(h)) for kind, h in rows.all()]
        finally:
            await engine.dispose()

    first_ids = sorted(first.live | {x, y})
    (before,) = _read_each(system_database_url, [first.household_id], first_ids)
    _assert_own_payment(before, first)

    expected: dict[OverrideKind, list[int]] = {"MERGE": [x, y], "SPLIT": [x]}
    steps: tuple[tuple[OverrideKind, list[tuple[str, int]]], ...] = (
        ("MERGE", [("MERGE", household)]),
        ("SPLIT", [("MERGE", household), ("SPLIT", household)]),
        ("MERGE", [("MERGE", household), ("SPLIT", household)]),
    )
    for kind, recorded in steps:
        assert asyncio.run(step(kind)) == expected[kind], kind
        assert asyncio.run(overrides()) == recorded, kind
        (after,) = _read_each(system_database_url, [first.household_id], first_ids)
        assert after == before, kind
