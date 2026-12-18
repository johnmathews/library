"""Tests for the Claude extractor with a mocked Anthropic client.

The SDK client object is mocked directly (``messages.parse`` as an
AsyncMock) — no HTTP-level mocking and no live API calls.
"""

import base64
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from library import storage
from library.config import Settings, get_settings
from library.extraction.extractor import (
    MAX_TEXT_CHARS_LONG,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    ExtractionSkipped,
    extract,
)
from library.extraction.schema import KIND_SLUGS, ExtractedMetadata
from library.llm.metering import HouseholdBudgetExhausted
from library.models import Document, DocumentSource


def make_metadata(**overrides: Any) -> ExtractedMetadata:
    base: dict[str, Any] = {
        "kind_slug": "invoice",
        "sender_name": "Eneco",
        "recipient_name": "John",
        "title": "Energierekening mei 2026",
        "summary": "Maandfactuur voor energie.",
        "document_date": "2026-05-15",
        "amount_total": "123.45",
        "currency": "EUR",
        "due_date": None,
        "expiry_date": None,
        "language": "nld",
        "tags": ["energie"],
        "confidence": "high",
        "reasoning_note": None,
    }
    base.update(overrides)
    return ExtractedMetadata.model_validate(base)


def make_response(
    metadata: ExtractedMetadata | None, input_tokens: int = 1_000, output_tokens: int = 200
) -> SimpleNamespace:
    return SimpleNamespace(
        parsed_output=metadata,
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens),
    )


def make_client(*responses: object) -> SimpleNamespace:
    """A fake AsyncAnthropic exposing only messages.parse."""
    return SimpleNamespace(messages=SimpleNamespace(parse=AsyncMock(side_effect=responses)))


def make_document(
    mime_type: str = "application/pdf",
    sha256: str = "0" * 64,
    ocr_confidence: float | None = None,
    page_count: int | None = None,
) -> Document:
    return Document(
        household_id=1,
        sha256=sha256,
        mime_type=mime_type,
        source=DocumentSource.UPLOAD,
        ocr_confidence=ocr_confidence,
        page_count=page_count,
    )


@pytest.fixture
def settings() -> Settings:
    return Settings(anthropic_api_key="test-key")


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


async def test_happy_path_uses_primary_model_once(settings: Settings) -> None:
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(),
        "Factuur Eneco mei 2026, totaal 123,45 EUR",
        client=client,
        settings=settings,
    )

    assert client.messages.parse.await_count == 1
    call = client.messages.parse.await_args
    assert call.kwargs["model"] == "claude-haiku-4-5"
    assert call.kwargs["output_format"] is ExtractedMetadata
    assert outcome.model == "claude-haiku-4-5"
    assert outcome.escalated is False
    assert outcome.input_mode == "text"
    # 1000 in @ $1/MTok + 200 out @ $5/MTok.
    assert outcome.cost_usd == pytest.approx(0.002)
    assert outcome.input_tokens == 1_000
    assert outcome.output_tokens == 200


async def test_low_confidence_escalates_to_sonnet(settings: Settings) -> None:
    client = make_client(
        make_response(make_metadata(confidence="low")),
        make_response(make_metadata(confidence="high"), input_tokens=2_000, output_tokens=400),
    )

    outcome = await extract(
        make_document(), "garbled but long enough text", client=client, settings=settings
    )

    assert client.messages.parse.await_count == 2
    models = [call.kwargs["model"] for call in client.messages.parse.await_args_list]
    assert models == ["claude-haiku-4-5", "claude-sonnet-4-6"]
    assert outcome.escalated is True
    assert outcome.model == "claude-sonnet-4-6"
    assert outcome.metadata.confidence == "high"
    # Both calls' usage is recorded: haiku 0.002 + sonnet (2000*3 + 400*15)/1e6.
    assert outcome.cost_usd == pytest.approx(0.002 + 0.012)
    assert outcome.input_tokens == 3_000
    assert outcome.output_tokens == 600


async def test_an_escalation_refused_by_the_cap_keeps_the_paid_first_result(
    settings: Settings,
) -> None:
    """The first call is paid for and usable: a refused escalation must not throw it away."""
    refusal = HouseholdBudgetExhausted(1, 4.99, 5.0)
    client = make_client(make_response(make_metadata(confidence="low")), refusal)

    outcome = await extract(
        make_document(), "garbled but long enough text", client=client, settings=settings
    )

    assert client.messages.parse.await_count == 2
    assert outcome.metadata.confidence == "low"
    assert outcome.model == "claude-haiku-4-5"
    assert outcome.escalated is False
    assert outcome.escalation_refused == refusal.skip_detail()
    assert outcome.cost_usd == pytest.approx(0.002)


async def test_a_refused_escalation_with_nothing_usable_is_still_refused(
    settings: Settings,
) -> None:
    client = make_client(make_response(None), HouseholdBudgetExhausted(1, 4.99, 5.0))

    with pytest.raises(HouseholdBudgetExhausted):
        await extract(
            make_document(), "garbled but long enough text", client=client, settings=settings
        )


async def test_parse_failure_escalates_to_sonnet(settings: Settings) -> None:
    client = make_client(
        ValueError("response did not match the schema"),
        make_response(make_metadata()),
    )

    outcome = await extract(
        make_document(), "perfectly fine ocr text here", client=client, settings=settings
    )

    assert client.messages.parse.await_count == 2
    assert outcome.escalated is True
    assert outcome.model == "claude-sonnet-4-6"


async def test_empty_parsed_output_escalates(settings: Settings) -> None:
    client = make_client(make_response(None), make_response(make_metadata()))

    outcome = await extract(
        make_document(), "perfectly fine ocr text here", client=client, settings=settings
    )

    assert client.messages.parse.await_count == 2
    assert outcome.escalated is True


async def test_api_error_propagates(settings: Settings) -> None:
    client = make_client(RuntimeError("api exploded"))

    with pytest.raises(RuntimeError, match="api exploded"):
        await extract(
            make_document(), "perfectly fine ocr text here", client=client, settings=settings
        )


async def test_long_ocr_text_is_sampled(settings: Settings) -> None:
    client = make_client(make_response(make_metadata()))

    # Distinctive head and a tail marker placed well clear of the very end so
    # it survives the bounded join even after the cap.
    head = "HEADMARKER" + "a" * 90
    tail_marker = "TAILMARKER"
    source = head + "b" * (50_000 - len(head) - len(tail_marker) - 200) + tail_marker + "c" * 200

    await extract(make_document(), source, client=client, settings=settings)

    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    assert content[0]["type"] == "text"
    sampled = content[0]["text"]
    # Sampling leaves explicit discontinuity markers and stays within budget.
    assert "[...]" in sampled
    assert len(sampled) <= MAX_TEXT_CHARS_LONG
    # Head is preserved at the very start.
    assert sampled.startswith("HEADMARKER")
    # A marker from near the end proves coverage extends well past the head.
    assert tail_marker in sampled


async def test_short_text_sent_whole(settings: Settings) -> None:
    client = make_client(make_response(make_metadata()))
    source = "Short but usable OCR text well under the cap."

    await extract(make_document(), source, client=client, settings=settings)

    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert content[0]["text"] == source
    assert "[...]" not in content[0]["text"]


async def test_empty_ocr_text_sends_pdf_document_block(settings: Settings, data_dir: Path) -> None:
    raw = b"%PDF-1.4 tiny fixture"
    stored = storage.store(raw, household_id=1)
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(sha256=stored.sha256), "   ", client=client, settings=settings
    )

    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    assert content[0]["type"] == "document"
    assert content[0]["source"]["media_type"] == "application/pdf"
    assert base64.standard_b64decode(content[0]["source"]["data"]) == raw
    assert outcome.input_mode == "document"


async def test_low_confidence_escalation_switches_to_vision(
    settings: Settings, data_dir: Path
) -> None:
    """Thin-OCR miss: primary runs on text, low confidence escalates with the FILE."""
    raw = b"%PDF-1.4 full invoice body the OCR never captured"
    stored = storage.store(raw, household_id=1)
    client = make_client(
        make_response(make_metadata(confidence="low")),  # haiku on thin OCR text
        make_response(make_metadata(confidence="high")),  # sonnet on the file
    )

    outcome = await extract(
        make_document(sha256=stored.sha256),
        "Garage Spaarndam B.V. IBAN NL82 — letterhead only, over twenty chars",
        client=client,
        settings=settings,
    )

    assert client.messages.parse.await_count == 2
    first = client.messages.parse.await_args_list[0].kwargs["messages"][0]["content"]
    second = client.messages.parse.await_args_list[1].kwargs["messages"][0]["content"]
    assert first[0]["type"] == "text"  # primary saw only the OCR text
    assert second[0]["type"] == "document"  # escalation sent the original PDF (vision)
    assert base64.standard_b64decode(second[0]["source"]["data"]) == raw
    assert outcome.escalated is True
    assert outcome.input_mode == "document"


async def test_escalation_falls_back_to_text_when_original_unusable(
    settings: Settings,
) -> None:
    """When the original can't be sent (unusable mime), escalation stays on text."""
    client = make_client(
        make_response(make_metadata(confidence="low")),
        make_response(make_metadata(confidence="high")),
    )

    outcome = await extract(
        make_document(mime_type="text/plain"),
        "a plain-text note with more than twenty characters of usable content",
        client=client,
        settings=settings,
    )

    assert client.messages.parse.await_count == 2
    second = client.messages.parse.await_args_list[1].kwargs["messages"][0]["content"]
    assert second[0]["type"] == "text"  # no usable original → text escalation, no regression
    assert outcome.escalated is True
    assert outcome.input_mode == "text"


async def test_high_confidence_never_escalates_to_vision(
    settings: Settings, data_dir: Path
) -> None:
    """A confident first pass must not trigger a (costly) vision retry."""
    raw = b"%PDF-1.4 body"
    stored = storage.store(raw, household_id=1)
    client = make_client(make_response(make_metadata(confidence="high")))

    outcome = await extract(
        make_document(sha256=stored.sha256),
        "plenty of usable OCR text, well over the twenty character floor",
        client=client,
        settings=settings,
    )

    assert client.messages.parse.await_count == 1  # no escalation, no vision spend
    assert outcome.escalated is False
    assert outcome.input_mode == "text"


def make_thin_receipt_text(chars: int = 460) -> str:
    """Garbled-but-substantial OCR text, doc-150 shaped (>= MIN_TEXT_CHARS)."""
    return ("kassabon 102,50 eur totaal x7#q " * 40)[:chars]


async def test_thin_scanned_doc_sends_file_on_primary_call(
    settings: Settings, data_dir: Path
) -> None:
    """Doc-150 shape: OCR ran (confidence set), 460 chars on 1 page — below the
    800 chars/page density threshold, so the PRIMARY call goes vision."""
    raw = b"%PDF-1.4 scanned till receipt"
    stored = storage.store(raw, household_id=1)
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(sha256=stored.sha256, ocr_confidence=71.9, page_count=1),
        make_thin_receipt_text(460),
        client=client,
        settings=settings,
    )

    assert client.messages.parse.await_count == 1  # no escalation needed
    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    assert content[0]["type"] == "document"  # the original PDF, not the thin text
    assert base64.standard_b64decode(content[0]["source"]["data"]) == raw
    assert outcome.input_mode == "document"
    assert outcome.escalated is False


async def test_born_digital_doc_with_thin_text_stays_text(
    settings: Settings, data_dir: Path
) -> None:
    """Same char count, but ocr_confidence is NULL (born-digital text layer):
    the density trigger must not fire — short receipts extract fine on text."""
    stored = storage.store(b"%PDF-1.4 born digital receipt", household_id=1)
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(sha256=stored.sha256, ocr_confidence=None, page_count=1),
        make_thin_receipt_text(460),
        client=client,
        settings=settings,
    )

    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert outcome.input_mode == "text"


async def test_dense_scanned_doc_stays_text(settings: Settings, data_dir: Path) -> None:
    """A well-OCR'd scan (3,000 chars/page) is above the threshold: no vision spend."""
    stored = storage.store(b"%PDF-1.4 scanned letter", household_id=1)
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(sha256=stored.sha256, ocr_confidence=90.0, page_count=1),
        make_thin_receipt_text(3_000),
        client=client,
        settings=settings,
    )

    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert outcome.input_mode == "text"


async def test_density_uses_per_page_average(settings: Settings, data_dir: Path) -> None:
    """2,000 chars over 4 pages is 500/page — below 800, so the trigger fires."""
    raw = b"%PDF-1.4 multi page scan"
    stored = storage.store(raw, household_id=1)
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(sha256=stored.sha256, ocr_confidence=80.0, page_count=4),
        make_thin_receipt_text(2_000),
        client=client,
        settings=settings,
    )

    assert outcome.input_mode == "document"


async def test_missing_page_count_treated_as_one_page(settings: Settings, data_dir: Path) -> None:
    """page_count NULL (legacy rows) counts as 1 page, not a division crash."""
    stored = storage.store(b"%PDF-1.4 legacy row", household_id=1)
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(sha256=stored.sha256, ocr_confidence=71.9, page_count=None),
        make_thin_receipt_text(460),
        client=client,
        settings=settings,
    )

    assert outcome.input_mode == "document"


async def test_thin_doc_with_unusable_mime_falls_back_to_text(settings: Settings) -> None:
    """Density fires but the original can't be sent (text/plain): fall back to
    the text call instead of skipping — the trigger must never regress a doc."""
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(mime_type="text/plain", ocr_confidence=71.9, page_count=1),
        make_thin_receipt_text(460),
        client=client,
        settings=settings,
    )

    assert client.messages.parse.await_count == 1
    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert outcome.input_mode == "text"


async def test_thin_doc_with_missing_artifact_falls_back_to_text(
    settings: Settings, data_dir: Path
) -> None:
    """Density fires but the original artifact is missing on disk: text fallback."""
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(ocr_confidence=71.9, page_count=1),  # sha never stored
        make_thin_receipt_text(460),
        client=client,
        settings=settings,
    )

    assert client.messages.parse.await_count == 1
    assert outcome.input_mode == "text"


async def test_density_threshold_zero_disables_trigger(data_dir: Path) -> None:
    """extraction_vision_min_chars_per_page=0 is the no-deploy kill switch."""
    settings = Settings(anthropic_api_key="test-key", extraction_vision_min_chars_per_page=0)
    stored = storage.store(b"%PDF-1.4 scanned till receipt", household_id=1)
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(sha256=stored.sha256, ocr_confidence=71.9, page_count=1),
        make_thin_receipt_text(460),
        client=client,
        settings=settings,
    )

    assert outcome.input_mode == "text"


async def test_thin_vision_primary_still_escalates_once_on_low_confidence(
    settings: Settings, data_dir: Path
) -> None:
    """Density trigger sends vision on the primary AND the model self-reports
    low confidence: escalate exactly once, reusing the same vision content."""
    raw = b"%PDF-1.4 scanned till receipt"
    stored = storage.store(raw, household_id=1)
    client = make_client(
        make_response(make_metadata(confidence="low")),
        make_response(make_metadata(confidence="high")),
    )

    outcome = await extract(
        make_document(sha256=stored.sha256, ocr_confidence=71.9, page_count=1),
        make_thin_receipt_text(460),
        client=client,
        settings=settings,
    )

    assert client.messages.parse.await_count == 2
    first = client.messages.parse.await_args_list[0].kwargs["messages"][0]["content"]
    second = client.messages.parse.await_args_list[1].kwargs["messages"][0]["content"]
    assert first[0]["type"] == "document"
    assert second[0]["type"] == "document"  # same vision content, not a text retry
    assert base64.standard_b64decode(second[0]["source"]["data"]) == raw
    assert outcome.escalated is True
    assert outcome.input_mode == "document"
    models = [call.kwargs["model"] for call in client.messages.parse.await_args_list]
    assert models == ["claude-haiku-4-5", "claude-sonnet-4-6"]


async def test_empty_ocr_text_sends_image_block_for_jpeg(
    settings: Settings, data_dir: Path
) -> None:
    raw = b"\xff\xd8\xff fake jpeg"
    stored = storage.store(raw, household_id=1)
    client = make_client(make_response(make_metadata()))

    outcome = await extract(
        make_document(mime_type="image/jpeg", sha256=stored.sha256),
        "",
        client=client,
        settings=settings,
    )

    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    assert content[0]["type"] == "image"
    assert content[0]["source"]["media_type"] == "image/jpeg"
    assert outcome.input_mode == "image"


async def test_heic_uses_derived_jpeg_conversion(settings: Settings, data_dir: Path) -> None:
    raw = b"heic original bytes"
    stored = storage.store(raw, household_id=1)
    converted = b"\xff\xd8\xff converted jpeg"
    (storage.derived_dir(stored.sha256, household_id=1) / "converted.jpg").write_bytes(converted)
    client = make_client(make_response(make_metadata()))

    await extract(
        make_document(mime_type="image/heic", sha256=stored.sha256),
        "",
        client=client,
        settings=settings,
    )

    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    assert content[0]["source"]["media_type"] == "image/jpeg"
    assert base64.standard_b64decode(content[0]["source"]["data"]) == converted


async def test_oversized_file_is_skipped_gracefully(settings: Settings, data_dir: Path) -> None:
    stored = storage.store(b"x" * (5 * 1024 * 1024 + 1), household_id=1)
    client = make_client()

    with pytest.raises(ExtractionSkipped) as excinfo:
        await extract(make_document(sha256=stored.sha256), "", client=client, settings=settings)

    assert excinfo.value.reason == "file_too_large"
    assert client.messages.parse.await_count == 0


async def test_unusable_mime_with_no_text_is_skipped(settings: Settings) -> None:
    client = make_client()

    with pytest.raises(ExtractionSkipped) as excinfo:
        await extract(make_document(mime_type="text/plain"), "  ", client=client, settings=settings)

    assert excinfo.value.reason == "input_unusable"
    assert client.messages.parse.await_count == 0


def test_system_prompt_requests_english_output() -> None:
    """All free-text metadata must be emitted in English (translated if needed),
    regardless of the document's source language."""
    assert "in English" in SYSTEM_PROMPT
    # The source language is still detected and reported separately.
    assert "language: nld, eng, mixed, or unknown" in SYSTEM_PROMPT


def test_system_prompt_mentions_topics_and_general_kinds() -> None:
    """The prompt now frames a mixed archive of general reference material and
    instructs the topics field; the old household-paperwork framing is gone."""
    assert "topics" in SYSTEM_PROMPT
    assert "research" in SYSTEM_PROMPT
    assert "household paperwork" not in SYSTEM_PROMPT


def test_system_prompt_defines_due_and_expiry_distinctly() -> None:
    """due_date and expiry_date must be defined and contrasted (not just named)."""
    assert "due_date:" in SYSTEM_PROMPT
    assert "expiry_date:" in SYSTEM_PROMPT
    # The obligation-vs-validity contrast and the Dutch homograph trap.
    assert "must ACT" in SYSTEM_PROMPT
    assert "NO LONGER VALID" in SYSTEM_PROMPT
    assert "vervaldatum" in SYSTEM_PROMPT


def test_system_prompt_forbids_generic_category_sender_names() -> None:
    """The sender must be the printed merchant/organisation name, never a
    category word like "Restaurant" — null when no name is legible. Bumped with
    the receipt-hardening prompt version so backfill re-extracts old docs."""
    assert "PRINTED" in SYSTEM_PROMPT
    assert '"Restaurant"' in SYSTEM_PROMPT
    assert "category word" in SYSTEM_PROMPT
    assert PROMPT_VERSION == "2026-12-18.1"


def test_a_receipt_reference_is_the_invoice_it_settles() -> None:
    """A receipt printing both numbers must give the invoice's, or the pair
    counts as two payments: differing references veto every merge (#296)."""
    from library.extraction.schema import ExtractedMetadata

    description = ExtractedMetadata.model_fields["reference"].description or ""
    assert "give that invoice's number" in description
    assert "not the receipt's" in description


def test_system_prompt_offers_and_disambiguates_quote() -> None:
    """`quote` must be in the offered vocabulary AND distinguished from invoice.

    The slug list is rendered from KIND_SLUGS, so listing it is automatic; the
    rule for choosing it over `invoice` is not. Without both, quotes land on
    `invoice` and inflate every spend answer in Ask.
    """
    assert "quote" in SYSTEM_PROMPT
    assert "offerte" in SYSTEM_PROMPT
    assert "not yet owed" in SYSTEM_PROMPT


def test_system_prompt_ties_salutation_to_recipient_and_signoff_to_sender() -> None:
    """The user's mental model: salutation -> recipient, sign-off -> sender."""
    assert "SALUTATION" in SYSTEM_PROMPT
    assert "SIGNER is the sender" in SYSTEM_PROMPT
    assert "addressee_raw:" in SYSTEM_PROMPT
    assert "signer_raw:" in SYSTEM_PROMPT


def test_recipient_can_be_an_organisation_named_in_the_address_block() -> None:
    """A company letter opening "Geachte heer/mevrouw" names its recipient only in
    the address block. Without this rule the model returned null for it."""
    from library.extraction.schema import ExtractedMetadata

    assert "person OR ORGANISATION" in SYSTEM_PROMPT
    assert "ADDRESS BLOCK decides" in SYSTEM_PROMPT
    assert "Geachte" in SYSTEM_PROMPT and "heer/mevrouw" in SYSTEM_PROMPT
    assert "Retouradres" in SYSTEM_PROMPT
    description = ExtractedMetadata.model_fields["recipient_name"].description or ""
    assert "person or organisation" in description
    assert "address block" in description


async def test_email_recipient_hint_appended_to_text_content(settings: Settings) -> None:
    client = make_client(make_response(make_metadata()))

    await extract(
        make_document(),
        "A letter with plenty of usable text for the text branch.",
        client=client,
        settings=settings,
        recipient_hint="John Mathews",
    )

    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    hint_blocks = [
        b for b in content if b["type"] == "text" and "addressed to John Mathews" in b["text"]
    ]
    assert len(hint_blocks) == 1
    # The document's own recipient still takes priority — say so in the hint.
    assert "takes priority" in hint_blocks[0]["text"]


async def test_no_recipient_hint_leaves_content_unchanged(settings: Settings) -> None:
    client = make_client(make_response(make_metadata()))

    await extract(
        make_document(),
        "A letter with plenty of usable text for the text branch.",
        client=client,
        settings=settings,
    )

    content = client.messages.parse.await_args.kwargs["messages"][0]["content"]
    assert all("addressed to" not in b.get("text", "") for b in content)


def _tax_rule() -> str:
    """The prompt text of the tax rule, from ``tax = `` to the next kind rule."""
    start = SYSTEM_PROMPT.index("tax = ")
    return SYSTEM_PROMPT[start : SYSTEM_PROMPT.index("letter =", start)]


def test_system_prompt_defines_the_tax_kind() -> None:
    """Tax is a kind the model is offered and told what it covers (D1)."""
    assert "tax" in KIND_SLUGS
    rule = _tax_rule()
    assert "tax authority" in rule
    assert "aanslag" in rule
    assert "belastingdienst" in rule
    assert "waterschapsbelasting" in rule


def test_system_prompt_utility_bill_is_providers_only() -> None:
    """A municipal levy is tax, not a utility bill."""
    start = SYSTEM_PROMPT.index("utility-bill = ")
    rule = " ".join(SYSTEM_PROMPT[start : SYSTEM_PROMPT.index("vs tax = ", start)].split())
    assert "energy, water, telecom or internet provider" in rule
    assert "municipal" not in rule
    # The tax rule itself says where the municipal levies go.
    assert "waste and sewer charges are tax" in " ".join(SYSTEM_PROMPT.split())
