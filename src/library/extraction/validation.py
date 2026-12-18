"""Deterministic, zero-cost validation of extracted metadata.

Each rule inspects already-extracted fields and the source OCR text and may
emit a :class:`Finding`. The module is pure (stdlib + models only) so it is
unit-testable without a database. Alongside the value-shape rules, several
rules cross-check extracted values against bilingual cue words in the OCR text
(due/expiry wording, salutation, sign-off) to catch the model mislabeling or
missing a recipient, sender, or date.
"""

import re
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from library.models import Document, ReviewStatus

_MIN_PLAUSIBLE_DATE: date = date(1990, 1, 1)

# Below this many non-whitespace characters an image's OCR text is considered
# near-empty (a logo/decoration, not a document). Mirrors MIN_TEXT_CHARS in
# library.extraction.extractor — defined locally because this module must stay
# pure (stdlib + models only) and extractor.py pulls in the SDK/config/storage.
_DECORATION_IMAGE_MAX_CHARS: int = 20

# Bilingual (Dutch/English) cue-word sets for deterministic date cross-checks.
# Anchored on full tokens/phrases, NOT the "verval-" stem, because Dutch
# "vervaldatum" (a payment DUE date on an invoice) and "vervalt"/"verloopt" (an
# EXPIRY on a pass or policy) are near-homographs that must not collide.
_DUE_CUES = re.compile(
    r"vervaldatum|uiterste\s+betaaldatum|te\s+betalen\s+v[oó]{1,2}r|gelieve\s+te\s+betalen"
    r"|betaal\s+voor|due\s+by|due\s+date|payable\s+by|pay\s+by|payment\s+due|amount\s+due",
    re.IGNORECASE,
)
# A tax filing letter: the tax office's yearly notice of when returns and their
# payments are due. It carries a due cue and states no amount, so missing_amount
# has nothing to have missed (#311). Two marks, either is enough: the letter's
# title word, or a schedule's repeated filing-period term. An assessment names
# its one period once or twice, so the count keeps it out.
_FILING_LETTER_TITLE = re.compile(r"aangiftebrief|filing\s+letter", re.IGNORECASE)
_FILING_PERIOD = re.compile(
    r"aangiftetijdvak|tijdvak|filing\s+period|return\s+period|tax\s+period", re.IGNORECASE
)
_FILING_SCHEDULE_MIN_PERIODS = 3
# A printed money amount. Either a currency sign or code beside a digit, in
# either order and with or without a space ("EUR1234" as well as "€ 12"), or a
# figure written as money with no sign at all ("1.234,00", "987,50"): OCR often
# drops or misreads the euro sign. Dates, dotted tax numbers and grouped payment
# references have no comma followed by exactly two digits, so they do not match.
_PRINTED_AMOUNT = re.compile(
    r"(?:€|\$|£|(?<![a-z])(?:EUR|euro|USD|GBP))\s*\d"
    r"|\d\s*(?:€|(?:EUR|euro)(?![a-z]))"
    r"|(?<![\d.,])\d+(?:\.\d{3})*,\d{2}(?![\d,])",
    re.IGNORECASE,
)
_EXPIRY_CUES = re.compile(
    r"geldig\s+tot|vervalt\s+op|verloopt|houdbaar\s+tot|valid\s+(?:until|through|to)"
    r"|expir(?:es|y|ation)",
    re.IGNORECASE,
)
# A salutation/addressee block signals the document names a recipient. Kept
# precise to avoid firing on ordinary prose: the dotted "t.a.v." abbreviation
# (not the bare "tav" inside "octave"/"Batavia"), "geachte"/"dear", "ter
# attentie van", and "beste" only at the start of a line (a real salutation),
# never the everyday Dutch adjective "beste" ("best") mid-sentence.
_SALUTATION_CUES = re.compile(
    r"\bdear\b|\bgeachte\b|t\.a\.v\.|ter\s+attentie\s+van|^\s*beste\b",
    re.IGNORECASE | re.MULTILINE,
)
# Kinds where "vervaldatum" means a payment DUE date (invoices/utilities) vs.
# kinds where it means an EXPIRY (passes, warranties, contracts). The
# due/expiry cross-check only fires in the direction the kind makes unambiguous,
# so a passport's "vervaldatum" is not misread as a mislabeled due date.
_MONETARY_KINDS: frozenset[str] = frozenset({"invoice", "utility-bill", "receipt", "quote", "tax"})
_VALIDITY_KINDS: frozenset[str] = frozenset({"certificate", "warranty", "contract", "ticket"})
# Bilingual (Dutch/English) CATEGORY words that are not merchant names. A sender
# resolved to one of these (classically a till receipt where the model fell back
# to "Restaurant" because the printed name was hard to read) is effectively
# useless for finding the document later. Matched full-string, case-insensitive,
# NEVER substring: "Garage Spaarndam" is a real merchant name and must not fire.
_GENERIC_SENDER_NAMES: frozenset[str] = frozenset(
    {
        "restaurant",
        "café",
        "cafe",
        "bar",
        "hotel",
        "shop",
        "store",
        "winkel",
        "supermarkt",
        "supermarket",
        "bakkerij",
        "bakery",
        "garage",
        "tankstation",
        "apotheek",
        "pharmacy",
        "ziekenhuis",
        "hospital",
        "gemeente",
        "webshop",
        "market",
        "markt",
    }
)
# A sign-off block signals the document is signed (its sender).
_SIGNOFF_CUES = re.compile(
    r"met\s+vriendelijke\s+groet|vriendelijke\s+groeten|hoogachtend"
    r"|best\s+regards|kind\s+regards|yours\s+(?:sincerely|faithfully)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Finding:
    """One validation concern about a document's extracted metadata."""

    rule: str
    field: str | None
    severity: str  # "warn" for now; reserved for future "error"
    message: str


def email_findings(extra: dict[str, Any] | None) -> list[Finding]:
    """The email-channel rules, computable from ``Document.extra`` alone.

    Pure over the hints the email channel stamps at ingest
    (``email_siblings_dropped``, ``email_selection``) — no other document
    field is read. That independence is the point: the email channel runs
    these at document creation (``library.ingest.ingest_file``) so a flagged
    email item is ``needs_review`` immediately, even when extraction is
    disabled or has not run yet; :func:`validate` reuses them verbatim so an
    extraction pass later recomputes the same findings.
    """
    extra = extra if isinstance(extra, dict) else {}
    findings: list[Finding] = []

    # email_attachments_dropped — this document came from an email whose *other*
    # attachments could not be added (stamped on extra at ingest by email_ingest,
    # only-when-non-empty), so the reviewer knows files are missing from the set.
    dropped = extra.get("email_siblings_dropped")
    if isinstance(dropped, list) and dropped:
        names = [
            str(item.get("filename") or "an unnamed file")
            for item in dropped
            if isinstance(item, dict)
        ]
        listed = ", ".join(names) if names else "one or more files"
        count = len(names) or len(dropped)
        noun = "attachment" if count == 1 else "attachments"
        findings.append(
            Finding(
                "email_attachments_dropped",
                None,
                "warn",
                f"the email included {count} other {noun} that could not be added: {listed}",
            )
        )

    # email_item_ambiguous — this document came from an email item that selection
    # tagged as "probably_noise" (stamped on extra["email_selection"] by the
    # selection unit; that is the only verdict it ever writes for a flagged
    # item), so the reviewer confirms it is a real document.
    sel = extra.get("email_selection")
    if isinstance(sel, dict) and sel.get("verdict") == "probably_noise":
        note = sel.get("reason")
        message = (
            f"this email item was flagged as possibly not a real document: {note.strip()}"
            if isinstance(note, str) and note.strip()
            else "this email item was flagged as possibly not a real document"
        )
        findings.append(Finding("email_item_ambiguous", None, "warn", message))

    return findings


def _is_amountless_filing_letter(text: str) -> bool:
    """True for a tax filing letter that prints no amount: when to file and pay,
    never how much. A letter that does print an amount is not exempt, because an
    amount extraction failed to read is what missing_amount is for."""
    if _PRINTED_AMOUNT.search(text):
        return False
    return bool(_FILING_LETTER_TITLE.search(text)) or (
        len(_FILING_PERIOD.findall(text)) >= _FILING_SCHEDULE_MIN_PERIODS
    )


# A money figure with exactly two decimals, in Dutch ("1.234,56") or English
# ("1,234.56") grouping, with an optional minus sign (ASCII or U+2212) right
# before the digits. Not preceded by a digit or separator, and not followed by
# another digit or by a separator and a digit, so a date ("05.12.2026") or a
# grouped integer ("12,345") does not yield a figure.
_MONEY_FIGURE = re.compile(
    r"(?<![\d.,])([-\u2212]?)(\d{1,3}(?:[.,]\d{3})+|\d+)[.,](\d{2})(?![.,]?\d)"
)


def _printed_amounts(text: str) -> set[Decimal]:
    """The distinct money figures printed in ``text``, signed."""
    amounts: set[Decimal] = set()
    for sign, whole, cents in _MONEY_FIGURE.findall(text):
        value = Decimal(f"{re.sub(r'[.,]', '', whole)}.{cents}")
        amounts.add(-value if sign else value)
    return amounts


def _amount_appears(amount: Decimal, text: str) -> bool:
    """True if the amount's digits appear in the OCR text, or it adds up two printed figures.

    Compares on digit sequences so "12,00", "€ 12.00" and "12.00" all match a
    stored ``Decimal("12.00")``. Falls back to the integer part to tolerate
    totals printed without decimals. Lenient by design: a false "present" is
    safer than nagging on a correct amount.

    The sum case: a dual-fuel energy statement prints the electricity total
    and the gas total but never their sum, which is the correct amount. So an
    amount equal to two **distinct** printed figures counts as grounded.
    Distinct, because an email prints every figure twice (a plain and a
    formatted copy), and x + x would ground any doubled figure. Two terms
    only: each extra term widens what a wrong amount can match by chance.
    """
    text_digits = re.sub(r"\D", "", text)
    if not text_digits:
        return False
    cents = f"{amount:.2f}".replace(".", "")
    integer = str(int(amount))
    if cents in text_digits or integer in text_digits:
        return True
    printed = _printed_amounts(text)
    return any(amount - figure in printed and amount - figure != figure for figure in printed)


def validate(
    document: Document,
    *,
    kind_slug: str | None,
    sender_name: str | None,
    ocr_floor: float,
    today: date,
) -> list[Finding]:
    """Run every rule against a document; return the findings that fired."""
    findings: list[Finding] = []
    text = document.ocr_text or ""
    extraction = document.extra.get("extraction") if isinstance(document.extra, dict) else None
    extraction = extraction if isinstance(extraction, dict) else {}

    # amount_grounding — amount set but its digits are absent from the text.
    # Only meaningful when the model actually read the OCR text. When extraction
    # ran on the page IMAGE instead (input_mode "document"/"image" — the vision
    # fallback or the born-unusable-OCR path), the amount was grounded in the
    # image, not the OCR text, so its absence from thin OCR is expected, not a
    # review concern. Absent/legacy input_mode predates the image paths and was
    # always text, so it keeps the check.
    read_the_image = extraction.get("input_mode") in ("document", "image")
    if (
        document.amount_total is not None
        and text
        and not read_the_image
        and not _amount_appears(document.amount_total, text)
    ):
        findings.append(
            Finding(
                rule="amount_grounding",
                field="amount_total",
                severity="warn",
                message=(
                    f"{document.amount_total:.2f} does not appear anywhere in the document's text"
                ),
            )
        )

    # date_plausibility — future, ancient, or due/expiry before the document date.
    doc_date = document.document_date
    if doc_date is not None:
        if doc_date > today:
            findings.append(
                Finding(
                    "date_plausibility", "document_date", "warn", "document_date is in the future"
                )
            )
        elif doc_date < _MIN_PLAUSIBLE_DATE:
            findings.append(
                Finding(
                    "date_plausibility", "document_date", "warn", "document_date is implausibly old"
                )
            )
        if document.due_date is not None and document.due_date < doc_date:
            findings.append(
                Finding("date_plausibility", "due_date", "warn", "due_date is before document_date")
            )
        if document.expiry_date is not None and document.expiry_date < doc_date:
            findings.append(
                Finding(
                    "date_plausibility",
                    "expiry_date",
                    "warn",
                    "expiry_date is before document_date",
                )
            )
    else:
        # No document_date to anchor against, so the "before document_date"
        # checks above cannot fire — still catch an implausibly ancient due or
        # expiry date on its own (a common OCR misread, e.g. a 19xx year).
        for field_name, value in (
            ("due_date", document.due_date),
            ("expiry_date", document.expiry_date),
        ):
            if value is not None and value < _MIN_PLAUSIBLE_DATE:
                findings.append(
                    Finding(
                        "date_plausibility", field_name, "warn", f"{field_name} is implausibly old"
                    )
                )

    # due_expiry_grounding — the due/expiry mix-up caught deterministically. If a
    # date is set but the OCR text shows ONLY the opposite kind of cue word, the
    # model likely mislabeled it (classically a Dutch "vervaldatum" — a due date —
    # written into expiry_date).
    if text:
        has_due_cue = bool(_DUE_CUES.search(text))
        has_expiry_cue = bool(_EXPIRY_CUES.search(text))
        # Only fire in the direction the kind disambiguates, so an ambiguous
        # homograph (Dutch "vervaldatum" = due on an invoice, expiry on a pass)
        # is not misread against a correctly-extracted date.
        if (
            document.expiry_date is not None
            and has_due_cue
            and not has_expiry_cue
            and kind_slug in _MONETARY_KINDS
        ):
            findings.append(
                Finding(
                    "due_expiry_grounding",
                    "expiry_date",
                    "warn",
                    "expiry_date is set but the text shows only payment/due wording "
                    "(the date may belong in due_date)",
                )
            )
        if (
            document.due_date is not None
            and has_expiry_cue
            and not has_due_cue
            and kind_slug in _VALIDITY_KINDS
        ):
            findings.append(
                Finding(
                    "due_expiry_grounding",
                    "due_date",
                    "warn",
                    "due_date is set but the text shows only validity/expiry wording "
                    "(the date may belong in expiry_date)",
                )
            )

    # amount_currency_coupling — exactly one of amount/currency is set.
    if (document.amount_total is None) != (document.currency is None):
        findings.append(
            Finding(
                "amount_currency_coupling",
                "currency",
                "warn",
                "the amount and its currency must be set together",
            )
        )

    # missing_sender — a monetary document (a bill/receipt/invoice always has a
    # payee) whose sender we could not identify. Scoped to amount-bearing docs so
    # it stays specific and doesn't nag on notes or personal letters.
    if document.amount_total is not None and document.sender_id is None:
        findings.append(
            Finding(
                "missing_sender",
                "sender_id",
                "warn",
                "this looks like a bill or receipt but the sender could not be identified",
            )
        )

    # generic_sender — the sender resolved to a bare category word ("Restaurant",
    # "Winkel", …), not a merchant/organisation name. Classically a scanned till
    # receipt where the printed shop name was hard to read and the model fell
    # back to the venue type. Full-string match only: a real name that contains
    # a category word ("Garage Spaarndam") must not fire. A null sender is
    # missing_sender's job, not this rule's. The caller resolves the name from
    # the document's sender relationship and threads it in as ``sender_name``.
    if sender_name is not None and sender_name.strip().casefold() in _GENERIC_SENDER_NAMES:
        findings.append(
            Finding(
                "generic_sender",
                "sender",
                "warn",
                f'the sender "{sender_name.strip()}" is a generic category word, '
                "not the merchant or organisation name printed on the document",
            )
        )

    # missing_recipient — the document appears to name an addressee (a stored
    # verbatim addressee, or a salutation in the text) yet no recipient was
    # recorded. Serves the "a personally-addressed document has a recipient" goal.
    addressee_raw = extraction.get("addressee_raw")
    if document.recipient_id is None and (
        (isinstance(addressee_raw, str) and addressee_raw.strip())
        or (text and _SALUTATION_CUES.search(text))
    ):
        findings.append(
            Finding(
                "missing_recipient",
                "recipient_id",
                "warn",
                "the document appears to name a recipient but none was recorded",
            )
        )

    # missing_sender (signed letter) — a signed document with no sender, for the
    # non-monetary case the amount-bearing rule above does not cover.
    signer_raw = extraction.get("signer_raw")
    if (
        document.amount_total is None
        and document.sender_id is None
        and (
            (isinstance(signer_raw, str) and signer_raw.strip())
            or (text and _SIGNOFF_CUES.search(text))
        )
    ):
        findings.append(
            Finding(
                "missing_sender",
                "sender_id",
                "warn",
                "the document appears to be signed but the sender could not be identified",
            )
        )

    # missing_amount — the text carries a payment/due term ("te betalen", "due by",
    # "vervaldatum", …) but no amount was extracted. The classic thin-OCR image-PDF
    # miss: the letterhead's payment line was OCR'd while the body's total was not.
    # A safety net for the confident-but-wrong case the vision escalation (which
    # only fires on low confidence) does not catch. Scoped to monetary kinds so the
    # Dutch homograph "vervaldatum" (expiry on a passport/ID/warranty, not a due
    # date) does not spuriously flag those — same guard as due_expiry_grounding.
    # A tax filing letter is exempt: it has a due cue and no amount to find.
    if (
        document.amount_total is None
        and kind_slug in _MONETARY_KINDS
        and text
        and _DUE_CUES.search(text)
        and not (kind_slug == "tax" and _is_amountless_filing_letter(text))
    ):
        findings.append(
            Finding(
                "missing_amount",
                "amount_total",
                "warn",
                "the document mentions payment or a due date but no amount was extracted",
            )
        )

    # missing_date — a monetary document with an amount but no document_date: a
    # bill or receipt always carries a printed date. The date analogue of
    # missing_amount for the confident-but-wrong thin-OCR case (the total was
    # read but the date line was not). Scoped to monetary kinds so undated
    # reference material quoting a price is not nagged about.
    if (
        document.amount_total is not None
        and document.document_date is None
        and kind_slug in _MONETARY_KINDS
    ):
        findings.append(
            Finding(
                "missing_date",
                "document_date",
                "warn",
                "this looks like a bill or receipt but no document date was extracted",
            )
        )

    # ocr_confidence_gate — extraction built on low-confidence OCR. Moot when the
    # model read the page IMAGE instead (input_mode document/image — the vision
    # fallback or born-unusable-OCR path): the accepted extraction did not consume
    # the OCR text, so its confidence says nothing about the result. Same
    # image-vs-text gate as amount_grounding above.
    if (
        document.ocr_confidence is not None
        and document.ocr_confidence < ocr_floor
        and not read_the_image
    ):
        findings.append(
            Finding(
                "ocr_confidence_gate",
                None,
                "warn",
                f"OCR confidence {document.ocr_confidence:.0f} below floor {ocr_floor:.0f}",
            )
        )

    # no_text_extracted — the document reached the pipeline's end with no
    # searchable text at all. It still becomes `indexed` (that invariant is
    # deliberate: the original is stored and viewable, and OCR can be re-run),
    # but with nothing to search it is invisible to every text query and to Ask,
    # so it must not pass silently — it goes to the review queue with a named
    # rule, exactly like decoration_image.
    #
    # `not read_the_image` is the same guard amount_grounding uses, for the same
    # reason: below MIN_TEXT_CHARS the extractor reads the page image instead, so
    # a vision-rescued photo legitimately has empty `ocr_text` while its metadata
    # was grounded in the image. Flagging those would nag about the case the
    # vision fallback exists to handle.
    if not text.strip() and not read_the_image:
        findings.append(
            Finding(
                "no_text_extracted",
                None,
                "warn",
                "no text could be extracted from this document, so it cannot be "
                "found by search — the original is stored and OCR can be re-run",
            )
        )

    # decoration_image — an image document whose OCR yielded almost no text
    # AND whose extraction grounded nothing. Thin OCR alone is not enough:
    # below MIN_TEXT_CHARS the extractor reads the image itself (vision
    # fallback), which rescues real photographed receipts — those come back
    # with an amount, date, or sender and must stay quiet here. A logo yields
    # none of the groundable fields (titles/summaries don't count: the model
    # happily invents "Company X logo"), so requiring all three empty keeps
    # the rule pointed at decorations that slipped past ingest filtering
    # instead of hiding them behind generic empty_extraction/missing_* reasons.
    if (
        (document.mime_type or "").startswith("image/")
        and len(re.sub(r"\s", "", text)) < _DECORATION_IMAGE_MAX_CHARS
        and document.amount_total is None
        and document.document_date is None
        and document.sender_id is None
    ):
        findings.append(
            Finding(
                "decoration_image",
                None,
                "warn",
                "this image produced almost no text and is likely a logo or "
                "decoration rather than a real document",
            )
        )

    # empty_extraction — kind=other and nothing else learned (incl. no
    # title/summary, so a general doc with a real summary is not flagged).
    if (
        (kind_slug is None or kind_slug == "other")
        and document.sender_id is None
        and document.document_date is None
        and document.amount_total is None
        and not document.title
        and not document.summary
    ):
        findings.append(
            Finding("empty_extraction", None, "warn", "extraction produced no useful metadata")
        )

    # self_reported_low — the model said it was unsure. Surface *why* when the
    # model left a one-line note (captured at apply.py into extra["extraction"]
    # ["reasoning_note"]); fall back to the generic line when it didn't.
    extraction = document.extra.get("extraction") if isinstance(document.extra, dict) else None
    if isinstance(extraction, dict) and extraction.get("confidence") == "low":
        note = extraction.get("reasoning_note")
        message = (
            f"the extractor was unsure: {note.strip()}"
            if isinstance(note, str) and note.strip()
            else "the extractor reported low confidence"
        )
        findings.append(Finding("self_reported_low", None, "warn", message))

    # Email-channel rules (email_attachments_dropped, email_item_ambiguous) —
    # they read only Document.extra, so they live in the pure email_findings
    # helper the email channel also runs at ingest (before any extraction).
    findings.extend(email_findings(document.extra if isinstance(document.extra, dict) else None))

    return findings


def derive_review_status(findings: list[Finding]) -> ReviewStatus:
    """Any finding => needs_review; otherwise unreviewed (never auto-verified)."""
    return ReviewStatus.NEEDS_REVIEW if findings else ReviewStatus.UNREVIEWED


def findings_to_payload(findings: list[Finding]) -> list[dict[str, Any]]:
    """Serialise findings for storage in ``extra["validation"]``."""
    return [asdict(f) for f in findings]


# --------------------------------------------------------------------------
# Resolutions: a person saying "this finding is fine as it is"
# --------------------------------------------------------------------------

#: A finding's ``field`` names the column a resolution snapshots, except where
#: a rule names the relation rather than its column (``generic_sender`` says
#: ``sender``, ``missing_sender`` says ``sender_id``: both are the sender).
_SNAPSHOT_COLUMN: dict[str, str] = {"sender": "sender_id", "recipient": "recipient_id"}


def field_snapshot(document: Document, field: str | None) -> str | None:
    """The string a resolution records for ``field``'s current value, or None.

    None for a document-level finding (``field`` is None) and for an empty
    field. Money is written with its two decimals, so an in-memory
    ``Decimal("214.6")`` and the stored ``214.60`` are one value.
    """
    if field is None:
        return None
    value = getattr(document, _SNAPSHOT_COLUMN.get(field, field), None)
    if value is None:
        return None
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def stored_resolutions(document: Document) -> list[dict[str, Any]]:
    """The resolutions persisted in ``extra["validation"]["resolved"]``; [] when none."""
    validation = document.extra.get("validation") if isinstance(document.extra, dict) else None
    resolved = validation.get("resolved") if isinstance(validation, dict) else None
    if not isinstance(resolved, list):
        return []
    return [entry for entry in resolved if isinstance(entry, dict)]


def resolution_record(
    document: Document, finding: Finding, *, user_id: int | None
) -> dict[str, Any]:
    """A resolution of ``finding`` as of the document's current values."""
    return {
        "rule": finding.rule,
        "field": finding.field,
        "value": field_snapshot(document, finding.field),
        "resolved_at": datetime.now(UTC).isoformat(),
        "resolved_by": user_id,
    }


def apply_resolutions(
    document: Document, findings: list[Finding], resolved: list[dict[str, Any]]
) -> tuple[list[Finding], list[dict[str, Any]]]:
    """Split fresh ``findings`` into the open ones, and the resolutions still in force.

    A resolution is keyed by its finding's ``(rule, field)`` and stays in force
    only while (1) that finding still fires and (2) the field still holds the
    value the resolution snapshotted. Otherwise it is dropped for good, not
    hidden: a value changed and changed back re-flags, because the person
    resolved the value they saw, not the one it returned to. A finding covered
    by a kept resolution is left out of the open findings, which is what every
    status policy and list surface then reads.

    Returns ``(open_findings, kept_resolutions)``, keeping the first
    resolution per key when an older payload holds two.
    """
    firing = {(finding.rule, finding.field) for finding in findings}
    kept: list[dict[str, Any]] = []
    covered: set[tuple[object, object]] = set()
    for entry in resolved:
        key = (entry.get("rule"), entry.get("field"))
        if key in covered or key not in firing:
            continue
        if entry.get("value") != field_snapshot(document, entry.get("field")):
            continue
        kept.append(entry)
        covered.add(key)
    open_findings = [f for f in findings if (f.rule, f.field) not in covered]
    return open_findings, kept
