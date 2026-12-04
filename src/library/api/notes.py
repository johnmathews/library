"""Notes REST API (U2): in-app note authoring with in-place editing + history.

A note is a born-digital ``text/markdown`` Document (``source=note``) composed
inside Library. It is ingested through the existing born-digital text path (one
DocumentPage, no OCR/vision API call) with auto-extracted metadata, but unlike
an upload it is:

- edited *in place* (the same Document row), with a version-history snapshot
  recorded in ``note_versions`` on every edit/restore, and
- exempt from the SHA-256 content dedup (its ``sha256`` is a salted digest), so
  re-editing back to an identical body — or authoring two identical notes —
  never collides.

Auth is enforced at include level in ``app.py`` (see ``documents.py``). The
serializer and 404 helper are reused from the documents router so a note's
detail payload is shaped exactly like any other document's.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from library import notes_service
from library.api.documents import _detail, _refresh_for_detail
from library.auth.deps import current_user
from library.auth.usage_limits import UsageAction, limit_per_user_and_household
from library.db import get_session
from library.jobs import defer_for_document, embed_document, extract_document
from library.models import (
    Document,
    DocumentSource,
    IngestionEvent,
    NoteVersion,
    User,
)
from library.schemas import DocumentDetail, NoteCreate, NoteUpdate, NoteVersionOut
from library.tenancy import get_in_household

router: APIRouter = APIRouter(tags=["notes"])


async def _get_note_or_404(session: AsyncSession, document_id: int) -> Document:
    """The note, or 404 if it does not exist, is in another household, is deleted,
    or is not a note."""
    document = await get_in_household(session, Document, document_id)
    is_note = document is not None and document.source == DocumentSource.NOTE
    if document is None or document.deleted_at is not None or not is_note:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="note not found")
    return document


def _versions_of(document: Document) -> list[ColumnElement[bool]]:
    """The conditions that pick ``document``'s versions, in its household."""
    return [
        NoteVersion.household_id == document.household_id,
        NoteVersion.document_id == document.id,
    ]


async def _next_version_no(session: AsyncSession, document: Document) -> int:
    """The next monotonic ``version_no`` for a note's history (1-based)."""
    current_max = (
        await session.execute(
            select(func.max(NoteVersion.version_no)).where(*_versions_of(document))
        )
    ).scalar()
    return (current_max or 0) + 1


async def _snapshot_current(session: AsyncSession, document: Document) -> None:
    """Append the note's current (title, body) to its version history.

    The current body is the document's ``ocr_text`` — for a born-digital note
    that is the authoritative Markdown layer the OCR passthrough captured.
    """
    session.add(
        NoteVersion(
            document_id=document.id,
            version_no=await _next_version_no(session, document),
            title=document.title,
            body=document.ocr_text or "",
        )
    )


async def _reprocess_note(document_id: int) -> None:
    """Re-run metadata extraction and embedding after an in-place edit.

    The displayable body (``ocr_text`` + the ``DocumentPage``) is already
    materialized synchronously by ``notes_service.apply_body``, so only the
    derived layers need the worker: extraction (metadata) and embedding
    (search vectors).
    Deferred after the commit — Procrastinate uses its own connection, so a job
    picked up before the edit committed would read stale content.
    """
    for task in (extract_document, embed_document):
        await defer_for_document(task, document_id=document_id)


@router.post(
    "/notes",
    response_model=DocumentDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Author a new note",
    dependencies=[Depends(limit_per_user_and_household(UsageAction.INGEST))],
    responses={429: {"description": "Too many uploads and notes; see Retry-After"}},
)
async def create_note(
    payload: NoteCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(current_user)],
) -> DocumentDetail:
    """Create a born-digital Markdown note by the signed-in user and queue the
    processing pipeline (``notes_service.create_note``, shared with MCP).

    The title is locked against re-extraction; the body is written under a
    salted sha (dedup bypass). Auto-extraction still fills summary/topics/tags/
    kind from the body.
    """
    document = await notes_service.create_note(
        session, title=payload.title, body_markdown=payload.body_markdown, uploader_id=user.id
    )
    await _refresh_for_detail(session, document)
    return await _detail(session, document)


@router.patch(
    "/notes/{document_id}",
    response_model=DocumentDetail,
    summary="Edit a note in place",
    responses={404: {"description": "Unknown, deleted, or non-note document"}},
)
async def update_note(
    document_id: int,
    payload: NoteUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DocumentDetail:
    """Snapshot the current (title, body) into history, then apply the edit.

    Only fields present in the body change. A body edit rewrites the stored file
    and ``ocr_text`` and re-queues extraction + markdown (markdown re-embeds).
    """
    document = await _get_note_or_404(session, document_id)
    provided = payload.model_dump(exclude_unset=True)
    # A no-op PATCH must not pollute the version history with a phantom snapshot.
    if not provided:
        await _refresh_for_detail(session, document)
        return await _detail(session, document)

    await _snapshot_current(session, document)

    body_changed = False
    if provided.get("title") is not None:
        notes_service.lock_title(document, provided["title"])
    if provided.get("body_markdown") is not None:
        await notes_service.apply_body(session, document, provided["body_markdown"])
        body_changed = True

    session.add(
        IngestionEvent(
            document_id=document.id,
            event="note_edited",
            detail={"fields": sorted(provided)},
        )
    )
    await session.commit()
    if body_changed:
        await _reprocess_note(document.id)
    await _refresh_for_detail(session, document)
    return await _detail(session, document)


@router.get(
    "/notes/{document_id}/versions",
    response_model=list[NoteVersionOut],
    summary="A note's version history (newest first)",
    responses={404: {"description": "Unknown, deleted, or non-note document"}},
)
async def list_note_versions(
    document_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[NoteVersionOut]:
    """Every prior (title, body) snapshot for the note, newest first."""
    document = await _get_note_or_404(session, document_id)
    rows = (
        (
            await session.execute(
                select(NoteVersion)
                .where(*_versions_of(document))
                .order_by(NoteVersion.version_no.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        NoteVersionOut(
            version_no=row.version_no,
            title=row.title,
            body=row.body,
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.post(
    "/notes/{document_id}/versions/{version_no}/restore",
    response_model=DocumentDetail,
    summary="Restore a note to a previous version",
    responses={404: {"description": "Unknown note, or unknown version number"}},
)
async def restore_note_version(
    document_id: int,
    version_no: int,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DocumentDetail:
    """Snapshot the current state, then re-apply the chosen version's content.

    The restore is itself an edit: the current (title, body) is snapshotted as a
    new version first, so a restore can always be undone.
    """
    document = await _get_note_or_404(session, document_id)
    target = (
        await session.execute(
            select(NoteVersion).where(*_versions_of(document), NoteVersion.version_no == version_no)
        )
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="note version not found")

    await _snapshot_current(session, document)
    notes_service.lock_title(document, target.title or "")
    await notes_service.apply_body(session, document, target.body)
    session.add(
        IngestionEvent(
            document_id=document.id,
            event="note_restored",
            detail={
                "restored_version_no": version_no,
                "restored_at": datetime.now(UTC).isoformat(),
            },
        )
    )
    await session.commit()
    await _reprocess_note(document.id)
    await _refresh_for_detail(session, document)
    return await _detail(session, document)
