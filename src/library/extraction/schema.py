"""Pydantic schema for Claude structured-output metadata extraction.

This model is the ``output_format`` passed to ``client.messages.parse()``.
Structured outputs do not support numeric min/max, string-length, or
array-length constraints, so anything of that shape is either instructed in
the prompt (summary length, tag style) or normalised by validators here
(tag slugs and cap, defensive amount parsing).

Date fields are typed ``date | None`` — pydantic renders them in the JSON
schema as ``{"type": "string", "format": "date"}``, which is in the
supported structured-outputs format list, and callers get real ``date``
objects. A before-validator trims whitespace and maps empty/placeholder
strings to ``None`` so sloppy-but-harmless model output degrades to "no
date"; a genuinely malformed date still raises a ``ValidationError``, which
the extractor treats as a parse failure and escalates.
"""

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

# The seeded rows of the `kinds` table: 11 from migration 0001, the three
# general-reference kinds from 0010 (reference, research, note), and `quote`
# from 0017 — 15 in total. Constraining the schema to these slugs means the
# model can never invent a kind; "other" is the explicit catch-all.
#
# This Literal is the single source of truth and KIND_SLUGS is derived from
# it (never the reverse — `Literal[*KIND_SLUGS]` does not type-check and
# pydantic will not accept it). A slug missing here is unreachable: the
# classification prompt is built from KIND_SLUGS and the structured-output
# schema rejects anything outside the Literal. `tests/test_migrations.py`
# pins this set to what the migrations actually seed.
KindSlug = Literal[
    "invoice",
    "receipt",
    "certificate",
    "utility-bill",
    "parking-ticket",
    "warranty",
    "manual",
    "reference",
    "research",
    "note",
    "letter",
    "contract",
    "ticket",
    "quote",
    "tax",
    "other",
]

KIND_SLUGS: tuple[str, ...] = get_args(KindSlug)

MAX_TAGS: int = 8
MAX_TOPICS: int = 12

# Strings the model sometimes emits instead of null for an absent date.
_DATE_PLACEHOLDERS: frozenset[str] = frozenset({"", "unknown", "none", "null", "n/a", "-"})


def _coerce_date(value: object) -> object:
    """Map empty/placeholder strings to None; leave real values for pydantic."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.lower() in _DATE_PLACEHOLDERS:
            return None
        return stripped
    return value


def normalize_amount_string(value: str | None) -> str | None:
    """Defensively normalise a decimal string; unparseable becomes None.

    A wrong amount is recoverable in the UI, but failing a whole structured
    output over "€ 12,50" is not worth it — hence normalise-or-drop instead of
    raise. Shared by :class:`ExtractedMetadata` and the repair schema
    (``library.extraction.repair.RepairMetadata``).
    """
    if value is None:
        return None
    cleaned = re.sub(r"[^\d.,\-]", "", value)
    if "," in cleaned and "." in cleaned:
        # Whichever separator comes last is the decimal point.
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return str(Decimal(cleaned))
    except InvalidOperation:
        return None


def normalize_currency_code(value: str | None) -> str | None:
    """Uppercase and validate an ISO 4217 code; anything else becomes None."""
    if value is None:
        return None
    code = value.strip().upper()
    return code if re.fullmatch(r"[A-Z]{3}", code) else None


# Mirrors `library.models.AmountKind`'s values. Kept as a plain string tuple
# here (rather than importing the enum) because this module is the Anthropic
# structured-output schema and has no other dependency on the ORM models;
# `apply.py` is what bridges a validated string to the real `AmountKind`.
AMOUNT_KINDS: tuple[str, ...] = (
    "payment_due",
    "payment_made",
    "assessment",
    "refund",
    "coverage_limit",
    "balance",
    "estimate",
    "none",
)


def normalize_amount_kind(value: str | None) -> str | None:
    """Map a model's answer onto one of ``AMOUNT_KINDS``, or None.

    Anything unrecognised becomes None rather than a guess. None is treated as
    not-summable downstream, so a misread can only ever cause a document to be
    left out of a total — never wrongly added to one.
    """
    if value is None:
        return None
    candidate = value.strip().lower().replace(" ", "_").replace("-", "_")
    return candidate if candidate in AMOUNT_KINDS else None


# Mirrors ``library.models.Document.reference``'s column width
# (``String(128)``). Truncating here, at the point the value is created,
# keeps both the ingest path and the amount backfill safe without either
# needing to know the column's width itself.
MAX_REFERENCE_CHARS: int = 128


class ExtractedMetadata(BaseModel):
    """Structured metadata Claude extracts from one document."""

    model_config = ConfigDict(extra="forbid")

    kind_slug: KindSlug = Field(
        description=(
            "The single document type that fits best. invoice = a request for "
            "payment now due (amount owed, often a due date); quote = a priced "
            "offer or estimate for work not yet done and not yet owed (Dutch "
            "'offerte'), which is NOT an invoice even though it carries a total; "
            "receipt = proof a payment "
            "already happened; utility-bill = a recurring charge from an "
            "energy, water, telecom or internet provider (prefer over invoice for "
            "utilities); tax = an assessment, demand, refund decision, return "
            "request or other letter from a tax authority about tax (national tax "
            "office, municipal tax department, water board); letter = "
            "personal or official correspondence with no contractual terms; "
            "contract = an agreement both parties are bound by; certificate = "
            "attests a fact or qualification; warranty = a guarantee tied to a "
            "purchase; ticket = an admission or travel ticket; manual = product "
            "or how-to instructions; research = a paper or study; reference = "
            "general reference material; note = personal notes. Use 'other' only "
            "when nothing else fits."
        )
    )
    sender_name: str | None = Field(
        description=(
            "The organisation or person that ISSUED the document, in short "
            "canonical form (e.g. 'Eneco', not 'Eneco Services B.V.'). For a "
            "letter or email the signer is the sender: a sign-off such as 'Met "
            "vriendelijke groet, Y' / 'Best regards, Y' / 'Hoogachtend, Y' means "
            "Y (or Y's organisation) is the sender, NOT the recipient. null when "
            "genuinely unclear."
        )
    )
    recipient_name: str | None = Field(
        description=(
            "The person or organisation the document is addressed TO. The "
            "salutation is the strongest signal when it names someone: 'Dear "
            "John' / 'Beste John' / 'Geachte heer Mathews' / 'T.a.v. John "
            "Mathews' -> John Mathews. When the salutation names no one "
            "('Geachte heer/mevrouw', 'Dear Sir or Madam'), the name at the top "
            "of the address block (above the street address) is the recipient, "
            "a company included. A letter, invoice or personally-addressed "
            "notice almost always HAS a recipient even if only a first name; "
            "extract it. Never confuse the salutation (recipient) with the "
            "sign-off (sender). null only for impersonal material such as a "
            "manual or generic reference document."
        )
    )
    title: str
    summary: str
    document_date: Annotated[
        date | None,
        BeforeValidator(_coerce_date),
        Field(description="The document's own issue or print date. null when absent."),
    ]
    amount_total: str | None
    currency: str | None
    amount_kind: str | None = Field(
        default=None,
        description=(
            "What amount_total IS, not how much it is. One of: "
            "payment_due (an invoice or bill the reader owes); "
            "payment_made (a receipt or confirmation that money was paid); "
            "assessment (a tax or levy demand); "
            "refund (money returned to the reader, or an amount owed cancelled — a "
            "credit note, refund receipt or reversal); "
            "coverage_limit (an insurance sum insured or maximum payout — NOT "
            "money anyone paid); "
            "balance (an account or statement position); "
            "estimate (a quote or indicative price, not yet owed); "
            "none (the amount is incidental, or is zero because nothing is due). "
            "Choose coverage_limit whenever the figure is a ceiling the insurer "
            "would pay rather than a premium the reader paid. null if unsure — "
            "an unsure answer leaves the amount out of totals, which is safe; a "
            "confident wrong answer corrupts them."
        ),
    )
    reference: str | None = Field(
        default=None,
        description=(
            "The document's own invoice, order, booking or assessment number, "
            "exactly as printed. On a receipt or payment confirmation that names "
            "the invoice it pays, give that invoice's number, not the receipt's "
            "own receipt or transaction number. This is what links an invoice to "
            "the receipt that settles it, so copy it verbatim including any "
            "prefix or punctuation. null when the document shows no such number."
        ),
    )
    due_date: Annotated[
        date | None,
        BeforeValidator(_coerce_date),
        Field(
            description=(
                "A date by which the recipient must ACT — pay, respond, renew or "
                "return ('te betalen voor', 'uiterste betaaldatum', 'vervaldatum' "
                "on an invoice, 'pay by', 'due by'). An obligation deadline, NOT a "
                "validity end. null when the document imposes no deadline."
            )
        ),
    ]
    expiry_date: Annotated[
        date | None,
        BeforeValidator(_coerce_date),
        Field(
            description=(
                "A date after which the document or entitlement is NO LONGER "
                "VALID (passports, warranties, insurance, contracts: 'geldig "
                "tot', 'vervalt op', 'verloopt', 'valid until', 'expires'). A "
                "validity horizon, NOT a payment deadline. Never copy the same "
                "date into both due_date and expiry_date — pick the field the "
                "surrounding words match. null when nothing expires."
            )
        ),
    ]
    language: Literal["nld", "eng", "mixed", "unknown"]
    tags: list[str]
    topics: list[str] = []
    confidence: Literal["high", "low"]
    reasoning_note: str | None
    addressee_raw: str | None = Field(
        default=None,
        description=(
            "The verbatim name the salutation/addressee block is directed at "
            "(e.g. the exact text after 'Dear' / 'Beste' / 'T.a.v.'), copied as "
            "printed, before any canonicalisation. When the salutation names no "
            "one, the first line of the address block. null when the document "
            "has neither a named salutation nor an address block."
        ),
    )
    signer_raw: str | None = Field(
        default=None,
        description=(
            "The verbatim name in the sign-off block (e.g. the exact text after "
            "'Met vriendelijke groet,' / 'Best regards,'), copied as printed. "
            "null when the document is not signed."
        ),
    )

    @field_validator(
        "sender_name",
        "recipient_name",
        "reasoning_note",
        "addressee_raw",
        "signer_raw",
        "reference",
        mode="after",
    )
    @classmethod
    def _blank_to_none(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            return None
        return value.strip() if value else value

    @field_validator("reference", mode="after")
    @classmethod
    def _clamp_reference(cls, value: str | None) -> str | None:
        """Truncate rather than discard an over-long reference.

        A truncated reference is still useful evidence for matching an
        invoice to its receipt, whereas dropping it loses the link
        entirely. ``Document.reference`` is ``String(128)``; an unclamped
        value from the model raises a ``DataError`` at commit time,
        destroying the whole extraction — this keeps the value safe at the
        point it is created, before any caller can write it to that column.
        """
        return value[:MAX_REFERENCE_CHARS] if value else value

    @field_validator("amount_kind", mode="after")
    @classmethod
    def _normalize_amount_kind(cls, value: str | None) -> str | None:
        return normalize_amount_kind(value)

    @field_validator("amount_total", mode="after")
    @classmethod
    def _normalize_amount(cls, value: str | None) -> str | None:
        """Defensively normalise a decimal string; unparseable becomes None.

        A wrong amount is recoverable in the UI, but failing the whole
        extraction over "€ 12,50" is not worth it — hence normalise-or-drop
        instead of raise.
        """
        return normalize_amount_string(value)

    @field_validator("currency", mode="after")
    @classmethod
    def _normalize_currency(cls, value: str | None) -> str | None:
        return normalize_currency_code(value)

    @field_validator("tags", mode="after")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        """Lowercase-slugify, deduplicate, and cap at MAX_TAGS client-side.

        The schema cannot carry array-length or pattern constraints, so the
        prompt instructs the style and this validator enforces it.
        """
        slugs: list[str] = []
        for raw in value:
            slug = re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")
            if slug and slug not in slugs:
                slugs.append(slug)
        return slugs[:MAX_TAGS]

    @field_validator("topics", mode="after")
    @classmethod
    def _normalize_topics(cls, value: list[str]) -> list[str]:
        """Strip, case-insensitively deduplicate, and cap at MAX_TOPICS.

        Unlike tags, topics stay human-readable (not slugified): they are
        short prose phrases describing what a general document covers.
        """
        topics: list[str] = []
        seen: set[str] = set()
        for raw in value:
            cleaned = raw.strip()
            key = cleaned.lower()
            if cleaned and key not in seen:
                seen.add(key)
                topics.append(cleaned)
        return topics[:MAX_TOPICS]
