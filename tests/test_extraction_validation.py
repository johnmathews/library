"""Unit tests for the pure extraction-validation rules (no DB, no IO)."""

from datetime import date
from decimal import Decimal

import pytest

from library.extraction.validation import (
    Finding,
    derive_review_status,
    email_findings,
    findings_to_payload,
    validate,
)
from library.models import Document, ReviewStatus

TODAY = date(2026, 6, 21)
FLOOR = 50.0


def _doc(**kwargs: object) -> Document:
    """A transient Document carrying only the attributes a rule reads.

    Built via the normal SQLAlchemy constructor (NOT __new__ + setattr):
    mapped columns are data descriptors, so an instance-dict value set with
    object.__setattr__ would be ignored on read. Unset scalar columns read
    back as None on a transient instance, which is what the rules expect.
    """
    defaults: dict[str, object] = {"ocr_text": "", "extra": {}}
    defaults.update(kwargs)
    return Document(**defaults)


def _rules(findings: list[Finding]) -> set[str]:
    return {f.rule for f in findings}


def test_amount_grounded_in_text_does_not_fire() -> None:
    doc = _doc(amount_total=Decimal("12.00"), currency="EUR", ocr_text="Totaal € 12,00 voldaan")
    assert "amount_grounding" not in _rules(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_amount_absent_from_text_fires() -> None:
    doc = _doc(amount_total=Decimal("999.99"), currency="EUR", ocr_text="Totaal € 12,00 voldaan")
    assert "amount_grounding" in _rules(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_amount_absent_but_read_from_image_does_not_fire() -> None:
    # The vision fallback: the model read the ORIGINAL FILE (input_mode "document"),
    # so the amount is grounded in the page image, not the thin OCR text. Its absence
    # from ocr_text is expected — do not flag it for review. (Regression: doc 144.)
    for mode in ("document", "image"):
        doc = _doc(
            amount_total=Decimal("144.19"),
            currency="EUR",
            ocr_text="Some letterhead only — no total here",
            extra={"extraction": {"input_mode": mode}},
        )
        assert "amount_grounding" not in _rules(
            validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY)
        ), f"amount_grounding should be suppressed for input_mode={mode}"


def test_amount_absent_from_text_still_fires_when_ocr_text_was_the_input() -> None:
    # When the model read the OCR text (input_mode "text"), an amount that isn't in
    # that text is genuinely ungrounded and still warrants review.
    doc = _doc(
        amount_total=Decimal("999.99"),
        currency="EUR",
        ocr_text="Totaal € 12,00 voldaan",
        extra={"extraction": {"input_mode": "text"}},
    )
    assert "amount_grounding" in _rules(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


# A dual-fuel monthly energy statement prints one total per fuel and never their
# sum, so the correct amount (the sum) is absent from the text. Synthetic figures.
_DUAL_FUEL_TEXT = """\
Overzicht energieverbruik
Stroom
Verbruiksafhankelijke kosten: €131,40
Verbruiksonafhankelijke kosten: €-2,85
Kosten totaal: €128,55
Gas
Verbruiksafhankelijke kosten: €61,17
Verbruiksonafhankelijke kosten: €19,62
Kosten totaal: €80,79
"""


def test_amount_that_sums_two_printed_amounts_does_not_fire() -> None:
    # 128.55 (electricity) + 80.79 (gas) = 209.34, printed nowhere.
    doc = _doc(amount_total=Decimal("209.34"), currency="EUR", ocr_text=_DUAL_FUEL_TEXT)
    assert "amount_grounding" not in _rules(
        validate(doc, kind_slug="utility-bill", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_amount_matching_no_printed_amount_or_pair_still_fires() -> None:
    doc = _doc(amount_total=Decimal("311.07"), currency="EUR", ocr_text=_DUAL_FUEL_TEXT)
    assert "amount_grounding" in _rules(
        validate(doc, kind_slug="utility-bill", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_amount_that_doubles_one_printed_amount_still_fires() -> None:
    # A pair is two DISTINCT figures. Email bodies often print every figure twice
    # (a plain and a formatted copy), so x + x would ground any doubled figure.
    text = "Totaal € 46,15\n\n**Totaal € 46,15**"
    doc = _doc(amount_total=Decimal("92.30"), currency="EUR", ocr_text=text)
    assert "amount_grounding" in _rules(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Totaal €1.234,56", {Decimal("1234.56")}),
        ("Total 1,234.56 due", {Decimal("1234.56")}),
        ("korting €-3,20", {Decimal("-3.20")}),
        ("korting € \u22123,20", {Decimal("-3.20")}),
        ("Total € 12.00.", {Decimal("12.00")}),
        ("187,17 en 102,05", {Decimal("187.17"), Decimal("102.05")}),
        ("Datum 05.12.2026", set()),
        ("IBAN NL00BANK0123456789", set()),
        ("Klantnummer 12,345", set()),
    ],
)
def test_printed_amounts_parses_money_figures(text: str, expected: set[Decimal]) -> None:
    from library.extraction.validation import _printed_amounts

    assert _printed_amounts(text) == expected


def test_future_document_date_fires() -> None:
    doc = _doc(document_date=date(2027, 1, 1))
    assert "date_plausibility" in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_implausibly_old_document_date_fires() -> None:
    doc = _doc(document_date=date(1980, 1, 1))
    assert "date_plausibility" in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_due_before_document_date_fires() -> None:
    doc = _doc(document_date=date(2026, 5, 1), due_date=date(2026, 4, 1))
    assert "date_plausibility" in _rules(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_amount_without_currency_fires() -> None:
    doc = _doc(amount_total=Decimal("10.00"), currency=None, ocr_text="10.00")
    assert "amount_currency_coupling" in _rules(
        validate(doc, kind_slug="receipt", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_low_ocr_confidence_fires() -> None:
    doc = _doc(ocr_confidence=30.0)
    assert "ocr_confidence_gate" in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_low_ocr_confidence_does_not_fire_when_extraction_read_the_image() -> None:
    # When the accepted extraction read the page IMAGE (vision fallback /
    # born-unusable-OCR), a low OCR confidence is irrelevant — the OCR text was not
    # the input we used, so don't flag it for review.
    for mode in ("document", "image"):
        doc = _doc(ocr_confidence=30.0, extra={"extraction": {"input_mode": mode}})
        assert "ocr_confidence_gate" not in _rules(
            validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
        ), f"ocr_confidence_gate should be suppressed for input_mode={mode}"


def test_low_ocr_confidence_still_fires_when_extraction_read_the_text() -> None:
    doc = _doc(ocr_confidence=30.0, extra={"extraction": {"input_mode": "text"}})
    assert "ocr_confidence_gate" in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_empty_extraction_fires() -> None:
    doc = _doc()  # kind other, no sender, no date, no amount
    assert "empty_extraction" in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_general_doc_with_summary_not_flagged_empty() -> None:
    """A general doc with a real title/summary but no sender/date/amount is
    informative, so empty_extraction must NOT fire."""
    doc = _doc(title="Router setup guide", summary="How to configure the home router.")
    assert "empty_extraction" not in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_reference_kind_never_empty() -> None:
    """A non-other kind (e.g. reference) never triggers empty_extraction,
    even with no sender/date/amount/title/summary."""
    doc = _doc()
    assert "empty_extraction" not in _rules(
        validate(doc, kind_slug="reference", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_self_reported_low_confidence_fires() -> None:
    doc = _doc(extra={"extraction": {"confidence": "low"}})
    assert "self_reported_low" in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def _finding(findings: list[Finding], rule: str) -> Finding:
    matches = [f for f in findings if f.rule == rule]
    assert matches, f"expected a {rule} finding, got {[f.rule for f in findings]}"
    return matches[0]


def test_self_reported_low_surfaces_reasoning_note() -> None:
    """When the model left a reasoning note, it replaces the generic message."""
    doc = _doc(
        extra={
            "extraction": {"confidence": "low", "reasoning_note": "two candidate totals on page 2"}
        }
    )
    finding = _finding(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "self_reported_low",
    )
    assert "two candidate totals on page 2" in finding.message


def test_self_reported_low_without_note_falls_back_to_generic() -> None:
    for extra in (
        {"extraction": {"confidence": "low"}},
        {"extraction": {"confidence": "low", "reasoning_note": "  "}},
    ):
        doc = _doc(extra=extra)
        finding = _finding(
            validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY),
            "self_reported_low",
        )
        assert finding.message == "the extractor reported low confidence"


def test_missing_sender_fires_on_amount_without_sender() -> None:
    doc = _doc(amount_total=Decimal("42.00"), currency="EUR", sender_id=None, ocr_text="42.00")
    finding = _finding(
        validate(doc, kind_slug="receipt", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "missing_sender",
    )
    assert finding.field == "sender_id"
    assert "sender" in finding.message


def test_missing_sender_does_not_fire_when_sender_present() -> None:
    doc = _doc(amount_total=Decimal("42.00"), currency="EUR", sender_id=7, ocr_text="42.00")
    assert "missing_sender" not in _rules(
        validate(doc, kind_slug="receipt", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_sender_does_not_fire_without_amount() -> None:
    doc = _doc(title="A note", summary="no money here", sender_id=None)
    assert "missing_sender" not in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_expiry_before_document_date_fires() -> None:
    """The expiry-before-document-date rule (previously untested — finding 7)."""
    doc = _doc(document_date=date(2026, 5, 1), expiry_date=date(2026, 4, 1))
    finding = _finding(
        validate(doc, kind_slug="warranty", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "date_plausibility",
    )
    assert finding.field == "expiry_date"


def test_due_date_implausibly_old_without_document_date_fires() -> None:
    """With no document_date to anchor against, a 19xx due date is still caught."""
    doc = _doc(due_date=date(1970, 1, 1))
    finding = _finding(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "date_plausibility",
    )
    assert finding.field == "due_date"


def test_due_expiry_grounding_flags_expiry_with_only_due_cue() -> None:
    """A Dutch 'vervaldatum' (a due date) mislabeled as expiry_date is caught."""
    doc = _doc(expiry_date=date(2026, 7, 1), ocr_text="Factuur. Vervaldatum: 1 juli 2026.")
    finding = _finding(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "due_expiry_grounding",
    )
    assert finding.field == "expiry_date"


def test_due_expiry_grounding_flags_due_with_only_expiry_cue() -> None:
    doc = _doc(due_date=date(2030, 1, 1), ocr_text="Paspoort geldig tot 1 januari 2030.")
    finding = _finding(
        validate(doc, kind_slug="certificate", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "due_expiry_grounding",
    )
    assert finding.field == "due_date"


def test_due_expiry_grounding_quiet_when_both_cues_present() -> None:
    doc = _doc(
        expiry_date=date(2026, 7, 1),
        ocr_text="Vervaldatum 1 juli 2026. Pas geldig tot 1 juli 2026.",
    )
    assert "due_expiry_grounding" not in _rules(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_recipient_fires_on_salutation() -> None:
    doc = _doc(recipient_id=None, ocr_text="Beste John,\n\nHierbij uw factuur.")
    finding = _finding(
        validate(doc, kind_slug="letter", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "missing_recipient",
    )
    assert finding.field == "recipient_id"


def test_missing_recipient_fires_on_stored_addressee_raw() -> None:
    doc = _doc(recipient_id=None, extra={"extraction": {"addressee_raw": "Dhr. J. de Vries"}})
    assert "missing_recipient" in _rules(
        validate(doc, kind_slug="letter", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_recipient_quiet_when_recipient_present() -> None:
    doc = _doc(recipient_id=3, ocr_text="Beste John,")
    assert "missing_recipient" not in _rules(
        validate(doc, kind_slug="letter", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_recipient_quiet_on_ordinary_prose() -> None:
    """The salutation cues must not fire on everyday words (no needs_review noise)."""
    for prose in (
        "Gustav Mahler composed the octave range in Batavia.",  # 'tav' substrings
        "Dit is de beste optie voor uw situatie.",  # mid-sentence Dutch 'beste'
    ):
        doc = _doc(recipient_id=None, ocr_text=prose)
        assert "missing_recipient" not in _rules(
            validate(doc, kind_slug="research", sender_name=None, ocr_floor=FLOOR, today=TODAY)
        ), prose


def test_due_expiry_grounding_quiet_on_passport_vervaldatum() -> None:
    """A passport/certificate 'vervaldatum' (its expiry) must not be misread as due."""
    doc = _doc(expiry_date=date(2030, 1, 1), ocr_text="Paspoort. Vervaldatum: 1 januari 2030.")
    assert "due_expiry_grounding" not in _rules(
        validate(doc, kind_slug="certificate", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_amount_fires_on_payment_cue_without_amount() -> None:
    """The thin-OCR miss: a payment/due term present but amount_total is null."""
    doc = _doc(
        amount_total=None,
        ocr_text="Garage Spaarndam. Gelieve te betalen binnen 14 dagen.",
    )
    finding = _finding(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "missing_amount",
    )
    assert finding.field == "amount_total"


def test_missing_amount_fires_on_a_tax_assessment_without_amount() -> None:
    """A tax assessment is a money document: it used to be filed as a utility
    bill and kept this safety net, so moving it to the Tax kind must not lose it."""
    doc = _doc(
        amount_total=None,
        ocr_text="Voorlopige aanslag. Te betalen voor 1 februari.",
    )
    finding = _finding(
        validate(doc, kind_slug="tax", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "missing_amount",
    )
    assert finding.field == "amount_total"


# A yearly filing schedule from a tax office, invented: four filing periods, each
# with a latest date for the return and the payment, an instruction to pay on
# time, and no amount anywhere.
_FILING_SCHEDULE = (
    "Aangiftebrief Omzetbelasting 2031\n"
    "Hieronder vindt u de aangiftetijdvakken van 2031 en de uiterste datums.\n"
    "Aangiftetijdvak | Uiterste ontvangstdatum aangifte en betaling\n"
    "01-01-2031 t/m 31-03-2031 | 30-04-2031\n"
    "01-04-2031 t/m 30-06-2031 | 31-07-2031\n"
    "Aan het eind van het aangiftetijdvak staat de aangifte voor u klaar.\n"
    "Uw betaling moet op de uiterste betaaldatum binnen zijn."
)


def test_missing_amount_quiet_on_a_tax_filing_letter() -> None:
    """A filing letter tells the reader when to file and pay. It states no
    amount, so there is nothing for extraction to have missed (#311)."""
    doc = _doc(amount_total=None, ocr_text=_FILING_SCHEDULE)
    assert "missing_amount" not in _rules(
        validate(doc, kind_slug="tax", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_amount_quiet_on_a_filing_schedule_without_the_title_word() -> None:
    """OCR can lose the title line. Three or more filing-period mentions mark
    the schedule on their own, in Dutch or in English."""
    dutch = _FILING_SCHEDULE.replace("Aangiftebrief Omzetbelasting 2031\n", "")
    english = (
        "Your filing periods for 2031.\n"
        "Filing period 1: return and payment due by 30 April.\n"
        "Filing period 2: return and payment due by 31 July.\n"
        "Filing period 3: return and payment due by 31 October."
    )
    for text in (dutch, english):
        doc = _doc(amount_total=None, ocr_text=text)
        assert "missing_amount" not in _rules(
            validate(doc, kind_slug="tax", sender_name=None, ocr_floor=FLOOR, today=TODAY)
        ), text


def test_missing_amount_fires_on_an_assessment_that_names_one_period() -> None:
    """An assessment names the period it covers once or twice. That is not a
    schedule: its amount is still missing."""
    doc = _doc(
        amount_total=None,
        ocr_text=(
            "Naheffingsaanslag omzetbelasting. Tijdvak: 1 januari t/m 31 maart.\n"
            "Over dit tijdvak is te weinig betaald. Te betalen voor 1 juni."
        ),
    )
    assert "missing_amount" in _rules(
        validate(doc, kind_slug="tax", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_amount_fires_on_a_filing_letter_that_states_an_amount() -> None:
    """The exemption is for a letter with no amount to find. One that prints
    an amount which extraction did not read is the miss the rule exists for."""
    doc = _doc(
        amount_total=None,
        ocr_text=_FILING_SCHEDULE + "\nTe betalen: € 1.234,00.",
    )
    assert "missing_amount" in _rules(
        validate(doc, kind_slug="tax", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


@pytest.mark.parametrize(
    "amount_line",
    [
        "Te betalen: 1.234,00",  # the currency sign lost in OCR
        "Te betalen 987,50 voor 1 juni",
        "Te betalen: EUR1234",  # the code run into the figure
        "Te betalen: 1234EUR",
    ],
)
def test_missing_amount_fires_on_a_filing_letter_whose_amount_lost_its_currency_sign(
    amount_line: str,
) -> None:
    """OCR often drops or misreads the euro sign. A figure written as money is
    still an amount the letter prints, so the letter is not exempt."""
    doc = _doc(amount_total=None, ocr_text=_FILING_SCHEDULE + "\n" + amount_line)
    assert "missing_amount" in _rules(
        validate(doc, kind_slug="tax", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_amount_quiet_on_a_filing_letter_with_dates_and_reference_numbers() -> None:
    """Dates, a dotted tax number and grouped payment references are figures a
    filing letter always carries. None of them is an amount."""
    doc = _doc(
        amount_total=None,
        ocr_text=(
            _FILING_SCHEDULE
            + "\nTax number: 1234.56.789.B.01\n"
            + "Period 01-01-2031 to 31-03-2031, file by 30-04-2031 or 30.04.2031.\n"
            + "Payment reference: 1234 5678 9012 3456\n"
        ),
    )
    assert "missing_amount" not in _rules(
        validate(doc, kind_slug="tax", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_amount_filing_exemption_is_only_for_the_tax_kind() -> None:
    """An invoice that happens to carry the same words keeps its safety net."""
    doc = _doc(amount_total=None, ocr_text=_FILING_SCHEDULE)
    assert "missing_amount" in _rules(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_amount_quiet_when_amount_present() -> None:
    doc = _doc(
        amount_total=Decimal("144.19"),
        currency="EUR",
        ocr_text="Totaal € 144,19. Gelieve te betalen binnen 14 dagen.",
    )
    assert "missing_amount" not in _rules(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_amount_quiet_without_payment_cue() -> None:
    doc = _doc(amount_total=None, ocr_text="A reference note about routers. No money here.")
    assert "missing_amount" not in _rules(
        validate(doc, kind_slug="reference", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_amount_quiet_on_non_monetary_vervaldatum() -> None:
    """A passport's 'vervaldatum' (expiry) with no amount must NOT flag missing_amount."""
    doc = _doc(amount_total=None, ocr_text="Paspoort. Vervaldatum: 1 januari 2030.")
    assert "missing_amount" not in _rules(
        validate(doc, kind_slug="certificate", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_date_fires_on_monetary_amount_without_date() -> None:
    """The date analogue of missing_amount: a receipt's total was read but its
    printed date was not — a bill or receipt always carries a date."""
    doc = _doc(
        amount_total=Decimal("47.50"),
        currency="EUR",
        document_date=None,
        sender_id=7,
        ocr_text="Totaal € 47,50",
    )
    findings = validate(doc, kind_slug="receipt", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    finding = _finding(findings, "missing_date")
    assert finding.field == "document_date"
    assert finding.severity == "warn"
    assert derive_review_status(findings) is ReviewStatus.NEEDS_REVIEW


def test_missing_date_quiet_on_non_monetary_kind() -> None:
    """An undated amount on a non-monetary kind (e.g. a reference doc quoting a
    price) is not a bill — no nagging."""
    doc = _doc(amount_total=Decimal("47.50"), currency="EUR", ocr_text="Totaal € 47,50")
    assert "missing_date" not in _rules(
        validate(doc, kind_slug="reference", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_date_quiet_when_date_present() -> None:
    doc = _doc(
        amount_total=Decimal("47.50"),
        currency="EUR",
        document_date=date(2026, 5, 1),
        ocr_text="Totaal € 47,50",
    )
    assert "missing_date" not in _rules(
        validate(doc, kind_slug="receipt", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_date_quiet_without_amount() -> None:
    """No amount extracted => missing_amount's territory, not missing_date's."""
    doc = _doc(amount_total=None, document_date=None, ocr_text="Gelieve te betalen")
    assert "missing_date" not in _rules(
        validate(doc, kind_slug="invoice", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_generic_sender_fires_on_category_word() -> None:
    """A sender resolved to a bare category word ('Restaurant') is not a
    merchant name — flag it for review. (Regression: prod doc 150.)"""
    doc = _doc(sender_id=7, ocr_text="Bedankt voor uw bezoek")
    findings = validate(
        doc, kind_slug="receipt", sender_name="Restaurant", ocr_floor=FLOOR, today=TODAY
    )
    finding = _finding(findings, "generic_sender")
    assert finding.field == "sender"
    assert finding.severity == "warn"
    assert derive_review_status(findings) is ReviewStatus.NEEDS_REVIEW


def test_generic_sender_matches_case_insensitively_and_bilingually() -> None:
    for name in ("RESTAURANT", "restaurant", "Winkel", "SUPERMARKT", "Café", "Pharmacy"):
        doc = _doc(sender_id=7)
        assert "generic_sender" in _rules(
            validate(doc, kind_slug="receipt", sender_name=name, ocr_floor=FLOOR, today=TODAY)
        ), name


def test_generic_sender_quiet_on_real_name_containing_category_word() -> None:
    """Full-string match only: 'Garage Spaarndam' is a real merchant name."""
    for name in ("Garage Spaarndam", "Hotel New York", "Restaurant De Kas"):
        doc = _doc(sender_id=7)
        assert "generic_sender" not in _rules(
            validate(doc, kind_slug="receipt", sender_name=name, ocr_floor=FLOOR, today=TODAY)
        ), name


def test_generic_sender_quiet_when_sender_unset() -> None:
    """A null sender is missing_sender's job, not generic_sender's."""
    doc = _doc(amount_total=Decimal("10.00"), currency="EUR", sender_id=None, ocr_text="10.00")
    findings = validate(doc, kind_slug="receipt", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    assert "generic_sender" not in _rules(findings)
    assert "missing_sender" in _rules(findings)


def test_decoration_image_fires_on_near_empty_image_ocr() -> None:
    """An image document whose OCR yielded almost nothing is likely a logo or
    decoration, not a real document — name the real cause instead of hiding it
    behind generic empty_extraction/missing_* reasons."""
    doc = _doc(mime_type="image/png", ocr_text="abc")
    findings = validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    finding = _finding(findings, "decoration_image")
    assert finding.severity == "warn"
    assert "logo" in finding.message
    assert derive_review_status(findings) is ReviewStatus.NEEDS_REVIEW


def test_decoration_image_quiet_on_image_with_dense_text() -> None:
    doc = _doc(mime_type="image/jpeg", ocr_text="Factuur 2026. " * 40)  # ~500 chars
    assert "decoration_image" not in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_decoration_image_quiet_when_vision_grounded_a_field() -> None:
    """Thin OCR on an image triggers the vision fallback; a photographed
    receipt the model actually read comes back with an amount/date/sender and
    must not be branded a decoration (a logo grounds none of the three)."""
    doc = _doc(mime_type="image/jpeg", ocr_text="abc", amount_total=Decimal("12.00"))
    assert "decoration_image" not in _rules(
        validate(doc, kind_slug="receipt", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_no_text_extracted_fires_on_empty_ocr() -> None:
    """A document with no searchable text must reach the review queue.

    It still becomes `indexed` (deliberate — the original is stored and OCR can
    be re-run), but with no text it is invisible to search and to Ask, so it
    must be named rather than pass silently.
    """
    doc = _doc(mime_type="application/pdf", ocr_text="")
    findings = validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    finding = _finding(findings, "no_text_extracted")
    assert finding.severity == "warn"
    assert "cannot be found by search" in finding.message
    assert derive_review_status(findings) is ReviewStatus.NEEDS_REVIEW


def test_no_text_extracted_fires_on_whitespace_only_ocr() -> None:
    """Whitespace is not text — an all-blank OCR layer is still textless."""
    doc = _doc(mime_type="application/pdf", ocr_text="  \n\n\t \r\n  ")
    assert "no_text_extracted" in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_no_text_extracted_quiet_when_vision_read_the_image() -> None:
    """The vision fallback reads the page image, so empty ocr_text is expected.

    This is the same `read_the_image` guard amount_grounding uses, for the same
    reason: nagging here would flag exactly the case the fallback exists to
    handle. Both input modes that mean "the model read the image" are covered.
    """
    for input_mode in ("document", "image"):
        doc = _doc(
            mime_type="image/jpeg",
            ocr_text="",
            extra={"extraction": {"input_mode": input_mode}},
        )
        assert "no_text_extracted" not in _rules(
            validate(doc, kind_slug="receipt", sender_name=None, ocr_floor=FLOOR, today=TODAY)
        ), input_mode


def test_no_text_extracted_quiet_when_any_text_was_read() -> None:
    """Thin text is a different rule's business (decoration_image / density)."""
    doc = _doc(mime_type="application/pdf", ocr_text="abc")
    assert "no_text_extracted" not in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_decoration_image_quiet_on_non_image_mime() -> None:
    """A thin-text PDF is the density/vision path's territory, not this rule's."""
    doc = _doc(mime_type="application/pdf", ocr_text="abc")
    assert "decoration_image" not in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_missing_sender_fires_on_signoff_without_amount() -> None:
    doc = _doc(
        sender_id=None,
        amount_total=None,
        ocr_text="...\n\nMet vriendelijke groet,\nGemeente Amsterdam",
    )
    finding = _finding(
        validate(doc, kind_slug="letter", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "missing_sender",
    )
    assert "signed" in finding.message


def test_missing_sender_signoff_quiet_when_sender_present() -> None:
    doc = _doc(sender_id=9, amount_total=None, ocr_text="Best regards,\nEneco")
    assert "missing_sender" not in _rules(
        validate(doc, kind_slug="letter", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_email_attachments_dropped_fires_and_lists_files() -> None:
    doc = _doc(
        title="Cover photo",
        extra={
            "email_siblings_dropped": [
                {"filename": "invoice-1.pdf", "reason": "unsupported_type", "detail": "x"},
                {"filename": "invoice-2.pdf", "reason": "unsupported_type", "detail": "x"},
            ]
        },
    )
    finding = _finding(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY),
        "email_attachments_dropped",
    )
    assert "2 other attachments" in finding.message
    assert "invoice-1.pdf" in finding.message and "invoice-2.pdf" in finding.message


def test_email_attachments_dropped_absent_when_no_siblings() -> None:
    doc = _doc(title="Cover photo", extra={"email_siblings_dropped": []})
    assert "email_attachments_dropped" not in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_email_item_ambiguous_fires_with_reason() -> None:
    doc = _doc(
        title="Calendar invite",
        extra={
            "email_selection": {
                "verdict": "probably_noise",
                "reason": "looks like a calendar invite",
                "source": "llm_label",
            }
        },
    )
    findings = validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    finding = _finding(findings, "email_item_ambiguous")
    assert "looks like a calendar invite" in finding.message
    assert derive_review_status(findings) is ReviewStatus.NEEDS_REVIEW


def test_email_item_ambiguous_probably_noise_fires() -> None:
    doc = _doc(
        extra={
            "email_selection": {
                "verdict": "probably_noise",
                "reason": "email signature logo",
                "source": "heuristic",
            }
        },
    )
    assert "email_item_ambiguous" in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_email_item_ambiguous_absent_when_verdict_keep() -> None:
    doc = _doc(
        extra={"email_selection": {"verdict": "keep", "reason": None, "source": "heuristic"}}
    )
    assert "email_item_ambiguous" not in _rules(
        validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
    )


def test_email_item_ambiguous_without_reason_generic_message() -> None:
    for extra in (
        {"email_selection": {"verdict": "probably_noise"}},
        {"email_selection": {"verdict": "probably_noise", "reason": None}},
        {"email_selection": {"verdict": "probably_noise", "reason": "  "}},
    ):
        doc = _doc(extra=extra)
        finding = _finding(
            validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY),
            "email_item_ambiguous",
        )
        assert "None" not in finding.message
        assert finding.message.strip()


# --- email_findings: the pure, extra-only helper the email channel runs at ingest ---


def test_email_findings_empty_for_none_and_irrelevant_extra() -> None:
    assert email_findings(None) == []
    assert email_findings({}) == []
    assert email_findings({"email_to": ["a@b.com"], "extraction": {"confidence": "high"}}) == []
    assert email_findings({"email_siblings_dropped": []}) == []
    assert email_findings({"email_selection": {"verdict": "keep", "reason": None}}) == []


def test_email_findings_fires_on_probably_noise_with_reason() -> None:
    findings = email_findings(
        {
            "email_selection": {
                "verdict": "probably_noise",
                "reason": "looks like a banner",
                "source": "llm_label",
            }
        }
    )
    assert [f.rule for f in findings] == ["email_item_ambiguous"]
    assert "looks like a banner" in findings[0].message
    assert derive_review_status(findings) is ReviewStatus.NEEDS_REVIEW


def test_email_findings_dead_ambiguous_verdict_no_longer_fires() -> None:
    # "ambiguous" was accepted but never written by any producer (selection only
    # writes "probably_noise"); the dead value is dropped from the rule.
    assert email_findings({"email_selection": {"verdict": "ambiguous", "reason": "x"}}) == []


def test_email_findings_fires_on_dropped_siblings() -> None:
    findings = email_findings(
        {
            "email_siblings_dropped": [
                {"filename": "form.docx", "reason": "unsupported_type", "detail": "x"}
            ]
        }
    )
    assert [f.rule for f in findings] == ["email_attachments_dropped"]
    assert "form.docx" in findings[0].message


def test_email_findings_agrees_with_validate() -> None:
    extra = {
        "email_siblings_dropped": [{"filename": "a.docx", "reason": "unsupported_type"}],
        "email_selection": {"verdict": "probably_noise", "reason": "logo", "source": "llm_label"},
    }
    doc = _doc(title="t", summary="s", extra=extra)
    via_validate = [
        f
        for f in validate(doc, kind_slug="other", sender_name=None, ocr_floor=FLOOR, today=TODAY)
        if f.rule in {"email_attachments_dropped", "email_item_ambiguous"}
    ]
    assert via_validate == email_findings(extra)


def test_clean_document_has_no_findings() -> None:
    doc = _doc(
        amount_total=Decimal("12.00"),
        currency="EUR",
        document_date=date(2026, 5, 1),
        ocr_text="Factuur totaal € 12,00",
        ocr_confidence=90.0,
        sender_id=7,
        extra={"extraction": {"confidence": "high"}},
    )
    assert (
        validate(doc, kind_slug="invoice", sender_name="Eneco", ocr_floor=FLOOR, today=TODAY) == []
    )


def test_derive_status_and_payload() -> None:
    assert derive_review_status([]) is ReviewStatus.UNREVIEWED
    findings = [Finding(rule="empty_extraction", field=None, severity="warn", message="x")]
    assert derive_review_status(findings) is ReviewStatus.NEEDS_REVIEW
    assert findings_to_payload(findings) == [
        {"rule": "empty_extraction", "field": None, "severity": "warn", "message": "x"}
    ]
