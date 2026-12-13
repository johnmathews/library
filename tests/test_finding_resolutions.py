"""Resolving validation findings one at a time, all at once (verify), and Undo.

A resolution lives in ``extra["validation"]["resolved"]`` with a snapshot of
the field's value; ``revalidate_document`` keeps it only while the finding
still fires and the field still holds that value (docs/api.md §1.6.2).

The fixture document fires three findings at once, so every test can show
that one resolution leaves the others alone:

- ``amount_grounding`` on ``amount_total`` (214.60 is not in the text),
- ``missing_sender`` on ``sender_id`` (an amount but no sender),
- ``missing_recipient`` on ``recipient_id`` (the text opens with "Dear").
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from library.extraction.validation import apply_resolutions, field_snapshot, validate
from library.models import Document, ReviewStatus
from tests.conftest import AuthUser
from tests.test_documents_api import list_docs, seed_document

AMOUNT = ("amount_grounding", "amount_total")
SENDER = ("missing_sender", "sender_id")
RECIPIENT = ("missing_recipient", "recipient_id")
ALL_THREE = {AMOUNT, SENDER, RECIPIENT}


def _flagged_document(database_url: str, **overrides: Any) -> int:
    """An invoice firing exactly AMOUNT, SENDER and RECIPIENT, in needs_review."""
    fields: dict[str, Any] = {
        "kind_slug": "invoice",
        "title": "Resolution fixture",
        "ocr_text": "Dear customer, your order has shipped. Thank you for shopping.",
        "amount_total": Decimal("214.60"),
        "currency": "EUR",
        "document_date": date(2026, 3, 2),
        "review_status": ReviewStatus.NEEDS_REVIEW,
    }
    fields.update(overrides)
    return seed_document(database_url, f"resolve-{uuid.uuid4().hex}", **fields)


def _keys(entries: list[dict[str, Any]]) -> set[tuple[str, str | None]]:
    return {(entry["rule"], entry["field"]) for entry in entries}


def _resolve(client: TestClient, document_id: int, key: tuple[str, str | None]) -> Any:
    rule, field = key
    return client.post(
        f"/api/documents/{document_id}/findings/resolve", json={"rule": rule, "field": field}
    )


def _events(body: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [event for event in body["events"] if event["event"] == name]


# ------------------------------------------------------------------ pure helpers


def test_field_snapshot_reads_the_column_behind_each_finding_field() -> None:
    document = Document(
        sender_id=7,
        recipient_id=9,
        amount_total=Decimal("214.6"),
        document_date=date(2026, 3, 2),
        currency="EUR",
    )
    # Rules name the sender both ways; both snapshot the sender_id column.
    assert field_snapshot(document, "sender") == "7"
    assert field_snapshot(document, "sender_id") == "7"
    assert field_snapshot(document, "recipient") == "9"
    assert field_snapshot(document, "recipient_id") == "9"
    # Money keeps its two decimals, so 214.6 and 214.60 are one value.
    assert field_snapshot(document, "amount_total") == "214.60"
    assert field_snapshot(document, "document_date") == "2026-03-02"
    assert field_snapshot(document, "currency") == "EUR"
    assert field_snapshot(document, "due_date") is None
    assert field_snapshot(document, None) is None


def test_apply_resolutions_keeps_only_a_matching_value_of_a_firing_finding() -> None:
    document = Document(
        ocr_text="Dear customer", extra={}, amount_total=Decimal("300.00"), currency="EUR"
    )
    findings = validate(
        document, kind_slug="invoice", sender_name=None, ocr_floor=50.0, today=date(2026, 6, 1)
    )
    assert AMOUNT in {(f.rule, f.field) for f in findings}
    stale = {"rule": "amount_grounding", "field": "amount_total", "value": "214.60"}
    current = {"rule": "missing_recipient", "field": "recipient_id", "value": None}
    not_firing = {"rule": "missing_amount", "field": "amount_total", "value": "300.00"}

    open_findings, kept = apply_resolutions(document, findings, [stale, current, not_firing])

    assert kept == [current]
    open_keys = {(f.rule, f.field) for f in open_findings}
    assert AMOUNT in open_keys
    assert RECIPIENT not in open_keys


def test_amount_grounding_message_names_the_value() -> None:
    document = Document(
        ocr_text="Dear customer", extra={}, amount_total=Decimal("214.6"), currency="EUR"
    )
    findings = validate(
        document, kind_slug="invoice", sender_name=None, ocr_floor=50.0, today=date(2026, 6, 1)
    )
    (finding,) = [f for f in findings if f.rule == "amount_grounding"]
    assert finding.message == "214.60 does not appear anywhere in the document's text"


# ------------------------------------------------------------------ the API


@pytest.mark.integration
def test_resolving_one_finding_leaves_the_others_open(
    api_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    document_id = _flagged_document(api_database_url)

    response = _resolve(api_client, document_id, AMOUNT)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["review_status"] == "needs_review"
    assert _keys(body["validation"]["findings"]) == {SENDER, RECIPIENT}
    (resolution,) = body["validation"]["resolved"]
    assert (resolution["rule"], resolution["field"]) == AMOUNT
    assert resolution["value"] == "214.60"
    assert resolution["resolved_by"] == auth_user.id
    assert resolution["resolved_at"]
    assert [e["detail"] for e in _events(body, "finding_resolved")] == [
        {"rule": "amount_grounding", "field": "amount_total"}
    ]


@pytest.mark.integration
def test_resolving_the_last_open_finding_verifies(
    api_client: TestClient, api_database_url: str
) -> None:
    document_id = _flagged_document(api_database_url)
    assert _resolve(api_client, document_id, AMOUNT).json()["review_status"] == "needs_review"
    assert _resolve(api_client, document_id, SENDER).json()["review_status"] == "needs_review"

    body = _resolve(api_client, document_id, RECIPIENT).json()

    assert body["review_status"] == "verified"
    assert body["validation"]["findings"] == []
    assert _keys(body["validation"]["resolved"]) == ALL_THREE


@pytest.mark.integration
def test_a_document_level_finding_resolves_with_a_null_field(
    api_client: TestClient, api_database_url: str
) -> None:
    document_id = seed_document(
        api_database_url,
        f"resolve-low-{uuid.uuid4().hex}",
        title="Low confidence",
        ocr_text="Plain text with nothing to flag.",
        extra={"extraction": {"confidence": "low"}},
        review_status=ReviewStatus.NEEDS_REVIEW,
    )

    body = _resolve(api_client, document_id, ("self_reported_low", None)).json()

    assert body["review_status"] == "verified"
    (resolution,) = body["validation"]["resolved"]
    assert resolution["field"] is None
    assert resolution["value"] is None


@pytest.mark.integration
def test_a_resolution_is_dropped_when_the_field_value_changes(
    api_client: TestClient, api_database_url: str
) -> None:
    document_id = _flagged_document(api_database_url)
    _resolve(api_client, document_id, AMOUNT)

    changed = api_client.patch(f"/api/documents/{document_id}", json={"amount_total": "300.00"})
    assert changed.status_code == 200, changed.text
    assert AMOUNT in _keys(changed.json()["validation"]["findings"])
    assert changed.json()["validation"]["resolved"] == []

    # Back to the value it was resolved at: the resolution was dropped, not
    # hidden, so the finding stays open.
    back = api_client.patch(f"/api/documents/{document_id}", json={"amount_total": "214.60"})
    assert back.status_code == 200, back.text
    assert AMOUNT in _keys(back.json()["validation"]["findings"])
    assert back.json()["review_status"] == "needs_review"


@pytest.mark.integration
def test_a_resolution_survives_an_unrelated_edit(
    api_client: TestClient, api_database_url: str
) -> None:
    document_id = _flagged_document(api_database_url)
    _resolve(api_client, document_id, AMOUNT)

    edited = api_client.patch(f"/api/documents/{document_id}", json={"title": "Renamed"})

    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert _keys(body["validation"]["findings"]) == {SENDER, RECIPIENT}
    assert _keys(body["validation"]["resolved"]) == {AMOUNT}


@pytest.mark.integration
def test_verify_records_a_resolution_for_every_open_finding(
    api_client: TestClient, api_database_url: str, auth_user: AuthUser
) -> None:
    document_id = _flagged_document(api_database_url)

    verified = api_client.post(f"/api/documents/{document_id}/verify")
    assert verified.status_code == 200, verified.text
    assert verified.json()["validation"]["findings"] == []
    assert _keys(verified.json()["validation"]["resolved"]) == ALL_THREE
    assert {r["resolved_by"] for r in verified.json()["validation"]["resolved"]} == {auth_user.id}

    edited = api_client.patch(f"/api/documents/{document_id}", json={"title": "Renamed"})

    assert edited.status_code == 200, edited.text
    assert edited.json()["review_status"] == "verified"
    assert edited.json()["validation"]["findings"] == []


@pytest.mark.integration
def test_reopen_clears_resolutions_and_flags_again(
    api_client: TestClient, api_database_url: str
) -> None:
    document_id = _flagged_document(api_database_url)
    api_client.post(f"/api/documents/{document_id}/verify")

    reopened = api_client.post(f"/api/documents/{document_id}/findings/reopen")

    assert reopened.status_code == 200, reopened.text
    body = reopened.json()
    assert body["review_status"] == "needs_review"
    assert body["validation"]["resolved"] == []
    assert _keys(body["validation"]["findings"]) == ALL_THREE
    assert [e["detail"] for e in _events(body, "review_reopened")] == [{}]


@pytest.mark.integration
def test_reopen_without_findings_is_unreviewed(
    api_client: TestClient, api_database_url: str
) -> None:
    document_id = seed_document(
        api_database_url,
        f"resolve-clean-{uuid.uuid4().hex}",
        title="Nothing to flag",
        ocr_text="Plain text with nothing to flag.",
        review_status=ReviewStatus.VERIFIED,
    )

    body = api_client.post(f"/api/documents/{document_id}/findings/reopen").json()

    assert body["review_status"] == "unreviewed"
    assert body["validation"]["findings"] == []


@pytest.mark.integration
def test_resolving_an_already_resolved_finding_changes_nothing(
    api_client: TestClient, api_database_url: str
) -> None:
    document_id = _flagged_document(api_database_url)
    first = _resolve(api_client, document_id, AMOUNT).json()

    again = _resolve(api_client, document_id, AMOUNT)

    assert again.status_code == 200, again.text
    assert again.json()["validation"] == first["validation"]
    assert len(_events(again.json(), "finding_resolved")) == 1


@pytest.mark.integration
def test_resolving_a_finding_that_is_not_open_is_404(
    api_client: TestClient, api_database_url: str
) -> None:
    document_id = _flagged_document(api_database_url)

    not_firing = _resolve(api_client, document_id, ("missing_date", "document_date"))
    wrong_field = _resolve(api_client, document_id, ("amount_grounding", "currency"))
    no_document = _resolve(api_client, 999_999_999, AMOUNT)

    assert not_firing.status_code == 404, not_firing.text
    assert not_firing.json()["detail"] == "finding not open"
    assert wrong_field.status_code == 404, wrong_field.text
    assert wrong_field.json()["detail"] == "finding not open"
    assert no_document.status_code == 404, no_document.text
    assert no_document.json()["detail"] == "document not found"
    detail = api_client.get(f"/api/documents/{document_id}").json()
    assert _events(detail, "finding_resolved") == []


@pytest.mark.integration
def test_a_stale_listed_finding_resolves_and_leaves_the_list(
    api_client: TestClient, api_database_url: str
) -> None:
    # The OCR stage stored no_text_extracted; the document has text since, so
    # the rule no longer fires. The page still lists it, so Resolve must work.
    stale = {
        "rule": "no_text_extracted",
        "field": None,
        "message": "no text could be extracted from this document",
        "severity": "warn",
    }
    document_id = seed_document(
        api_database_url,
        f"resolve-stale-{uuid.uuid4().hex}",
        title="Stale finding",
        ocr_text="Plain text with nothing to flag.",
        extra={"validation": {"findings": [stale]}},
        review_status=ReviewStatus.NEEDS_REVIEW,
    )

    response = _resolve(api_client, document_id, ("no_text_extracted", None))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["review_status"] == "verified"
    assert body["validation"]["findings"] == []
    assert [e["detail"] for e in _events(body, "finding_resolved")] == [
        {"rule": "no_text_extracted", "field": None}
    ]


@pytest.mark.integration
def test_a_resolve_body_with_a_misnamed_key_is_422(
    api_client: TestClient, api_database_url: str
) -> None:
    document_id = _flagged_document(api_database_url)

    url = f"/api/documents/{document_id}/findings/resolve"
    misnamed = api_client.post(url, json={"rule": "amount_grounding", "fields": "amount_total"})
    # A stray key beside a valid pair is refused too, not dropped.
    extra = api_client.post(
        url, json={"rule": "amount_grounding", "field": "amount_total", "note": "fine"}
    )

    assert misnamed.status_code == 422, misnamed.text
    assert extra.status_code == 422, extra.text


@pytest.mark.integration
def test_list_rows_leave_out_a_resolved_finding(
    api_client: TestClient, api_database_url: str
) -> None:
    tag = f"resolve-list-{uuid.uuid4().hex[:8]}"
    document_id = _flagged_document(api_database_url, tag_slugs=[tag])
    assert _resolve(api_client, document_id, AMOUNT).status_code == 200

    (row,) = list_docs(api_client, tag=tag)["items"]

    assert row["review_status"] == "needs_review"
    assert _keys(row["review_findings"]) == {SENDER, RECIPIENT}
