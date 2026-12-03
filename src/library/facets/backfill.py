"""Which documents a labelling run should touch, and the run itself."""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from library.config import Settings
from library.facets.apply import label_and_apply
from library.llm.metering import HouseholdBudgetExhausted
from library.models import Document, DocumentLabel
from library.tenancy import household_of

logger = logging.getLogger(__name__)


async def documents_needing_labels(
    session: AsyncSession, *, relabel: bool, limit: int | None
) -> list[int]:
    """The household's non-deleted document ids to label, oldest first.

    Without ``relabel``, a document carrying ANY label is skipped, which is what
    makes the command safe to re-run after adding a facet: it picks up only what
    has never been labelled.
    """
    has_label = exists().where(DocumentLabel.document_id == Document.id)
    statement = (
        select(Document.id)
        .where(Document.household_id == household_of(session), Document.deleted_at.is_(None))
        .order_by(Document.id)
    )
    if not relabel:
        statement = statement.where(~has_label)
    if limit is not None:
        statement = statement.limit(limit)
    return list((await session.execute(statement)).scalars())


async def run_backfill(
    session: AsyncSession,
    settings: Settings,
    *,
    relabel: bool,
    limit: int | None,
    on_capped: Callable[[HouseholdBudgetExhausted], None] | None = None,
) -> tuple[int, int, int]:
    """Label each selected document. Returns ``(labelled, empty, skipped)``.

    Each document commits on its own so a failure part-way leaves the work
    already done in place; the command is re-runnable by design.

    Each document is also labelled inside a SAVEPOINT, which is what makes that
    promise hold for a *database* failure. A statement-level Postgres error
    aborts the whole transaction, so without it one bad document would take the
    rest of the run with it — every later commit would raise
    InFailedSqlTransaction. Rolling back to the savepoint discards only that
    document's writes; it is counted as skipped and the run continues.

    ``empty`` counts a document that ran to completion without error but had
    nothing applied — every proposal below the confidence floor, or (the
    production incident this guards against) a wholly unparseable model
    response. Previously that case was counted as ``labelled`` alongside real
    successes, so a total labelling failure across a run still printed
    ``labelled 5, skipped 0``.

    The household's monthly AI cap stops the run: every later document would
    be refused too. The refusal is logged once, with no stack trace, and handed
    to ``on_capped`` (the CLI prints it); the documents left count as skipped.
    """
    ids = await documents_needing_labels(session, relabel=relabel, limit=limit)
    labelled = empty = skipped = 0
    for position, document_id in enumerate(ids):
        try:
            async with session.begin_nested():
                outcome = await label_and_apply(session, settings, document_id)
        except HouseholdBudgetExhausted as exc:
            logger.warning("facet labelling stopped: %s", exc.notice())
            if on_capped is not None:
                on_capped(exc)
            skipped += len(ids) - position
            break
        except Exception:  # one document must never abort the archive run
            logger.exception("facet labelling failed for document %s", document_id)
            skipped += 1
            continue
        if outcome is None:
            skipped += 1
            continue
        await session.commit()
        if not outcome.applied:
            logger.warning(
                "facet labelling applied nothing for document %s (unknown=%r, suggested=%r)",
                document_id,
                outcome.unknown,
                outcome.suggested,
            )
            empty += 1
            continue
        labelled += 1
    return labelled, empty, skipped
