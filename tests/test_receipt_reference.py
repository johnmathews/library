"""Receipts that quote their invoice's number take it as their reference (#296).

An invoice and its receipt whose `reference` values differ are never one
payment (the `payment_edges` VETO), so a receipt extracted with its own receipt
number doubles every total. Each case seeds a fresh, invented sender; the
receipt's text quotes an invoice number the way a real receipt prints it.
"""

import asyncio
import hashlib
import uuid
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

from library.cli import app
from library.config import get_settings
from library.models import (
    AmountKind,
    Document,
    DocumentSource,
    DocumentStatus,
    IngestionEvent,
    Sender,
)
from library.money.payments import payment_group
from library.money.receipt_reference import REPAIR_EVENT, apply_repairs, find_repairs

pytestmark = pytest.mark.integration


async def _run[T](database_url: str, work: Callable[[AsyncSession], Awaitable[T]]) -> T:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            result = await work(session)
            await session.commit()
            return result
    finally:
        await engine.dispose()


# (date, amount, kind, reference, page text)
Row = tuple[str, str, AmountKind, str | None, str | None]


def _seed(database_url: str, rows: list[Row], *, sender: int | None = None) -> list[int]:
    """Seed documents for one sender (a fresh one unless `sender` names one)."""

    async def _work(session: AsyncSession) -> list[int]:
        sender_id = sender
        if sender_id is None:
            row = Sender(name=f"Vendor-{uuid.uuid4().hex[:8]}")
            session.add(row)
            await session.flush()
            sender_id = row.id
        ids: list[int] = []
        for when, amount, kind, reference, body in rows:
            marker = f"receipt-ref:{uuid.uuid4()}"
            doc = Document(
                sha256=hashlib.sha256(marker.encode()).hexdigest(),
                mime_type="application/pdf",
                source=DocumentSource.EMAIL,
                status=DocumentStatus.INDEXED,
                title=marker,
                sender_id=sender_id,
                document_date=date.fromisoformat(when),
                amount_total=Decimal(amount),
                currency="EUR",
                amount_kind=kind,
                reference=reference,
                pages_markdown=body,
            )
            session.add(doc)
            await session.flush()
            ids.append(doc.id)
        return ids

    return asyncio.run(_run(database_url, _work))


def _repairs_for(database_url: str, ids: list[int]) -> dict[int, str]:
    """The repairs found among `ids`: receipt id -> the reference it would take."""
    repairs = asyncio.run(_run(database_url, find_repairs))
    return {r.receipt_id: r.new_reference for r in repairs if r.receipt_id in ids}


def _apply(database_url: str) -> int:
    async def _work(session: AsyncSession) -> int:
        return await apply_repairs(session, await find_repairs(session))

    return asyncio.run(_run(database_url, _work))


def _group(database_url: str, document_id: int) -> list[int]:
    return asyncio.run(_run(database_url, lambda s: payment_group(s, document_id)))


def _receipt_text(invoice_number: str, receipt_number: str) -> str:
    return (
        f"# Receipt\n\n| Invoice number | {invoice_number} |\n"
        f"| Receipt number | {receipt_number} |\n\nAmount paid EUR 40.00"
    )


def test_a_receipt_quoting_its_invoice_takes_its_number_and_counts_once(
    api_database_url: str,
) -> None:
    invoice, receipt = _seed(
        api_database_url,
        [
            (
                "2026-10-14",
                "40.00",
                AmountKind.PAYMENT_DUE,
                "INV-7731-0015",
                "# Invoice INV-7731-0015",
            ),
            (
                "2026-10-14",
                "40.00",
                AmountKind.PAYMENT_MADE,
                "4410-2231-9001",
                _receipt_text("INV-7731-0015", "4410-2231-9001"),
            ),
        ],
    )
    # The defect: two payments, though one was made.
    assert _group(api_database_url, invoice) == [invoice]

    assert _repairs_for(api_database_url, [invoice, receipt]) == {receipt: "INV-7731-0015"}
    _apply(api_database_url)

    # The outcome: one payment, through R2 (the same reference).
    assert _group(api_database_url, invoice) == sorted([invoice, receipt])

    async def _events(session: AsyncSession) -> list[dict[str, object]]:
        rows = await session.scalars(
            select(IngestionEvent).where(
                IngestionEvent.document_id == receipt, IngestionEvent.event == REPAIR_EVENT
            )
        )
        return [row.detail for row in rows]

    events = asyncio.run(_run(api_database_url, _events))
    assert events == [{"from": "4410-2231-9001", "to": "INV-7731-0015", "invoice_id": invoice}]


def test_a_second_run_finds_nothing(api_database_url: str) -> None:
    invoice, receipt = _seed(
        api_database_url,
        [
            ("2026-10-14", "41.00", AmountKind.PAYMENT_DUE, "INV-8000-0001", None),
            (
                "2026-10-14",
                "41.00",
                AmountKind.PAYMENT_MADE,
                "R-5555-0001",
                _receipt_text("INV-8000-0001", "R-5555-0001"),
            ),
        ],
    )
    _apply(api_database_url)
    assert _repairs_for(api_database_url, [invoice, receipt]) == {}


def test_a_subscription_receipt_takes_its_own_cycles_invoice_not_the_previous_one(
    api_database_url: str,
) -> None:
    """Same sender and amount every month: only the number the receipt prints counts."""
    jan_invoice, feb_invoice, feb_receipt = _seed(
        api_database_url,
        [
            ("2026-01-14", "18.00", AmountKind.PAYMENT_DUE, "SUB-0001", None),
            ("2026-02-14", "18.00", AmountKind.PAYMENT_DUE, "SUB-0002", None),
            (
                "2026-02-14",
                "18.00",
                AmountKind.PAYMENT_MADE,
                "9911-0002",
                _receipt_text("SUB-0002", "9911-0002"),
            ),
        ],
    )
    assert _repairs_for(api_database_url, [jan_invoice, feb_invoice, feb_receipt]) == {
        feb_receipt: "SUB-0002"
    }


def test_no_repair_without_the_same_amount_sender_or_a_live_invoice(api_database_url: str) -> None:
    # A different amount: a part payment, or another purchase.
    other_amount = _seed(
        api_database_url,
        [
            ("2026-10-01", "50.00", AmountKind.PAYMENT_DUE, "INV-A-1001", None),
            (
                "2026-10-01",
                "25.00",
                AmountKind.PAYMENT_MADE,
                "RC-A-1001",
                _receipt_text("INV-A-1001", "RC-A-1001"),
            ),
        ],
    )
    # A different sender quoting the same number.
    (invoice_elsewhere,) = _seed(
        api_database_url, [("2026-10-02", "30.00", AmountKind.PAYMENT_DUE, "INV-B-2002", None)]
    )
    (receipt_elsewhere,) = _seed(
        api_database_url,
        [
            (
                "2026-10-02",
                "30.00",
                AmountKind.PAYMENT_MADE,
                "RC-B-2002",
                _receipt_text("INV-B-2002", "RC-B-2002"),
            )
        ],
    )
    # A deleted invoice.
    deleted_invoice, receipt_of_deleted = _seed(
        api_database_url,
        [
            ("2026-10-03", "31.00", AmountKind.PAYMENT_DUE, "INV-C-3003", None),
            (
                "2026-10-03",
                "31.00",
                AmountKind.PAYMENT_MADE,
                "RC-C-3003",
                _receipt_text("INV-C-3003", "RC-C-3003"),
            ),
        ],
    )

    async def _delete(session: AsyncSession) -> None:
        doc = await session.get(Document, deleted_invoice)
        assert doc is not None
        doc.deleted_at = datetime.now(UTC)

    asyncio.run(_run(api_database_url, _delete))

    ids = [*other_amount, invoice_elsewhere, receipt_elsewhere, deleted_invoice, receipt_of_deleted]
    assert _repairs_for(api_database_url, ids) == {}


def test_a_receipt_quoting_two_candidate_invoices_is_left_alone(api_database_url: str) -> None:
    """Nothing says which of the two it paid."""
    first, second, receipt = _seed(
        api_database_url,
        [
            ("2026-10-05", "60.00", AmountKind.PAYMENT_DUE, "INV-D-4001", None),
            ("2026-10-05", "60.00", AmountKind.PAYMENT_DUE, "INV-D-4002", None),
            (
                "2026-10-05",
                "60.00",
                AmountKind.PAYMENT_MADE,
                "RC-D-4000",
                "Pays INV-D-4001 and INV-D-4002",
            ),
        ],
    )
    assert _repairs_for(api_database_url, [first, second, receipt]) == {}


def test_a_receipt_with_no_reference_or_a_short_one_is_not_matched(api_database_url: str) -> None:
    """No reference: the VETO never fires, R1 already merges. A short one could match by chance."""
    no_ref = _seed(
        api_database_url,
        [
            ("2026-10-06", "70.00", AmountKind.PAYMENT_DUE, "INV-E-5001", None),
            (
                "2026-10-06",
                "70.00",
                AmountKind.PAYMENT_MADE,
                None,
                _receipt_text("INV-E-5001", "-"),
            ),
        ],
    )
    short = _seed(
        api_database_url,
        [
            ("2026-10-07", "71.00", AmountKind.PAYMENT_DUE, "12", None),
            (
                "2026-10-07",
                "71.00",
                AmountKind.PAYMENT_MADE,
                "RC-F-6001",
                "Paid 12 October, receipt RC-F-6001",
            ),
        ],
    )
    assert _repairs_for(api_database_url, [*no_ref, *short]) == {}
    assert _group(api_database_url, no_ref[0]) == sorted(no_ref)


def test_a_reference_changed_after_the_scan_is_not_overwritten(api_database_url: str) -> None:
    invoice, receipt = _seed(
        api_database_url,
        [
            ("2026-10-08", "72.00", AmountKind.PAYMENT_DUE, "INV-G-7001", None),
            (
                "2026-10-08",
                "72.00",
                AmountKind.PAYMENT_MADE,
                "RC-G-7001",
                _receipt_text("INV-G-7001", "RC-G-7001"),
            ),
        ],
    )

    async def _work(session: AsyncSession) -> int:
        repairs = [r for r in await find_repairs(session) if r.receipt_id == receipt]
        doc = await session.get(Document, receipt)
        assert doc is not None
        doc.reference = "HAND-FIXED"
        await session.flush()
        return await apply_repairs(session, repairs)

    assert asyncio.run(_run(api_database_url, _work)) == 0

    async def _reference(session: AsyncSession) -> str | None:
        doc = await session.get(Document, receipt)
        return doc.reference if doc else None

    assert asyncio.run(_run(api_database_url, _reference)) == "HAND-FIXED"
    assert _group(api_database_url, invoice) == [invoice]


@pytest.fixture
def cli_database_url(api_database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Point the CLI's settings at the shared test database."""
    monkeypatch.setenv("LIBRARY_DATABASE_URL", api_database_url)
    get_settings.cache_clear()
    yield api_database_url
    get_settings.cache_clear()


def test_the_command_lists_by_default_and_writes_only_with_apply(cli_database_url: str) -> None:
    invoice, receipt = _seed(
        cli_database_url,
        [
            ("2026-10-09", "73.00", AmountKind.PAYMENT_DUE, "INV-H-8001", None),
            (
                "2026-10-09",
                "73.00",
                AmountKind.PAYMENT_MADE,
                "RC-H-8001",
                _receipt_text("INV-H-8001", "RC-H-8001"),
            ),
        ],
    )
    runner = CliRunner()

    dry = runner.invoke(app, ["repair-receipt-references"])
    assert dry.exit_code == 0, dry.output
    assert f"{receipt}\tRC-H-8001 -> INV-H-8001\t(invoice {invoice})" in dry.output
    assert "dry run, nothing written" in dry.output
    assert _group(cli_database_url, invoice) == [invoice]

    applied = runner.invoke(app, ["repair-receipt-references", "--apply"])
    assert applied.exit_code == 0, applied.output
    assert "repaired" in applied.output
    assert _group(cli_database_url, invoice) == sorted([invoice, receipt])
