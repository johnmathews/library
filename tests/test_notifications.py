"""Pushover client tests (W1): send + validate, no network, no database.

The httpx boundary is faked with ``httpx.MockTransport`` (the same strategy as
``test_importer``/``test_embedding_client``), so these are pure unit tests of
request shape and response parsing.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from library import notifications
from library.models import AmountKind, HouseholdMembership, User
from library.notifications import (
    PushoverResult,
    dispatch_attachments_dropped_notification,
    dispatch_document_completion,
    dispatch_document_notification,
    dispatch_email_held_notification,
    send_pushover,
    validate_pushover,
)
from library.schemas import (
    NotificationEvent,
    get_notification_credentials,
    resolve_notification_settings,
)


def _enabled_blob(**overrides: object) -> dict[str, object]:
    blob = {
        "notifications": {
            "enabled": True,
            "pushover_app_token": "app",
            "pushover_user_key": "usr",
            "pushover_device": "iphone",
            "events": ["document_success", "processing_error"],
        }
    }
    blob["notifications"].update(overrides)  # type: ignore[union-attr]
    return blob


def test_resolve_notification_settings_defaults_for_empty() -> None:
    out = resolve_notification_settings(None)
    assert out.enabled is False
    assert out.pushover_app_token_set is False
    assert out.pushover_user_key_set is False
    assert out.pushover_device is None
    assert out.events == []


def test_resolve_notification_settings_is_secret_safe() -> None:
    out = resolve_notification_settings(_enabled_blob())
    dumped = out.model_dump()
    assert dumped["pushover_app_token_set"] is True
    assert "pushover_app_token" not in dumped
    assert "pushover_user_key" not in dumped
    assert out.events == [NotificationEvent.DOCUMENT_SUCCESS, NotificationEvent.PROCESSING_ERROR]


def test_get_credentials_returns_when_configured() -> None:
    creds = get_notification_credentials(_enabled_blob())
    assert creds is not None
    assert creds.app_token == "app"
    assert creds.user_key == "usr"
    assert creds.device == "iphone"
    assert NotificationEvent.DOCUMENT_SUCCESS in creds.events


def test_get_credentials_none_when_disabled() -> None:
    assert get_notification_credentials(_enabled_blob(enabled=False)) is None


def test_get_credentials_none_when_missing_key() -> None:
    blob = _enabled_blob()
    del blob["notifications"]["pushover_user_key"]  # type: ignore[union-attr]
    assert get_notification_credentials(blob) is None


def test_get_credentials_none_when_no_events_selected() -> None:
    assert get_notification_credentials(_enabled_blob(events=[])) is None


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_send_success_posts_form_encoded() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["content_type"] = request.headers.get("content-type")
        captured["body"] = request.content.decode()
        return httpx.Response(
            200,
            json={"status": 1, "request": "abc-123"},
            headers={"X-Limit-App-Remaining": "7496"},
        )

    async with _client(handler) as client:
        result = await send_pushover(
            app_token="tok",
            user_key="usr",
            message="hello",
            title="Title",
            priority=1,
            client=client,
        )

    assert result.ok is True
    assert result.request_id == "abc-123"
    assert result.app_remaining == 7496
    assert captured["url"] == "https://api.pushover.net/1/messages.json"
    assert "application/x-www-form-urlencoded" in str(captured["content_type"])
    body = str(captured["body"])
    # Form-encoded (data=), not JSON.
    assert "token=tok" in body
    assert "user=usr" in body
    assert "message=hello" in body
    assert "priority=1" in body
    assert "title=Title" in body


async def test_send_omits_empty_optionals() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.content.decode()
        return httpx.Response(200, json={"status": 1, "request": "r"})

    async with _client(handler) as client:
        await send_pushover(app_token="t", user_key="u", message="m", client=client)

    body = captured["body"]
    assert "title=" not in body
    assert "device=" not in body
    assert "url=" not in body


async def test_send_invalid_user_flagged() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "status": 0,
                "user": "invalid",
                "errors": ["user identifier is invalid"],
                "request": "r",
            },
        )

    async with _client(handler) as client:
        result = await send_pushover(app_token="t", user_key="bad", message="m", client=client)

    assert result.ok is False
    assert result.invalid_user is True
    assert result.invalid_token is False
    assert result.errors == ("user identifier is invalid",)


async def test_send_invalid_token_flagged() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "status": 0,
                "token": "invalid",
                "errors": ["application token is invalid"],
            },
        )

    async with _client(handler) as client:
        result = await send_pushover(app_token="bad", user_key="u", message="m", client=client)

    assert result.ok is False
    assert result.invalid_token is True
    assert result.invalid_user is False


async def test_send_quota_429() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"status": 0, "errors": ["message limit reached"]},
            headers={"X-Limit-App-Remaining": "0"},
        )

    async with _client(handler) as client:
        result = await send_pushover(app_token="t", user_key="u", message="m", client=client)

    assert result.ok is False
    assert result.app_remaining == 0
    assert result.errors == ("message limit reached",)


async def test_send_transport_error_is_captured_not_raised() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    async with _client(handler) as client:
        result = await send_pushover(app_token="t", user_key="u", message="m", client=client)

    assert result.ok is False
    assert result.errors and "request failed" in result.errors[0]


async def test_validate_success_returns_devices() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(200, json={"status": 1, "devices": ["iphone", "desktop"]})

    async with _client(handler) as client:
        validation = await validate_pushover(app_token="t", user_key="u", client=client)

    assert validation.valid is True
    assert validation.devices == ("iphone", "desktop")
    assert captured["url"] == "https://api.pushover.net/1/users/validate.json"


async def test_validate_failure_returns_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"status": 0, "errors": ["user identifier is invalid"]})

    async with _client(handler) as client:
        validation = await validate_pushover(app_token="t", user_key="bad", client=client)

    assert validation.valid is False
    assert validation.errors == ("user identifier is invalid",)


# --- Dispatch logic (W3): fake session + patched send_pushover, no DB/network ---
#
# The fake answers each statement by the entity it selects: the document, the
# member user, or a membership row. It ignores the predicates, so these tests
# cover the opt-in logic; tests/test_notification_members.py runs the
# membership queries against Postgres.


class _FakeUser:
    def __init__(self, preferences: dict[str, object], *, user_id: int = 3) -> None:
        self.preferences = preferences
        self.id = user_id


def _FakeDocument(
    uploader: _FakeUser | None,
    *,
    title: str | None = None,
    filename: str | None = None,
    doc_id: int = 7,
    sender: str | None = None,
    recipient: str | None = None,
    kind: str | None = None,
    **fields: object,
) -> SimpleNamespace:
    """A stand-in for a ``Document`` row; details are absent unless given."""

    def named(name: str | None) -> SimpleNamespace | None:
        return None if name is None else SimpleNamespace(name=name)

    return SimpleNamespace(
        **{
            "uploader": uploader,
            "uploader_id": None if uploader is None else uploader.id,
            "household_id": 1,
            "title": title,
            "original_filename": filename,
            "id": doc_id,
            "sender": named(sender),
            "recipient": named(recipient),
            "kind": named(kind),
            "amount_total": None,
            "amount_kind": None,
            "currency": None,
            "due_date": None,
            "document_date": None,
            "summary": None,
            "mime_type": "application/pdf",
            "sha256": "a" * 64,
            **fields,
        }
    )


class _FakeResult:
    def __init__(self, value: object) -> None:
        self._value = value

    def scalar_one_or_none(self) -> object:
        return self._value

    def first(self) -> object:
        return None if self._value is None else (self._value,)

    def scalars(self) -> SimpleNamespace:
        """The "every member" query: these tests' households have no members to list."""
        return SimpleNamespace(all=list)


class _FakeSession:
    def __init__(self, found, *, member: bool = True) -> None:
        self._found = found
        self._member = member

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def execute(self, statement: object) -> _FakeResult:
        entity = statement.column_descriptions[0]["entity"]  # type: ignore[attr-defined]
        if entity is HouseholdMembership:
            return _FakeResult(3 if self._member else None)
        if entity is User:
            return _FakeResult(self._found if self._member else None)
        return _FakeResult(self._found)


def _factory_for(found, *, member: bool = True):
    def factory() -> _FakeSession:
        return _FakeSession(found, member=member)

    return factory


@pytest.fixture
def captured_sends(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    sends: list[dict[str, object]] = []

    async def _fake_send(**kwargs: object) -> PushoverResult:
        sends.append(kwargs)
        return PushoverResult(ok=True, request_id="r")

    monkeypatch.setattr(notifications, "send_pushover", _fake_send)
    return sends


def _owner(*events: str, **extra: object) -> _FakeUser:
    prefs = {
        "notifications": {
            "enabled": True,
            "pushover_app_token": "app",
            "pushover_user_key": "usr",
            "events": list(events),
            **extra,
        }
    }
    return _FakeUser(prefs)


async def test_completion_sends_success_when_not_needs_review(captured_sends) -> None:
    doc = _FakeDocument(_owner("document_success"), title="Invoice")
    sent = await dispatch_document_completion(
        _factory_for(doc), 7, household_id=1, needs_review=False
    )
    assert sent is True
    assert len(captured_sends) == 1
    assert captured_sends[0]["title"] == "Invoice"
    assert captured_sends[0]["message"] == "Finished processing."
    assert captured_sends[0]["priority"] == 0


async def test_completion_sends_needs_review_when_flagged_and_opted_in(captured_sends) -> None:
    doc = _FakeDocument(_owner("document_success", "needs_review"))
    sent = await dispatch_document_completion(
        _factory_for(doc), 7, household_id=1, needs_review=True
    )
    assert sent is True
    assert captured_sends[0]["title"] == "Needs review: Document 7"


async def test_completion_falls_back_to_success_when_review_not_opted_in(captured_sends) -> None:
    doc = _FakeDocument(_owner("document_success"))  # needs_review NOT enabled
    sent = await dispatch_document_completion(
        _factory_for(doc), 7, household_id=1, needs_review=True
    )
    assert sent is True
    assert captured_sends[0]["title"] == "Document 7"


async def test_completion_sends_nothing_when_no_relevant_events(captured_sends) -> None:
    doc = _FakeDocument(_owner("duplicate"))  # neither success nor needs_review
    sent = await dispatch_document_completion(
        _factory_for(doc), 7, household_id=1, needs_review=True
    )
    assert sent is False
    assert captured_sends == []


async def test_error_dispatch_uses_high_priority(captured_sends) -> None:
    doc = _FakeDocument(_owner("processing_error"))
    sent = await dispatch_document_notification(
        _factory_for(doc), 7, household_id=1, kind=NotificationEvent.PROCESSING_ERROR
    )
    assert sent is True
    assert captured_sends[0]["title"] == "Processing failed: Document 7"
    assert captured_sends[0]["priority"] == 1


async def test_duplicate_dispatch_respects_opt_in(captured_sends) -> None:
    doc = _FakeDocument(_owner("document_success"))  # duplicate NOT enabled
    sent = await dispatch_document_notification(
        _factory_for(doc), 7, household_id=1, kind=NotificationEvent.DUPLICATE
    )
    assert sent is False
    assert captured_sends == []


async def test_no_owner_and_no_members_sends_nothing(captured_sends) -> None:
    doc = _FakeDocument(uploader=None)
    sent = await dispatch_document_completion(
        _factory_for(doc), 7, household_id=1, needs_review=False
    )
    assert sent is False
    assert captured_sends == []


async def test_disabled_owner_sends_nothing(captured_sends) -> None:
    doc = _FakeDocument(_owner("document_success", enabled=False))
    sent = await dispatch_document_completion(
        _factory_for(doc), 7, household_id=1, needs_review=False
    )
    assert sent is False
    assert captured_sends == []


async def test_deep_link_url_built_from_base(captured_sends) -> None:
    doc = _FakeDocument(_owner("document_success"), doc_id=42)
    await dispatch_document_completion(
        _factory_for(doc),
        42,
        household_id=1,
        needs_review=False,
        document_url_base="https://lib.example.com/",
    )
    assert captured_sends[0]["url"] == "https://lib.example.com/documents/42"


async def test_send_failure_returns_false_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _failing_send(**kwargs: object) -> PushoverResult:
        return PushoverResult(ok=False, errors=("boom",))

    monkeypatch.setattr(notifications, "send_pushover", _failing_send)
    doc = _FakeDocument(_owner("document_success"))
    sent = await dispatch_document_completion(
        _factory_for(doc), 7, household_id=1, needs_review=False
    )
    assert sent is False


async def test_loaded_document_dispatch_duplicate(captured_sends) -> None:
    doc = _FakeDocument(_owner("duplicate"), title="Receipt")
    sent = await notifications.dispatch_loaded_document_notification(
        _FakeSession(doc), doc, NotificationEvent.DUPLICATE
    )
    assert sent is True
    assert captured_sends[0]["title"] == "Duplicate: Receipt"


async def test_loaded_document_dispatch_no_owner_and_no_members(captured_sends) -> None:
    doc = _FakeDocument(uploader=None)
    sent = await notifications.dispatch_loaded_document_notification(
        _FakeSession(doc), doc, NotificationEvent.DUPLICATE
    )
    assert sent is False
    assert captured_sends == []


# --- Attachments-dropped dispatch (document-less; reuses processing_error opt-in) ---


async def test_attachments_dropped_notifies_owner(captured_sends) -> None:
    sent = await dispatch_attachments_dropped_notification(
        _factory_for(_owner("processing_error")),
        7,
        household_id=1,
        subject="Scan batch",
        filenames=["invoice-1.pdf", "invoice-2.pdf"],
        document_url_base="https://library.example.com/",
    )
    assert sent is True
    assert captured_sends[0]["title"] == "Attachments not added"
    assert captured_sends[0]["priority"] == 1  # high, like processing_error
    message = captured_sends[0]["message"]
    assert "2 attachments" in message
    assert "invoice-1.pdf" in message and "invoice-2.pdf" in message
    assert "Scan batch" in message
    # The Documents page is the app's root; there is no /documents page.
    assert captured_sends[0]["url"] == "https://library.example.com/"


async def test_attachments_dropped_respects_opt_in(captured_sends) -> None:
    # Owner opted into document_success but NOT processing_error → no push.
    sent = await dispatch_attachments_dropped_notification(
        _factory_for(_owner("document_success")),
        7,
        household_id=1,
        subject="Scan batch",
        filenames=["invoice-1.pdf"],
    )
    assert sent is False
    assert captured_sends == []


async def test_attachments_dropped_no_owner_or_files_sends_nothing(captured_sends) -> None:
    assert (
        await dispatch_attachments_dropped_notification(
            _factory_for(_owner("processing_error")),
            None,
            household_id=1,
            subject="x",
            filenames=["a.pdf"],
        )
        is False
    )
    assert (
        await dispatch_attachments_dropped_notification(
            _factory_for(_owner("processing_error")), 7, household_id=1, subject="x", filenames=[]
        )
        is False
    )
    assert captured_sends == []


# --- Email-held dispatch (document-less; dedicated email_held opt-in, W17) ---


async def test_email_held_notifies_opted_in_owner(captured_sends) -> None:
    sent = await dispatch_email_held_notification(
        _factory_for(_owner("email_held")),
        7,
        household_id=1,
        subject="Weekly digest",
        reason="newsletter blast",
        held_url_base="https://lib.example.com/",
    )
    assert sent is True
    assert len(captured_sends) == 1
    assert captured_sends[0]["title"] == "Email held for review"
    assert captured_sends[0]["priority"] == 0  # review work, not an error
    assert captured_sends[0]["url"] == "https://lib.example.com/held-emails"
    message = str(captured_sends[0]["message"])
    assert "Weekly digest" in message
    assert "newsletter blast" in message


async def test_email_held_respects_opt_in(captured_sends) -> None:
    # Owner opted into other events but NOT email_held → no push.
    sent = await dispatch_email_held_notification(
        _factory_for(_owner("processing_error", "document_success")),
        7,
        household_id=1,
        subject="Weekly digest",
        reason="newsletter blast",
    )
    assert sent is False
    assert captured_sends == []


async def test_email_held_no_owner_sends_nothing(captured_sends) -> None:
    sent = await dispatch_email_held_notification(
        _factory_for(_owner("email_held")), None, household_id=1, subject="x", reason="y"
    )
    assert sent is False
    assert captured_sends == []


async def test_email_held_send_failure_returns_false_not_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _failing_send(**kwargs: object) -> PushoverResult:
        return PushoverResult(ok=False, errors=("boom",))

    monkeypatch.setattr(notifications, "send_pushover", _failing_send)
    sent = await dispatch_email_held_notification(
        _factory_for(_owner("email_held")), 7, household_id=1, subject="x", reason="y"
    )
    assert sent is False


# --- Only a current member of the household is told (W20) ---


async def test_completion_sends_nothing_to_an_owner_no_longer_a_member(captured_sends) -> None:
    doc = _FakeDocument(_owner("document_success"))
    sent = await dispatch_document_completion(
        _factory_for(doc, member=False), 7, household_id=1, needs_review=False
    )
    assert sent is False
    assert captured_sends == []


async def test_error_push_sends_nothing_to_an_owner_no_longer_a_member(captured_sends) -> None:
    doc = _FakeDocument(_owner("processing_error"))
    sent = await dispatch_document_notification(
        _factory_for(doc, member=False), 7, NotificationEvent.PROCESSING_ERROR, household_id=1
    )
    assert sent is False
    assert captured_sends == []


async def test_duplicate_push_sends_nothing_to_an_owner_no_longer_a_member(captured_sends) -> None:
    doc = _FakeDocument(_owner("duplicate"))
    sent = await notifications.dispatch_loaded_document_notification(
        _FakeSession(doc, member=False), doc, NotificationEvent.DUPLICATE
    )
    assert sent is False
    assert captured_sends == []


async def test_dropped_and_held_pushes_send_nothing_to_a_non_member(captured_sends) -> None:
    owner = _owner("processing_error", "email_held")
    dropped = await dispatch_attachments_dropped_notification(
        _factory_for(owner, member=False), 3, household_id=1, subject="x", filenames=["a.pdf"]
    )
    held = await dispatch_email_held_notification(
        _factory_for(owner, member=False), 3, household_id=1, subject="x", reason="y"
    )
    assert (dropped, held) == (False, False)
    assert captured_sends == []


# --- What a document push says ------------------------------------------------


async def _completion(document: object, *, needs_review: bool = False) -> bool:
    return await dispatch_document_completion(
        _factory_for(document), 7, household_id=1, needs_review=needs_review
    )


def _bill(owner: _FakeUser, **fields: object) -> SimpleNamespace:
    details: dict[str, object] = {
        "title": "Energy bill December",
        "sender": "Voorbeeld B.V.",
        "kind": "Invoice",
        "recipient": "J. Jansen",
        "amount_total": Decimal("1131.40"),
        "amount_kind": AmountKind.PAYMENT_DUE,
        "currency": "EUR",
        "due_date": date(2027, 1, 14),
        "document_date": date(2026, 12, 5),
        "summary": "The energy bill\nfor December.",
        **fields,
    }
    return _FakeDocument(owner, **details)  # type: ignore[arg-type]


async def test_push_carries_the_documents_details(captured_sends) -> None:
    assert await _completion(_bill(_owner("document_success")))
    assert captured_sends[0]["title"] == "Energy bill December"
    assert captured_sends[0]["message"] == (
        "From Voorbeeld B.V. · Invoice\n"
        "€1,131.40, due 14 Jan 2027\n"
        "Dated 5 Dec 2026 · For J. Jansen\n"
        "The energy bill for December."
    )


async def test_push_leaves_out_details_the_document_lacks(captured_sends) -> None:
    document = _FakeDocument(
        _owner("document_success"), title="Letter", kind="Letter", document_date=date(2026, 3, 1)
    )
    assert await _completion(document)
    assert captured_sends[0]["message"] == "Letter\nDated 1 Mar 2026"


@pytest.mark.parametrize(
    ("kind", "currency", "due", "line"),
    [
        (AmountKind.PAYMENT_DUE, "EUR", None, "€20.00"),
        (AmountKind.PAYMENT_MADE, "EUR", date(2027, 1, 14), "€20.00 paid"),
        (AmountKind.REFUND, "GBP", None, "£20.00 refund"),
        (AmountKind.COVERAGE_LIMIT, "CHF", None, "CHF 20.00 cover limit"),
        (AmountKind.BALANCE, "USD", None, "$20.00 balance"),
        (AmountKind.ESTIMATE, "EUR", None, "€20.00 estimate"),
        (None, None, None, "20.00"),
        (None, None, date(2027, 1, 14), "20.00, due 14 Jan 2027"),
    ],
)
async def test_push_says_what_the_amount_is(
    captured_sends, kind: AmountKind | None, currency: str | None, due: date | None, line: str
) -> None:
    """A cover limit or a refund must not read as a sum to pay."""
    document = _FakeDocument(
        _owner("document_success"),
        amount_total=Decimal("20.00"),
        amount_kind=kind,
        currency=currency,
        due_date=due,
    )
    assert await _completion(document)
    assert captured_sends[0]["message"] == line


async def test_push_names_a_due_date_without_an_amount(captured_sends) -> None:
    document = _FakeDocument(_owner("document_success"), due_date=date(2027, 1, 14))
    assert await _completion(document)
    assert captured_sends[0]["message"] == "Due 14 Jan 2027"


async def test_push_marks_a_problem_in_the_title_and_keeps_the_details(captured_sends) -> None:
    owner = _owner("needs_review", "processing_error", "duplicate")
    bill = _bill(owner)
    assert await _completion(bill, needs_review=True)
    for kind in (NotificationEvent.PROCESSING_ERROR, NotificationEvent.DUPLICATE):
        assert await dispatch_document_notification(_factory_for(bill), 7, kind, household_id=1)

    assert [send["title"] for send in captured_sends] == [
        "Needs review: Energy bill December",
        "Processing failed: Energy bill December",
        "Duplicate: Energy bill December",
    ]
    assert all("From Voorbeeld B.V." in str(send["message"]) for send in captured_sends)


async def test_push_stays_within_pushovers_limits(captured_sends) -> None:
    document = _bill(_owner("needs_review"), title="t" * 400, summary="s" * 3000)
    assert await _completion(document, needs_review=True)
    title, message = str(captured_sends[0]["title"]), str(captured_sends[0]["message"])
    assert len(title) == 250 and title.startswith("Needs review: ttt") and title.endswith("…")
    assert len(message) == 1024 and message.startswith("From Voorbeeld") and message.endswith("…")


# --- The first-page image -----------------------------------------------------


@pytest.fixture
def rendered(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """Record which image source each push used, without files on disk."""
    calls: list[str] = []

    def render(mime_type: str, original: Path, derived: Path) -> bytes:
        calls.append("render")
        return b"page"

    def stored(derived: Path) -> bytes:
        calls.append("stored")
        return b"thumb"

    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(notifications.thumbnails, "render_first_page_jpeg", render)
    monkeypatch.setattr(notifications.thumbnails, "stored_thumbnail_jpeg", stored)
    return calls


async def test_no_image_unless_the_owner_asked_for_it(captured_sends, rendered) -> None:
    assert await _completion(_bill(_owner("document_success")))
    assert captured_sends[0]["image"] is None
    assert rendered == []


async def test_image_is_attached_when_the_owner_asked_for_it(captured_sends, rendered) -> None:
    assert await _completion(_bill(_owner("document_success", include_image=True)))
    assert captured_sends[0]["image"] == b"page"
    assert rendered == ["render"]


async def test_duplicate_push_reuses_the_stored_thumbnail(captured_sends, rendered) -> None:
    """It is sent from the web server, which must not run the PDF renderer."""
    document = _bill(_owner("duplicate", include_image=True))
    assert await dispatch_document_notification(
        _factory_for(document), 7, NotificationEvent.DUPLICATE, household_id=1
    )
    assert captured_sends[0]["image"] == b"thumb"
    assert rendered == ["stored"]


async def test_push_goes_out_without_an_image_that_fails_to_render(
    captured_sends, rendered, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(*args: object) -> bytes:
        raise OSError("broken file")

    monkeypatch.setattr(notifications.thumbnails, "render_first_page_jpeg", explode)
    assert await _completion(_bill(_owner("document_success", include_image=True)))
    assert captured_sends[0]["image"] is None
    assert captured_sends[0]["title"] == "Energy bill December"


@pytest.mark.parametrize(
    ("first", "requests", "sent"),
    [
        (httpx.Response(400, json={"status": 0, "errors": ["attachment is invalid"]}), 2, True),
        (httpx.Response(413, text="too large"), 2, True),
        # Text would fail the same way, or might arrive twice: one try only.
        (httpx.Response(400, json={"status": 0, "token": "invalid", "errors": ["x"]}), 1, False),
        (httpx.Response(429, json={"status": 0, "errors": ["limit"]}), 1, False),
        (httpx.Response(500, text="oops"), 1, False),
    ],
)
async def test_a_rejected_image_is_dropped_and_the_text_sent(
    rendered, first: httpx.Response, requests: int, sent: bool
) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["content-type"].split(";")[0])
        return first if len(seen) == 1 else httpx.Response(200, json={"status": 1})

    document = _bill(_owner("document_success", include_image=True))
    async with _client(handler) as client:
        result = await dispatch_document_completion(
            _factory_for(document), 7, household_id=1, needs_review=False, client=client
        )
    assert result is sent
    assert seen == ["multipart/form-data", "application/x-www-form-urlencoded"][:requests]


async def test_send_posts_the_image_as_a_jpeg_attachment() -> None:
    captured: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.content
        return httpx.Response(200, json={"status": 1})

    async with _client(handler) as client:
        result = await send_pushover(
            app_token="t", user_key="u", message="m", image=b"\xff\xd8jpeg", client=client
        )
    assert result.ok is True
    body = captured["body"]
    assert b'name="attachment"; filename="document.jpg"' in body
    assert b"Content-Type: image/jpeg" in body
    assert b"\xff\xd8jpeg" in body
    assert b'name="message"' in body


def test_image_setting_is_off_unless_stored_as_true() -> None:
    assert resolve_notification_settings(_enabled_blob()).include_image is False
    assert resolve_notification_settings(_enabled_blob(include_image="yes")).include_image is False
    assert resolve_notification_settings(_enabled_blob(include_image=True)).include_image is True
    creds = get_notification_credentials(_enabled_blob(include_image=True))
    assert creds is not None and creds.include_image is True
