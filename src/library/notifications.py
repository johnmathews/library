"""Pushover push notifications (per-user, opt-in).

Each user supplies their *own* Pushover application token and user key in
their notification settings (see ``library.schemas`` notification settings and
``docs/jobs-and-notifications.md``); we POST form-encoded to the Pushover
messages API. There is no official Pushover Python SDK, so this uses the
project's existing ``httpx`` dependency.

The module has two layers:

* Low-level API calls — :func:`send_pushover` and :func:`validate_pushover` —
  which never raise on an *API-level* failure (a bad token, a quota hit). They
  return a result object so callers decide how to react. Transport errors are
  likewise folded into the result rather than raised.
* The higher-level dispatchers, such as :func:`dispatch_document_notification`,
  which find who to tell, consult their settings, and send each person at most
  one push. They are fully best-effort: any failure is logged and swallowed so
  it can never fail the pipeline job or an ingest request (mirroring
  ``library.jobs.notify_document_event``).

**Who is told about a document.** The person who added it. When nobody is
recorded as adding it (a scan dropped in the inbox folder, a Paperless import,
an email from an address no member has claimed), every member of its household
is told, each by their own settings.

**Only members are told.** Every dispatcher names the household the document,
the file or the email is in, and sends only to a user who is a member of it
now. An uploader who has left the household, or been removed, hears nothing
more of its documents, and nobody hears in their place. The membership is read
with explicit household predicates, never left to row-level security: the
email poll runs on system sessions, which it does not bind.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from library import thumbnails
from library.document_reads import document_web_url
from library.models import AmountKind, Document, HouseholdMembership, User
from library.schemas import NotificationEvent, get_notification_credentials
from library.storage import derived_path, path_for

logger = logging.getLogger(__name__)

#: Base for the Pushover REST API. A module attribute so tests can point the
#: client at an ``httpx.MockTransport`` URL without monkeypatching internals.
PUSHOVER_API_BASE = "https://api.pushover.net/1"
_TIMEOUT_S = 10.0

# Pushover priorities (docs: https://pushover.net/api#priority). We use only
# normal and high — never emergency (which mandates retry/expire).
_PRIORITY_NORMAL = 0
_PRIORITY_HIGH = 1

# Pushover's limits, in characters (docs: https://pushover.net/api).
_MAX_TITLE_CHARS = 250
_MAX_MESSAGE_CHARS = 1024


@dataclass(frozen=True, slots=True)
class PushoverResult:
    """Outcome of a single Pushover messages call."""

    ok: bool
    request_id: str | None = None
    errors: tuple[str, ...] = ()
    invalid_token: bool = False
    invalid_user: bool = False
    app_remaining: int | None = None
    #: The HTTP status of a refusal; ``None`` on success or a transport error.
    status_code: int | None = None


@dataclass(frozen=True, slots=True)
class PushoverValidation:
    """Outcome of a Pushover ``users/validate`` call."""

    valid: bool
    errors: tuple[str, ...] = ()
    devices: tuple[str, ...] = ()


def _app_remaining(headers: httpx.Headers) -> int | None:
    """Parse the ``X-Limit-App-Remaining`` quota header, if present."""
    raw = headers.get("X-Limit-App-Remaining")
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _parse_message_response(response: httpx.Response) -> PushoverResult:
    """Map a Pushover messages response to a :class:`PushoverResult`.

    Pushover returns HTTP 200 with ``{"status": 1, ...}`` on success and a 4xx
    with ``{"status": 0, "errors": [...]}`` on bad input, echoing the offending
    field (``"token": "invalid"`` / ``"user": "invalid"``) so we can tell which
    credential is wrong.
    """
    remaining = _app_remaining(response.headers)
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    if body.get("status") == 1:
        return PushoverResult(ok=True, request_id=body.get("request"), app_remaining=remaining)
    errors = tuple(str(item) for item in body.get("errors", [])) or (
        f"HTTP {response.status_code}",
    )
    return PushoverResult(
        ok=False,
        request_id=body.get("request"),
        errors=errors,
        invalid_token=body.get("token") == "invalid",
        invalid_user=body.get("user") == "invalid",
        app_remaining=remaining,
        status_code=response.status_code,
    )


async def send_pushover(
    *,
    app_token: str,
    user_key: str,
    message: str,
    title: str | None = None,
    url: str | None = None,
    url_title: str | None = None,
    device: str | None = None,
    priority: int = _PRIORITY_NORMAL,
    image: bytes | None = None,
    client: httpx.AsyncClient | None = None,
) -> PushoverResult:
    """Send one Pushover message; never raises on an API or transport failure.

    Posts ``application/x-www-form-urlencoded`` (``data=``, not ``json=``) to
    ``messages.json``, or multipart when there is an ``image`` (JPEG bytes) to
    attach. Returns ``ok=False`` with ``errors`` populated on a bad
    token/user, a quota hit, or a transport error.
    """
    data: dict[str, str] = {
        "token": app_token,
        "user": user_key,
        "message": message,
        "priority": str(priority),
    }
    for key, value in (
        ("title", title),
        ("url", url),
        ("url_title", url_title),
        ("device", device),
    ):
        if value:
            data[key] = value
    files = {"attachment": ("document.jpg", image, "image/jpeg")} if image else None

    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(timeout=_TIMEOUT_S)
    try:
        try:
            response = await client.post(
                f"{PUSHOVER_API_BASE}/messages.json", data=data, files=files
            )
        except httpx.HTTPError as error:
            return PushoverResult(ok=False, errors=(f"request failed: {error}",))
        return _parse_message_response(response)
    finally:
        if owns_client:
            await client.aclose()


async def validate_pushover(
    *,
    app_token: str,
    user_key: str,
    device: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> PushoverValidation:
    """Validate a Pushover token/user(/device) without sending a message.

    Used at save time so a typo surfaces immediately. ``status == 1`` means the
    pair is usable and the account has at least one active device.
    """
    data: dict[str, str] = {"token": app_token, "user": user_key}
    if device:
        data["device"] = device

    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(timeout=_TIMEOUT_S)
    try:
        try:
            response = await client.post(f"{PUSHOVER_API_BASE}/users/validate.json", data=data)
        except httpx.HTTPError as error:
            return PushoverValidation(valid=False, errors=(f"request failed: {error}",))
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if body.get("status") == 1:
            devices = tuple(str(item) for item in body.get("devices", []))
            return PushoverValidation(valid=True, devices=devices)
        errors = tuple(str(item) for item in body.get("errors", [])) or (
            f"HTTP {response.status_code}",
        )
        return PushoverValidation(valid=False, errors=errors)
    finally:
        if owns_client:
            await client.aclose()


# --- Document-event dispatch (wired into the pipeline in jobs.py / ingest.py) ---

# Per-event presentation: (what goes before the document's title, Pushover
# priority). Errors go out at high priority so they bypass the recipient's
# quiet hours; everything else at normal priority.
_EVENT_PREFIXES: dict[NotificationEvent, tuple[str, int]] = {
    NotificationEvent.DOCUMENT_SUCCESS: ("", _PRIORITY_NORMAL),
    NotificationEvent.PROCESSING_ERROR: ("Processing failed: ", _PRIORITY_HIGH),
    NotificationEvent.NEEDS_REVIEW: ("Needs review: ", _PRIORITY_NORMAL),
    NotificationEvent.DUPLICATE: ("Duplicate: ", _PRIORITY_NORMAL),
}

# The message when nothing is known about the document: Pushover refuses an
# empty one.
_EVENT_FALLBACKS: dict[NotificationEvent, str] = {
    NotificationEvent.DOCUMENT_SUCCESS: "Finished processing.",
    NotificationEvent.PROCESSING_ERROR: "This document could not be processed.",
    NotificationEvent.NEEDS_REVIEW: "Processed, but some details may need checking.",
    NotificationEvent.DUPLICATE: "This file was already in your library.",
}

# What the amount is, where "€20.00" alone would read as a sum to pay.
_AMOUNT_NOTES: dict[AmountKind, str] = {
    AmountKind.PAYMENT_MADE: "paid",
    AmountKind.REFUND: "refund",
    AmountKind.COVERAGE_LIMIT: "cover limit",
    AmountKind.BALANCE: "balance",
    AmountKind.ESTIMATE: "estimate",
}

_CURRENCY_SYMBOLS: dict[str, str] = {"EUR": "€", "GBP": "£", "USD": "$"}


@dataclass(frozen=True, slots=True)
class _ImageSource:
    """Where to find the picture of a document's first page."""

    mime_type: str
    sha256: str
    household_id: int


@dataclass(frozen=True, slots=True)
class _DocumentTarget:
    """One person to tell about one document, and how to reach them.

    Carries the person's full opted-in ``events`` set so a caller can pick which
    of several candidate kinds to send (e.g. needs-review vs success) without a
    second database round-trip. ``image`` is ``None`` unless they asked for one.
    """

    app_token: str
    user_key: str
    device: str | None
    events: frozenset[NotificationEvent]
    label: str
    details: str
    image: _ImageSource | None
    document_id: int


def _one_line(text: str | None) -> str:
    """``text`` with every run of whitespace, newlines included, as one space."""
    return " ".join((text or "").split())


def _clip(text: str, limit: int) -> str:
    """``text`` in at most ``limit`` characters, ending in "…" when cut."""
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"


def _format_date(value: date) -> str:
    """As the web app's compact dates: 14 Jan 2027."""
    return f"{value.day} {value:%b %Y}"


def _document_label(document: Document) -> str:
    """A short human label for the document: the push's title."""
    return (
        _one_line(document.title)
        or _one_line(document.original_filename)
        or f"Document {document.id}"
    )


def _amount_line(document: Document) -> str:
    """The amount, what it is and when it is due; a due date alone; or ""."""
    # A paid document's due date is history.
    paid = document.amount_kind is AmountKind.PAYMENT_MADE
    due = "" if document.due_date is None or paid else f"due {_format_date(document.due_date)}"
    if document.amount_total is None:
        return f"D{due[1:]}" if due else ""
    currency = (document.currency or "").strip()
    unit = _CURRENCY_SYMBOLS.get(currency, f"{currency} " if currency else "")
    amount = f"{unit}{document.amount_total:,.2f}"
    note = "" if document.amount_kind is None else _AMOUNT_NOTES.get(document.amount_kind, "")
    return ", ".join(part for part in (f"{amount} {note}".rstrip(), due) if part)


def _document_details(document: Document) -> str:
    """What the push says about the document, a line per subject; "" if nothing."""
    who_and_what = [
        f"From {_one_line(document.sender.name)}" if document.sender else "",
        _one_line(document.kind.name) if document.kind else "",
    ]
    when_and_for = [
        f"Dated {_format_date(document.document_date)}" if document.document_date else "",
        f"For {_one_line(document.recipient.name)}" if document.recipient else "",
    ]
    lines = [
        " · ".join(part for part in who_and_what if part),
        _amount_line(document),
        " · ".join(part for part in when_and_for if part),
        _one_line(document.summary),
    ]
    return "\n".join(line for line in lines if line)


async def is_member(session: AsyncSession, user_id: int, household_id: int) -> bool:
    """Whether ``user_id`` is a member of ``household_id`` now."""
    found = await session.execute(
        select(HouseholdMembership.user_id).where(
            HouseholdMembership.user_id == user_id,
            HouseholdMembership.household_id == household_id,
        )
    )
    return found.first() is not None


async def _member(session: AsyncSession, user_id: int, household_id: int) -> User | None:
    """The user ``user_id`` if they are a member of ``household_id`` now, else ``None``."""
    found = await session.execute(
        select(User)
        .join(HouseholdMembership, HouseholdMembership.user_id == User.id)
        .where(User.id == user_id, HouseholdMembership.household_id == household_id)
    )
    return found.scalar_one_or_none()


async def _members(session: AsyncSession, household_id: int) -> list[User]:
    """Everyone who is a member of ``household_id`` now, in a stable order."""
    found = await session.execute(
        select(User)
        .join(HouseholdMembership, HouseholdMembership.user_id == User.id)
        .where(HouseholdMembership.household_id == household_id)
        .order_by(User.id)
    )
    return list(found.scalars().all())


async def _document_recipients(session: AsyncSession, document: Document) -> list[User]:
    """Who hears about ``document`` (``uploader`` populated).

    Its uploader, while they are a member of its household; every member when
    it has no uploader.
    """
    if document.uploader_id is None:
        return await _members(session, document.household_id)
    if document.uploader is None or not await is_member(
        session, document.uploader_id, document.household_id
    ):
        return []
    return [document.uploader]


def _document_target(document: Document, user: User) -> _DocumentTarget | None:
    """How to tell ``user`` about ``document``; ``None`` without send-ready settings."""
    creds = get_notification_credentials(user.preferences)
    if creds is None:
        return None
    return _DocumentTarget(
        app_token=creds.app_token,
        user_key=creds.user_key,
        device=creds.device,
        events=creds.events,
        label=_document_label(document),
        details=_document_details(document),
        image=_ImageSource(document.mime_type, document.sha256, document.household_id)
        if creds.include_image
        else None,
        document_id=document.id,
    )


async def _document_targets(session: AsyncSession, document: Document) -> list[_DocumentTarget]:
    """A target for everyone who hears about ``document`` and can be reached."""
    recipients = await _document_recipients(session, document)
    targets = (_document_target(document, user) for user in recipients)
    return [target for target in targets if target is not None]


async def _resolve_targets(
    session_factory: async_sessionmaker[AsyncSession],
    document_id: int,
    household_id: int,
) -> list[_DocumentTarget]:
    """Load the document on a short-lived session and find who to tell.

    Nobody when the document is not in ``household_id``.
    """
    async with session_factory() as session:
        document = (
            await session.execute(
                select(Document)
                .where(Document.id == document_id, Document.household_id == household_id)
                .options(selectinload(Document.uploader))
            )
        ).scalar_one_or_none()
        if document is None:
            return []
        return await _document_targets(session, document)


async def _push_image(source: _ImageSource, kind: NotificationEvent) -> bytes | None:
    """The first page as a JPEG, or ``None``: a push never fails for its picture.

    A duplicate push is sent by whatever took the file in, often the web
    server, so it reuses the stored thumbnail: pdfium is not thread-safe and
    does not belong in a process answering requests. The other pushes come
    from the worker, before the thumbnail job has run, and render the page.
    """
    derived = derived_path(source.sha256, household_id=source.household_id)
    try:
        if kind is NotificationEvent.DUPLICATE:
            return await asyncio.to_thread(thumbnails.stored_thumbnail_jpeg, derived)
        original = path_for(source.sha256, household_id=source.household_id)
        return await asyncio.to_thread(
            thumbnails.render_first_page_jpeg, source.mime_type, original, derived
        )
    except Exception:
        logger.warning("no push image for %s; sending text only", source.sha256, exc_info=True)
        return None


def _image_refused(result: PushoverResult) -> bool:
    """Whether the same push without its image could still be accepted.

    Only for a request Pushover refused outright. Not for bad credentials or a
    spent quota, which refuse the text too, and not for a server or transport
    error, after which a second try could deliver the push twice.
    """
    return (
        result.status_code is not None
        and 400 <= result.status_code < 500
        and result.status_code != httpx.codes.TOO_MANY_REQUESTS
        and not (result.invalid_token or result.invalid_user)
    )


async def _send_for_target(
    target: _DocumentTarget,
    kind: NotificationEvent,
    document_id: int,
    *,
    document_url_base: str | None,
    client: httpx.AsyncClient | None,
) -> bool:
    """Send one push for ``kind`` to a resolved target; never raises."""
    prefix, priority = _EVENT_PREFIXES[kind]
    url = document_web_url(document_url_base, target.document_id)
    image = None if target.image is None else await _push_image(target.image, kind)

    async def send(attached: bytes | None) -> PushoverResult:
        return await send_pushover(
            app_token=target.app_token,
            user_key=target.user_key,
            message=_clip(target.details or _EVENT_FALLBACKS[kind], _MAX_MESSAGE_CHARS),
            title=_clip(f"{prefix}{target.label}", _MAX_TITLE_CHARS),
            url=url,
            url_title="Open in Library" if url else None,
            device=target.device,
            priority=priority,
            image=attached,
            client=client,
        )

    result = await send(image)
    if image is not None and not result.ok and _image_refused(result):
        logger.warning(
            "pushover refused the image for document %s (%s); sending text only",
            document_id,
            ", ".join(result.errors),
        )
        result = await send(None)
    if not result.ok:
        logger.warning(
            "pushover %s for document %s failed: %s",
            kind.value,
            document_id,
            ", ".join(result.errors),
        )
        return False
    if result.app_remaining is not None and result.app_remaining < 100:
        logger.warning("pushover app quota low: %s messages remaining", result.app_remaining)
    return True


async def _send_to_each(
    targets: Sequence[_DocumentTarget],
    choose: Callable[[_DocumentTarget], NotificationEvent | None],
    *,
    document_url_base: str | None,
    client: httpx.AsyncClient | None,
) -> bool:
    """Send each target the push ``choose`` picks for them; ``True`` if any went out.

    One person's failure never costs the next person their push.
    """
    sent = False
    for target in targets:
        kind = choose(target)
        if kind is None:
            continue
        try:
            delivered = await _send_for_target(
                target,
                kind,
                target.document_id,
                document_url_base=document_url_base,
                client=client,
            )
        except Exception:
            logger.warning(
                "could not send the %s push for document %s; continuing",
                kind.value,
                target.document_id,
                exc_info=True,
            )
            continue
        sent = sent or delivered
    return sent


async def dispatch_document_notification(
    session_factory: async_sessionmaker[AsyncSession],
    document_id: int,
    kind: NotificationEvent,
    *,
    household_id: int,
    document_url_base: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Best-effort: push ``kind`` to whoever hears about the document and opted in.

    Loads the document of ``household_id`` on a short-lived session (decoupled
    from the caller's unit of work) and sends each person at most one Pushover
    message: its uploader, or every member when it has none. Returns ``True``
    if a message was sent. Never raises — every failure is logged and swallowed.
    """
    try:
        return await _send_to_each(
            await _resolve_targets(session_factory, document_id, household_id),
            lambda target: kind if kind in target.events else None,
            document_url_base=document_url_base,
            client=client,
        )
    except Exception:  # pragma: no cover - defensive: dispatch is best-effort
        logger.warning(
            "could not dispatch %s notification for document %s; continuing",
            kind.value,
            document_id,
            exc_info=True,
        )
        return False


async def dispatch_loaded_document_notification(
    session: AsyncSession,
    document: Document,
    kind: NotificationEvent,
    *,
    document_url_base: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Best-effort push for an already-loaded document (``uploader`` populated).

    For callers that already hold the document and don't run inside the worker
    pipeline — notably the ingest-time ``duplicate`` event, which never enters
    the pipeline and so has no worker job to notify from. ``session`` reads who
    is a member of the document's household. Never raises.
    """
    try:
        return await _send_to_each(
            await _document_targets(session, document),
            lambda target: kind if kind in target.events else None,
            document_url_base=document_url_base,
            client=client,
        )
    except Exception:  # pragma: no cover - defensive: dispatch is best-effort
        logger.warning(
            "could not dispatch %s notification for document %s; continuing",
            kind.value,
            document.id,
            exc_info=True,
        )
        return False


def _format_dropped_message(subject: str | None, filenames: list[str | None]) -> str:
    """Body for the 'attachments couldn't be added' push."""
    named = [name for name in filenames if name] or ["an attachment"]
    shown = ", ".join(named[:5])
    if len(named) > 5:
        shown += f", +{len(named) - 5} more"
    where = f" from “{subject}”" if subject else ""
    count = len(filenames)
    noun = "attachment" if count == 1 else "attachments"
    return f"{count} {noun}{where} couldn't be added to your library: {shown}."


async def dispatch_attachments_dropped_notification(
    session_factory: async_sessionmaker[AsyncSession],
    owner_id: int | None,
    *,
    household_id: int,
    subject: str | None,
    filenames: list[str | None],
    document_url_base: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Best-effort: tell an owner that some email attachments could not be added.

    Unlike the document-centric dispatchers this has *no* document (the content
    never became a row), so it resolves the owner's credentials directly and
    reuses the ``processing_error`` opt-in (a dropped attachment is a processing
    problem) at high priority. Only while the owner is a member of
    ``household_id``, the household the email was filed into. Returns ``True``
    if a message was sent; never raises — mirrors the other dispatchers.
    """
    if owner_id is None or not filenames:
        return False
    try:
        async with session_factory() as session:
            owner = await _member(session, owner_id, household_id)
            if owner is None:
                return False
            creds = get_notification_credentials(owner.preferences)
        if creds is None or NotificationEvent.PROCESSING_ERROR not in creds.events:
            return False
        _, priority = _EVENT_PREFIXES[NotificationEvent.PROCESSING_ERROR]
        url = f"{document_url_base.rstrip('/')}/documents" if document_url_base else None
        result = await send_pushover(
            app_token=creds.app_token,
            user_key=creds.user_key,
            message=_format_dropped_message(subject, filenames),
            title="Attachments not added",
            url=url,
            url_title="Open Library" if url else None,
            device=creds.device,
            priority=priority,
            client=client,
        )
        if not result.ok:
            logger.warning(
                "pushover attachments-dropped for owner %s failed: %s",
                owner_id,
                ", ".join(result.errors),
            )
            return False
        return True
    except Exception:  # pragma: no cover - defensive: dispatch is best-effort
        logger.warning(
            "could not dispatch attachments-dropped notification for owner %s; continuing",
            owner_id,
            exc_info=True,
        )
        return False


def _format_email_held_message(subject: str | None, reason: str | None) -> str:
    """Body for the 'email held for review' push."""
    label = f"“{subject}”" if subject else "An email"
    why = f" ({reason})" if reason else ""
    return f"{label} was held for review{why}. Ingest it anyway or dismiss it."


async def dispatch_email_held_notification(
    session_factory: async_sessionmaker[AsyncSession],
    owner_id: int | None,
    *,
    household_id: int,
    subject: str | None,
    reason: str | None,
    held_url_base: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Best-effort: tell an owner that one of their emails was held for review.

    Like :func:`dispatch_attachments_dropped_notification` this has no document
    (nothing was ingested — that is the point of a hold), so it resolves the
    owner's credentials directly, and only while the owner is a member of
    ``household_id``, the household holding the email. Opt-in via the
    dedicated ``email_held``
    event, at normal priority (a hold is review work, not an error). The link
    goes to the held-emails review queue (``{held_url_base}/held-emails``).
    Returns ``True`` if a message was sent; never raises — a Pushover outage
    must never affect the poll.
    """
    if owner_id is None:
        return False
    try:
        async with session_factory() as session:
            owner = await _member(session, owner_id, household_id)
            if owner is None:
                return False
            creds = get_notification_credentials(owner.preferences)
        if creds is None or NotificationEvent.EMAIL_HELD not in creds.events:
            return False
        url = f"{held_url_base.rstrip('/')}/held-emails" if held_url_base else None
        result = await send_pushover(
            app_token=creds.app_token,
            user_key=creds.user_key,
            message=_format_email_held_message(subject, reason),
            title="Email held for review",
            url=url,
            url_title="Open held emails" if url else None,
            device=creds.device,
            priority=_PRIORITY_NORMAL,
            client=client,
        )
        if not result.ok:
            logger.warning(
                "pushover email-held for owner %s failed: %s",
                owner_id,
                ", ".join(result.errors),
            )
            return False
        return True
    except Exception:  # pragma: no cover - defensive: dispatch is best-effort
        logger.warning(
            "could not dispatch email-held notification for owner %s; continuing",
            owner_id,
            exc_info=True,
        )
        return False


async def dispatch_inbox_refused_notification(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    household_id: int,
    filename: str,
    reason: str,
    library_url_base: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Best-effort: tell the household a file in the inbox folder was not added.

    There is no document and nobody is recorded as dropping the file, so every
    member of ``household_id`` who opted into ``processing_error`` is told, at
    high priority, as for a dropped email attachment. ``reason`` is a full
    sentence saying what is wrong with the file. Returns ``True`` if a message was sent; never
    raises.
    """
    try:
        async with session_factory() as session:
            members = await _members(session, household_id)
            credentials = [get_notification_credentials(user.preferences) for user in members]
    except Exception:
        logger.warning("could not dispatch the refused-file push; continuing", exc_info=True)
        return False
    _, priority = _EVENT_PREFIXES[NotificationEvent.PROCESSING_ERROR]
    url = f"{library_url_base.rstrip('/')}/documents" if library_url_base else None
    sent = False
    for creds in credentials:
        if creds is None or NotificationEvent.PROCESSING_ERROR not in creds.events:
            continue
        try:
            result = await send_pushover(
                app_token=creds.app_token,
                user_key=creds.user_key,
                message=_clip(
                    f"{_one_line(filename)} was not added. {reason} "
                    "The file is in the failed folder.",
                    _MAX_MESSAGE_CHARS,
                ),
                title="Inbox file not added",
                url=url,
                url_title="Open Library" if url else None,
                device=creds.device,
                priority=priority,
                client=client,
            )
        except Exception:
            logger.warning("could not send a refused-file push; continuing", exc_info=True)
            continue
        if not result.ok:
            logger.warning("pushover refused-file failed: %s", ", ".join(result.errors))
            continue
        sent = True
    return sent


async def dispatch_document_completion(
    session_factory: async_sessionmaker[AsyncSession],
    document_id: int,
    *,
    household_id: int,
    needs_review: bool,
    document_url_base: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Best-effort: send the single completion push for a finished document.

    Decision (one push each, never two): someone who opted into
    ``needs_review`` gets that when the document needs review; otherwise they
    get the ``document_success`` push if they opted into it. Who is told is the
    module's rule: the uploader, or every member of ``household_id`` when the
    document has none. Returns ``True`` if a message was sent. Never raises.
    """

    def choose(target: _DocumentTarget) -> NotificationEvent | None:
        if needs_review and NotificationEvent.NEEDS_REVIEW in target.events:
            return NotificationEvent.NEEDS_REVIEW
        if NotificationEvent.DOCUMENT_SUCCESS in target.events:
            return NotificationEvent.DOCUMENT_SUCCESS
        return None

    try:
        return await _send_to_each(
            await _resolve_targets(session_factory, document_id, household_id),
            choose,
            document_url_base=document_url_base,
            client=client,
        )
    except Exception:  # pragma: no cover - defensive: dispatch is best-effort
        logger.warning(
            "could not dispatch completion notification for document %s; continuing",
            document_id,
            exc_info=True,
        )
        return False
