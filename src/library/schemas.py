"""Pydantic request/response schemas for the HTTP API.

See docs/api.md for the full surface description. ``Decimal`` fields
(``amount_total``) serialize to JSON strings to preserve precision.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from library.models import (
    AmountKind,
    DocumentLanguage,
    DocumentSource,
    DocumentStatus,
    HeldEmailStatus,
    ReviewStatus,
)


class DocumentUploadResponse(BaseModel):
    """Body returned by POST /api/documents (201 created, 200 duplicate)."""

    id: int
    sha256: str
    status: DocumentStatus
    duplicate: bool


class KindOut(BaseModel):
    """A document kind, expanded inline."""

    slug: str
    name: str


class KindDetailOut(KindOut):
    """A kind as its own routes return it: with the household's hint."""

    hint: str | None = Field(
        default=None,
        description=(
            "What the household says belongs under this kind. Extraction reads it "
            "when it picks a kind for a document. Null when the kind has none."
        ),
    )


class SenderOut(BaseModel):
    """A sender, expanded inline."""

    id: int
    name: str


class RecipientOut(BaseModel):
    """A recipient, expanded inline."""

    id: int
    name: str


class TagOut(BaseModel):
    """A tag, expanded inline."""

    slug: str
    name: str


class ProjectRef(BaseModel):
    """A project/collection, expanded inline on a document."""

    slug: str
    name: str


class MatterRef(BaseModel):
    """A business-matter category, expanded inline on a document."""

    slug: str
    name: str


class ValidationFindingSummary(BaseModel):
    """A single validation concern, in the compact shape list rows carry so the
    dashboard and review queue can show *why* a document needs review without
    the full ``validation`` blob (detail-only). Mirrors
    ``extraction.validation.Finding``."""

    rule: str
    field: str | None
    message: str


class FindingRef(BaseModel):
    """Body of ``POST /api/documents/{id}/findings/resolve``: which finding.

    The pair names a finding as ``validation.findings`` lists it. Unknown keys
    are refused (422), so a misnamed field cannot pass as a document-level
    finding by defaulting to null.
    """

    model_config = ConfigDict(extra="forbid")

    rule: str = Field(min_length=1, description="The finding's rule, e.g. `amount_grounding`.")
    field: str | None = Field(
        description="The finding's field, e.g. `amount_total`; null for a document-level finding."
    )


class IngestionEventOut(BaseModel):
    """One entry of a document's append-only audit trail."""

    event: str
    detail: dict[str, Any]
    created_at: datetime


class CommentIn(BaseModel):
    """Body of POST/PATCH /api/documents/{id}/comments/*."""

    body: str = Field(min_length=1)

    @field_validator("body")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("body must not be blank")
        return v


class CommentOut(BaseModel):
    """One comment on a document — via the comments API or the document detail."""

    id: int
    document_id: int
    author_id: int | None
    body: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DocumentFields(BaseModel):
    """The document fields every list row and detail body carries.

    Built by ``document_reads.list_item_fields``; shared by GET /api/documents
    (``DocumentListItem``), the detail body and the MCP read tools.
    """

    id: int
    title: str | None
    summary: str | None
    kind: KindOut | None
    sender: SenderOut | None
    recipient: RecipientOut | None = None
    tags: list[TagOut] = Field(description="Sorted by slug.")
    topics: list[str] = Field(default_factory=list, description="Extracted free-text topics.")
    projects: list[ProjectRef] = Field(default_factory=list, description="Sorted by slug.")
    matters: list[MatterRef] = Field(default_factory=list, description="Sorted by slug.")
    document_date: date | None
    due_date: date | None = None
    expiry_date: date | None = None
    language: DocumentLanguage
    status: DocumentStatus
    mime_type: str
    page_count: int | None
    created_at: datetime
    updated_at: datetime = Field(
        description="Last edit time; bumps on any change, including tags/projects."
    )
    has_searchable_pdf: bool
    has_thumbnail: bool
    review_status: ReviewStatus
    review_findings: list[ValidationFindingSummary] = Field(
        default_factory=list,
        description=(
            "Compact validation findings when review_status is needs_review "
            "(rule/field/message); empty otherwise. Full provenance is on the "
            "detail endpoint's `validation`."
        ),
    )
    amount_total: Decimal | None = Field(
        default=None,
        description="Always a magnitude; amount_kind says what it is (a refund is money back).",
    )
    currency: str | None = None
    amount_kind: AmountKind | None = Field(
        default=None,
        description=(
            "What amount_total is: payment_due, payment_made, assessment, refund, "
            "coverage_limit, balance, estimate or none; null when not yet decided."
        ),
    )


class DocumentListItem(DocumentFields):
    """One row of GET /api/documents."""

    snippet: str | None = Field(
        default=None,
        description=(
            "Only with a search query. ts_headline fragments over the document text "
            "with <b>/</b> markers. NOT HTML-escaped: render as text, handle <b> "
            "deliberately."
        ),
    )
    rank: float | None = Field(
        default=None,
        description="Only with a search query. greatest(ts_rank dutch, ts_rank english).",
    )


class DocumentListResponse(BaseModel):
    """Paginated body of GET /api/documents."""

    items: list[DocumentListItem]
    total: int = Field(description="Filtered count before limit/offset.")
    limit: int
    offset: int


class DeletedDocumentItem(DocumentListItem):
    """One row of GET /api/documents/deleted: a soft-deleted document plus the
    metadata the Recently-Deleted UI needs to show how long it has left."""

    deleted_at: datetime = Field(description="When the document was soft-deleted.")
    purge_at: datetime = Field(
        description="When the daily purge will hard-delete it (deleted_at + retention)."
    )
    days_remaining: int = Field(
        description="Whole days until purge_at, floored at 0 (0 = eligible on the next purge run).",
    )


class DeletedDocumentListResponse(BaseModel):
    """Paginated body of GET /api/documents/deleted."""

    items: list[DeletedDocumentItem]
    total: int = Field(description="Total soft-deleted documents before limit/offset.")
    limit: int
    offset: int
    retention_days: int = Field(
        description="Configured retention window; purge_at = deleted_at + this many days."
    )


class HeldEmailItem(BaseModel):
    """One row of GET /api/held-emails: an email the poller held for review."""

    id: int
    message_id: str | None = Field(
        description="The RFC 5322 Message-ID — the authoritative IMAP pointer."
    )
    sender: str | None
    subject: str | None
    received_at: datetime | None = Field(description="The message's Date: header, if parseable.")
    created_at: datetime = Field(description="When the poller held the email.")
    verdict: str = Field(
        description="Hold trigger: llm_hold, below_substance, nothing_ingested, or sender_unknown."
    )
    reason: str | None = Field(description="Human-readable trigger detail (e.g. the LLM's reason).")
    status: HeldEmailStatus
    owner_id: int | None
    owner: str | None = Field(
        description=(
            "The resolved owner's display name (falls back to username); null when "
            "the sender matched no user and no default owner is configured."
        )
    )
    resolved_at: datetime | None
    document_ids: list[int] = Field(
        description="Documents created by an ingest-anyway resolution; empty otherwise."
    )
    last_error: str | None = Field(
        description="Most recent failed-resolution error (e.g. message not found on re-fetch)."
    )


class HeldEmailDetail(HeldEmailItem):
    """Body of GET /api/held-emails/{id}: list item plus the full decision trace."""

    trace: dict[str, Any] = Field(
        description=(
            "Snapshot of the per-item selection trace the poller recorded at hold "
            "time (the email_selection event shape, plus label_usage when the LLM "
            "pass billed)."
        )
    )


class HeldEmailListResponse(BaseModel):
    """Paginated body of GET /api/held-emails."""

    items: list[HeldEmailItem]
    total: int = Field(description="Filtered count before limit/offset.")
    limit: int
    offset: int


class HeldEmailIngestQueuedResponse(BaseModel):
    """202 body of POST /api/held-emails/{id}/ingest."""

    queued: bool
    job_id: int = Field(description="The Procrastinate job id (see GET /api/jobs).")


class DocumentDetail(DocumentListItem):
    """Body of GET/PATCH /api/documents/{id}: list item plus full content."""

    deleted_at: datetime | None = Field(
        default=None,
        description=(
            "When the document was soft-deleted, or null if live. Non-null only "
            "when fetched with ?include_deleted=true (the Recently-Deleted read path)."
        ),
    )
    ocr_text: str | None
    ocr_confidence: float | None
    source: DocumentSource
    original_filename: str | None
    sha256: str
    extraction: dict[str, Any] | None = Field(
        description="Provenance of the last Claude extraction run, if any."
    )
    user_edited_fields: list[str] = Field(
        description="Fields locked by user edits; re-extraction never overwrites them."
    )
    validation: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Latest validation run: the open `findings`, the `resolved` findings a "
            "person accepted, and provenance."
        ),
    )
    events: list[IngestionEventOut] = Field(description="Audit trail, oldest first.")
    comments: list[CommentOut] = Field(description="User comments, newest first.")


CurrencyCode = Annotated[
    str, StringConstraints(min_length=3, max_length=3, pattern=r"^[A-Za-z]{3}$", to_upper=True)
]

#: Six-digit hex with a leading hash — a chart split value's stored colour
#: override (spec §2.5), on both `facet_values` and `senders`. The same shape
#: the database CHECK enforces (migration 0037), stated here so a malformed
#: colour is a 422 the owner can read rather than an `IntegrityError`
#: translated after the fact. Shared by `library.api.facets` and
#: `library.api.taxonomy` so the two PATCH routes cannot drift apart on the
#: one contract they both owe the same database constraint.
Colour = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]


#: A tag slug as ``tags.slug`` (``String(64)``) stores it: a longer one is a
#: validation error naming the bound, not a database error.
TagSlug = Annotated[str, StringConstraints(max_length=64)]


class DocumentUpdate(BaseModel):
    """PATCH /api/documents/{id} body; only fields present in the body change.

    ``null`` clears nullable fields; ``tags`` is a full-replacement slug
    list (``[]`` clears, ``null`` is rejected); ``language`` cannot be null.
    """

    title: str | None = None
    summary: str | None = None
    document_date: date | None = None
    kind_slug: str | None = Field(default=None, description="Must be an existing kind slug.")
    sender: str | None = Field(
        default=None, description="Sender name; upserted case-insensitively."
    )
    recipient: str | None = Field(
        default=None, description="Recipient name; upserted case-insensitively."
    )
    tags: list[TagSlug] | None = Field(
        default=None,
        description=(
            "Full replacement list of tag slugs (at most 64 characters each); created if unknown."
        ),
    )
    projects: list[str] | None = Field(
        default=None,
        description=(
            "Full replacement list of project slugs or names; created if unknown. "
            "`[]` clears membership, `null` is rejected."
        ),
    )
    matters: list[str] | None = Field(
        default=None,
        description=(
            "Full replacement list of matter slugs or names; created if unknown. "
            "`[]` clears membership, `null` is rejected. Flags the field user-edited "
            "so the LLM classifier stops auto-assigning matters to this document."
        ),
    )
    language: DocumentLanguage | None = None
    amount_total: Decimal | None = None
    currency: CurrencyCode | None = None
    due_date: date | None = None
    expiry_date: date | None = None


class ExtractionQueuedResponse(BaseModel):
    """202 body of POST /api/documents/{id}/extract."""

    queued: bool
    job_id: int = Field(description="The Procrastinate job id (see GET /api/jobs).")


#: A note's title cap: the web editor's limit. The title also becomes the
#: stored filename (``<title>.md``, a 1024-character column).
NOTE_TITLE_MAX_CHARS: int = 200


class NoteCreate(BaseModel):
    """Body of POST /api/notes — author a new in-app note."""

    title: str = Field(
        min_length=1,
        max_length=NOTE_TITLE_MAX_CHARS,
        description="The note title (locked against re-extraction).",
    )
    body_markdown: str = Field(description="The note body, authored as Markdown.")


class NoteUpdate(BaseModel):
    """Body of PATCH /api/notes/{id}; only fields present in the body change."""

    title: str | None = Field(default=None, min_length=1, max_length=NOTE_TITLE_MAX_CHARS)
    body_markdown: str | None = None


class NoteVersionOut(BaseModel):
    """One snapshot in a note's version history (newest-first in listings)."""

    version_no: int
    title: str | None
    body: str
    created_at: datetime


class LoginRequest(BaseModel):
    """Body of POST /api/auth/login."""

    username: str
    password: str


class DashboardField(StrEnum):
    """A metadata field that can be shown on a dashboard tile.

    The five date fields mirror the detail page's five document dates: DATE is
    the document's own date (`document_date`; the value stays ``"date"`` for
    back-compat with saved preferences), DUE_DATE / EXPIRY_DATE the invoice-due /
    validity-end dates, ADDED_DATE the library ingest time (`created_at`), and
    LAST_EDITED the last metadata edit (`updated_at`).
    """

    KIND = "kind"
    SENDER = "sender"
    TAGS = "tags"
    DATE = "date"
    DUE_DATE = "due_date"
    EXPIRY_DATE = "expiry_date"
    ADDED_DATE = "added_date"
    LAST_EDITED = "last_edited"
    LANGUAGE = "language"
    STATUS = "status"
    AMOUNT = "amount"
    FILE_TYPE = "file_type"


DEFAULT_DASHBOARD_FIELDS: Final[list[DashboardField]] = [
    DashboardField.KIND,
    DashboardField.SENDER,
    DashboardField.TAGS,
    DashboardField.DATE,
    DashboardField.LANGUAGE,
    DashboardField.STATUS,
]


class DashboardPreferences(BaseModel):
    """Which metadata fields appear on the dashboard tiles, and in what order.

    The list is order-significant: it drives BOTH which fields show AND the
    order they render in on each card (the frontend DocumentListView renders
    its card meta row by iterating this list). Fields omitted from the list
    are hidden.
    """

    dashboard_fields: list[DashboardField]

    @field_validator("dashboard_fields", mode="before")
    @classmethod
    def _clean(cls, value: object) -> list[DashboardField]:
        """Keep only known field keys, de-duplicated, order preserved.

        Order is preserved because it is meaningful (see the class docstring):
        the stored sequence is the render order on the card. Tolerant on
        purpose: unknown/garbage values are dropped (never a 422 or 500), so a
        hand-edited row or a renamed field can't break the dashboard.
        """
        if not isinstance(value, list):
            return []
        valid = {field.value for field in DashboardField}
        seen: set[str] = set()
        cleaned: list[DashboardField] = []
        for item in value:
            if isinstance(item, str) and item in valid and item not in seen:
                seen.add(item)
                cleaned.append(DashboardField(item))
        return cleaned


def resolve_dashboard_preferences(
    preferences: dict[str, Any] | None,
) -> DashboardPreferences:
    """Resolve a user's stored ``preferences`` blob to display fields.

    Absent ``dashboard_fields`` key -> the default set. An explicit (even
    empty) list is honoured and cleaned.
    """
    blob = preferences or {}
    if "dashboard_fields" not in blob:
        return DashboardPreferences(dashboard_fields=DEFAULT_DASHBOARD_FIELDS)
    return DashboardPreferences(dashboard_fields=blob["dashboard_fields"])


class BackgroundTone(StrEnum):
    """The page-canvas colour behind the dashboard tiles.

    A named token, not a hex value: the frontend owns the actual colour for
    each tone (assets/main.css), so the palette can be retuned without a
    schema or data migration. Applies to light mode only — dark mode keeps
    its near-black canvas regardless.
    """

    NEUTRAL = "neutral"  # gray-200 — the default; clear separation from white tiles
    LIGHT = "light"  # gray-100 — the original, airier canvas
    SOFT = "soft"  # a gentle step down from light
    SLATE = "slate"  # cool, with a subtle violet undertone
    SAND = "sand"  # warm neutral
    MIST = "mist"  # cool blue-grey


DEFAULT_BACKGROUND_TONE: Final[BackgroundTone] = BackgroundTone.NEUTRAL


def _resolve_background_tone(blob: dict[str, Any]) -> BackgroundTone:
    """Pick the stored tone, falling back to the default for absent/garbage.

    Tolerant like ``DashboardPreferences._clean``: an unknown or hand-edited
    value resolves to the default rather than raising.
    """
    raw = blob.get("background_tone")
    if isinstance(raw, str) and raw in {tone.value for tone in BackgroundTone}:
        return BackgroundTone(raw)
    return DEFAULT_BACKGROUND_TONE


class TilePreview(StrEnum):
    """How a dashboard tile renders the document's first-page thumbnail.

    A4 pages are tall and narrow; the tile box is landscape. ``FULL_WIDTH``
    fills the tile width and crops the lower part of the page (the default);
    ``WHOLE_PAGE`` shows the entire first page letterboxed inside the box.
    The frontend owns the actual CSS object-fit for each value.
    """

    FULL_WIDTH = "full_width"  # fill width, crop bottom — the default
    WHOLE_PAGE = "whole_page"  # show the whole page, letterboxed


DEFAULT_TILE_PREVIEW: Final[TilePreview] = TilePreview.FULL_WIDTH


def _resolve_tile_preview(blob: dict[str, Any]) -> TilePreview:
    """Pick the stored preview mode, falling back for absent/garbage values."""
    raw = blob.get("tile_preview")
    if isinstance(raw, str) and raw in {mode.value for mode in TilePreview}:
        return TilePreview(raw)
    return DEFAULT_TILE_PREVIEW


DEFAULT_PHONE_COLUMNS: Final[int] = 2
_ALLOWED_PHONE_COLUMNS: Final[frozenset[int]] = frozenset({1, 2, 3})


def _coerce_phone_columns(value: object) -> int:
    """Coerce any stored/submitted value to an allowed column count.

    Tolerant like :func:`_resolve_tile_preview`: a non-int, an out-of-range
    number, or a hand-edited string resolves to the default rather than raising.
    """
    if isinstance(value, bool):  # bool is an int subclass — reject it explicitly
        return DEFAULT_PHONE_COLUMNS
    if isinstance(value, int) and value in _ALLOWED_PHONE_COLUMNS:
        return value
    return DEFAULT_PHONE_COLUMNS


def _resolve_phone_columns(blob: dict[str, Any]) -> int:
    """Pick the stored phone column count, falling back for absent/garbage values."""
    return _coerce_phone_columns(blob.get("phone_columns"))


DEFAULT_HIDE_SUMMARY_MOBILE: Final[bool] = False


def _resolve_hide_summary_mobile(blob: dict[str, Any]) -> bool:
    """Pick the stored "hide tile description on mobile" flag.

    Tolerant like the other appearance resolvers: only a real ``bool`` counts;
    anything else (absent key, a hand-edited string/number) resolves to the
    default rather than raising.
    """
    raw = blob.get("hide_summary_mobile")
    return raw if isinstance(raw, bool) else DEFAULT_HIDE_SUMMARY_MOBILE


DEFAULT_ASK_PROFILE: Final[str] = ""
# Hard cap on the "About you" notes Ask reads every turn. Generous for a
# household (a few dozen lines) and small next to the tool results a turn
# already ships; the point is that a runaway paste cannot become a prompt.
MAX_ASK_PROFILE_CHARS: Final[int] = 4000


def _resolve_ask_profile(blob: dict[str, Any]) -> str:
    """Pick the stored Ask profile ("About you" notes), stripped.

    Tolerant like the other resolvers: only a real ``str`` counts; anything
    else (absent key, a hand-edited number/list) resolves to the empty default
    rather than raising. Over-long stored text is clipped to the cap so a
    blob written before the cap existed cannot exceed it on read.
    """
    raw = blob.get("ask_profile")
    if not isinstance(raw, str):
        return DEFAULT_ASK_PROFILE
    return raw.strip()[:MAX_ASK_PROFILE_CHARS]


class AskProfilePreferences(BaseModel):
    """Body of PUT /api/settings/ask-profile — the user's "About you" notes.

    Unlike the appearance flags this is **not** coerced on failure: the text is
    the user's own words, so an over-long body is a ``422`` they can act on,
    not a silent truncation.
    """

    ask_profile: str = Field(default=DEFAULT_ASK_PROFILE, max_length=MAX_ASK_PROFILE_CHARS)

    @field_validator("ask_profile", mode="after")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class DockPosition(StrEnum):
    """Where the freeform-card action dock docks on the dashboard.

    A named token, not a coordinate: the frontend owns the actual CSS
    placement for each position, so the layout can be retuned without a
    schema or data migration.
    """

    TOP_LEFT = "top-left"
    TOP_MIDDLE = "top-middle"
    TOP_RIGHT = "top-right"  # the default
    BOTTOM_LEFT = "bottom-left"
    BOTTOM_RIGHT = "bottom-right"


DEFAULT_DOCK_POSITION: Final[DockPosition] = DockPosition.TOP_RIGHT


def _resolve_dock_position(blob: dict[str, Any]) -> DockPosition:
    """Pick the stored dock position, falling back to the default for absent/garbage.

    Tolerant like :func:`_resolve_background_tone`: an unknown or hand-edited
    value resolves to the default rather than raising.
    """
    raw = blob.get("dock_position")
    if isinstance(raw, str) and raw in {position.value for position in DockPosition}:
        return DockPosition(raw)
    return DEFAULT_DOCK_POSITION


class AppearancePreferences(BaseModel):
    """Body of PUT /api/settings/appearance — page-canvas tone + tile preview + dock position."""

    background_tone: BackgroundTone
    tile_preview: TilePreview = DEFAULT_TILE_PREVIEW
    dock_position: DockPosition = DEFAULT_DOCK_POSITION
    phone_columns: int = DEFAULT_PHONE_COLUMNS
    hide_summary_mobile: bool = DEFAULT_HIDE_SUMMARY_MOBILE

    @field_validator("background_tone", mode="before")
    @classmethod
    def _default_unknown(cls, value: object) -> BackgroundTone:
        """Coerce an unknown/garbage tone to the default (never a 422)."""
        if isinstance(value, str) and value in {tone.value for tone in BackgroundTone}:
            return BackgroundTone(value)
        return DEFAULT_BACKGROUND_TONE

    @field_validator("tile_preview", mode="before")
    @classmethod
    def _default_unknown_tile_preview(cls, value: object) -> TilePreview:
        """Coerce an unknown/garbage preview mode to the default (never a 422)."""
        if isinstance(value, str) and value in {mode.value for mode in TilePreview}:
            return TilePreview(value)
        return DEFAULT_TILE_PREVIEW

    @field_validator("dock_position", mode="before")
    @classmethod
    def _default_unknown_dock_position(cls, value: object) -> DockPosition:
        """Coerce an unknown/garbage dock position to the default (never a 422)."""
        if isinstance(value, str) and value in {position.value for position in DockPosition}:
            return DockPosition(value)
        return DEFAULT_DOCK_POSITION

    @field_validator("phone_columns", mode="before")
    @classmethod
    def _default_out_of_range_phone_columns(cls, value: object) -> int:
        """Coerce an unknown/out-of-range column count to the default (never a 422)."""
        return _coerce_phone_columns(value)

    @field_validator("hide_summary_mobile", mode="before")
    @classmethod
    def _default_non_bool_hide_summary_mobile(cls, value: object) -> bool:
        """Coerce a non-bool flag to the default (never a 422)."""
        return value if isinstance(value, bool) else DEFAULT_HIDE_SUMMARY_MOBILE


# Per-kind tile border colours are stored as raw ``#rrggbb`` hex — unlike the
# named ``background_tone`` token — because the Settings colour picker offers an
# arbitrary colour, not a fixed palette. The *defaults* still live frontend-side
# (assets + api/settings.ts), so only user overrides are persisted here.
_HEX_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")

# Cap the stored map so a hand-edited blob can never carry an unbounded palette;
# there are only ~15 seeded kinds, so this is generous headroom.
MAX_KIND_COLOURS: Final[int] = 64


def _clean_kind_colors(raw: object) -> dict[str, str]:
    """Keep only ``{slug: '#rrggbb'}`` pairs, hex lower-cased; drop the rest.

    Tolerant like :meth:`DashboardPreferences._clean`: a non-dict, an unknown
    value type, or a malformed/short hex is dropped rather than raising, so a
    hand-edited preferences blob never 500s the dashboard.
    """
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, str] = {}
    for slug, value in raw.items():
        if len(cleaned) >= MAX_KIND_COLOURS:
            break
        if isinstance(slug, str) and slug and isinstance(value, str) and _HEX_COLOUR.match(value):
            cleaned[slug] = value.lower()
    return cleaned


def _resolve_kind_colors(blob: dict[str, Any]) -> dict[str, str]:
    """The stored per-kind colour overrides, cleaned; empty when unset."""
    return _clean_kind_colors(blob.get("kind_colors"))


class KindColorsPreferences(BaseModel):
    """Body of PUT /api/settings/kind-colors — per-kind tile border colours.

    A sparse map of kind slug → ``#rrggbb``. Only overrides are stored; a kind
    absent from the map falls back to the frontend's built-in default palette,
    and an empty map resets every kind to its default. Malformed entries are
    dropped (never a 422), matching the other tolerant preference resolvers.
    """

    kind_colors: dict[str, str] = {}

    @field_validator("kind_colors", mode="before")
    @classmethod
    def _clean(cls, value: object) -> dict[str, str]:
        return _clean_kind_colors(value)


class NotificationEvent(StrEnum):
    """A document event a user can choose to be pushed about (via Pushover)."""

    DOCUMENT_SUCCESS = "document_success"  # finished the full pipeline
    PROCESSING_ERROR = "processing_error"  # failed somewhere in the pipeline
    NEEDS_REVIEW = "needs_review"  # processed but low-confidence / flagged
    DUPLICATE = "duplicate"  # ingested content already in the library
    EMAIL_HELD = "email_held"  # an email was held for review instead of filed


#: New users get nothing until they opt in — notifications are off by default.
DEFAULT_NOTIFICATION_EVENTS: Final[list[NotificationEvent]] = []


def _clean_events(value: object) -> list[NotificationEvent]:
    """Keep only known event keys, de-duplicated, order preserved.

    Tolerant like :meth:`DashboardPreferences._clean`: unknown/garbage values
    are dropped rather than raising, so a hand-edited row or a renamed event
    can never 422 a settings save.
    """
    if not isinstance(value, list):
        return []
    valid = {event.value for event in NotificationEvent}
    seen: set[str] = set()
    cleaned: list[NotificationEvent] = []
    for item in value:
        if isinstance(item, str) and item in valid and item not in seen:
            seen.add(item)
            cleaned.append(NotificationEvent(item))
    return cleaned


def _clean_addresses(value: object) -> list[str]:
    """Normalise a list of email addresses: lowercased, stripped, de-duplicated.

    The from-addresses a user forwards mail from (email-in attribution). Tolerant
    like the other preference cleaners — garbage is dropped, never a 422.
    """
    if not isinstance(value, list):
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in value:
        if isinstance(item, str):
            address = item.strip().lower()
            if address and address not in seen:
                seen.add(address)
                cleaned.append(address)
    return cleaned


class NotificationSettingsIn(BaseModel):
    """Body of PUT /api/settings/notifications (write model).

    The Pushover credentials are secrets: an absent or empty ``pushover_*``
    value means "leave the stored one unchanged" (so saving only ``events``
    never wipes the token). ``pushover_device`` and ``events`` are echoed back
    in the read model, so they are authoritative from the payload.
    """

    enabled: bool = False
    pushover_app_token: str | None = None
    pushover_user_key: str | None = None
    pushover_device: str | None = None
    events: list[NotificationEvent] = Field(default_factory=list)
    # Attach a picture of the document's first page. Off unless asked for: the
    # page is uploaded to Pushover, a third party.
    include_image: bool = False
    # From-addresses this user forwards mail from (email-in attribution): an
    # email whose sender matches is owned by — and notified to — this user.
    email_forward_addresses: list[str] = Field(default_factory=list)

    @field_validator("events", mode="before")
    @classmethod
    def _clean(cls, value: object) -> list[NotificationEvent]:
        return _clean_events(value)

    @field_validator("email_forward_addresses", mode="before")
    @classmethod
    def _clean_addrs(cls, value: object) -> list[str]:
        return _clean_addresses(value)

    @field_validator("pushover_app_token", "pushover_user_key", "pushover_device", mode="before")
    @classmethod
    def _blank_to_none(cls, value: object) -> object:
        """Treat an empty/whitespace string as absent (keep-existing)."""
        if isinstance(value, str) and not value.strip():
            return None
        return value


class NotificationSettingsOut(BaseModel):
    """Resolved notification settings (read model) — never exposes secrets.

    The raw Pushover token/key are write-only; the client only learns whether
    each is configured (``*_set``), so a leaked ``/auth/me`` or ``/settings``
    response cannot reveal a user's credentials.
    """

    enabled: bool
    pushover_app_token_set: bool
    pushover_user_key_set: bool
    pushover_device: str | None
    events: list[NotificationEvent]
    include_image: bool
    email_forward_addresses: list[str]


@dataclass(frozen=True, slots=True)
class NotificationCredentials:
    """Internal: the secrets + event set needed to actually send a push.

    Returned by :func:`get_notification_credentials` only when a user is fully
    configured (enabled + both credentials present). Never serialized.
    """

    app_token: str
    user_key: str
    device: str | None
    events: frozenset[NotificationEvent]
    include_image: bool


def _notifications_blob(preferences: dict[str, Any] | None) -> dict[str, Any]:
    """The ``notifications`` sub-dict of a preferences blob (empty if absent)."""
    blob = (preferences or {}).get("notifications")
    return blob if isinstance(blob, dict) else {}


def resolve_notification_settings(
    preferences: dict[str, Any] | None,
) -> NotificationSettingsOut:
    """Resolve a stored ``preferences`` blob to the secret-safe read model."""
    blob = _notifications_blob(preferences)
    app_token = blob.get("pushover_app_token")
    user_key = blob.get("pushover_user_key")
    device = blob.get("pushover_device")
    return NotificationSettingsOut(
        enabled=bool(blob.get("enabled", False)),
        pushover_app_token_set=bool(app_token),
        pushover_user_key_set=bool(user_key),
        pushover_device=device if isinstance(device, str) and device else None,
        events=_clean_events(blob.get("events", DEFAULT_NOTIFICATION_EVENTS)),
        include_image=blob.get("include_image") is True,
        email_forward_addresses=_clean_addresses(blob.get("email_forward_addresses", [])),
    )


def get_notification_credentials(
    preferences: dict[str, Any] | None,
) -> NotificationCredentials | None:
    """Return send-ready credentials, or ``None`` if the user can't be pushed.

    ``None`` whenever notifications are disabled, either credential is missing,
    or no events are selected — the caller (the dispatcher) then sends nothing.
    """
    blob = _notifications_blob(preferences)
    if not blob.get("enabled"):
        return None
    app_token = blob.get("pushover_app_token")
    user_key = blob.get("pushover_user_key")
    if not (isinstance(app_token, str) and isinstance(user_key, str)):
        return None
    events = frozenset(_clean_events(blob.get("events", [])))
    if not events:
        return None
    device = blob.get("pushover_device")
    return NotificationCredentials(
        app_token=app_token,
        user_key=user_key,
        device=device if isinstance(device, str) and device else None,
        events=events,
        include_image=blob.get("include_image") is True,
    )


class LLMSurfaceOut(BaseModel):
    """One switchable LLM surface, as the Settings view renders it."""

    surface: str
    label: str
    description: str
    #: What this surface uses in the household the request works in.
    backend: Literal["api", "subscription"]
    #: What the operator set for the instance (the override, else the
    #: environment). ``backend`` is ``api`` instead wherever the household may
    #: not use the subscription (docs/llm-backends.md §2.1). ``None`` for
    #: anyone but the operator.
    instance_backend: Literal["api", "subscription"] | None
    # What the environment would give if the override row were deleted, so the
    # UI can show "overridden" rather than leaving the admin guessing whether a
    # value is deployed config or something a person changed.
    default: Literal["api", "subscription"]
    overridden: bool
    # The model this surface answers with (e.g. `claude-opus-4-8`). Instance
    # config, not a secret, and readable by every signed-in user so the Ask
    # composer can say what will answer.
    model: str


class LLMBackendsOut(BaseModel):
    """The LLM backend section of the Settings view.

    Instance-wide, not per-user. Readable by any signed-in user (it explains why
    Ask behaves as it does); only an admin may change it.
    """

    surfaces: list[LLMSurfaceOut]
    # "healthy" / "degraded" / "unhealthy" plus a human-readable reason. Present
    # regardless of the current backend so an admin can tell *before* switching
    # whether the subscription would work.
    # ``None`` for anyone but the operator: how the host is set up is theirs.
    credentials_status: str | None
    credentials_detail: str | None
    api_key_configured: bool
    editable: bool
    #: Whether the household the request works in may use the operator's
    #: subscription; ``None`` when it works in no household.
    subscription_allowed: bool | None = None


class LLMBackendIn(BaseModel):
    """Set one surface's backend."""

    backend: Literal["api", "subscription"]


class UserPreferences(BaseModel):
    """All resolved per-user display preferences (read model).

    Returned by GET /api/settings and embedded in ``UserOut``. Writes are
    split per concern (dashboard fields vs appearance vs notifications) so each
    Settings tab saves independently; this model is the union the client reads
    back.
    """

    dashboard_fields: list[DashboardField]
    background_tone: BackgroundTone
    tile_preview: TilePreview
    dock_position: DockPosition
    phone_columns: int
    hide_summary_mobile: bool
    kind_colors: dict[str, str]
    notifications: NotificationSettingsOut
    # Free-text "About you" notes appended to the Ask prompt (docs/ask.md §1.2).
    ask_profile: str


def resolve_preferences(preferences: dict[str, Any] | None) -> UserPreferences:
    """Resolve the stored ``preferences`` blob to the full read model.

    Reuses :func:`resolve_dashboard_preferences` for field cleaning/defaults
    and :func:`_resolve_background_tone` for the canvas tone.
    """
    blob = preferences or {}
    return UserPreferences(
        dashboard_fields=resolve_dashboard_preferences(blob).dashboard_fields,
        background_tone=_resolve_background_tone(blob),
        tile_preview=_resolve_tile_preview(blob),
        dock_position=_resolve_dock_position(blob),
        phone_columns=_resolve_phone_columns(blob),
        hide_summary_mobile=_resolve_hide_summary_mobile(blob),
        kind_colors=_resolve_kind_colors(blob),
        notifications=resolve_notification_settings(blob),
        ask_profile=_resolve_ask_profile(blob),
    )


class EmailTriageHoldOut(BaseModel):
    """The hold-for-review switches (see docs/ingestion.md, "Held for review")."""

    enabled: bool  # master switch — false reverts every trigger to pre-hold behaviour
    below_substance: bool
    unknown_senders: bool


class EmailTriageAllowlistOut(BaseModel):
    """Sender allowlist state — the count only, never the addresses.

    Any authenticated user can read this page, so the allowlisted addresses
    themselves (other people's email addresses) are not exposed.
    """

    # False only when mail is not routed by address and the instance-wide list
    # is empty: then every sender is accepted. Routed, the household's own list
    # is always in force, and empty lets no one in.
    configured: bool
    count: int


class EmailTriageNoiseFilterOut(BaseModel):
    """The deterministic noise gate and its tiny-image/decoration thresholds."""

    enabled: bool
    tiny_image_max_bytes: int
    tiny_image_max_edge_px: int
    # Decoration-image signal ceilings (>= 2 of filename/size/shape must fire).
    decoration_max_bytes: int
    decoration_max_edge_px: int


class EmailTriageLabelOut(BaseModel):
    """The optional per-email LLM label pass (see library.email_label)."""

    enabled: bool  # the LIBRARY_EMAIL_LABEL_ENABLED flag
    active: bool  # enabled AND an Anthropic API key is configured
    model: str
    daily_budget_usd: float
    body_snippet_chars: int
    prompt_version: str


class EmailTriageBodySubstanceOut(BaseModel):
    """The body-substance gate thresholds (module constants in email_ingest)."""

    min_words: int
    min_chars: int


class EmailTriageOut(BaseModel):
    """Effective email-in triage configuration (GET /api/settings/email-triage).

    Instance-wide and read-only — computed from ``get_settings()`` so it always
    reflects the live environment. Secret-free by construction: no credentials,
    no host details beyond the configured boolean, no allowlist addresses.
    """

    email_in_configured: bool  # LIBRARY_EMAIL_HOST is set (the poller runs)
    poll_minutes: int
    held_folder: str
    processed_folder: str
    hold: EmailTriageHoldOut
    allowlist: EmailTriageAllowlistOut
    noise_filter: EmailTriageNoiseFilterOut
    label: EmailTriageLabelOut
    body_substance: EmailTriageBodySubstanceOut
    imap_timeout_seconds: float


class EmailSkipDecisionOut(BaseModel):
    """One skipped item from a stored per-email selection trace.

    A compact projection of the ``SelectionDecision.as_detail()`` shape: only
    what a human needs to judge "was this skip right?" — no mime/size/stage.
    """

    kind: str  # "attachment" or "body"
    filename: str | None
    reason: str | None  # the stable skip code (e.g. decoration_image)
    detail: str | None  # the human sentence behind the reason


class EmailRecentSkipOut(BaseModel):
    """One email whose selection skipped at least one item.

    The stored row keeps the FULL decision list; this projection returns only
    the decisions that were actual skips (reason in the skip-reason set), so
    the payload stays compact.
    """

    id: int
    message_id: str | None
    subject: str | None
    from_address: str | None
    created_at: datetime
    decisions: list[EmailSkipDecisionOut]


class EmailRecentSkipsOut(BaseModel):
    """Body of GET /api/settings/email-triage/recent-skips (newest first)."""

    recent_skips: list[EmailRecentSkipOut]


class ActiveHouseholdIn(BaseModel):
    """Body of POST /api/auth/active-household."""

    model_config = ConfigDict(extra="forbid")

    household_id: int = Field(ge=1, description="A household you are a member of.")


class ActiveHouseholdOut(BaseModel):
    """The household the user's requests work in, and their role there."""

    id: int
    name: str
    role: str = Field(description="viewer, member, admin or owner")


class UserOut(BaseModel):
    """The authenticated user (login response and GET /api/auth/me)."""

    id: int
    username: str
    display_name: str
    is_operator: bool = Field(
        description="Whether this user runs the instance (docs/admin.md §1.1.1)."
    )
    is_admin: bool = Field(
        description="Deprecated: the same value as is_operator, kept for one release."
    )
    active_household: ActiveHouseholdOut | None = Field(
        description="The household requests work in and the user's role there; null when "
        "there is none to work in (no membership, or several and none chosen)."
    )
    preferences: UserPreferences
    email: str | None = Field(
        default=None, description="The account's own email address; null when it has none."
    )
    email_verified: bool = Field(
        default=False,
        description="Whether that address is confirmed; false when there is no address.",
    )
    is_demo: bool = Field(
        description="Whether this is a throwaway account of the public demo, refused the "
        "routes docs/admin.md §1.1.3 lists for demo accounts.",
    )


class TokenCreateRequest(BaseModel):
    """Body of POST /api/auth/tokens."""

    name: Annotated[str, StringConstraints(min_length=1, max_length=255)]


class TokenCreatedResponse(BaseModel):
    """201 body of POST /api/auth/tokens — the only time the secret appears."""

    id: int
    name: str
    token: str = Field(description="The bearer secret. Shown once; store it now.")
    created_at: datetime
    household_id: int = Field(
        description="The household the token works in: the one the request worked in."
    )


class TokenInfo(BaseModel):
    """One row of GET /api/auth/tokens; never contains secrets or hashes."""

    id: int
    name: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    household_id: int | None = Field(
        description="The household the token works in; null for a token made before "
        "tokens named one and not used since."
    )


class HouseholdChoice(BaseModel):
    """A household the signed-in user can connect an app to."""

    id: int
    name: str


class OAuthRequestOut(BaseModel):
    """GET /api/oauth/requests/{id}: what the consent page shows."""

    client_id: str
    client_name: str | None = Field(description="As the client registered it; may be absent.")
    redirect_uri: str = Field(description="Where the answer is sent (the client's callback).")
    redirect_host: str = Field(description="The host of redirect_uri, for display.")
    scopes: list[str]
    expires_at: datetime
    expired: bool = Field(description="True once past expires_at; approving then answers 410.")
    households: list[HouseholdChoice] = Field(
        description="The signed-in user's households, in id order: the app is connected to "
        "one of them. With several, approving needs household_id."
    )


class OAuthApproveIn(BaseModel):
    """Optional body of POST /api/oauth/requests/{id}/approve.

    ``extra="forbid"``: a misspelt field is a 422, never a silently
    ignored choice that connects the app to another household.
    """

    model_config = ConfigDict(extra="forbid")

    household_id: int | None = Field(
        default=None,
        ge=1,
        le=2**63 - 1,
        description="The household to connect the app to; omit when the user has only one.",
    )


class OAuthRedirectOut(BaseModel):
    """POST /api/oauth/requests/{id}/approve|deny: send the browser here next."""

    redirect_to: str = Field(
        description="The client's redirect URI with code (or error=access_denied), state and iss."
    )


class OAuthGrantOut(BaseModel):
    """One row of GET /api/oauth/grants: an app connected over OAuth."""

    id: int
    client_id: str
    client_name: str | None
    created_at: datetime
    last_used_at: datetime | None
    household_id: int | None = Field(
        description="The household the app works in; null for a connection made before "
        "connections named one and not used since."
    )


class JobInfo(BaseModel):
    """One row from GET /api/jobs: a Procrastinate job enriched with the
    pipeline state of the document it processes (when it has one).

    The document fields are null for jobs without a ``document_id`` (e.g. the
    periodic email poll) or whose document has since been deleted.
    """

    id: int
    status: str
    task_name: str
    attempts: int
    scheduled_at: datetime | None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    document_id: int | None
    active: bool
    document_title: str | None = None
    document_status: str | None = None
    error: str | None = None
    cost_usd: float | None = None
    tokens: int | None = None


class MarkdownPage(BaseModel):
    """One page of a document's per-page markdown rendering."""

    page_number: int
    markdown: str


class MarkdownResponse(BaseModel):
    """Body of GET /api/documents/{id}/markdown."""

    page_count: int
    pages: list[MarkdownPage]


class DocumentsOverTimeQuery(BaseModel):
    """The query string of ``GET /api/stats/documents-over-time``.

    ``extra="forbid"``: a parameter the route does not know (a misspelt
    ``date_form``) answers ``422`` instead of being dropped, which would
    return the unfiltered series with a ``200``.
    """

    model_config = ConfigDict(extra="forbid")

    interval: Literal["month", "week", "day"] = "month"
    date_field: Literal["added", "document_date"] = "added"
    split: Literal["source"] | None = None
    date_from: date | None = Field(
        default=None, description="Inclusive lower bound on the counted date field."
    )
    date_to: date | None = Field(
        default=None, description="Inclusive upper bound on the counted date field."
    )
    kind: str | None = Field(default=None, description="Kind slug, e.g. `invoice`.")
    source: DocumentSource | None = None

    @model_validator(mode="after")
    def _window_is_in_order(self) -> "DocumentsOverTimeQuery":
        # A reversed window would answer 200 with no rows, which reads as
        # "nothing was added". The MCP tool refuses it the same way.
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_from > self.date_to
        ):
            raise ValueError(f"date_from {self.date_from} is after date_to {self.date_to}")
        return self


class DocumentsOverTimeRow(BaseModel):
    """One period of the series; ``by_source`` only when split by source."""

    period: str
    period_start: date
    count: int
    by_source: dict[str, int] | None = None


class DocumentsOverTimeCoverage(BaseModel):
    """How much of the matching set the rows account for."""

    matched: int
    included: int
    excluded: dict[str, int]
    needs_review: int


class DocumentsOverTimeTimeline(BaseModel):
    """What the series counts, and whether its last period is still running."""

    date_field: Literal["added", "document_date"]
    interval: Literal["month", "week", "day"]
    time_zone: str
    first_period: str | None
    last_period: str | None
    partial_last_period: bool


class DocumentsOverTimeOut(BaseModel):
    """The documents-over-time series (``structured_query.count_over_time``)."""

    result_type: Literal["count_over_time"]
    rows: list[DocumentsOverTimeRow]
    coverage: DocumentsOverTimeCoverage
    timeline: DocumentsOverTimeTimeline
