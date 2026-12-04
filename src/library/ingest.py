"""Ingestion service: bytes in, Document row + queued processing job out.

This is the single entry point for every ingestion channel (upload now;
consume folder, email, and MCP later — hence the ``source`` parameter).
See docs/ingestion.md for the full flow.
"""

import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import filetype
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from library.config import get_settings
from library.docx import CONVERTED_MARKDOWN_NAME, DOCX_MIME, docx_to_markdown
from library.extraction.extractor import PROMPT_VERSION
from library.extraction.validation import (
    derive_review_status,
    email_findings,
    findings_to_payload,
)
from library.households import quota
from library.households.pdf_passwords import passwords_for
from library.images import CONVERTED_JPEG_NAME, HEIC_MIME_TYPES, normalize_image
from library.jobs import defer_for_document, process_document
from library.models import Document, DocumentSource, HouseholdMembership, IngestionEvent, User
from library.notifications import dispatch_loaded_document_notification
from library.pdf_unlock import PdfLockedError, unlock_pdf
from library.schemas import NotificationEvent
from library.storage import derived_dir, store
from library.tenancy import household_id_default, household_of

logger = logging.getLogger(__name__)

ALLOWED_MIME_TYPES: frozenset[str] = frozenset(
    {
        "application/pdf",
        "image/jpeg",
        "image/png",
        "image/heic",
        "image/heif",
        "image/tiff",
        "text/plain",
        "text/markdown",
        DOCX_MIME,
    }
)

# Common client-declared aliases, normalised before validation.
_MIME_ALIASES: dict[str, str] = {
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "image/tif": "image/tiff",
    "text/plain; charset=utf-8": "text/plain",
    "text/markdown; charset=utf-8": "text/markdown",
    "text/x-markdown": "text/markdown",
}

# Filename suffixes that mark UTF-8-decodable content as Markdown rather than
# plain text (used only when content sniffing cannot identify a binary type).
_MARKDOWN_SUFFIXES: frozenset[str] = frozenset({".md", ".markdown"})


class IngestError(Exception):
    """Base class for ingestion failures."""


class UnsupportedMimeTypeError(IngestError):
    """The content is not one of the accepted document types."""

    def __init__(self, mime: str | None) -> None:
        self.mime = mime
        super().__init__(f"unsupported mime type: {mime!r}")


class DeletedDuplicateError(IngestError):
    """The same content exists as a soft-deleted document (sha256 is unique)."""

    def __init__(self, document: Document) -> None:
        self.document = document
        super().__init__(f"content matches soft-deleted document {document.id}")


class StorageFullError(IngestError):
    """A new file would take the household past its storage quota; nothing was stored.

    The message says how full it is (``library.households.quota``).
    """

    #: The ``code`` of the ``403`` the API answers with.
    code = "household_storage_full"


async def require_room(
    session: AsyncSession, household_id: int, *, incoming_bytes: int, incoming_documents: int = 1
) -> None:
    """Raise :class:`StorageFullError` when this would take the household past its quota."""
    reason = await quota.refusal(
        session,
        household_id,
        get_settings(),
        incoming_bytes=incoming_bytes,
        incoming_documents=incoming_documents,
    )
    if reason is not None:
        raise StorageFullError(reason)


@dataclass(frozen=True, slots=True)
class IngestResult:
    """Outcome of an ingest call: the document and whether it already existed."""

    document: Document
    duplicate: bool


def detect_mime(content: bytes, claimed: str | None, filename: str | None = None) -> str | None:
    """Determine the mime type, preferring content sniffing over the client's claim.

    ``filetype`` (pure Python, magic-bytes based) covers every binary type we
    accept; it cannot identify text, so UTF-8-decodable content falls back to
    ``text/markdown`` (when ``filename`` ends ``.md``/``.markdown``) or
    ``text/plain``. The binary sniff always wins over the filename. The claimed
    type is the last resort.
    """
    kind = filetype.guess(content)
    if kind is not None:
        return str(kind.mime)
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        pass
    else:
        if filename is not None and Path(filename).suffix.lower() in _MARKDOWN_SUFFIXES:
            return "text/markdown"
        return "text/plain"
    if claimed:
        normalized = claimed.strip().lower()
        return _MIME_ALIASES.get(normalized, normalized)
    return None


class OwnerNotMemberError(ValueError):
    """The configured default owner exists but is not a member of the household."""


async def resolve_owner_id(
    session: AsyncSession, username: str | None, *, household_id: int | None = None
) -> int | None:
    """Resolve a configured default-owner username to a user id, or ``None``.

    Used by the consume-folder and paperless-import paths (which have no inherent
    uploader) to attribute documents to a default owner so the owner-as-recipient
    fallback can fire. Unknown or unset usernames resolve to ``None``.

    The owner must be a member of the household the documents go to
    (``household_id``, else the session's): a user of another household is
    never made a document's uploader. Such a user raises
    :class:`OwnerNotMemberError`, which says what to change; the import stops
    on it, and the consume folder logs it and files the document with no
    uploader.
    """
    if not username:
        return None
    user_id = (
        await session.execute(select(User.id).where(User.username == username))
    ).scalar_one_or_none()
    if user_id is None:
        return None
    household = household_of(session) if household_id is None else household_id
    member = await session.scalar(
        select(HouseholdMembership.user_id).where(
            HouseholdMembership.household_id == household,
            HouseholdMembership.user_id == user_id,
        )
    )
    if member is None:
        raise OwnerNotMemberError(
            f"the default owner {username!r} is not a member of household {household}, so "
            "documents filed there cannot be attributed to them. Name a member of that "
            "household, or add them to it (library household add-member)."
        )
    return user_id


async def _duplicate_result(
    session: AsyncSession,
    existing: Document,
    *,
    filename: str | None,
    source: DocumentSource,
    extra_event_detail: dict[str, object] | None,
) -> IngestResult:
    """Record a ``duplicate_upload`` event against ``existing`` and notify.

    The shared exit for both duplicate paths: the pre-insert sha256 check and
    the IntegrityError fallback when two ingests race the same content past
    that check.
    """
    session.add(
        IngestionEvent(
            household_id=existing.household_id,
            document_id=existing.id,
            event="duplicate_upload",
            detail={
                "filename": filename,
                "source": source.value,
                **(extra_event_detail or {}),
            },
        )
    )
    await session.commit()
    logger.info("duplicate upload of document %s (sha256 %s)", existing.id, existing.sha256)
    # Duplicates never enter the worker pipeline, so notify here from the
    # already-loaded document rather than from jobs.py. `existing.uploader`
    # is populated by the selectin load on the caller's query and stays valid
    # after commit because every session factory uses expire_on_commit=False
    # (library.db.get_sessionmaker) — so no lazy reload fires in this sync
    # access path. Best-effort — never fails the ingest. Guarded end-to-end
    # by tests/test_ingest_api.py::test_duplicate_upload_notifies_owner. The
    # session reads whether the owner is still a member of the household.
    await dispatch_loaded_document_notification(
        session,
        existing,
        NotificationEvent.DUPLICATE,
        document_url_base=get_settings().public_base_url,
    )
    return IngestResult(existing, duplicate=True)


async def _same_content(session: AsyncSession, household_id: int, sha256: str) -> Document | None:
    """The document of ``household_id`` with these bytes, deleted or not; never another's."""
    return (
        await session.execute(
            select(Document).where(Document.household_id == household_id, Document.sha256 == sha256)
        )
    ).scalar_one_or_none()


async def ingest_file(
    session: AsyncSession,
    *,
    content: bytes,
    filename: str | None,
    mime: str | None = None,
    source: DocumentSource,
    uploader_id: int | None = None,
    extra_event_detail: dict[str, object] | None = None,
    extra_document: dict[str, object] | None = None,
    defer_processing: bool = True,
) -> IngestResult:
    """Validate, store, register, and enqueue processing for one file.

    Raises UnsupportedMimeTypeError for content outside the allowed set and
    DeletedDuplicateError when the content matches a soft-deleted document.
    Returns ``duplicate=True`` (with the existing document, no new file or
    row) when a non-deleted document already has this content.

    ``extra_event_detail`` lets a channel attach provenance to the recorded
    ``received``/``duplicate_upload`` event (e.g. email sender/subject/
    message-id — see ``library.email_ingest``); keys are merged into the
    standard detail dict.

    ``extra_document`` seeds ``Document.extra`` (JSONB) at creation so a channel
    can carry a hint into extraction (e.g. the email ``To:`` addresses under
    ``email_to``, read by ``extraction.apply`` as the recipient fallback). It is
    only applied to a newly created document; a duplicate reuses the existing
    row's ``extra`` unchanged.

    ``defer_processing=False`` skips queueing the standard pipeline job; a
    caller that pre-fills pipeline outputs (the paperless importer reuses
    paperless's OCR text) takes over status handling and job deferral
    itself (see ``library.importer.runner``).
    """
    detected = detect_mime(content, mime, filename)
    if detected not in ALLOWED_MIME_TYPES:
        raise UnsupportedMimeTypeError(detected)

    # The household the document is filed into. Its PDF passwords, and only
    # its, are tried on an encrypted PDF; dedup looks only there; and the file
    # is stored under its root: the same bytes in another household are
    # another document, and saying otherwise would tell this household what
    # another holds. Explicit rather than left to row-level security: the
    # email poll runs on the system role, which sees every household.
    household_id = household_id_default()

    # Unlock a password-protected PDF before hashing/storing so the decrypted
    # file becomes the source of truth (dedup, OCR, thumbnails, viewer, and
    # download all see a normal unlocked PDF). Safe: the app is behind auth. A
    # locked PDF whose password is unknown is stored as-is and fails OCR with a
    # clear reason (library.ocr.router raises EncryptedPdfError) — visible and
    # retryable. See docs/ingestion.md.
    pdf_unlocked = False
    if detected == "application/pdf":
        try:
            passwords = await passwords_for(session, household_id, get_settings())
            unlocked = unlock_pdf(content, passwords)
        except PdfLockedError as exc:
            logger.info("%s; storing the encrypted original for sha check", exc)
        else:
            if unlocked is not content:
                content = unlocked
                pdf_unlocked = True

    sha256 = hashlib.sha256(content).hexdigest()

    existing = await _same_content(session, household_id, sha256)
    if existing is not None:
        if existing.deleted_at is not None:
            raise DeletedDuplicateError(existing)
        return await _duplicate_result(
            session,
            existing,
            filename=filename,
            source=source,
            extra_event_detail=extra_event_detail,
        )

    # A duplicate stores nothing, so only a new file is weighed against the quota.
    await require_room(session, household_id, incoming_bytes=len(content))

    stored = store(content, household_id=household_id)

    # HEIC originals stay the source of truth; the JPEG conversion becomes a
    # derived artifact used by downstream steps.
    if detected in HEIC_MIME_TYPES:
        normalized = normalize_image(content, detected)
        converted_path = derived_dir(sha256, household_id=household_id) / CONVERTED_JPEG_NAME
        converted_path.write_bytes(normalized.content)

    # The .docx original stays the source of truth (downloadable, re-convertible);
    # its Markdown conversion is written as a derived artifact that the OCR
    # passthrough, extraction, chunker, and viewer consume as text. The document's
    # mime_type stays DOCX_MIME, threaded through those surfaces (run_ocr,
    # markdown.apply, jobs chunker) — see docs/ingestion.md.
    #
    # Best-effort: a corrupt .docx that still sniffs as DOCX_MIME may fail to
    # convert. Don't fail the upload (and orphan the just-stored original) — skip
    # the derived write and let the pipeline handle it. The worker's OCR docx
    # branch re-converts from the original when converted.md is missing, so a
    # genuinely unreadable file surfaces as a normal `failed` document (visible,
    # retryable) instead of a 500. The email channel already skips such an
    # attachment (email_ingest catches the error per-attachment).
    if detected == DOCX_MIME:
        try:
            markdown = docx_to_markdown(content)
        except Exception:
            logger.warning(
                "docx conversion failed at ingest for sha %s; deferring to the worker",
                sha256,
                exc_info=True,
            )
        else:
            converted_path = (
                derived_dir(sha256, household_id=household_id) / CONVERTED_MARKDOWN_NAME
            )
            converted_path.write_text(markdown, encoding="utf-8")

    document = Document(
        household_id=household_id,
        sha256=sha256,
        mime_type=detected,
        size_bytes=len(content),
        source=source,
        original_filename=filename,
        uploader_id=uploader_id,
        extra={**(extra_document or {})},
    )
    # Email triage flags (dropped siblings, a probably_noise label verdict —
    # carried in via ``extra_document``) must be visible even when extraction is
    # disabled or has not run yet, so compute them at creation: set the review
    # status and seed ``extra["validation"]`` in the exact shape
    # ``extraction.apply._apply_validation`` writes, so the frontend reason
    # panel reads it unchanged. A later successful extraction recomputes both
    # via the full ``validate()`` (which includes these same rules); extraction
    # early-returns leave this ingest-time status untouched. Non-email channels
    # carry no email hints, so this is a no-op for them.
    flags = email_findings(extra_document)
    if flags:
        document.review_status = derive_review_status(flags)
        document.extra = {
            **document.extra,
            "validation": {
                "prompt_version": PROMPT_VERSION,
                "findings": findings_to_payload(flags),
                "validated_at": datetime.now(UTC).isoformat(),
            },
        }
    session.add(document)
    try:
        await session.flush()
        session.add(
            IngestionEvent(
                household_id=household_id,
                document_id=document.id,
                event="received",
                detail={
                    "filename": filename,
                    "size": len(content),
                    "mime_type": detected,
                    "source": source.value,
                    "pdf_unlocked": pdf_unlocked,
                    **(extra_event_detail or {}),
                },
            )
        )
        # Commit before deferring: Procrastinate defers over its own connection,
        # so a job deferred first could be picked up before the row is visible.
        await session.commit()
    except IntegrityError:
        # Two ingests raced the same content into one household past the
        # pre-insert check (sha256 is unique per household). The stored file
        # is content-addressed, so the winner's bytes are identical — recover
        # by re-reading the winning row, in this household only, and reporting
        # a normal duplicate instead of an error.
        await session.rollback()
        existing = await _same_content(session, household_id, sha256)
        if existing is None:
            raise  # not the dedup race — propagate the original failure
        if existing.deleted_at is not None:
            raise DeletedDuplicateError(existing) from None
        return await _duplicate_result(
            session,
            existing,
            filename=filename,
            source=source,
            extra_event_detail=extra_event_detail,
        )
    if defer_processing:
        await defer_for_document(
            process_document, document_id=document.id, household_id=document.household_id
        )
    logger.info(
        "ingested document %s (sha256 %s, %s, created=%s)",
        document.id,
        sha256,
        detected,
        stored.created,
    )
    return IngestResult(document, duplicate=False)
