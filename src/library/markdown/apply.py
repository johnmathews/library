"""Run vision markdown generation for a document and persist per-page rows.

Same invariant as extraction: **markdown never fails a document.** Disabled,
missing key, blown budget, unusable input, API errors — all end in a
skip/failed audit event and a normal return, so the pipeline continues.
"""

import logging
from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from library.config import Settings
from library.docx import DOCX_MIME
from library.llm.metering import (
    HouseholdBudgetExhausted,
    Meter,
    Surface,
    instance_spend_today_usd,
    llm_user_id,
    metered_client,
)
from library.markdown.generator import (
    PROMPT_VERSION,
    MarkdownSkipped,
    generate_markdown,
)
from library.markdown.renderer import render_page_images
from library.models import Document, DocumentPage, IngestionEvent
from library.storage import derived_path, path_for
from library.tenancy import household_of

logger = logging.getLogger(__name__)


def document_markdown_text(page_markdowns: Sequence[str]) -> str | None:
    """Concatenate a document's page markdown (in page order) for the FTS mirror.

    ``documents.pages_markdown`` denormalizes the per-page "understood layer" so
    the same-row generated FTS columns can index it. This joins the ordered page
    markdown with the SAME ``\\n\\n`` delimiter the 0025 migration's ``string_agg``
    backfill uses, and returns ``None`` for a page-less document so the column is
    NULL and FTS falls back to ``ocr_text``.
    """
    if not page_markdowns:
        return None
    return "\n\n".join(page_markdowns)


async def todays_markdown_spend_usd(session: AsyncSession) -> float:
    """Today's markdown spend in every household (the day starts at midnight in Amsterdam)."""
    return await instance_spend_today_usd(session, (Surface.MARKDOWN,))


async def _record_event(
    session: AsyncSession, document: Document, event: str, detail: dict[str, Any]
) -> None:
    session.add(IngestionEvent(document_id=document.id, event=event, detail=detail))
    await session.commit()


async def _apply_born_digital_markdown(session: AsyncSession, document: Document) -> None:
    """Synthesize the markdown layer for born-digital text directly from OCR text.

    For ``text/markdown``/``text/plain`` — and Word ``.docx``, whose derived
    Markdown is captured as ``ocr_text`` by the OCR passthrough — the text layer
    is already authoritative, so one ``DocumentPage`` is written verbatim — no
    Anthropic call, no budget consumption, bypassing ``markdown_max_pages``.
    """
    body = (document.ocr_text or "").strip()
    if not body:
        document.pages_markdown = None
        await _record_event(session, document, "markdown_skipped", {"reason": "no_text"})
        return
    await session.execute(delete(DocumentPage).where(DocumentPage.document_id == document.id))
    session.add(
        DocumentPage(
            document_id=document.id,
            page_number=1,
            markdown=body,
            char_count=len(body),
        )
    )
    document.page_count = 1
    document.pages_markdown = document_markdown_text([body])
    await _record_event(
        session,
        document,
        "markdown_completed",
        {"engine": "passthrough", "model": None, "pages": 1, "cost_usd": 0.0},
    )
    logger.info(
        "markdown passthrough for born-digital document %s (%s)", document.id, document.mime_type
    )


async def already_generated(session: AsyncSession, document: Document) -> bool:
    """True when this document already has markdown at the current PROMPT_VERSION.

    Markdown keeps no stamp on ``document.extra``; its completion marker is the
    ``markdown_completed`` ingestion event, which is committed in the *same*
    transaction as the page rows (see the tail of :func:`apply_markdown`) — so
    the event's existence is exactly the proof that the pages it describes are
    durable. Version-scoped, mirroring ``already_repaired``: a prompt bump makes
    every document eligible again. The born-digital passthrough records no
    ``prompt_version``, so it never matches — re-running it is free.
    """
    statement = (
        select(IngestionEvent.id)
        .where(
            IngestionEvent.document_id == document.id,
            IngestionEvent.event == "markdown_completed",
            IngestionEvent.detail["prompt_version"].astext == PROMPT_VERSION,
        )
        .limit(1)
    )
    return (await session.execute(statement)).first() is not None


async def apply_markdown(
    session: AsyncSession, document: Document, settings: Settings, *, force: bool = False
) -> None:
    """Generate per-page markdown for one document and persist it (best-effort).

    Gate order (each skip records its reason, and no Anthropic call is made on
    any skip path): born-digital passthrough (no spend at all) → ``disabled`` →
    ``missing_api_key`` → ``already_generated`` (idempotency, see
    :func:`already_generated`) → ``budget`` (checked last, as in extraction) →
    ``input_unusable``.

    ``force=True`` bypasses the ``already_generated`` guard for the deliberate
    re-run path (the ``markdown_document`` task, behind ``library backfill`` /
    ``backfill-markdown`` and the budget backfill). The pipeline leaves it
    False: a worker killed after the markdown hook committed its pages, but
    before the loop advanced ``status`` to ``embed``, would otherwise resume
    into a second billed vision pass over a document that already has its
    markdown layer.
    """
    if document.mime_type in ("text/markdown", "text/plain", DOCX_MIME):
        await _apply_born_digital_markdown(session, document)
        return
    if not settings.markdown_enabled:
        await _record_event(session, document, "markdown_skipped", {"reason": "disabled"})
        return
    if settings.anthropic_api_key is None:
        await _record_event(session, document, "markdown_skipped", {"reason": "missing_api_key"})
        return
    if not force and await already_generated(session, document):
        await _record_event(
            session,
            document,
            "markdown_skipped",
            {"reason": "already_generated", "prompt_version": PROMPT_VERSION},
        )
        return

    spent = await todays_markdown_spend_usd(session)
    if spent >= settings.markdown_daily_budget_usd:
        await _record_event(
            session,
            document,
            "markdown_skipped",
            {
                "reason": "budget",
                "spent_usd": spent,
                "budget_usd": settings.markdown_daily_budget_usd,
            },
        )
        return

    try:
        images = render_page_images(
            document.mime_type,
            path_for(document.sha256, household_id=document.household_id),
            # Read only (a TIFF's searchable PDF, a HEIC's JPEG): the directory
            # that has them, the legacy one for an unmoved household-1 document.
            derived_path(document.sha256, household_id=document.household_id),
            max_pages=settings.markdown_max_pages,
            long_side_px=settings.markdown_image_long_side_px,
        )
    except Exception as exc:
        logger.exception("markdown renderer raised for document %s", document.id)
        await _record_event(
            session,
            document,
            "markdown_skipped",
            {"reason": "input_unusable", "error": str(exc)},
        )
        return

    if not images:
        await _record_event(
            session,
            document,
            "markdown_skipped",
            {"reason": "input_unusable", "mime": document.mime_type},
        )
        return

    meter = Meter(
        Surface.MARKDOWN,
        household_id=household_of(session),
        document_id=document.id,
        llm_user=llm_user_id(document.uploader_id),
    )
    try:
        async with metered_client(settings, meter) as client:
            result = await generate_markdown(
                document, document.ocr_text or "", images, client=client, settings=settings
            )
    except MarkdownSkipped as exc:
        await _record_event(
            session, document, "markdown_skipped", {"reason": exc.reason, "detail": str(exc)}
        )
        return
    except HouseholdBudgetExhausted as exc:
        await _record_event(session, document, "markdown_skipped", exc.skip_detail())
        return
    except Exception as exc:
        logger.exception("markdown generation failed for document %s", document.id)
        await session.rollback()
        await session.refresh(document)
        await _record_event(
            session,
            document,
            "markdown_failed",
            {"error": str(exc), "prompt_version": PROMPT_VERSION},
        )
        return

    await session.execute(delete(DocumentPage).where(DocumentPage.document_id == document.id))
    for page in result.pages:
        session.add(
            DocumentPage(
                document_id=document.id,
                page_number=page.page_number,
                markdown=page.markdown,
                char_count=len(page.markdown),
            )
        )
    # result.pages is page-ordered; mirror the concatenation into the FTS column.
    document.pages_markdown = document_markdown_text([page.markdown for page in result.pages])
    await _record_event(
        session,
        document,
        "markdown_completed",
        {
            "model": result.model,
            "prompt_version": result.prompt_version,
            "pages": len(result.pages),
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "cost_usd": result.cost_usd,
        },
    )
    logger.info(
        "markdown completed for document %s: pages=%s cost=$%.4f",
        document.id,
        len(result.pages),
        result.cost_usd,
    )
