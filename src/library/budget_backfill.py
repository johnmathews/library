"""Finding documents whose LLM metadata was skipped by a budget.

Two budgets skip extraction and markdown and leave the document ``indexed``
(OCR-searchable, without LLM metadata until re-run):

* the instance's daily budgets (``extraction_daily_budget_usd`` /
  ``markdown_daily_budget_usd``): an ``extraction_skipped`` /
  ``markdown_skipped`` event with ``detail->>'reason' = 'budget'``. They reset
  every day, so a re-run on the next day fills the document in.
* the household's monthly AI cap (docs/llm-backends.md §9.3): the same events
  with ``reason = 'household_budget'``. It resets at midnight in Amsterdam on
  the 1st of the month (:func:`library.llm.metering.month_start`), or when the
  operator raises the cap, so such a document is re-run only once its
  household is under its cap again.

These queries surface such documents so they can be counted (admin
visibility) or re-enqueued (the daily ``backfill_budget_skipped`` task, when
``budget_backfill_enabled`` is set), each in its own household.

The cap skips matter classification too (``matter_classification_skipped``),
which has a job of its own and is re-queued the same way
(:func:`cap_skipped_matter_documents`). It also skips facet labelling and the
fill-only extraction repair, which are not re-queued: neither has a job of its
own, and re-running them means re-paying the extraction or markdown they
follow. ``library label-archive`` labels whatever has no labels.

A document counts as *currently* budget-skipped for a stage when the **most
recent** event for that stage is a budget skip — a later ``*_completed`` clears
it, so a document that has since been filled in is not reported.
"""

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from library.config import get_settings
from library.llm.metering import month_start

# Per stage, keep only each document's latest event, then keep documents whose
# latest is a budget skip. `id DESC` orders events chronologically (BigInteger
# PK, monotonic). A document qualifies if either stage is budget-skipped.
_LATEST = """
WITH latest AS (
    SELECT document_id, detail->>'reason' AS reason FROM (
        SELECT DISTINCT ON (document_id) document_id, event, detail
        FROM ingestion_events
        WHERE event IN ('extraction_completed', 'extraction_skipped', 'extraction_failed')
        ORDER BY document_id, id DESC
    ) e WHERE event = 'extraction_skipped'
    UNION ALL
    SELECT document_id, detail->>'reason' AS reason FROM (
        SELECT DISTINCT ON (document_id) document_id, event, detail
        FROM ingestion_events
        WHERE event IN ('markdown_completed', 'markdown_skipped', 'markdown_failed')
        ORDER BY document_id, id DESC
    ) m WHERE event = 'markdown_skipped'
)
"""

#: The household's spend this month (settled plus reserved) is under its cap.
#: The month starts at ``:month_start``, which only ``metering.month_start``
#: computes, so the cap's month has one definition. ``CAST``, not
#: ``::numeric``, as everywhere in this repo's SQL.
_UNDER_CAP = """
(SELECT coalesce(sum(CASE s.status WHEN 'settled' THEN s.cost_usd
                                   WHEN 'reserved' THEN s.reserved_usd ELSE 0 END), 0)
   FROM llm_spend s
  WHERE s.household_id = d.household_id
    AND s.created_at >= :month_start)
< coalesce((SELECT h.monthly_ai_cap_usd FROM households h WHERE h.id = d.household_id),
           CAST(:default_cap AS numeric))
"""

#: Every budget-skipped document, whether or not its household is still over its cap.
_ALL_SKIPPED = (
    _LATEST
    + """
SELECT d.id, d.household_id
FROM documents d
WHERE d.deleted_at IS NULL AND d.id IN (
    SELECT document_id FROM latest WHERE reason IN ('budget', 'household_budget')
)
"""
)

#: The ones worth re-running now: a daily-budget skip, or a household-cap skip
#: in a household that is under its cap again.
_RUNNABLE_SQL = text(
    _LATEST
    + f"""
SELECT d.id, d.household_id
FROM documents d
WHERE d.deleted_at IS NULL AND (
    d.id IN (SELECT document_id FROM latest WHERE reason = 'budget')
    OR (d.id IN (SELECT document_id FROM latest WHERE reason = 'household_budget')
        AND {_UNDER_CAP})
)
ORDER BY d.id
"""
)
_BUDGET_SKIPPED_COUNT_SQL = text(f"SELECT count(*) FROM ({_ALL_SKIPPED}) s")

#: Documents whose latest matter classification was a household-cap skip, in a
#: household that is under its cap again.
_MATTERS_SQL = text(
    f"""
SELECT d.id, d.household_id
FROM documents d
JOIN (
    SELECT DISTINCT ON (document_id) document_id, event, detail
    FROM ingestion_events
    WHERE event IN ('matter_classification_completed', 'matter_classification_skipped')
    ORDER BY document_id, id DESC
) m ON m.document_id = d.id
WHERE d.deleted_at IS NULL
  AND m.event = 'matter_classification_skipped'
  AND m.detail->>'reason' = 'household_budget'
  AND {_UNDER_CAP}
ORDER BY d.id
"""
)


def _cap_parameters(now: datetime | None) -> dict[str, object]:
    """What :data:`_UNDER_CAP` binds: the default cap and the month's start at ``now``."""
    return {
        "default_cap": str(get_settings().household_monthly_ai_cap_usd),
        "month_start": month_start(now),
    }


async def budget_skipped_documents(
    session: AsyncSession, *, now: datetime | None = None
) -> list[tuple[int, int]]:
    """``(id, household_id)`` of each non-deleted document worth re-running now.

    Skipped by the daily budget, or by its household's monthly cap when that
    household is under its cap again. For extraction or markdown, in id order,
    across every household the session can see: the daily backfill reads them
    on a system session and queues each document's jobs in its own household.
    ``now`` (default: the current time) picks the month, for tests.
    """
    rows = (await session.execute(_RUNNABLE_SQL, _cap_parameters(now))).all()
    return [(int(row.id), int(row.household_id)) for row in rows]


async def cap_skipped_matter_documents(
    session: AsyncSession, *, now: datetime | None = None
) -> list[tuple[int, int]]:
    """``(id, household_id)`` of each document whose matter classification the
    household's cap skipped, now that the household is under its cap again.
    ``now`` picks the month, as for :func:`budget_skipped_documents`."""
    rows = (await session.execute(_MATTERS_SQL, _cap_parameters(now))).all()
    return [(int(row.id), int(row.household_id)) for row in rows]


async def budget_skipped_count(session: AsyncSession) -> int:
    """Count of non-deleted documents currently skipped by either budget (for admin stats)."""
    return int((await session.execute(_BUDGET_SKIPPED_COUNT_SQL)).scalar_one())
