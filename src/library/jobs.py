"""Procrastinate job queue wiring and the document-processing pipeline.

The pipeline advances a document through ``received -> ocr -> extract ->
markdown -> embed -> indexed``, recording an ingestion event per transition.
The OCR stage runs the routed engines from ``library.ocr``; the extract
stage runs Claude metadata extraction from ``library.extraction``; the
markdown stage runs Claude-vision per-page markdown generation; the embed
stage chunks the text and computes embeddings.

**Retries.** Procrastinate does not retry by default: an unhandled exception
marks a job ``failed`` permanently, so before :data:`TRANSIENT_RETRY` every task
lost its work to a single network blip. Retrying tasks carry
``retry=TRANSIENT_RETRY``, whose ``retry_exceptions`` is an **allowlist** — that
direction is the whole design. A denylist would retry anything not yet thought
of, so a deterministic bug (a ``ValueError``, an unsupported MIME, a parse
failure, a pydantic ``ValidationError``) would burn every attempt and land in
``failed`` many minutes later with the same error. With an allowlist those fail
on the first attempt, which is both faster and truthful; only the named
transient classes are ever retried.

Which tasks retry, and why not the rest, is pinned by
``tests/test_jobs_pipeline.py::test_retry_policy_per_task`` — a table covering
every task in this module, so a new task cannot be added without an explicit
decision. Two groups deliberately do not retry: ``generate_thumbnail`` (a
deterministic render of one file; a failure is a bad file, not bad luck, and the
thumbnail is best-effort) and the nine ``@job_app.periodic`` tasks, where the
next scheduled tick *is* the retry and adding a second recovery mechanism would
race the schedule.

**Households.** Every task that acts on one household's data takes
``household_id`` beside ``document_id`` (or ``held_email_id``) and runs its body
inside :func:`library.tenancy.household_context`, so the rows it writes and
each transaction it opens carry that household. The argument is required: a
job without one (queued for a document already gone, or by an image from
before migration 0082, which gave every waiting job its household) fails
closed with :class:`JobHouseholdMissingError`, and a job whose household is
not its document's with :class:`HouseholdMismatchError`. Jobs are queued only through
:func:`defer_for_document` and :func:`defer_in_household`, which put the
household into the arguments. The periodic tasks work across households on
system sessions (``docs/jobs-and-notifications.md`` §1.2.3). No job starts work
in a household that is being erased (:class:`~library.tenancy.HouseholdErasingError`),
except the erasure itself.

**Priorities.** One household's backlog must not hold up another's work, so
:func:`defer_in_household` queues a household's job at minus that household's
waiting jobs, a follow-up at its running job's priority, and the periodic tasks
and the erasure at fixed priorities above every backlog (:func:`job_priority`,
``docs/jobs-and-notifications.md`` §1.2.5).
"""

import asyncio
import functools
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import anthropic
import httpx
from procrastinate import App, JobContext, PsycopgConnector, RetryStrategy
from procrastinate.exceptions import AlreadyEnqueued
from procrastinate.jobs import DEFAULT_PRIORITY
from procrastinate.tasks import Task
from sqlalchemy import Select, delete, select
from sqlalchemy import text as sql_text
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from library import job_retention, thumbnails
from library.config import get_settings
from library.db import get_sessionmaker
from library.document_reads import load_comments, load_pages
from library.embedding import EmbeddingError, embed_texts
from library.embedding.chunker import chunker_for_mime
from library.extraction.apply import apply_extraction, flag_textless_document
from library.extraction.repair import maybe_repair_extraction
from library.households import erase as household_erase
from library.households import export as household_export
from library.markdown.apply import apply_markdown
from library.matter_classifier import PROMPT_VERSION as MATTER_CLASSIFIER_PROMPT_VERSION
from library.matter_classifier import apply_matter_classification
from library.models import (
    Document,
    DocumentChunk,
    DocumentStatus,
    HeldEmail,
    Household,
    HouseholdExport,
    IngestionEvent,
    ReviewStatus,
)
from library.notifications import (
    dispatch_document_completion,
    dispatch_document_notification,
)
from library.ocr import router as ocr_router
from library.schemas import NotificationEvent
from library.storage import derived_dir, path_for
from library.storage import remove as remove_stored_files
from library.tenancy import (
    HouseholdErasingError,
    current_household,
    get_in_household,
    household_context,
    no_household_session,
    system_session,
    system_sessionmaker,
)

logger = logging.getLogger(__name__)

# Next status in the happy path; INDEXED and FAILED are terminal.
#
# A document's status names the stage it has *entered*, never one it finished:
# ``advance_pipeline`` commits the transition (so the SSE stream can show "now
# doing X") before running that stage's hook. Reading a status as "this stage is
# done" and jumping straight to ``_NEXT_STATUS`` would silently skip the work of
# a stage a crashed worker never completed — see ``advance_pipeline``.
_NEXT_STATUS: dict[DocumentStatus, DocumentStatus] = {
    DocumentStatus.RECEIVED: DocumentStatus.OCR,
    DocumentStatus.OCR: DocumentStatus.EXTRACT,
    DocumentStatus.EXTRACT: DocumentStatus.MARKDOWN,
    DocumentStatus.MARKDOWN: DocumentStatus.EMBED,
    DocumentStatus.EMBED: DocumentStatus.INDEXED,
}

_TERMINAL_STATUSES: frozenset[DocumentStatus] = frozenset(
    {DocumentStatus.INDEXED, DocumentStatus.FAILED}
)


def procrastinate_conninfo(database_url: str) -> str:
    """Translate a SQLAlchemy asyncpg URL into a libpq URL for psycopg."""
    return database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


# Postgres NOTIFY channel the SSE endpoint (``library.api.events``) listens on.
# The worker emits on it as documents move through the pipeline; the payload is
# a compact JSON object kept well under Postgres's 8 kB NOTIFY limit.
EVENTS_CHANNEL = "library_doc_events"


async def notify_document_event(
    session_factory: async_sessionmaker[AsyncSession],
    document_id: int,
    event: str,
    status: str,
    *,
    household_id: int,
    title: str | None = None,
) -> None:
    """Best-effort Postgres NOTIFY so the SSE endpoint can push live updates.

    The payload names the document's household: a NOTIFY reaches every
    listener, and the api's broker (``library.events_broker``) gives it only
    to the streams of that household.

    Runs on its own short-lived session, fully decoupled from the pipeline's
    unit of work: a NOTIFY failure is isolated to this session (the ``async
    with`` rolls it back on error) and can never strand a document or fail the
    job — any error is logged and swallowed, mirroring the thumbnail-defer
    guard. Crosses the worker→api process boundary via Postgres itself.
    """
    payload = json.dumps(
        {
            "document_id": document_id,
            "household_id": household_id,
            "event": event,
            "status": status,
            "title": title,
        }
    )
    try:
        async with session_factory() as session:
            await session.execute(
                sql_text("SELECT pg_notify(:channel, :payload)"),
                {"channel": EVENTS_CHANNEL, "payload": payload},
            )
            await session.commit()
    except Exception:
        logger.warning(
            "could not emit %s NOTIFY for document %s; continuing",
            event,
            document_id,
            exc_info=True,
        )


job_app: App = App(
    connector=PsycopgConnector(conninfo=procrastinate_conninfo(get_settings().database_url))
)


class JobHouseholdMissingError(RuntimeError):
    """A household task's job does not name its household.

    Raised before the job does any work, and not on the transient allowlist:
    the same arguments can never succeed. Queue the work again, which names
    the household (:func:`defer_for_document`).
    """


class HouseholdMismatchError(RuntimeError):
    """A job names one household and the row it acts on belongs to another.

    Raised before the job does any work, and deliberately not on the transient
    allowlist: the same arguments can never succeed, so the job fails at once.
    """


#: The priority of every periodic task: ahead of any household's backlog, so
#: the mail poll and the sweeps run on time however much work is waiting.
PERIODIC_PRIORITY: int = 100

#: The priority of a household's erasure: ahead of every household's work, so
#: an erasure waiting for the household's running jobs is not starved by other
#: households' backlogs. Below :data:`PERIODIC_PRIORITY`.
ERASURE_PRIORITY: int = 50

#: The most waiting jobs a household's backlog counts, so the count stays cheap.
BACKLOG_CAP: int = 1_000_000

#: The priority of the job running in this task, while a household task runs
#: (set by :func:`_household_task`). A follow-up it queues in its own household
#: inherits it, so a document's later stages keep the place its first job had.
_running_job_priority: ContextVar[int | None] = ContextVar(
    "library_running_job_priority", default=None
)

#: A household's waiting jobs. The expression and the ``status`` test match the
#: partial index migration 0062 makes, so the count reads that index. ``CAST``,
#: not ``::type``.
_HOUSEHOLD_BACKLOG = sql_text(
    """
    SELECT count(*) FROM (
        SELECT 1 FROM procrastinate_jobs
        WHERE status = 'todo' AND CAST(args ->> 'household_id' AS bigint) = :household_id
        LIMIT :cap
    ) AS waiting
    """
)


async def household_backlog(household_id: int, session: AsyncSession | None = None) -> int:
    """How many of ``household_id``'s jobs are waiting, at most :data:`BACKLOG_CAP`.

    Read through ``session`` when given (a CLI command's own connection), else
    on a session of the app role in no household: ``procrastinate_jobs`` has
    no row-level security, and the api, which queues most jobs, may not use
    the system role (docs/adr/0002). On the caller's session the count runs
    in a savepoint, so a count that fails rolls back only itself and leaves
    the caller's transaction usable.
    """
    parameters = {"household_id": household_id, "cap": BACKLOG_CAP}
    if session is not None:
        async with session.begin_nested():
            return int((await session.execute(_HOUSEHOLD_BACKLOG, parameters)).scalar_one())
    async with no_household_session() as own:
        return int((await own.execute(_HOUSEHOLD_BACKLOG, parameters)).scalar_one())


async def job_priority(
    task: Task[Any, Any, Any],
    *,
    household_id: int | None,
    options: dict[str, Any] | None = None,
    session: AsyncSession | None = None,
) -> int | None:
    """The priority a job of ``task`` gets, or ``None`` to keep the task's own.

    Procrastinate runs the highest priority first, and the oldest job first
    within one priority. So that one household's backlog cannot hold up
    another's work, a household's job gets minus the number of its jobs
    already waiting: a household with nothing waiting goes first. In order:

    * a priority in ``options`` is kept (``None``);
    * a task that declares a priority of its own keeps it (``None``): the
      periodic tasks and the erasure;
    * a job in no household keeps the default (``None``);
    * a follow-up queued by a household task in its own household inherits
      the running job's priority;
    * else minus the household's backlog (:func:`household_backlog`).

    Ranking is best-effort: a backlog that cannot be read is logged and the
    job keeps the default priority, because a failed count must never stop
    work from being queued.
    """
    if options is not None and options.get("priority") is not None:
        return None
    if task.priority != DEFAULT_PRIORITY or household_id is None:
        return None
    inherited = _running_job_priority.get()
    if inherited is not None and household_id == current_household.get():
        return inherited
    try:
        backlog = await household_backlog(household_id, session)
    except Exception as error:
        # The type only, as elsewhere: a database error's text can quote arguments.
        logger.warning(
            "could not read household %s's job backlog (%s); queueing %s at the default priority",
            household_id,
            type(error).__name__,
            task.name,
        )
        return None
    return -backlog


async def defer_in_household(
    task: Task[Any, Any, Any],
    *,
    household_id: int | None,
    options: dict[str, Any] | None = None,
    session: AsyncSession | None = None,
    **task_kwargs: Any,
) -> int:
    """Queue ``task`` with ``household_id`` among its arguments; the job id.

    The one place a job is queued, so every job that acts on a household's
    data names it. ``None`` leaves the argument out, which only a system task
    (one that takes no household) should: a household task queued so fails at
    once with :class:`JobHouseholdMissingError` (migration 0082). That is what
    :func:`defer_for_document` does for a document that is gone. ``options``
    are Procrastinate's ``configure`` options (a lock, a queueing lock, a
    delay, a priority). Unless they or the task name a
    priority, the job's comes from :func:`job_priority`, read through
    ``session`` when given. :func:`defer_for_document` is the usual way in.
    """
    priority = await job_priority(task, household_id=household_id, options=options, session=session)
    if priority is not None and priority != task.priority:
        options = {**(options or {}), "priority": priority}
    if household_id is not None:
        task_kwargs["household_id"] = household_id
    # Without options, the task's own ``defer_async``, which tests replace to make queueing fail.
    deferrer = task.configure(**options) if options else task
    return await deferrer.defer_async(**task_kwargs)


async def _household_of(statement: Select[tuple[int]], session: AsyncSession | None) -> int | None:
    """Run a one-value household lookup on ``session``, or on a system session."""
    if session is not None:
        return (await session.execute(statement)).scalar_one_or_none()
    async with system_session() as system:
        return (await system.execute(statement)).scalar_one_or_none()


def _document_household(document_id: int) -> Select[tuple[int]]:
    return select(Document.household_id).where(Document.id == document_id)


async def defer_for_document(
    task: Task[Any, Any, Any],
    *,
    document_id: int,
    household_id: int | None = None,
    session: AsyncSession | None = None,
    **task_kwargs: Any,
) -> int:
    """Queue a job on one document, in the document's household; the job id.

    The household is ``household_id`` when given, else the current household
    (a request's, or the job's that queues a follow-up), else the document's
    own, read through ``session`` when given (the caller's own connection,
    which a CLI command must use) or a system session. A document that does not
    exist queues the job without a household, and the job then fails at once
    (:class:`JobHouseholdMissingError`), as a job for a missing document failed.
    """
    if household_id is None:
        household_id = current_household.get()
    if household_id is None:
        household_id = await _household_of(_document_household(document_id), session)
        if household_id is None:
            logger.warning("queueing %s for missing document %s", task.name, document_id)
    return await defer_in_household(
        task, household_id=household_id, session=session, document_id=document_id, **task_kwargs
    )


@asynccontextmanager
async def _in_household_of(
    task: str, what: str, row_id: int, statement: Select[tuple[int]], household_id: int
) -> AsyncIterator[None]:
    """Run a job's body in its household, once the row it acts on is found there.

    One system-role session reads the row's household. A job that names
    another household raises :class:`HouseholdMismatchError`, and one whose
    household is being erased raises
    :class:`~library.tenancy.HouseholdErasingError`, before doing anything. A
    row that is gone leaves the body to fail or skip as it always has, in the
    job's household.
    """
    async with system_session() as system:
        actual = await _household_of(statement, system)
        erasing = (
            await system.execute(select(Household.erasing_at).where(Household.id == household_id))
        ).scalar_one_or_none() is not None
    if actual is not None and household_id != actual:
        logger.error(
            "%s: job for %s %s names household %s, but it belongs to household %s; not processing",
            task,
            what,
            row_id,
            household_id,
            actual,
        )
        raise HouseholdMismatchError(
            f"{what} {row_id} belongs to household {actual}, not {household_id}"
        )
    if erasing:
        logger.warning(
            "%s: household %s is being erased; not processing %s %s",
            task,
            household_id,
            what,
            row_id,
        )
        raise HouseholdErasingError(household_id)
    with household_context(household_id):
        yield


def _in_household_of_document(
    task: str, document_id: int, household_id: int
) -> AbstractAsyncContextManager[None]:
    return _in_household_of(
        task, "document", document_id, _document_household(document_id), household_id
    )


_HouseholdTaskBody = Callable[..., Coroutine[Any, Any, None]]


def _job_arguments(kwargs: dict[str, Any]) -> str:
    """A job's arguments for a log line: ids only, which is all a household task takes."""
    return ", ".join(f"{key}={value}" for key, value in sorted(kwargs.items()))


def _household_task(
    *, name: str, retry: RetryStrategy | bool = False
) -> Callable[[_HouseholdTaskBody], Task[Any, Any, Any]]:
    """Register a household task: it needs its household; its follow-ups inherit its priority.

    A call without ``household_id`` raises :class:`JobHouseholdMissingError`
    before the body runs.

    Procrastinate hands a task its job (and so the job's priority) only when it
    is registered with ``pass_context``. This registers the body that way and
    keeps the body's own signature: the worker's call carries the
    :class:`~procrastinate.JobContext` first, which sets
    :data:`_running_job_priority` while the body runs, and a direct call (a
    test's) carries none and sets nothing.
    """

    def register(body: _HouseholdTaskBody) -> Task[Any, Any, Any]:
        @functools.wraps(body)
        async def run(*args: Any, **kwargs: Any) -> None:
            priority: int | None = None
            if args and isinstance(args[0], JobContext):
                job = args[0].job
                priority = job.priority if job is not None else None
                args = args[1:]
            if kwargs.get("household_id") is None:
                logger.error(
                    "%s: job %s names no household; not processing", name, _job_arguments(kwargs)
                )
                raise JobHouseholdMissingError(
                    f"{name}: the job names no household ({_job_arguments(kwargs)}); "
                    "queue the work again"
                )
            token = _running_job_priority.set(priority)
            try:
                await body(*args, **kwargs)
            finally:
                _running_job_priority.reset(token)

        task = job_app.task(name=name, retry=retry, pass_context=True)(run)
        return cast(Task[Any, Any, Any], task)

    return register


#: Exception classes that mean "try again", never "this input is wrong".
#:
#: An allowlist by construction — see the module docstring. Every entry is a
#: failure of a *dependency* (network, rate limit, upstream 5xx, a dropped
#: Postgres connection), so the same job with the same arguments can succeed
#: unchanged a minute later. Anything absent from this tuple fails on the first
#: attempt.
TRANSIENT_EXCEPTIONS: tuple[type[Exception], ...] = (
    # Anthropic: connection loss, rate limiting, upstream 5xx, and timeouts.
    # Deliberately not APIStatusError wholesale — that covers 4xx too, and a 400
    # for a malformed request or a 401 for a bad key will never succeed on retry.
    anthropic.APIConnectionError,
    anthropic.APITimeoutError,
    anthropic.RateLimitError,
    anthropic.InternalServerError,
    # httpx transport-level failures (the embedder client, IMAP-over-HTTP paths).
    # TransportError is the base of ConnectError/ReadTimeout/etc; HTTPStatusError
    # is NOT a subclass of it, so a 4xx response still fails fast.
    httpx.TransportError,
    # Postgres. OperationalError is a dropped/reset connection, a deadlock or a
    # failover window; InterfaceError is a connection-level fault from the
    # driver. Both are transient.
    #
    # Deliberately NOT DBAPIError, which the plan proposed: it is the *parent*
    # of IntegrityError, DataError, ProgrammingError and NotSupportedError, so
    # allowlisting it would retry constraint violations and SQL bugs — the exact
    # deterministic failures an allowlist exists to exclude. Caught by
    # test_transient_allowlist_excludes_deterministic_failures.
    OperationalError,
    InterfaceError,
    # The local embedder container being unreachable or still loading bge-m3.
    EmbeddingError,
)

#: The retry policy shared by every task that can fail transiently.
#:
#: Exponential backoff, so a rate limit or a restarting dependency is given
#: progressively longer to recover instead of being hammered: attempts land at
#: roughly 4s, 8s, 16s, 32s. Five attempts spans ~1 minute, which comfortably
#: covers a container restart or a failover without letting a genuinely broken
#: dependency keep a job alive for hours.
TRANSIENT_RETRY: RetryStrategy = RetryStrategy(
    max_attempts=5,
    exponential_wait=4,
    retry_exceptions=TRANSIENT_EXCEPTIONS,
)


async def run_ocr(session: AsyncSession, document: Document) -> None:
    """OCR stage: route to the right engine, persist results, record an event.

    The routed OCR work is CPU-bound and subprocess-heavy, so it runs in a
    thread (``asyncio.to_thread``) to keep the async worker responsive. On
    success the document gains ``ocr_text``/``ocr_confidence``/``page_count``/
    ``searchable_pdf`` and an ``ocr_completed`` event; on failure an
    ``ocr_failed`` event is committed and the error re-raised (the pipeline's
    generic failure handling then marks the document failed).
    """
    original_path = path_for(document.sha256, household_id=document.household_id)
    derived = derived_dir(document.sha256, household_id=document.household_id)
    try:
        result = await asyncio.to_thread(ocr_router.run_ocr, document, original_path, derived)
    except Exception as exc:
        session.add(
            IngestionEvent(
                document_id=document.id,
                event="ocr_failed",
                detail={"error": str(exc)},
            )
        )
        await session.commit()
        raise
    document.ocr_text = result.text or None
    document.ocr_confidence = result.confidence
    document.page_count = result.pages
    document.searchable_pdf = result.searchable_pdf is not None
    detail: dict[str, object] = {
        "engine": result.engine,
        "confidence": result.confidence,
        "pages": result.pages,
        "characters": len(result.text),
    }
    if result.gate is not None:
        # The confidence gate retried via the photo path: record both raw
        # confidences (incomparable scales; `engine` names the kept one).
        detail["gate"] = {
            "tesseract_confidence": result.gate.tesseract_confidence,
            "rapidocr_confidence": result.gate.rapidocr_confidence,
        }
    session.add(
        IngestionEvent(
            document_id=document.id,
            event="ocr_completed",
            detail=detail,
        )
    )
    # A document with no text still reaches `indexed` — that invariant is
    # deliberate — but it is invisible to search and to Ask, so it must not pass
    # silently. Flag it here rather than relying on extraction's validation:
    # extraction skips `input_unusable` for exactly this document, and every
    # skip path returns before validation runs.
    if flag_textless_document(document):
        session.add(
            IngestionEvent(
                document_id=document.id,
                event="ocr_empty",
                detail={"engine": result.engine, "pages": result.pages},
            )
        )
        logger.warning(
            "OCR produced no text for document %s (engine=%s); flagged for review",
            document.id,
            result.engine,
        )
    await session.commit()
    logger.info(
        "OCR completed for document %s: engine=%s confidence=%s pages=%s chars=%s",
        document.id,
        result.engine,
        result.confidence,
        result.pages,
        len(result.text),
    )


async def run_extraction(session: AsyncSession, document: Document) -> None:
    """Extraction stage: Claude metadata extraction (best-effort, never raises).

    Skips/failures are recorded as ingestion events and the pipeline
    continues — extraction must not stop a document from reaching
    ``indexed`` (it stays searchable by OCR text either way).

    Re-runnable, and *guarded*: a resume re-enters this hook, so
    ``apply_extraction``'s ``already_extracted`` check (current
    ``PROMPT_VERSION`` stamped on ``extra["extraction"]``) is what keeps a
    resume from paying twice for an extraction that already finished.
    """
    await apply_extraction(session, document, get_settings())


async def run_markdown(session: AsyncSession, document: Document) -> None:
    """Markdown stage: Claude vision per-page markdown (best-effort, never raises).

    After the markdown layer is written, the fill-only extraction repair pass
    (``library.extraction.repair``) gets one look at ``pages_markdown`` to fill
    a missing date/sender the extract stage left behind. Also best-effort: it
    records its own completed/skipped event and never raises.

    Both halves are guarded against a resume re-spending on work that already
    finished: ``already_generated`` for the vision pass, ``already_repaired``
    for the repair pass.
    """
    settings = get_settings()
    await apply_markdown(session, document, settings)
    await maybe_repair_extraction(session, document, settings)


def compose_context_header(document: Document) -> str:
    """The document-identity line prepended to every chunk before embedding.

    ``sender · date · kind · title``, omitting whatever the document lacks. A
    chunk reading only ``Bedrag EUR 0,00`` otherwise carries no trace of who
    sent it, when, or what it is, so a question naming any of those cannot
    match it on meaning (finding #6).

    Returns ``""`` for a document with none of the four — the caller must then
    embed the bare text rather than a leading blank line.

    Safe to read these attributes here: ``sender`` and ``kind`` are
    ``lazy="selectin"`` and ``get_sessionmaker()`` sets ``expire_on_commit=
    False``, so they survive the commits ``_record_embed_event`` performs.
    Verified by execution, not assumed — do not "defensively" re-fetch.
    """
    parts = (
        document.sender.name if document.sender else None,
        document.document_date.isoformat() if document.document_date else None,
        document.kind.slug if document.kind else None,
        document.title,
    )
    return " · ".join(part for part in parts if part)


async def _record_embed_event(
    session: AsyncSession, document: Document, event: str, detail: dict[str, object]
) -> None:
    session.add(IngestionEvent(document_id=document.id, event=event, detail=detail))
    await session.commit()


async def run_embed(session: AsyncSession, document: Document) -> None:
    """Embedding stage: chunk OCR text and store vectors (best-effort).

    Like extraction, embedding must never stop a document reaching
    ``indexed``: when disabled, textless, or the embedder is unreachable, the
    reason is recorded as an event and swallowed. Re-running replaces the
    document's existing chunks (idempotent re-embed).
    """
    settings = get_settings()
    if not settings.embedding_enabled:
        await _record_embed_event(session, document, "embedding_skipped", {"reason": "disabled"})
        return

    pages = await load_pages(session, document.id)

    chunker = chunker_for_mime(document.mime_type)
    chunk_records: list[tuple[str, int | None]] = []
    if pages:
        for page in pages:
            for piece in chunker(
                page.markdown,
                max_chars=settings.embedding_chunk_chars,
                overlap=settings.embedding_chunk_overlap,
            ):
                chunk_records.append((piece, page.page_number))
    else:
        for piece in chunker(
            document.ocr_text or "",
            max_chars=settings.embedding_chunk_chars,
            overlap=settings.embedding_chunk_overlap,
        ):
            chunk_records.append((piece, None))

    comments = await load_comments(session, document.id, newest_first=False)
    # One chunk per comment (never sub-chunked), framed to carry the date so
    # the text itself explains when it was written.
    comment_records: list[tuple[str, int]] = [
        (f"User comment ({comment.created_at.date().isoformat()}): {comment.body}", comment.id)
        for comment in comments
    ]

    if not chunk_records and not comment_records:
        await _record_embed_event(session, document, "embedding_skipped", {"reason": "no_text"})
        return

    # The header is embedded WITH each chunk but stored beside it, so retrieval
    # matches on document identity while Ask's excerpt stays the raw passage.
    context_header = compose_context_header(document)
    texts = [text for text, _ in chunk_records] + [text for text, _ in comment_records]
    embed_inputs = [f"{context_header}\n\n{text}" if context_header else text for text in texts]
    try:
        vectors = await embed_texts(embed_inputs, settings=settings)
    except EmbeddingError as exc:
        await _record_embed_event(
            session, document, "embedding_failed", {"error": str(exc), "chunks": len(texts)}
        )
        return

    content_vectors = vectors[: len(chunk_records)]
    comment_vectors = vectors[len(chunk_records) :]

    await session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document.id))
    for index, ((text, page_number), vector) in enumerate(
        zip(chunk_records, content_vectors, strict=True), start=1
    ):
        session.add(
            DocumentChunk(
                document_id=document.id,
                chunk_index=index,
                page_number=page_number,
                text=text,
                context_header=context_header or None,
                embedding=vector,
                comment_id=None,
            )
        )
    for offset, ((text, comment_id), vector) in enumerate(
        zip(comment_records, comment_vectors, strict=True), start=1
    ):
        session.add(
            DocumentChunk(
                document_id=document.id,
                chunk_index=len(chunk_records) + offset,
                page_number=None,
                text=text,
                context_header=context_header or None,
                embedding=vector,
                comment_id=comment_id,
            )
        )
    await _record_embed_event(
        session,
        document,
        "embedded",
        {"chunks": len(texts), "model": settings.embedding_model_name, "page_aware": bool(pages)},
    )
    logger.info(
        "embedded document %s into %s chunks (page_aware=%s, comments=%s)",
        document.id,
        len(texts),
        bool(pages),
        len(comment_records),
    )


async def _defer_best_effort(
    session: AsyncSession,
    document_id: int,
    task: str,
    defer: Callable[[], Awaitable[object]],
) -> None:
    """Queue a best-effort follow-up job; make a lost defer durable if it fails.

    These deferrals are correctly best-effort — the document's own work is
    already committed and a queue hiccup must never strand it in ``failed``. But
    a ``logger.warning`` is not a record: logs rotate, nobody greps them, and
    the *observable* result was a document that quietly never got its thumbnail
    or its matter classification — the two deferrals that take this path — with
    nothing on the document to say so. The retry policy does not help here — the job never got
    queued, so there is nothing to retry.

    So the failure is also written as a ``job_defer_failed`` ingestion event,
    which surfaces on the document's own timeline and is queryable. Committing
    the event is itself wrapped: recording a loss must not become a second,
    larger loss by failing the document.
    """
    try:
        await defer()
        return
    except Exception as exc:
        logger.warning(
            "could not queue %s for document %s; continuing",
            task,
            document_id,
            exc_info=True,
        )
        deferral_error = str(exc)

    try:
        session.add(
            IngestionEvent(
                document_id=document_id,
                event="job_defer_failed",
                detail={"task": task, "error": deferral_error},
            )
        )
        await session.commit()
    except Exception:
        logger.warning(
            "could not record job_defer_failed for document %s task %s",
            document_id,
            task,
            exc_info=True,
        )


async def _run_stage_hook(
    session: AsyncSession, document: Document, status: DocumentStatus
) -> None:
    """Run the work associated with having entered the given status."""
    if status is DocumentStatus.OCR:
        await run_ocr(session, document)
        # Thumbnail rendering needs nothing from extraction (and the HEIC
        # conversion already exists from ingest), so once OCR has finished
        # it runs as a separate job, in parallel with the extract stage.
        # Best-effort: OCR results are already committed, and a transient
        # queue error here must not strand the document in ``failed``.
        await _defer_best_effort(
            session,
            document.id,
            "thumbnail",
            lambda: defer_for_document(
                generate_thumbnail, document_id=document.id, household_id=document.household_id
            ),
        )
    elif status is DocumentStatus.EXTRACT:
        await run_extraction(session, document)
        # Matter classification reads the title/summary/sender extraction just
        # set, but needs nothing else, so it runs as its own best-effort job in
        # parallel with the later stages (it sees the committed extraction once
        # this pipeline transaction lands). A transient queue error here must
        # not strand the document in ``failed``. ``skip_if_classified`` makes
        # the deferred job a no-op when a resume re-defers it for a document
        # the first job already classified — see the task's docstring.
        await _defer_best_effort(
            session,
            document.id,
            "matter classification",
            lambda: defer_for_document(
                classify_document_matters,
                document_id=document.id,
                household_id=document.household_id,
                skip_if_classified=True,
            ),
        )
    elif status is DocumentStatus.MARKDOWN:
        await run_markdown(session, document)
    elif status is DocumentStatus.EMBED:
        await run_embed(session, document)


async def advance_pipeline(
    session_factory: async_sessionmaker[AsyncSession], document_id: int
) -> None:
    """Advance a document through the status lifecycle until indexed.

    Resumes from the document's current status, so re-running on an already
    indexed (or failed) document is a no-op. A resume *re-runs* the stage the
    document is sitting in before advancing past it: the status records the
    stage that was **entered**, not one that finished (the transition is
    committed and NOTIFYd before the hook runs), so a worker killed mid-hook
    leaves the work undone — skipping ahead would, for example, drive a document
    killed inside OCR to ``indexed`` with ``ocr_text`` still NULL. Every stage
    hook is idempotent, so redoing one is safe.

    Redoing one is also *cheap*, but only because each billed hook carries its
    own completion guard. The status is committed at the top of the loop and the
    hook runs after it, so a hook's own results land while the status still
    names that stage: a kill in the window between "hook committed" and "next
    iteration committed the advance" leaves a finished stage looking exactly
    like an interrupted one. The stage's own durable evidence — not the status —
    is what tells them apart: ``already_extracted``
    (``extra["extraction"]["prompt_version"]``), ``already_generated``
    (a ``markdown_completed`` event at the current prompt version),
    ``already_repaired``, and ``skip_if_classified`` on the deferred
    matter-classification job. OCR and embedding are unguarded on purpose —
    local CPU and a local sidecar, no per-call billing.

    Any exception marks the document failed, records a ``failed`` event, and
    re-raises so the job is also marked failed in Procrastinate.
    """
    async with session_factory() as session:
        document = await get_in_household(session, Document, document_id)
        if document is None:
            raise ValueError(f"document {document_id} not found")
        if document.status in _TERMINAL_STATUSES:
            logger.info("document %s already %s; nothing to do", document_id, document.status)
            return
        # Read once: the failure path below runs after a rollback, and the
        # events and pushes it sends must still name the household.
        household_id = document.household_id

        try:
            if document.status is not DocumentStatus.RECEIVED:
                # `status` records the stage that was ENTERED, not one that finished:
                # a worker killed inside a hook leaves the status advanced and the
                # work undone. Every stage hook is idempotent (see each run_*
                # docstring), so a resume re-runs the entered stage before advancing
                # past it. Inside the `try` so a failure here marks the document
                # failed exactly as it would on the first pass.
                await _run_stage_hook(session, document, document.status)
            while document.status is not DocumentStatus.INDEXED:
                previous = document.status
                document.status = _NEXT_STATUS[previous]
                session.add(
                    IngestionEvent(
                        document_id=document.id,
                        event="status_changed",
                        detail={"from": previous.value, "to": document.status.value},
                    )
                )
                await session.commit()
                await notify_document_event(
                    session_factory,
                    document.id,
                    "status_changed",
                    document.status.value,
                    household_id=household_id,
                    title=document.title,
                )
                await _run_stage_hook(session, document, document.status)
            # Reached INDEXED: send the owner one completion push (success, or
            # needs-review when extraction flagged the document). Best-effort.
            await dispatch_document_completion(
                session_factory,
                document.id,
                household_id=household_id,
                needs_review=document.review_status == ReviewStatus.NEEDS_REVIEW,
                document_url_base=get_settings().public_base_url,
            )
        except Exception as exc:
            failed_in = document.status
            await session.rollback()
            document.status = DocumentStatus.FAILED
            session.add(
                IngestionEvent(
                    document_id=document.id,
                    event="failed",
                    detail={"error": str(exc), "status": failed_in.value},
                )
            )
            await session.commit()
            await notify_document_event(
                session_factory,
                document.id,
                "failed",
                "failed",
                household_id=household_id,
                title=document.title,
            )
            await dispatch_document_notification(
                session_factory,
                document.id,
                NotificationEvent.PROCESSING_ERROR,
                household_id=household_id,
                document_url_base=get_settings().public_base_url,
            )
            logger.exception("document %s failed during %s", document_id, failed_in.value)
            raise


@_household_task(name="library.jobs.process_document", retry=TRANSIENT_RETRY)
async def process_document(document_id: int, *, household_id: int) -> None:
    """Background task: run the processing pipeline for one document."""
    async with _in_household_of_document("process_document", document_id, household_id):
        await advance_pipeline(get_sessionmaker(), document_id)


async def run_generate_thumbnail(
    session_factory: async_sessionmaker[AsyncSession], document_id: int
) -> None:
    """Render the first-page WebP thumbnail for a document and record an event.

    The artifact lands at ``derived/<sha>/thumb.webp``; its existence is the
    only thumbnail marker (no database column). Types without a visual
    (plain text) record a ``thumbnail_skipped`` event instead.
    """
    async with session_factory() as session:
        document = await get_in_household(session, Document, document_id)
        if document is None:
            raise ValueError(f"document {document_id} not found")
        target = await asyncio.to_thread(
            thumbnails.render_thumbnail,
            document.mime_type,
            path_for(document.sha256, household_id=document.household_id),
            derived_dir(document.sha256, household_id=document.household_id),
        )
        if target is None:
            event = "thumbnail_skipped"
            detail = {"reason": "unsupported_mime", "mime_type": document.mime_type}
        else:
            event = "thumbnail_generated"
            detail = {"artifact": target.name}
        session.add(IngestionEvent(document_id=document.id, event=event, detail=detail))
        await session.commit()
        logger.info("thumbnail %s for document %s", event, document_id)


@_household_task(name="library.jobs.generate_thumbnail")
async def generate_thumbnail(document_id: int, *, household_id: int) -> None:
    """Background task: render the first-page thumbnail for one document.

    Deferred by the pipeline after OCR completes; safe to re-run (the
    artifact is simply rewritten).
    """
    async with _in_household_of_document("generate_thumbnail", document_id, household_id):
        await run_generate_thumbnail(get_sessionmaker(), document_id)


@_household_task(name="library.jobs.extract_document", retry=TRANSIENT_RETRY)
async def extract_document(document_id: int, *, household_id: int) -> None:
    """Background task: (re-)run metadata extraction for one document.

    Deferred manually (e.g. after a prompt upgrade) — independent of the
    pipeline status, so it also works on already-indexed documents.
    Re-extraction overwrites extraction-owned fields but honours
    ``extra["user_edited_fields"]`` and never removes tags. ``force=True``:
    every caller of this task is asking for a re-run *on purpose* (a re-extract
    button, an edited note body, a prompt upgrade), so the pipeline-only
    ``already_extracted`` guard is bypassed here.
    """
    async with (
        _in_household_of_document("extract_document", document_id, household_id),
        get_sessionmaker()() as session,
    ):
        document = await get_in_household(session, Document, document_id)
        if document is None:
            raise ValueError(f"document {document_id} not found")
        await apply_extraction(session, document, get_settings(), force=True)


@_household_task(name="library.jobs.classify_document_matters", retry=TRANSIENT_RETRY)
async def classify_document_matters(
    document_id: int,
    replace: bool = False,
    skip_if_classified: bool = False,
    *,
    household_id: int,
) -> None:
    """Background task: auto-file one document into business matters.

    Deferred at ingest (right after extraction, ``replace=False`` so it can only
    add) and by the ``sweep-matters`` CLI. With ``replace=True`` (the
    ``--reclassify`` sweep) it re-files from scratch, replacing auto-assigned
    matters. Either way it honours ``extra["user_edited_fields"]`` and works on
    already-indexed documents.

    ``skip_if_classified=True`` (the pipeline's defer, never the CLI's) skips
    the billed call when ``extra["matter_classification"]`` is already stamped
    with the current classifier prompt version. This is the *defer side* of the
    resume guard: a pipeline resumed in the window after the extract hook
    finished re-defers this job, and merge mode would then pay for a prediction
    whose matters are all already attached. The guard lives here rather than in
    ``apply_matter_classification`` because ``sweep-matters --all`` re-runs
    merge mode over already-classified documents *by design* (to pick up a new
    or re-hinted matter) — guarding the classifier itself would silently break
    that. Evaluated when the job runs, not when it is deferred, so a duplicate
    job queued behind the original still sees the original's stamp.
    """
    async with (
        _in_household_of_document("classify_document_matters", document_id, household_id),
        get_sessionmaker()() as session,
    ):
        document = await get_in_household(session, Document, document_id)
        if document is None:
            raise ValueError(f"document {document_id} not found")
        if skip_if_classified:
            previous = document.extra.get("matter_classification")
            if (
                isinstance(previous, dict)
                and previous.get("prompt_version") == MATTER_CLASSIFIER_PROMPT_VERSION
            ):
                logger.info(
                    "matter-classify: document %s already classified at %s; skipping",
                    document_id,
                    MATTER_CLASSIFIER_PROMPT_VERSION,
                )
                return
        await apply_matter_classification(session, document, get_settings(), replace=replace)
        await session.commit()


@_household_task(name="library.jobs.embed_document", retry=TRANSIENT_RETRY)
async def embed_document(document_id: int, *, household_id: int) -> None:
    """Background task: (re-)embed one document, independent of pipeline status.

    Deferred by the backfill CLI to populate chunks for documents indexed
    before the embedding stage existed. Best-effort and idempotent (replaces
    any existing chunks); works on already-indexed documents.
    """
    async with (
        _in_household_of_document("embed_document", document_id, household_id),
        get_sessionmaker()() as session,
    ):
        document = await get_in_household(session, Document, document_id)
        if document is None:
            raise ValueError(f"document {document_id} not found")
        await run_embed(session, document)


@_household_task(name="library.jobs.markdown_document", retry=TRANSIENT_RETRY)
async def markdown_document(document_id: int, *, household_id: int) -> None:
    """Background task: (re-)generate markdown for one document, then re-embed.

    Deferred by the backfill CLI (and after a prompt upgrade), independent of
    pipeline status. Best-effort and idempotent (replaces a document's pages
    and, via run_embed, its chunks). ``force=True``: a caller who defers this
    task wants the pages regenerated, so the pipeline-only ``already_generated``
    guard is bypassed. Like the pipeline stage, it runs the fill-only extraction
    repair pass after the markdown layer is written; the repair's
    ``already_repaired`` guard keeps re-runs from re-spending *there*.
    """
    async with (
        _in_household_of_document("markdown_document", document_id, household_id),
        get_sessionmaker()() as session,
    ):
        document = await get_in_household(session, Document, document_id)
        if document is None:
            raise ValueError(f"document {document_id} not found")
        settings = get_settings()
        await apply_markdown(session, document, settings, force=True)
        await maybe_repair_extraction(session, document, settings)
        await run_embed(session, document)


def _every_n_minutes_cron(minutes: int) -> str:
    """A cron expression firing every ``minutes`` minutes.

    Cron steps live in the minute field (0-59), so the value is clamped
    to 1-59; a disabled feature (``minutes <= 0``) still ticks every minute
    and no-ops in its task body rather than warranting a second schedule shape.
    """
    return f"*/{min(max(minutes, 1), 59)} * * * *"


def email_poll_cron(minutes: int) -> str:
    """Cron expression for the email poller: every ``minutes`` minutes."""
    return _every_n_minutes_cron(minutes)


def sweep_cron(minutes: int) -> str:
    """Cron expression for the stalled-job sweeper: every ``minutes`` minutes."""
    return _every_n_minutes_cron(minutes)


@job_app.periodic(cron=sweep_cron(get_settings().stalled_job_sweep_minutes))
@job_app.task(name="library.jobs.sweep_stalled_jobs", priority=PERIODIC_PRIORITY)
async def sweep_stalled_jobs(timestamp: int) -> None:
    """Periodic task: re-enqueue ``process_document`` jobs stranded by a crash.

    A hard-killed worker (OOM/SIGKILL/host crash/redeploy mid-stage) never runs
    ``advance_pipeline``'s failure handler, so its in-flight job stays in
    ``doing`` and the document is stuck in a non-terminal status with no
    re-queue. This finds such jobs by a stale worker heartbeat
    (``stalled_job_heartbeat_seconds``, kept well above Procrastinate's ~10 s
    heartbeat so a live worker mid-OCR is never swept) and retries each; the
    pipeline then resumes idempotently from the stranded status. Instant no-op
    when ``stalled_job_sweep_minutes`` is 0 (the schedule still ticks).

    Depends on ``stalled_worker_prune_seconds``: ``get_stalled_jobs`` can only
    see a stranded job while its dead worker's row still exists. Procrastinate
    prunes worker rows at the next worker startup, so that prune timeout is set
    high (24 h) in ``library.worker`` — otherwise a redeploy could delete the
    crashed worker's row before this sweep ever runs, hiding the job forever.
    """
    settings = get_settings()
    if settings.stalled_job_sweep_minutes <= 0:
        return
    manager = job_app.job_manager
    stalled = await manager.get_stalled_jobs(
        task_name="library.jobs.process_document",
        seconds_since_heartbeat=settings.stalled_job_heartbeat_seconds,
    )
    recovered = 0
    for job in stalled:
        await manager.retry_job(job)
        recovered += 1
    if recovered:
        logger.warning(
            "sweep_stalled_jobs (scheduled for %s): re-enqueued %s stalled process_document job(s)",
            timestamp,
            recovered,
        )


@job_app.periodic(cron="*/5 * * * *")
@job_app.task(name="library.jobs.sweep_llm_reservations", priority=PERIODIC_PRIORITY)
async def sweep_llm_reservations(timestamp: int) -> None:
    """Periodic task: charge AI spend reservations no call settled their estimate.

    A worker killed mid-call, or a settle that could not be written, leaves its
    ``llm_spend`` row ``reserved``. Each tick settles every reservation older
    than ``metering.RESERVATION_TTL`` (36 minutes, longer than any call can
    run) at its estimate, marked ``estimated``, in every household, on the
    system role (docs/llm-backends.md §9.2): the call may well have been
    billed, so it keeps counting against the cap and the daily budgets. A call
    that does answer after that still settles its row at its real cost.
    """
    from library.llm.metering import settle_stale_reservations

    charged = await settle_stale_reservations()
    if charged:
        logger.warning(
            "sweep_llm_reservations (scheduled for %s): charged %s stale reservation(s) "
            "their estimate",
            timestamp,
            charged,
        )


@job_app.periodic(cron="17 3 * * *")
@job_app.task(name="library.jobs.backfill_budget_skipped", priority=PERIODIC_PRIORITY)
async def backfill_budget_skipped(timestamp: int) -> None:
    """Daily task: re-enqueue documents whose LLM metadata was skipped by budget.

    A burst can exhaust the per-day extraction/markdown budget, leaving documents
    ``indexed`` but without LLM metadata (an ``extraction_skipped`` /
    ``markdown_skipped`` event with ``reason: budget``). The budget resets daily,
    so this runs in the small hours and re-enqueues those documents, and those a
    household's monthly AI cap skipped (``reason: household_budget``) once that
    household is under its cap again — reusing the
    same ``extract_document`` + ``markdown_document`` path as the backfill CLI, so
    it honours ``extra["user_edited_fields"]`` and re-checks the budget itself.
    A matter classification the cap skipped is re-queued on its own
    (``classify_document_matters``) once the household is under its cap. Facet
    labelling and the fill-only repair are not: they have no job of their own,
    and re-running them means re-paying the extraction or markdown they follow
    (docs/llm-backends.md §9.3).
    Opt-in: instant no-op unless ``budget_backfill_enabled`` is set (it spends).
    """
    settings = get_settings()
    if not settings.budget_backfill_enabled:
        return
    # Imported lazily: budget_backfill only needs models, but keeping the import
    # local mirrors poll_email_inbox and avoids widening this module's import at
    # start-up for an opt-in feature.
    from library.budget_backfill import budget_skipped_documents, cap_skipped_matter_documents

    # Across every household, so on the system role; each document's jobs
    # carry its own household.
    async with system_session() as session:
        documents = await budget_skipped_documents(session)
        matters = await cap_skipped_matter_documents(session)
    for document_id, household_id in documents:
        for task in (extract_document, markdown_document):
            await defer_for_document(task, document_id=document_id, household_id=household_id)
    for document_id, household_id in matters:
        await defer_for_document(
            classify_document_matters,
            document_id=document_id,
            household_id=household_id,
            skip_if_classified=True,
        )
    if matters:
        logger.info(
            "backfill_budget_skipped (scheduled for %s): re-enqueued matter classification "
            "for %s document(s) the household cap skipped",
            timestamp,
            len(matters),
        )
    if documents:
        logger.info(
            "backfill_budget_skipped (scheduled for %s): re-enqueued %s budget-skipped document(s)",
            timestamp,
            len(documents),
        )


@job_app.periodic(cron="41 3 * * *")
@job_app.task(name="library.jobs.purge_deleted_documents", priority=PERIODIC_PRIORITY)
async def purge_deleted_documents(timestamp: int) -> None:
    """Daily task: hard-delete documents soft-deleted longer than the retention
    window — the second half of the Recently-Deleted lifecycle (see
    docs/api.md, "Soft delete").

    Selects documents whose ``deleted_at`` is older than
    ``deleted_retention_days``, deletes their rows (chunks, comments, pages,
    events, note versions, spend lines, and tag/project/matter links all cascade
    at the DB level), then removes their on-disk originals and derived artifacts. Rows are
    committed gone *before* files are unlinked, so an unlink failure leaves at
    worst an orphaned file (harmless, reclaimable) rather than a live row whose
    file has vanished. Kill switch: an instant no-op unless
    ``deleted_purge_enabled`` is set.
    """
    settings = get_settings()
    if not settings.deleted_purge_enabled:
        return
    cutoff = datetime.now(UTC) - timedelta(days=settings.deleted_retention_days)
    # Across every household, so on the system role.
    async with system_session() as session:
        expired = (
            await session.execute(
                select(Document.id, Document.household_id, Document.sha256).where(
                    Document.deleted_at.is_not(None), Document.deleted_at < cutoff
                )
            )
        ).all()
        if not expired:
            return
        await session.execute(delete(Document).where(Document.id.in_([row.id for row in expired])))
        await session.commit()
    # Each household stores its files under its own root, and sha256 is
    # unique within a household, so the files under the row's household and
    # digest belong to exactly the row just deleted: unlink is unconditional.
    # Another household with the same bytes has its own copy, untouched.
    for row in expired:
        remove_stored_files(row.sha256, household_id=row.household_id)
    logger.info(
        "purge_deleted_documents (scheduled for %s): hard-deleted %s expired document(s)",
        timestamp,
        len(expired),
    )


@job_app.periodic(cron=email_poll_cron(get_settings().email_poll_minutes))
@job_app.task(
    name="library.jobs.poll_email_inbox",
    queueing_lock="poll_email_inbox",
    lock="poll_email_inbox",
    priority=PERIODIC_PRIORITY,
)
async def poll_email_inbox(timestamp: int) -> None:
    """Periodic task: poll the IMAP inbox for attachment documents.

    Instant no-op while ``LIBRARY_EMAIL_HOST`` is unset (the schedule
    still ticks; the task just returns). The synchronous IMAP work runs
    in a thread via ``poll_mailbox_async`` so the worker loop stays
    responsive. Overlap-guarded: ``queueing_lock`` keeps at most one poll
    queued (the periodic deferrer skips ``AlreadyEnqueued`` ticks) and
    ``lock`` stops two polls from ever running concurrently, so a slow
    IMAP round-trip cannot pile up overlapping runs.
    """
    settings = get_settings()
    if settings.email_host is None:
        return
    # Imported lazily: email_ingest imports library.ingest, which imports
    # this module for process_document — a top-level import would cycle.
    from library.email_ingest import poll_mailbox_async

    # The poll works on system sessions: no one household is known until a
    # message is read. With LIBRARY_EMAIL_ADDRESS set, poll_mailbox_async
    # routes each message to the household whose plus-address it reached and
    # sets that household around its writes; without it (deprecated), every
    # message goes to LIBRARY_EMAIL_HOUSEHOLD_ID's household.
    summary = await poll_mailbox_async(settings, system_sessionmaker())
    logger.info("email poll (scheduled for %s): %s", timestamp, summary)


@_household_task(name="library.jobs.ingest_held_email", retry=TRANSIENT_RETRY)
async def ingest_held_email(
    held_email_id: int, resolved_by_id: int | None = None, *, household_id: int
) -> None:
    """On-demand task: ingest a held email anyway (the human override).

    Deferred by ``POST /api/held-emails/{id}/ingest``. Re-fetches the message
    from the Held folder by Message-ID and runs it through the normal ingest
    path with override semantics (no label call, body-substance gate bypassed
    when the attachments produce nothing); resolves the ``held_emails`` row to
    ``ingested`` and moves the message to the Processed folder. A row that is
    no longer ``held`` makes this a logged no-op, so a double-fired job is
    harmless.
    """
    settings = get_settings()
    # Imported lazily: email_ingest imports library.ingest, which imports
    # this module for process_document — a top-level import would cycle.
    from library.email_ingest import ingest_held_email_async

    async with _in_household_of(
        "ingest_held_email",
        "held email",
        held_email_id,
        select(HeldEmail.household_id).where(HeldEmail.id == held_email_id),
        household_id,
    ):
        await ingest_held_email_async(
            settings, get_sessionmaker(), held_email_id, resolved_by_id=resolved_by_id
        )


# ------------------------------------------------------- household export and erasure


@_household_task(name="library.jobs.export_household", retry=TRANSIENT_RETRY)
async def export_household(export_id: int, *, household_id: int) -> None:
    """On-demand task: make one household export's zip file (docs/api.md §1.26.4).

    Deferred by ``POST /api/household/export``. Runs in the export's
    household, and not at all in one being erased. Idempotent: an export
    already made or failed is left alone, and one interrupted is made again.
    """
    async with _in_household_of(
        "export_household",
        "household export",
        export_id,
        select(HouseholdExport.household_id).where(HouseholdExport.id == export_id),
        household_id,
    ):
        await household_export.run_export(export_id, household_id)


#: How long an erasure waiting for the household's running jobs waits before looking again.
ERASURE_RECHECK_SECONDS: int = 30

#: How long after a household is marked the hourly sweep treats its erasure as lost.
ERASURE_RESUME_AFTER: timedelta = timedelta(minutes=10)


def _erasure_lock(household_id: int) -> str:
    return f"erase-household-{household_id}"


async def defer_erasure(household_id: int, *, schedule_in: int | None = None) -> bool:
    """Queue the erasure of ``household_id``; ``False`` when one is queued already.

    One lock per household, so two erasures of it never run at once, and one
    queueing lock, so it is queued at most once.
    """
    lock = _erasure_lock(household_id)
    options: dict[str, Any] = {"lock": lock, "queueing_lock": lock}
    if schedule_in is not None:
        options["schedule_in"] = {"seconds": schedule_in}
    try:
        await defer_in_household(erase_household, household_id=household_id, options=options)
    except AlreadyEnqueued:
        return False
    return True


@job_app.task(name="library.jobs.erase_household", retry=TRANSIENT_RETRY, priority=ERASURE_PRIORITY)
async def erase_household(*, household_id: int) -> None:
    """On-demand task: erase one household marked for erasure (docs/architecture.md §1.3.3).

    Deferred by ``DELETE /api/household`` and by deleting the last member's
    account. While a job of the household is running it queues itself again
    :data:`ERASURE_RECHECK_SECONDS` later. Idempotent and resumable.
    """
    report = await household_erase.run_erasure(household_id)
    if report.outcome is household_erase.ErasureOutcome.WAITING:
        logger.info(
            "erase_household: household %s has a running job; looking again in %ss",
            household_id,
            ERASURE_RECHECK_SECONDS,
        )
        await defer_erasure(household_id, schedule_in=ERASURE_RECHECK_SECONDS)


@job_app.periodic(cron="53 3 * * *")
@job_app.task(name="library.jobs.purge_expired_exports", priority=PERIODIC_PRIORITY)
async def purge_expired_exports(timestamp: int) -> None:
    """Daily task: delete household exports past their expiry, and export files with no row.

    Across every household, on a system session (docs/jobs-and-notifications.md §1.2.3).
    """
    rows, files = await household_export.purge_expired_exports()
    if rows or files:
        logger.info(
            "purge_expired_exports (scheduled for %s): deleted %s export(s) and %s file(s)",
            timestamp,
            rows,
            files,
        )


#: The households marked for erasure long enough ago that have no erasure job
#: queued or running. ``CAST``, not ``::type``.
_LOST_ERASURES = sql_text(
    """
    SELECT h.id FROM households h
    WHERE h.erasing_at IS NOT NULL AND h.erasing_at < :cutoff
      AND NOT EXISTS (
        SELECT 1 FROM procrastinate_jobs j
        WHERE j.task_name = 'library.jobs.erase_household'
          AND j.status IN ('todo', 'doing')
          AND j.args ->> 'household_id' = CAST(h.id AS text)
      )
    ORDER BY h.id
    """
)


@job_app.periodic(cron="23 * * * *")
@job_app.task(name="library.jobs.resume_household_erasures", priority=PERIODIC_PRIORITY)
async def resume_household_erasures(timestamp: int) -> None:
    """Hourly task: queue the erasure again of each household whose erasure job was lost.

    A household marked for erasure more than :data:`ERASURE_RESUME_AFTER` ago,
    with no erasure job queued or running: the queueing after the mark failed,
    or the job failed for good. Across every household, on a system session.
    """
    cutoff = datetime.now(UTC) - ERASURE_RESUME_AFTER
    async with system_session() as session:
        lost = list((await session.execute(_LOST_ERASURES, {"cutoff": cutoff})).scalars().all())
    for household_id in lost:
        if await defer_erasure(int(household_id)):
            logger.warning(
                "resume_household_erasures (scheduled for %s): queued the erasure of household %s "
                "again",
                timestamp,
                household_id,
            )


@job_app.periodic(cron="29 4 * * *")
@job_app.task(name="library.jobs.prune_finished_jobs", priority=PERIODIC_PRIORITY)
async def prune_finished_jobs(timestamp: int) -> None:
    """Daily task: delete the jobs that finished more than a month ago (#269).

    Waiting and running jobs stay, however old. Across every household's jobs,
    on the system role (``procrastinate_jobs`` has no row-level security);
    :mod:`library.job_retention` says what goes and why.
    """
    deleted = await job_retention.prune_finished_jobs(system_sessionmaker())
    logger.info("prune_finished_jobs (scheduled for %s): deleted %s job(s)", timestamp, deleted)


#: The daily demo reset's name, and its lock and queueing lock.
DEMO_RESET_TASK: str = "library.jobs.demo_reset"


# 08:07 UTC: 09:07 in Amsterdam in winter, 10:07 in summer. By day on purpose: the
# reset writes to the document store, and at night that wakes the host's sleeping
# disks. Its own lock, so a reset still waiting for the demo's jobs is never
# joined by a second one.
@job_app.periodic(cron="7 8 * * *")
@job_app.task(
    name=DEMO_RESET_TASK,
    queueing_lock=DEMO_RESET_TASK,
    lock=DEMO_RESET_TASK,
    priority=PERIODIC_PRIORITY,
)
async def demo_reset(timestamp: int) -> None:
    """Daily task: reset the public demo and delete its visitors' accounts (docs/admin.md §1.1.8).

    A no-op unless ``LIBRARY_DEMO_ENABLED`` is on. :mod:`library.demo.reset`
    says what it does; it waits up to ten minutes for the demo household's
    running jobs, and when one still runs it fails
    (:class:`~library.demo.reset.DemoResetRefusedError`), so the failure is
    on the Jobs page. It opens system sessions, and an app-role one in the
    demo household for the seed.
    """
    if not get_settings().demo_enabled:
        return
    # Imported lazily: the demo package imports this module (the seed queues jobs).
    from library.demo import reset

    report = await reset.reset_demo()
    if report.outcome is reset.DemoResetOutcome.REFUSED:
        raise reset.DemoResetRefusedError(
            f"demo_reset (scheduled for {timestamp}): {report.refusal}"
        )


# The account mail job lives with the accounts code; importing it here
# registers it with ``job_app`` wherever this module is loaded (the worker).
from library.accounts import tasks as _account_tasks  # noqa: E402,F401
