"""Give a receipt the reference of the invoice it settles (#296).

`reference` is what pairs an invoice with its receipt (`docs/money-facts.md`
§3), and two documents whose references differ are never one payment: the
`payment_edges` VETO fires before the same-day rule (R1) and the
complementary-kind rule (R3). A receipt that prints both the invoice number it
pays and its own receipt number can be extracted with the receipt number, and
then it and its invoice are counted as two payments, silently doubling every
total that includes them.

The extraction prompt now asks for the settled invoice's number. This module
repairs receipts extracted before that, deterministically and with no model
call: a receipt (`payment_made`) whose text quotes the reference of exactly one
invoice (`payment_due`) from the same household and sender, for the same
amount and currency, takes that invoice's reference. R2 (same reference) then
merges the two. `library repair-receipt-references` lists the repairs and, with
`--apply`, makes them.

Only a receipt whose own reference is set and differs is considered: one with
no reference never meets the VETO, so R1 and R3 already apply to it. A receipt
that quotes two candidate invoices is left alone, since nothing here says which
one it paid.
"""

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from library.models import Document, IngestionEvent

#: A reference shorter than this could appear in a receipt's text by chance
#: (a "12" in a date or an amount), so it is never matched.
MIN_REFERENCE_CHARS = 4

#: The event recorded on each repaired receipt.
REPAIR_EVENT = "reference_repaired"


@dataclass(frozen=True)
class ReferenceRepair:
    receipt_id: int
    invoice_id: int
    household_id: int
    old_reference: str
    new_reference: str


# One row per receipt with exactly one matching invoice. `CAST`, not `::`:
# `text()` would leave a `:param::type` unbound. The receipt's searchable text
# is its page markdown and its OCR text, as the search index reads it.
_CANDIDATES = text(
    """
    WITH matches AS (
        SELECT r.id AS receipt_id, i.id AS invoice_id, r.household_id,
               r.reference AS old_reference, i.reference AS new_reference
        FROM documents r
        JOIN documents i
          ON i.household_id = r.household_id
         AND i.sender_id = r.sender_id
         AND i.currency = r.currency
         AND i.amount_total = r.amount_total
         AND i.id <> r.id
        WHERE r.deleted_at IS NULL AND i.deleted_at IS NULL
          AND r.amount_kind = 'payment_made' AND i.amount_kind = 'payment_due'
          AND r.reference IS NOT NULL AND i.reference IS NOT NULL
          AND r.reference <> i.reference
          AND length(i.reference) >= CAST(:min_chars AS integer)
          AND strpos(
                coalesce(r.pages_markdown, '') || ' ' || coalesce(r.ocr_text, ''),
                i.reference
              ) > 0
    )
    SELECT receipt_id, min(invoice_id) AS invoice_id, household_id,
           old_reference, min(new_reference) AS new_reference
    FROM matches
    GROUP BY receipt_id, household_id, old_reference
    HAVING count(DISTINCT new_reference) = 1
    ORDER BY receipt_id
    """
)


async def find_repairs(session: AsyncSession) -> list[ReferenceRepair]:
    """Every receipt that quotes exactly one same-payment invoice's reference."""
    rows = (await session.execute(_CANDIDATES, {"min_chars": MIN_REFERENCE_CHARS})).all()
    return [
        ReferenceRepair(
            receipt_id=row.receipt_id,
            invoice_id=row.invoice_id,
            household_id=row.household_id,
            old_reference=row.old_reference,
            new_reference=row.new_reference,
        )
        for row in rows
    ]


async def apply_repairs(session: AsyncSession, repairs: list[ReferenceRepair]) -> int:
    """Write each repair and record it on the receipt; the caller commits.

    A receipt whose reference changed since `find_repairs` read it is skipped,
    so a run cannot overwrite a correction made in between.
    """
    applied = 0
    for repair in repairs:
        document = await session.get(Document, repair.receipt_id)
        if document is None or document.deleted_at is not None:
            continue
        if document.reference != repair.old_reference:
            continue
        document.reference = repair.new_reference
        session.add(
            IngestionEvent(
                household_id=repair.household_id,
                document_id=repair.receipt_id,
                event=REPAIR_EVENT,
                detail={
                    "from": repair.old_reference,
                    "to": repair.new_reference,
                    "invoice_id": repair.invoice_id,
                },
            )
        )
        applied += 1
    return applied
