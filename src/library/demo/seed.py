"""Seed an empty household with the demo's made-up archive, without a model call.

:func:`seed_demo_documents` follows the paperless importer
(``library.importer.runner``) rather than the upload pipeline, because the
pipeline makes a Claude call for every document (extraction, then the
markdown vision pass) and the demo must cost nothing to seed. For each
document of ``library.demo.content`` it:

1. renders a born-digital PDF with fpdf2 (:func:`render_pdf`), whose text
   layer is dense enough that the OCR router would trust it;
2. files it through ``ingest_file(defer_processing=False)``, so it is stored,
   weighed against the quota and recorded exactly as an upload is, but no
   pipeline job is queued;
3. sets every field extraction would have set (title, summary, date, kind,
   sender, recipient, amount, tags, language, a ``category`` label) directly,
   lists them in ``extra["user_edited_fields"]`` so a later re-extraction
   leaves them alone, stores the rendered text as ``ocr_text`` and marks the
   document ``verified`` and ``indexed``.

The two notes are filed as ``notes_service.create_note`` files one, but
without the pipeline job it queues. The two saved charts are written as
``POST /api/spending`` writes one. Once everything is committed it queues a
``generate_thumbnail`` job for each PDF and an ``embed_document`` job for
every document, so semantic search and the thumbnails follow when the worker
runs them: the embedder is local, and neither job calls a model.

The seed refuses (:class:`DemoSeedRefusedError`) a household that already
holds a document or a chart, so it runs once on a new household and again
only after a reset. Each document is committed on its own, as in the
importer: a seed that fails halfway leaves what it filed, and the way back is
``library household reset`` and a new seed.
"""

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fpdf import FPDF
from fpdf.enums import XPos, YPos
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from library.demo.content import (
    ANCHOR_DATE,
    CHARTS,
    DOCUMENTS,
    NOTES,
    DemoDocument,
    DemoNote,
    add_months,
    expand,
)
from library.extraction.apply import get_or_create_tag, upsert_recipient, upsert_sender
from library.facets.vocabulary import set_document_label
from library.households.seed import seed_household
from library.ingest import ingest_file
from library.jobs import defer_for_document, embed_document, generate_thumbnail
from library.models import (
    Chart,
    Document,
    DocumentSource,
    DocumentStatus,
    HouseholdMembership,
    HouseholdRole,
    IngestionEvent,
    Kind,
    ReviewStatus,
)
from library.notes_service import apply_body
from library.tenancy import household_of

#: How old the newest document is, at least, on the day of the seed.
NEWEST_DOCUMENT_AGE: timedelta = timedelta(days=7)

#: The day a seed takes as today when it is not given one.
DEMO_TIME_ZONE: ZoneInfo = ZoneInfo("Europe/Amsterdam")

#: ``ocr_completed``'s engine for a seeded document's text.
OCR_ENGINE: str = "demo-seed"

#: The facet a document's ``category`` is a value of (``facets.seed``).
CATEGORY_FACET: str = "category"


class DemoSeedRefusedError(RuntimeError):
    """The household is not empty, so the demo archive was not seeded into it."""


@dataclass(frozen=True, slots=True)
class SeedReport:
    """What :func:`seed_demo_documents` filed and queued."""

    household_id: int
    documents: int
    notes: int
    charts: int
    #: Thumbnail and embedding jobs queued.
    jobs_queued: int
    #: Every document and note filed, in the order they were filed.
    document_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class RenderedPdf:
    """A demo document as a PDF, and the text its text layer holds."""

    content: bytes
    text: str
    pages: int


# ------------------------------------------------------------------- dates


def months_to_shift(today: date) -> int:
    """The whole months that bring the newest document to a week or more before ``today``.

    Whole months, not days, so a monthly bill keeps its day of the month and
    each lands in a month of its own. The newest document then falls between
    one and five weeks before ``today``.
    """
    latest = today - NEWEST_DOCUMENT_AGE
    months = (latest.year - ANCHOR_DATE.year) * 12 + latest.month - ANCHOR_DATE.month
    while add_months(ANCHOR_DATE, months) > latest:
        months -= 1
    return months


def shift_date(day: date, months: int) -> date:
    """``day`` moved by ``months`` whole months (clamped to a shorter month's end)."""
    return add_months(day, months)


def _today() -> date:
    return datetime.now(DEMO_TIME_ZONE).date()


# --------------------------------------------------------------------- PDF

_BlockKind = Literal["letterhead", "heading", "text", "small", "space", "table"]


@dataclass(frozen=True, slots=True)
class _Block:
    kind: _BlockKind
    text: str = ""
    rows: tuple[tuple[str, ...], ...] = ()


def _cells(line: str) -> tuple[str, ...]:
    return tuple(cell.strip() for cell in line.strip().strip("|").split("|"))


def _blocks(body: str) -> Iterator[_Block]:
    """The body's markup (``library.demo.content``) as blocks to render."""
    rows: list[tuple[str, ...]] = []
    for line in body.splitlines():
        if line.startswith("|"):
            rows.append(_cells(line))
            continue
        if rows:
            yield _Block("table", rows=tuple(rows))
            rows = []
        if line.startswith("# "):
            yield _Block("letterhead", line[2:])
        elif line.startswith("## "):
            yield _Block("heading", line[3:])
        elif line.startswith("~ "):
            yield _Block("small", line[2:])
        elif not line.strip():
            yield _Block("space")
        else:
            yield _Block("text", line)
    if rows:
        yield _Block("table", rows=tuple(rows))


def _plain_text(blocks: list[_Block]) -> str:
    """The text a reader, and full-text search, see: the markup gone."""
    lines: list[str] = []
    for block in blocks:
        if block.kind == "table":
            lines.extend("  ".join(cell for cell in row if cell) for row in block.rows)
        elif block.kind == "space":
            if lines and lines[-1]:
                lines.append("")
        else:
            lines.append(block.text)
    return "\n".join(lines).strip()


#: A cell that holds an amount or a count, which reads best right-aligned.
_FIGURE = re.compile(r"^(EUR |-?\d)")


def _render_table(pdf: FPDF, rows: tuple[tuple[str, ...], ...]) -> None:
    """A table, each column as wide as its longest cell; figures right-aligned."""
    columns = max(len(row) for row in rows)
    grid = [tuple(row[i] if i < len(row) else "" for i in range(columns)) for row in rows]
    widths = tuple(max(8, *(len(row[i]) for row in grid)) for i in range(columns))
    align = tuple(
        "RIGHT" if i > 0 and all(_FIGURE.match(row[i]) for row in grid[1:] if row[i]) else "LEFT"
        for i in range(columns)
    )
    pdf.set_font("Helvetica", size=9)
    with pdf.table(
        col_widths=widths,
        text_align=align,
        line_height=5.5,
        borders_layout="HORIZONTAL_LINES",
        first_row_as_headings=True,
    ) as table:
        for cells in grid:
            row = table.row()
            for cell in cells:
                row.cell(cell)
    pdf.ln(2)


def render_pdf(document: DemoDocument, on: date) -> RenderedPdf:
    """``document`` as a born-digital A4 PDF dated ``on``, its placeholders filled from it.

    Helvetica, a PDF core font: the text layer is the text itself, so the OCR
    router reads it rather than running OCR. The PDF's dates are ``on``, so
    a seed on a given day renders the same bytes.
    """
    title = expand(document.title, on, document.language)
    blocks = list(_blocks(expand(document.body, on, document.language)))
    pdf = FPDF(format="A4")
    pdf.set_margins(left=20, top=18, right=20)
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.set_title(title)
    pdf.set_author(document.sender)
    pdf.set_creator("Library demo")
    pdf.set_creation_date(datetime.combine(on, time(9, 0), tzinfo=UTC))
    pdf.add_page()
    for block in blocks:
        match block.kind:
            case "letterhead":
                pdf.set_font("Helvetica", style="B", size=18)
                pdf.set_text_color(32, 64, 112)
                pdf.multi_cell(0, 9, block.text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                pdf.set_text_color(0, 0, 0)
            case "heading":
                pdf.ln(1)
                pdf.set_font("Helvetica", style="B", size=12)
                pdf.multi_cell(0, 7, block.text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            case "small":
                pdf.set_font("Helvetica", style="I", size=7.5)
                pdf.set_text_color(110, 110, 110)
                pdf.multi_cell(0, 4, block.text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                pdf.set_text_color(0, 0, 0)
            case "space":
                pdf.ln(3)
            case "text":
                pdf.set_font("Helvetica", size=10)
                pdf.multi_cell(0, 5, block.text, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            case "table":
                _render_table(pdf, block.rows)
    return RenderedPdf(content=bytes(pdf.output()), text=_plain_text(blocks), pages=pdf.pages_count)


# -------------------------------------------------------------------- seed


async def _require_empty(session: AsyncSession, household_id: int) -> None:
    documents = await session.scalar(
        select(func.count()).select_from(Document).where(Document.household_id == household_id)
    )
    charts = await session.scalar(
        select(func.count()).select_from(Chart).where(Chart.household_id == household_id)
    )
    if documents or charts:
        raise DemoSeedRefusedError(
            f"household {household_id} already has {documents} documents and {charts} charts, "
            "so the demo archive was not seeded: it seeds only an empty household. Reset the "
            "household first (library household reset)."
        )


async def _owner_of(session: AsyncSession, household_id: int) -> int | None:
    """The household's first owner, whom seeded documents are filed by; ``None`` if none."""
    return await session.scalar(
        select(HouseholdMembership.user_id)
        .where(
            HouseholdMembership.household_id == household_id,
            HouseholdMembership.role == HouseholdRole.OWNER.value,
        )
        .order_by(HouseholdMembership.created_at, HouseholdMembership.user_id)
        .limit(1)
    )


async def _kind_ids(session: AsyncSession, household_id: int) -> dict[str, int]:
    rows = await session.execute(
        select(Kind.slug, Kind.id).where(Kind.household_id == household_id)
    )
    return dict(rows.tuples().all())


def _events(document: Document, characters: int) -> list[IngestionEvent]:
    """What the pipeline would have recorded, and that this document was seeded."""
    return [
        IngestionEvent(
            document_id=document.id,
            event="ocr_completed",
            detail={"engine": OCR_ENGINE, "characters": characters},
        ),
        IngestionEvent(
            document_id=document.id,
            event="status_changed",
            detail={"from": DocumentStatus.RECEIVED.value, "to": DocumentStatus.INDEXED.value},
        ),
        IngestionEvent(document_id=document.id, event="demo_seeded", detail={}),
    ]


async def _seed_document(
    session: AsyncSession,
    spec: DemoDocument,
    *,
    months: int,
    kinds: dict[str, int],
    uploader_id: int | None,
) -> Document:
    on = shift_date(spec.document_date, months)
    rendered = render_pdf(spec, on)
    result = await ingest_file(
        session,
        content=rendered.content,
        filename=f"{spec.key}.pdf",
        mime="application/pdf",
        source=DocumentSource.IMPORT,
        uploader_id=uploader_id,
        extra_document={"demo": {"key": spec.key}},
        defer_processing=False,
    )
    if result.duplicate:
        raise DemoSeedRefusedError(
            f"demo document {spec.key!r} renders the same bytes as document {result.document.id}"
        )
    document = result.document
    # Unloaded on a freshly flushed row; a lazy load raises under the async session.
    await session.refresh(document, attribute_names=["tags"])
    edited = [
        "title",
        "summary",
        "document_date",
        "language",
        "kind_id",
        "sender_id",
        "tags",
    ]
    document.title = expand(spec.title, on, spec.language)
    document.summary = expand(spec.summary, on, spec.language)
    document.document_date = on
    document.language = spec.language
    document.kind_id = kinds[spec.kind]
    document.sender_id = (await upsert_sender(session, spec.sender)).id
    if spec.recipient is not None:
        document.recipient_id = (await upsert_recipient(session, spec.recipient)).id
        edited.append("recipient_id")
    for slug in spec.tags:
        document.tags.append(await get_or_create_tag(session, slug))
    if spec.amount is not None:
        document.amount_total = spec.amount.value
        document.amount_kind = spec.amount.kind
        document.currency = spec.amount.currency
        edited += ["amount_total", "amount_kind", "currency"]
    if spec.reference is not None:
        document.reference = spec.reference
        edited.append("reference")
    if spec.due_days is not None:
        document.due_date = on + timedelta(days=spec.due_days)
        edited.append("due_date")
    if spec.expiry_days is not None:
        document.expiry_date = on + timedelta(days=spec.expiry_days)
        edited.append("expiry_date")
    document.ocr_text = rendered.text
    document.page_count = rendered.pages
    document.review_status = ReviewStatus.VERIFIED
    document.status = DocumentStatus.INDEXED
    document.extra = {**(document.extra or {}), "user_edited_fields": sorted(edited)}
    session.add_all(_events(document, len(rendered.text)))
    await session.flush()
    if spec.category is not None:
        await set_document_label(session, document.id, CATEGORY_FACET, spec.category)
    await session.commit()
    return document


async def _seed_note(
    session: AsyncSession,
    note: DemoNote,
    *,
    household_id: int,
    months: int,
    kinds: dict[str, int],
    uploader_id: int | None,
) -> Document:
    """A note as ``notes_service.create_note`` files one, but with its metadata and no job."""
    on = shift_date(note.document_date, months)
    title = expand(note.title, on, note.language)
    body = expand(note.body, on, note.language)
    document = Document(
        household_id=household_id,
        # Fixed rather than salted as a note's usually is: the household is
        # empty, so nothing can share it, and a seed on one day is the same.
        sha256=hashlib.sha256(f"library-demo-note\0{note.key}\0{body}".encode()).hexdigest(),
        mime_type="text/markdown",
        source=DocumentSource.NOTE,
        title=title,
        original_filename=f"{title}.md",
        uploader_id=uploader_id,
        extra={
            "demo": {"key": note.key},
            "user_edited_fields": sorted(
                ["title", "summary", "document_date", "language", "kind_id", "tags"]
            ),
        },
    )
    session.add(document)
    await session.flush()
    await session.refresh(document, attribute_names=["tags"])
    await apply_body(session, document, body)
    document.summary = expand(note.summary, on, note.language)
    document.document_date = on
    document.language = note.language
    document.kind_id = kinds[note.kind]
    for slug in note.tags:
        document.tags.append(await get_or_create_tag(session, slug))
    document.review_status = ReviewStatus.VERIFIED
    document.status = DocumentStatus.INDEXED
    session.add(
        IngestionEvent(
            document_id=document.id,
            event="received",
            detail={"source": DocumentSource.NOTE.value, "size": document.size_bytes},
        )
    )
    session.add_all(_events(document, len(body)))
    await session.commit()
    return document


async def seed_demo_documents(
    session: AsyncSession,
    household_id: int,
    *,
    today: date | None = None,
    uploader_id: int | None = None,
) -> SeedReport:
    """File the demo archive into the empty household ``household_id``; see the module docstring.

    ``session`` must be on the app role and work in ``household_id`` (its own
    household, or the context's: ``household_session`` or the CLI's
    ``_run_household``), so row-level security checks every row. It is
    committed. The household needs nothing but to exist and be empty: the
    starter kinds and facet vocabulary are seeded first if it lacks them.

    ``today`` (by default today in Amsterdam) dates the archive, through
    :func:`months_to_shift`. Documents are filed by ``uploader_id``, by default
    the household's first owner, or by no one when it has none.

    The process must have the job queue open (``job_app.open_async()``), as
    for the importer. Raises :class:`DemoSeedRefusedError` when the household
    already holds a document or a chart, before anything is written.
    """
    if session.info.get("system"):
        raise ValueError(
            "the demo is seeded on the app role, in its household, not on a system session"
        )
    working = household_of(session)
    if working != household_id:
        raise ValueError(
            f"the session works in household {working}, not in household {household_id}, "
            "which the demo was to be seeded into"
        )
    await _require_empty(session, household_id)
    await seed_household(session, household_id)
    await session.commit()

    if uploader_id is None:
        uploader_id = await _owner_of(session, household_id)
    months = months_to_shift(today if today is not None else _today())
    kinds = await _kind_ids(session, household_id)

    filed: list[Document] = []
    for spec in DOCUMENTS:
        filed.append(
            await _seed_document(session, spec, months=months, kinds=kinds, uploader_id=uploader_id)
        )
    for note in NOTES:
        filed.append(
            await _seed_note(
                session,
                note,
                household_id=household_id,
                months=months,
                kinds=kinds,
                uploader_id=uploader_id,
            )
        )
    session.add_all(
        Chart(
            household_id=household_id,
            name=chart.name,
            question_text=chart.question_text,
            rule=dict(chart.rule),
            default_grain=chart.default_grain,
            default_split=chart.default_split,
            display_currency=chart.display_currency,
            ordinal=ordinal,
        )
        for ordinal, chart in enumerate(CHARTS)
    )
    await session.commit()

    # Queued only once every row is committed: Procrastinate queues on its own
    # connection, and a job must find its document.
    jobs = 0
    for document in filed:
        tasks = [generate_thumbnail, embed_document]
        if document.mime_type != "application/pdf":
            tasks = [embed_document]
        for task in tasks:
            await defer_for_document(
                task, document_id=document.id, household_id=household_id, session=session
            )
            jobs += 1
    await session.commit()

    return SeedReport(
        household_id=household_id,
        documents=len(DOCUMENTS),
        notes=len(NOTES),
        charts=len(CHARTS),
        jobs_queued=jobs,
        document_ids=tuple(document.id for document in filed),
    )
