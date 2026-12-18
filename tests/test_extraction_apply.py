"""Integration tests for applying extraction results (real test Postgres)."""

import dataclasses
import hashlib
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from procrastinate.testing import InMemoryConnector
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from library.config import Settings, get_settings
from library.extraction import apply as apply_module
from library.extraction.apply import (
    EXTRACTION_SPEND_SURFACES,
    apply_extraction,
    match_existing_recipient,
    match_user_by_email,
    resolve_recipient_from_email,
    upsert_recipient,
    upsert_sender,
)
from library.extraction.extractor import (
    PROMPT_VERSION,
    CallUsage,
    ExtractionOutcome,
)
from library.extraction.schema import ExtractedMetadata
from library.facets.apply import LabellingOutcome
from library.jobs import advance_pipeline, extract_document, job_app
from library.llm.metering import HouseholdBudgetExhausted, instance_spend_today_usd
from library.models import (
    AmountKind,
    Document,
    DocumentLanguage,
    DocumentSource,
    DocumentStatus,
    Facet,
    FacetValueSuggestion,
    HouseholdMembership,
    HouseholdRole,
    IngestionEvent,
    LlmSpend,
    Recipient,
    ReviewStatus,
    Sender,
    SpendLine,
    Tag,
    User,
)
from library.ocr import router as ocr_router
from library.ocr.base import OcrResult

pytestmark = pytest.mark.integration


@pytest.fixture
async def engine(api_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(api_database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    """Direct-call settings: key present, budget far above any test spend."""
    return Settings(anthropic_api_key="test-key", extraction_daily_budget_usd=1_000.0)


@pytest.fixture
def fake_router(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> OcrResult:
    result = OcrResult(
        text="Factuur Eneco mei 2026, totaal 123,45 EUR",
        confidence=90.0,
        searchable_pdf=None,
        engine="tesseract",
        pages=1,
    )

    def fake_run_ocr(document: Document, original_path: Path, derived: Path) -> OcrResult:
        return result

    monkeypatch.setattr(ocr_router, "run_ocr", fake_run_ocr)
    return result


def make_metadata(**overrides: Any) -> ExtractedMetadata:
    base: dict[str, Any] = {
        "kind_slug": "invoice",
        "sender_name": "Eneco",
        "recipient_name": "John",
        "title": "Energierekening mei 2026",
        "summary": "Maandfactuur voor energie. Te betalen voor 1 juli 2026.",
        "document_date": "2026-05-15",
        "amount_total": "123.45",
        "currency": "EUR",
        "due_date": "2026-07-01",
        "expiry_date": None,
        "language": "nld",
        "tags": ["energie", "wonen"],
        "confidence": "high",
        "reasoning_note": None,
    }
    base.update(overrides)
    return ExtractedMetadata.model_validate(base)


def make_outcome(metadata: ExtractedMetadata, cost_usd: float = 0.002) -> ExtractionOutcome:
    return ExtractionOutcome(
        metadata=metadata,
        model="claude-haiku-4-5",
        prompt_version=PROMPT_VERSION,
        input_mode="text",
        escalated=False,
        calls=[
            CallUsage(
                model="claude-haiku-4-5",
                input_tokens=1_000,
                output_tokens=200,
                cost_usd=cost_usd,
            )
        ],
    )


def patch_extract(monkeypatch: pytest.MonkeyPatch, outcome: ExtractionOutcome | Exception) -> None:
    async def fake_extract(document: Document, ocr_text: str, **kwargs: Any) -> ExtractionOutcome:
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(apply_module, "extract", fake_extract)


async def make_document(
    session_factory: async_sessionmaker[AsyncSession],
    marker: str,
    *,
    ocr_text: str | None = "Factuur Eneco",
    **kwargs: Any,
) -> int:
    sha = hashlib.sha256(marker.encode()).hexdigest()
    async with session_factory() as session:
        document = Document(
            sha256=sha,
            mime_type="application/pdf",
            source=DocumentSource.UPLOAD,
            original_filename=f"{marker}.pdf",
            ocr_text=ocr_text,
            **kwargs,
        )
        session.add(document)
        await session.commit()
        return document.id


async def _member(session: AsyncSession, user: User) -> None:
    """Add ``user`` and make them a member of household 1, the suite's household.

    A name or an address resolves only to a member of the household worked in,
    and a user's recipient is made only in a household they are a member of.
    """
    session.add(user)
    await session.flush()
    session.add(HouseholdMembership(household_id=1, user_id=user.id, role=HouseholdRole.MEMBER))
    await session.flush()


async def get_events(
    session_factory: async_sessionmaker[AsyncSession], document_id: int
) -> list[tuple[str, dict[str, Any]]]:
    async with session_factory() as session:
        events = (
            (
                await session.execute(
                    select(IngestionEvent)
                    .where(IngestionEvent.document_id == document_id)
                    .order_by(IngestionEvent.id)
                )
            )
            .scalars()
            .all()
        )
        return [(event.event, event.detail) for event in events]


async def test_dutch_invoice_outcome_populates_metadata(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as session:
        # Extraction only assigns a recipient that already exists (it never
        # invents one), so "John" must be present for it to be matched. The
        # test DB is shared, so seed idempotently.
        existing_john = (
            await session.execute(select(Recipient).where(Recipient.name == "John"))
        ).scalar_one_or_none()
        if existing_john is None:
            session.add(Recipient(name="John"))
            await session.commit()

    patch_extract(monkeypatch, make_outcome(make_metadata()))
    document_id = await make_document(session_factory, "apply-happy")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.kind is not None and document.kind.slug == "invoice"
        assert document.sender is not None and document.sender.name == "Eneco"
        assert document.recipient is not None and document.recipient.name == "John"
        assert document.title == "Energierekening mei 2026"
        assert document.document_date == date(2026, 5, 15)
        assert document.due_date == date(2026, 7, 1)
        assert document.amount_total == Decimal("123.45")
        assert document.currency == "EUR"
        assert document.language is DocumentLanguage.NLD
        assert {tag.slug for tag in document.tags} >= {"energie", "wonen"}
        extraction = document.extra["extraction"]
        assert extraction["prompt_version"] == PROMPT_VERSION
        assert extraction["model"] == "claude-haiku-4-5"
        assert extraction["confidence"] == "high"
        assert extraction["cost_usd"] == pytest.approx(0.002)
        assert set(extraction["fields_set"]) >= {
            "kind_id",
            "sender_id",
            "recipient_id",
            "title",
            "amount_total",
        }

    events = await get_events(session_factory, document_id)
    completed = [detail for event, detail in events if event == "extraction_completed"]
    assert len(completed) == 1
    assert completed[0]["model"] == "claude-haiku-4-5"
    assert completed[0]["cost_usd"] == pytest.approx(0.002)
    assert completed[0]["input_tokens"] == 1_000


async def test_an_allocated_amount_survives_re_extraction_and_the_skip_is_reported(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spend lines outrank a re-read of the page, and the skip is on the record.

    Migration 0035's mirror trigger refuses an ``amount_total`` write that would
    orphan an allocation. On the API path that becomes a named 400; here there
    is nobody to tell, and the refusal would arrive at the commit that writes
    ``extraction_completed`` — failing the whole document, and losing a good
    extraction, over one field it had no business changing.

    So the amount is treated exactly like a user-edited field: left alone. The
    part that is not optional is that it is *reported* — silence here would be
    the same defect in a different costume — hence ``skipped_fields``.
    """
    patch_extract(monkeypatch, make_outcome(make_metadata(amount_total="123.45")))
    document_id = await make_document(
        session_factory, "apply-allocated-amount", amount_total=Decimal("100.00")
    )
    async with session_factory() as session:
        session.add(SpendLine(document_id=document_id, amount=Decimal("100.00")))
        await session.commit()

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.amount_total == Decimal("100.00"), "the allocation's amount stood"
        extraction = document.extra["extraction"]
        assert extraction["skipped_fields"] == ["amount_total"]
        assert "amount_total" not in extraction["fields_set"]
        # The rest of the extraction still landed — the point of skipping the
        # one field rather than letting the job die on it.
        assert document.title == "Energierekening mei 2026"

    events = await get_events(session_factory, document_id)
    assert [event for event, _ in events] == ["extraction_completed"]
    # ...and on the surface the owner actually reads. `extra["extraction"]` is
    # not one: the document timeline renders the EVENT detail, so a skip that
    # stopped at `extra` was still silent to the person it concerns.
    (_, detail) = events[0]
    assert detail["skipped_fields"] == ["amount_total"]


async def test_a_re_extracted_currency_cannot_drift_from_the_allocated_amount(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`currency` and `amount_kind` are locked alongside `amount_total`.

    They share the `scalar_values` loop, so skipping only the amount left a
    re-read free to write a different currency while the number stayed pinned to
    the lines — a document whose amount is denominated in something other than
    what its spend lines are in.

    Nothing would have reported it. `amount_currency_coupling` is an XOR on
    *presence* (`extraction/validation.py`), so it cannot fire when both fields
    are set, which is exactly this state. That is why the fix is a wider skip
    rather than a new validation rule: the rule has no way to see it.
    """
    patch_extract(
        monkeypatch,
        make_outcome(make_metadata(amount_total="123.45", currency="USD", amount_kind="refund")),
    )
    document_id = await make_document(
        session_factory,
        "apply-allocated-currency",
        amount_total=Decimal("100.00"),
        # The document must ALREADY carry a currency and a kind: the guard
        # withholds a *change*, not a fill, so a blank one here would be
        # written and this test would pass for the wrong reason.
        currency="EUR",
        amount_kind=AmountKind.PAYMENT_MADE,
    )
    async with session_factory() as session:
        session.add(SpendLine(document_id=document_id, amount=Decimal("100.00")))
        await session.commit()

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.amount_total == Decimal("100.00")
        assert document.currency == "EUR", (
            "the currency must not describe a number it no longer denominates"
        )
        assert document.amount_kind is AmountKind.PAYMENT_MADE
        extraction = document.extra["extraction"]
        assert set(extraction["skipped_fields"]) == {"amount_total", "currency", "amount_kind"}
        # The rest of the re-extraction still landed: the skip is scoped to the
        # three fields the allocation owns, not a refusal of the whole document.
        assert document.title == "Energierekening mei 2026"

    events = await get_events(session_factory, document_id)
    (_, detail) = events[0]
    assert set(detail["skipped_fields"]) == {"amount_total", "currency", "amount_kind"}


async def test_an_unallocated_amount_is_still_overwritten_and_nothing_is_reported(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The control. A skip that fired for every document would satisfy the test
    above while quietly stopping re-extraction from ever correcting an amount."""
    patch_extract(monkeypatch, make_outcome(make_metadata(amount_total="123.45")))
    document_id = await make_document(
        session_factory, "apply-unallocated-amount", amount_total=Decimal("100.00")
    )
    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.amount_total == Decimal("123.45")
        assert "skipped_fields" not in document.extra["extraction"]


async def test_apply_extraction_calls_the_facet_labeller(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The success path hands the freshly-persisted document to the labeller.

    ``conftest._facet_labelling_disabled_by_default`` makes this a no-op for
    every other test in the suite; here we monkeypatch it back to a stub (the
    same technique ``patch_extract`` uses for ``extract``) to prove
    ``apply_extraction`` actually calls it, with the document's own id, after
    the extracted fields have already been written.
    """
    calls: list[int] = []

    async def fake_label_and_apply(
        session: AsyncSession,
        settings: Settings,
        document_id: int,
        *,
        client: Any = None,
        backend: str = "api",
    ) -> LabellingOutcome:
        # The document must already carry its extracted fields by the time the
        # labeller runs, or it would be labelling on stale/empty data.
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.title == "Energierekening mei 2026"
        calls.append(document_id)
        return LabellingOutcome(
            document_id=document_id, applied={"category": "invoice"}, unknown=(), suggested=()
        )

    monkeypatch.setattr(apply_module, "label_and_apply", fake_label_and_apply)
    patch_extract(monkeypatch, make_outcome(make_metadata()))
    document_id = await make_document(session_factory, "apply-facet-hook")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    assert calls == [document_id]


async def test_facet_labelling_failure_never_fails_the_document(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A labelling error is logged and swallowed; extraction still completes.

    The failure injected here is a **database** error, not a ``RuntimeError``:
    an over-long ``suggested_label`` (the column is VARCHAR(255)) is the way
    this hook actually breaks in production, and it is the only kind of failure
    that tests the guard. A pure-Python exception never touches the
    transaction, so a try/except alone passes it whether or not the transaction
    survives; a statement-level Postgres error aborts the transaction, and the
    very next statement — ``_record_event``, which is also what commits — then
    raises InFailedSqlTransaction and the extracted metadata is lost.
    """
    facet_key = f"c1-{uuid.uuid4().hex[:8]}"

    async def broken_label_and_apply(
        session: AsyncSession,
        settings: Settings,
        document_id: int,
        *,
        client: Any = None,
        backend: str = "api",
    ) -> None:
        facet = Facet(key=facet_key, label="C1")
        session.add(facet)
        await session.flush()
        await session.execute(
            insert(FacetValueSuggestion).values(
                facet_id=facet.id,
                document_id=document_id,
                suggested_label="x" * 400,  # VARCHAR(255): StringDataRightTruncation
                reason="an over-long suggestion the model returned",
                state="pending",
            )
        )

    monkeypatch.setattr(apply_module, "label_and_apply", broken_label_and_apply)
    patch_extract(monkeypatch, make_outcome(make_metadata()))
    document_id = await make_document(session_factory, "apply-facet-hook-failure")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        # The extracted fields still landed — the labelling failure did not
        # roll anything back or otherwise disturb the success path.
        assert document.title == "Energierekening mei 2026"
        # The savepoint rolled back the labelling's own writes, and only those.
        facet_id = (
            await session.execute(select(Facet.id).where(Facet.key == facet_key))
        ).scalar_one_or_none()
        assert facet_id is None

    events = await get_events(session_factory, document_id)
    completed = [detail for event, detail in events if event == "extraction_completed"]
    assert len(completed) == 1


async def test_sender_upsert_is_case_insensitive(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as session:
        session.add(Sender(name="ENECO Services"))
        await session.commit()

    patch_extract(monkeypatch, make_outcome(make_metadata(sender_name="eneco services")))
    document_id = await make_document(session_factory, "apply-sender-ci")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        count = (
            await session.execute(
                select(func.count())
                .select_from(Sender)
                .where(func.lower(Sender.name) == "eneco services")
            )
        ).scalar_one()
        assert count == 1
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.sender is not None and document.sender.name == "ENECO Services"


async def test_upsert_sender_collapses_internal_whitespace(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """OCR can double up internal spaces (e.g. "De  Hooge   Waerder"); that must
    resolve to the same sender row as the normally-spaced name, not create a
    duplicate (matching taxonomy.create_sender's ``" ".join(name.split())``).
    """
    async with session_factory() as session:
        a = await upsert_sender(session, "De Hooge Waerder")
        b = await upsert_sender(session, "De  Hooge   Waerder")
        await session.commit()
        assert a.id == b.id


async def test_recipient_upsert_is_case_insensitive(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as session:
        session.add(Recipient(name="Apply CI Recipient"))
        await session.commit()

    patch_extract(monkeypatch, make_outcome(make_metadata(recipient_name="apply ci recipient")))
    document_id = await make_document(session_factory, "apply-recipient-ci")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        count = (
            await session.execute(
                select(func.count())
                .select_from(Recipient)
                .where(func.lower(Recipient.name) == "apply ci recipient")
            )
        ).scalar_one()
        assert count == 1
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient is not None and document.recipient.name == "Apply CI Recipient"


async def test_user_edited_recipient_is_never_overwritten(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as session:
        locked = Recipient(name="Apply Locked Recipient")
        session.add(locked)
        await session.commit()
        locked_id = locked.id

    patch_extract(monkeypatch, make_outcome(make_metadata(recipient_name="John")))
    document_id = await make_document(
        session_factory,
        "apply-recipient-locked",
        recipient_id=locked_id,
        extra={"user_edited_fields": ["recipient_id"]},
    )

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert (
            document.recipient is not None and document.recipient.name == "Apply Locked Recipient"
        )
        assert "recipient_id" not in document.extra["extraction"]["fields_set"]


async def test_tags_are_created_once_and_reused(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with session_factory() as session:
        session.add(Tag(slug="zonnepanelen", name="Zonnepanelen"))
        await session.commit()

    patch_extract(monkeypatch, make_outcome(make_metadata(tags=["zonnepanelen", "verzekering"])))
    document_id = await make_document(session_factory, "apply-tags")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        for slug in ("zonnepanelen", "verzekering"):
            count = (
                await session.execute(select(func.count()).select_from(Tag).where(Tag.slug == slug))
            ).scalar_one()
            assert count == 1
        document = await session.get(Document, document_id)
        assert document is not None
        assert {tag.slug for tag in document.tags} == {"zonnepanelen", "verzekering"}


async def test_user_edited_fields_are_never_overwritten(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_extract(monkeypatch, make_outcome(make_metadata()))
    document_id = await make_document(
        session_factory,
        "apply-user-edited",
        title="My own title",
        extra={"user_edited_fields": ["title", "tags"]},
    )

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.title == "My own title"
        assert document.tags == []
        assert document.summary == make_metadata().summary  # non-edited fields still set
        fields_set = document.extra["extraction"]["fields_set"]
        assert "title" not in fields_set
        assert "tags" not in fields_set
        # The user_edited_fields marker survives the extra merge.
        assert document.extra["user_edited_fields"] == ["title", "tags"]


async def test_reextraction_overwrites_previous_extraction_values(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A *deliberate* re-extraction overwrites; an unforced repeat is skipped.

    ``force=True`` is what every re-run caller passes (the ``extract_document``
    task behind the re-extract endpoint, the note-edit reprocess, the backfill
    CLIs). Without it, a repeat at the same ``PROMPT_VERSION`` is an
    ``already_extracted`` skip — the guard that stops a pipeline resume from
    paying twice for an extraction that already finished.
    """
    document_id = await make_document(session_factory, "apply-rerun")

    patch_extract(monkeypatch, make_outcome(make_metadata(title="First title")))
    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    patch_extract(monkeypatch, make_outcome(make_metadata(title="Second title")))
    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)  # unforced: guarded

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.title == "First title"

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings, force=True)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.title == "Second title"

    events = await get_events(session_factory, document_id)
    skipped = [detail for event, detail in events if event == "extraction_skipped"]
    assert skipped == [{"reason": "already_extracted", "prompt_version": PROMPT_VERSION}]


async def test_extraction_failure_still_reaches_indexed(
    session_factory: async_sessionmaker[AsyncSession],
    fake_router: OcrResult,
    job_connector: InMemoryConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIBRARY_ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("LIBRARY_EXTRACTION_DAILY_BUDGET_USD", "1000")
    get_settings.cache_clear()
    patch_extract(monkeypatch, RuntimeError("anthropic api unreachable"))
    document_id = await make_document(session_factory, "apply-failure", ocr_text=None)

    await advance_pipeline(session_factory, document_id)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.status is DocumentStatus.INDEXED

    events = await get_events(session_factory, document_id)
    failed = [detail for event, detail in events if event == "extraction_failed"]
    assert len(failed) == 1
    assert failed[0]["error"] == "anthropic api unreachable"
    assert failed[0]["prompt_version"] == PROMPT_VERSION


async def test_extraction_skipped_without_api_key_and_document_indexed(
    session_factory: async_sessionmaker[AsyncSession],
    fake_router: OcrResult,
    job_connector: InMemoryConnector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LIBRARY_ANTHROPIC_API_KEY", raising=False)
    get_settings.cache_clear()
    document_id = await make_document(session_factory, "apply-no-key", ocr_text=None)

    await advance_pipeline(session_factory, document_id)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.status is DocumentStatus.INDEXED

    events = await get_events(session_factory, document_id)
    skipped = [detail for event, detail in events if event == "extraction_skipped"]
    assert skipped == [{"reason": "missing_api_key"}]


async def test_extraction_skipped_when_disabled(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_extract(monkeypatch, RuntimeError("must not be called"))
    document_id = await make_document(session_factory, "apply-disabled")
    settings = Settings(anthropic_api_key="test-key", extraction_enabled=False)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    events = await get_events(session_factory, document_id)
    skipped = [detail for event, detail in events if event == "extraction_skipped"]
    assert skipped == [{"reason": "disabled"}]


async def test_budget_exceeded_skips_extraction(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document_id = await make_document(session_factory, "apply-budget")
    async with session_factory() as session:
        # Today's extraction spend is the AI spend ledger's, every household's.
        session.add(
            LlmSpend(
                household_id=1,
                surface="extraction_repair",
                model="claude-haiku-4-5",
                backend="api",
                status="settled",
                cost_usd=Decimal(10),
            )
        )
        await session.commit()

    patch_extract(monkeypatch, RuntimeError("must not be called"))
    settings = Settings(anthropic_api_key="test-key", extraction_daily_budget_usd=5.0)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert await instance_spend_today_usd(session, EXTRACTION_SPEND_SURFACES) >= 10.0
        await apply_extraction(session, document, settings)

    events = await get_events(session_factory, document_id)
    skipped = [detail for event, detail in events if event == "extraction_skipped"]
    assert len(skipped) == 1
    assert skipped[0]["reason"] == "budget"
    assert skipped[0]["spent_usd"] >= 10.0
    assert skipped[0]["budget_usd"] == 5.0


async def test_a_household_over_its_cap_skips_extraction(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The metered call refuses before the model; the skip says why, and nothing is set."""
    patch_extract(monkeypatch, HouseholdBudgetExhausted(1, 5.5, 5.0))
    document_id = await make_document(session_factory, "apply-household-budget")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    events = await get_events(session_factory, document_id)
    skipped = [detail for event, detail in events if event == "extraction_skipped"]
    assert skipped == [{"reason": "household_budget", "spent_usd": 5.5, "cap_usd": 5.0}]
    assert not [event for event, _ in events if event == "extraction_failed"]


async def test_labelling_refused_by_the_cap_is_recorded_and_extraction_completes(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def capped_label_and_apply(*args: Any, **kwargs: Any) -> None:
        raise HouseholdBudgetExhausted(1, 5.5, 5.0)

    monkeypatch.setattr(apply_module, "label_and_apply", capped_label_and_apply)
    patch_extract(monkeypatch, make_outcome(make_metadata()))
    document_id = await make_document(session_factory, "apply-labelling-capped")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    events = await get_events(session_factory, document_id)
    assert [detail for event, detail in events if event == "facet_labelling_skipped"] == [
        {"reason": "household_budget", "spent_usd": 5.5, "cap_usd": 5.0}
    ]
    assert [event for event, _ in events if event == "extraction_completed"]


async def test_an_escalation_refused_by_the_cap_applies_the_first_result_for_review(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The paid first result is applied, flagged for review, and the refusal recorded;
    nothing re-runs a capped extraction on its own (the budget backfill is opt-in)."""
    refused = {"reason": "household_budget", "spent_usd": 4.99, "cap_usd": 5.0}
    outcome = dataclasses.replace(
        make_outcome(make_metadata(confidence="low", title="Capped title")),
        escalation_refused=refused,
    )
    patch_extract(monkeypatch, outcome)

    async def validation_breaks(*args: Any, **kwargs: Any) -> None:
        # Validation's low-confidence rule would flag it too, but validation is
        # best-effort: the refusal flags the document on its own.
        raise RuntimeError("validation unavailable")

    monkeypatch.setattr(apply_module, "_apply_validation", validation_breaks)
    document_id = await make_document(session_factory, "apply-escalation-capped")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.title == "Capped title"
        assert document.review_status is ReviewStatus.NEEDS_REVIEW
    events = await get_events(session_factory, document_id)
    assert [detail for event, detail in events if event == "extraction_escalation_skipped"] == [
        refused
    ]
    [completed] = [detail for event, detail in events if event == "extraction_completed"]
    assert completed["escalation_refused"] == refused
    assert not [event for event, _ in events if event == "extraction_skipped"]


async def test_apply_sets_needs_review_on_flagged_extraction(
    session_factory: async_sessionmaker[AsyncSession],
    data_dir: Path,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A future document_date makes the document needs_review with a finding."""
    metadata = ExtractedMetadata(
        kind_slug="invoice",
        sender_name="Eneco",
        recipient_name="John",
        title="t",
        summary="s",
        document_date=date(2099, 1, 1),
        amount_total="10.00",
        currency="EUR",
        due_date=None,
        expiry_date=None,
        language="nld",
        tags=[],
        confidence="high",
        reasoning_note=None,
    )
    outcome = ExtractionOutcome(
        metadata=metadata,
        model="claude-haiku-4-5",
        prompt_version=PROMPT_VERSION,
        input_mode="text",
        escalated=False,
        calls=[CallUsage("claude-haiku-4-5", 10, 10, 0.0)],
    )

    async def fake_extract(
        document, ocr_text, *, client, settings, recipient_hint=None, kinds=None
    ):
        return outcome

    monkeypatch.setattr(apply_module, "extract", fake_extract)

    async with session_factory() as session:
        doc = Document(
            sha256="d" * 64,
            mime_type="text/plain",
            source=DocumentSource.UPLOAD,
            ocr_text="Factuur Eneco totaal 10,00",
            extra={},
        )
        session.add(doc)
        await session.commit()
        await apply_extraction(session, doc, settings)
        await session.refresh(doc)

    from library.models import ReviewStatus

    assert doc.review_status is ReviewStatus.NEEDS_REVIEW
    rules = {f["rule"] for f in doc.extra["validation"]["findings"]}
    assert "date_plausibility" in rules


async def test_apply_sets_unreviewed_on_clean_extraction(
    session_factory: async_sessionmaker[AsyncSession],
    data_dir: Path,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metadata = ExtractedMetadata(
        kind_slug="invoice",
        sender_name="Eneco",
        recipient_name="John",
        title="t",
        summary="s",
        document_date=date(2026, 5, 1),
        amount_total="10.00",
        currency="EUR",
        due_date=None,
        expiry_date=None,
        language="nld",
        tags=[],
        confidence="high",
        reasoning_note=None,
    )
    outcome = ExtractionOutcome(
        metadata=metadata,
        model="claude-haiku-4-5",
        prompt_version=PROMPT_VERSION,
        input_mode="text",
        escalated=False,
        calls=[CallUsage("claude-haiku-4-5", 10, 10, 0.0)],
    )

    async def fake_extract(
        document, ocr_text, *, client, settings, recipient_hint=None, kinds=None
    ):
        return outcome

    monkeypatch.setattr(apply_module, "extract", fake_extract)

    async with session_factory() as session:
        doc = Document(
            sha256="e" * 64,
            mime_type="text/plain",
            source=DocumentSource.UPLOAD,
            ocr_text="Factuur Eneco totaal 10,00 EUR",
            ocr_confidence=95.0,
            extra={},
        )
        session.add(doc)
        await session.commit()
        await apply_extraction(session, doc, settings)
        await session.refresh(doc)

    from library.models import ReviewStatus

    assert doc.review_status is ReviewStatus.UNREVIEWED
    assert doc.extra["validation"]["findings"] == []


async def test_extract_document_task_registered_and_deferrable() -> None:
    assert extract_document.name == "library.jobs.extract_document"
    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        async with job_app.open_async():
            await extract_document.defer_async(document_id=7)
        assert len(connector.jobs) == 1
        job = next(iter(connector.jobs.values()))
        assert job["task_name"] == "library.jobs.extract_document"
        assert job["args"] == {"document_id": 7}


# ----------------------------------------- dual-name recipient resolution (W13)


async def test_upsert_recipient_matches_username(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A name equal to a user's username resolves to that user's linked recipient."""
    async with session_factory() as session:
        user = User(username="alice", password_hash="x", display_name="Alice Smith")
        await _member(session, user)

        recipient = await upsert_recipient(session, "Alice")  # case-insensitive username
        await session.commit()

        assert recipient.user_id == user.id
        # Named by the display name, not the matched username.
        assert recipient.name == "Alice Smith"


async def test_upsert_recipient_matches_display_name_same_row(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Username and display name resolve to one and the same recipient row."""
    async with session_factory() as session:
        user = User(username="bob", password_hash="x", display_name="Bob Jones")
        await _member(session, user)

        by_username = await upsert_recipient(session, "bob")
        by_display = await upsert_recipient(session, "BOB JONES")
        await session.commit()

        assert by_username.id == by_display.id
        assert by_display.user_id == user.id


async def test_upsert_recipient_plain_name_unlinked(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A name matching no user upserts a plain, user-less recipient."""
    async with session_factory() as session:
        recipient = await upsert_recipient(session, "Acme Logistics BV")
        await session.commit()

        assert recipient.user_id is None
        assert recipient.name == "Acme Logistics BV"


async def test_upsert_recipient_keeps_a_new_spelling_a_person_typed(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A manual edit is exact: "Add 'J C Voorbeeld'" creates that spelling rather than
    silently picking the stored "J.C. Voorbeeld" the loose extraction match would."""
    tag = uuid.uuid4().hex[:6]
    async with session_factory() as session:
        session.add(Recipient(name=f"J.C. Voorbeeld {tag}"))
        await session.commit()

    async with session_factory() as session:
        recipient = await upsert_recipient(session, f"J C Voorbeeld {tag}")
        await session.commit()

        assert recipient.name == f"J C Voorbeeld {tag}"


# -------------------------------- match_existing_recipient (inference: never invents)


async def test_match_existing_recipient_matches_user_by_name(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A name equal to a user's username/display name resolves to their recipient."""
    async with session_factory() as session:
        user = User(username=f"mer-{uuid.uuid4().hex[:8]}", password_hash="x", display_name="Carol")
        await _member(session, user)

        matched = await match_existing_recipient(session, "carol")  # case-insensitive
        await session.commit()

        assert matched is not None
        assert matched.user_id == user.id
        assert matched.name == "Carol"


async def test_match_existing_recipient_matches_plain_recipient_case_insensitively(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A name matching an existing plain (user-less) recipient resolves to it."""
    name = f"Existing Recipient {uuid.uuid4().hex[:6]}"
    async with session_factory() as session:
        session.add(Recipient(name=name))
        await session.commit()

    async with session_factory() as session:
        matched = await match_existing_recipient(session, name.upper())
        assert matched is not None
        assert matched.name == name
        assert matched.user_id is None


async def test_match_existing_recipient_ignores_punctuation_and_spacing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The model drops a final period ("B.V" for "B.V."): still the same recipient."""
    tag = uuid.uuid4().hex[:6]
    async with session_factory() as session:
        session.add(Recipient(name=f"Voorbeeld Holding B.V. {tag}"))
        await session.commit()

    async with session_factory() as session:
        before = (await session.execute(select(func.count()).select_from(Recipient))).scalar_one()
        matched = await match_existing_recipient(session, f"VOORBEELD HOLDING B.V {tag}")
        await session.commit()
        after = (await session.execute(select(func.count()).select_from(Recipient))).scalar_one()

    assert matched is not None
    assert matched.name == f"Voorbeeld Holding B.V. {tag}"
    assert after == before


async def test_match_existing_recipient_prefers_exact_then_oldest_loose_match(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Exact (case-insensitive) beats a loose match; among loose matches the oldest wins."""
    tag = uuid.uuid4().hex[:6]
    async with session_factory() as session:
        oldest = Recipient(name=f"J.C. Voorbeeld {tag}")
        session.add(oldest)
        await session.flush()
        newer = Recipient(name=f"JC Voorbeeld {tag}")
        session.add(newer)
        await session.commit()
        oldest_id, newer_id = oldest.id, newer.id

    async with session_factory() as session:
        exact = await match_existing_recipient(session, f"jc voorbeeld {tag}")
        loose = await match_existing_recipient(session, f"J C Voorbeeld {tag}")

    assert exact is not None and exact.id == newer_id
    assert loose is not None and loose.id == oldest_id


async def test_match_existing_recipient_unknown_returns_none_and_creates_nothing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """An unknown name returns None and never inserts a new recipient row."""
    unknown = f"Nobody {uuid.uuid4().hex[:8]}"
    async with session_factory() as session:
        before = (await session.execute(select(func.count()).select_from(Recipient))).scalar_one()
        matched = await match_existing_recipient(session, unknown)
        await session.commit()
        after = (await session.execute(select(func.count()).select_from(Recipient))).scalar_one()

    assert matched is None
    assert after == before


# --------------------------------- email To: → recipient fallback (only-fill-when-empty)


async def _make_user_with_forward(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    username: str,
    display_name: str,
    forward_addresses: list[str],
) -> int:
    async with session_factory() as session:
        user = User(
            username=username,
            password_hash="x",
            display_name=display_name,
            preferences={"notifications": {"email_forward_addresses": forward_addresses}},
        )
        await _member(session, user)
        await session.commit()
        return user.id


async def test_match_user_by_email_is_case_insensitive(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    address = f"box-{uuid.uuid4().hex[:8]}@example.com"
    user_id = await _make_user_with_forward(
        session_factory,
        username=f"mbe-{uuid.uuid4().hex[:8]}",
        display_name="Match By Email",
        forward_addresses=[address],
    )
    async with session_factory() as session:
        assert await match_user_by_email(session, f"  {address.upper()} ") == user_id
        assert await match_user_by_email(session, f"nobody-{uuid.uuid4().hex}@example.com") is None
        assert await match_user_by_email(session, "") is None


async def test_resolve_recipient_from_email_returns_user_recipient(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    address = f"rr-{uuid.uuid4().hex[:8]}@example.com"
    display_name = f"Recipient User {uuid.uuid4().hex[:6]}"
    user_id = await _make_user_with_forward(
        session_factory,
        username=f"rru-{uuid.uuid4().hex[:8]}",
        display_name=display_name,
        forward_addresses=[address],
    )
    async with session_factory() as session:
        # First matching address wins; unknown ones are skipped.
        recipient_id = await resolve_recipient_from_email(
            session, [f"unknown-{uuid.uuid4().hex}@x.test", address.upper()]
        )
        await session.commit()
        assert recipient_id is not None
        recipient = await session.get(Recipient, recipient_id)
        assert recipient is not None
        assert recipient.user_id == user_id
        assert recipient.name == display_name


async def test_resolve_recipient_from_email_unknown_returns_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        assert await resolve_recipient_from_email(session, []) is None
        assert (
            await resolve_recipient_from_email(session, [f"nobody-{uuid.uuid4().hex}@x.test"])
            is None
        )


async def test_apply_fills_recipient_from_email_to_when_llm_empty(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LLM leaves recipient null → fallback fills it from the email To: user."""
    address = f"fill-{uuid.uuid4().hex[:8]}@example.com"
    display_name = f"Fallback User {uuid.uuid4().hex[:6]}"
    user_id = await _make_user_with_forward(
        session_factory,
        username=f"fbu-{uuid.uuid4().hex[:8]}",
        display_name=display_name,
        forward_addresses=[address],
    )
    patch_extract(monkeypatch, make_outcome(make_metadata(recipient_name=None)))
    document_id = await make_document(
        session_factory, f"apply-to-fallback-{uuid.uuid4().hex[:8]}", extra={"email_to": [address]}
    )

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient is not None
        assert document.recipient.user_id == user_id
        assert document.recipient.name == display_name
        assert "recipient_id" in document.extra["extraction"]["fields_set"]


async def test_apply_llm_recipient_wins_over_email_to(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the LLM names an *existing* recipient, the To:-derived user is NOT used."""
    address = f"lose-{uuid.uuid4().hex[:8]}@example.com"
    llm_recipient = f"Acme Corp {uuid.uuid4().hex[:6]}"
    await _make_user_with_forward(
        session_factory,
        username=f"lwu-{uuid.uuid4().hex[:8]}",
        display_name=f"Should Not Win {uuid.uuid4().hex[:6]}",
        forward_addresses=[address],
    )
    async with session_factory() as session:
        # The LLM name only wins over the To: fallback when it already exists;
        # inference never creates a recipient from an unmatched extracted name.
        session.add(Recipient(name=llm_recipient))
        await session.commit()
    patch_extract(monkeypatch, make_outcome(make_metadata(recipient_name=llm_recipient)))
    document_id = await make_document(
        session_factory, f"apply-llm-wins-{uuid.uuid4().hex[:8]}", extra={"email_to": [address]}
    )

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient is not None
        assert document.recipient.name == llm_recipient
        assert document.recipient.user_id is None  # the plain LLM name, not the To: user


async def test_apply_email_to_matching_nobody_leaves_recipient_none(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A To: address matching no user leaves recipient null when the LLM is empty.

    With no ``uploader_id`` on the document, the owner fallback cannot fire
    either, so recipient stays unset.
    """
    patch_extract(monkeypatch, make_outcome(make_metadata(recipient_name=None)))
    document_id = await make_document(
        session_factory,
        f"apply-to-nobody-{uuid.uuid4().hex[:8]}",
        extra={"email_to": [f"nobody-{uuid.uuid4().hex}@example.com"]},
    )

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient_id is None
        assert "recipient_id" not in document.extra["extraction"]["fields_set"]


# ------------------------------ owner (uploader) → recipient fallback (final tier)


async def test_apply_falls_back_to_uploader_when_nothing_else_resolves(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A forwarded doc that names no recipient is attributed to its owner.

    The document states no recipient (and there is no matching To: address), but
    it has an ``uploader_id`` (resolved from the forwarder at ingest). The rung-3
    fallback attributes the document to that owner's recipient.
    """
    async with session_factory() as session:
        owner = User(username=f"owner-{uuid.uuid4().hex[:8]}", password_hash="x", display_name="")
        await _member(session, owner)
        await session.commit()
        owner_id = owner.id
        owner_username = owner.username

    # The document names no recipient → rungs 1 and 2 produce nothing.
    patch_extract(monkeypatch, make_outcome(make_metadata(recipient_name=None)))
    document_id = await make_document(
        session_factory,
        f"apply-owner-fallback-{uuid.uuid4().hex[:8]}",
        uploader_id=owner_id,
    )

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient is not None
        assert document.recipient.user_id == owner_id
        # Recipient is named after the owner (display_name empty → username).
        assert document.recipient.name == owner_username
        assert "recipient_id" in document.extra["extraction"]["fields_set"]


async def test_apply_email_to_wins_over_uploader_fallback(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The To:-identified user takes precedence over the owner fallback."""
    address = f"to-wins-{uuid.uuid4().hex[:8]}@example.com"
    to_user_id = await _make_user_with_forward(
        session_factory,
        username=f"tou-{uuid.uuid4().hex[:8]}",
        display_name=f"To User {uuid.uuid4().hex[:6]}",
        forward_addresses=[address],
    )
    async with session_factory() as session:
        owner = User(username=f"owner-{uuid.uuid4().hex[:8]}", password_hash="x", display_name="")
        await _member(session, owner)
        await session.commit()
        owner_id = owner.id

    patch_extract(monkeypatch, make_outcome(make_metadata(recipient_name=None)))
    document_id = await make_document(
        session_factory,
        f"apply-to-over-owner-{uuid.uuid4().hex[:8]}",
        uploader_id=owner_id,
        extra={"email_to": [address]},
    )

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient is not None
        assert document.recipient.user_id == to_user_id  # To: user, not the owner
        assert document.recipient.user_id != owner_id


# ------------------------- inference must not invent recipients (extract-only path)


async def test_apply_llm_recipient_matching_existing_is_assigned(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An extracted name that matches an existing recipient is assigned to it."""
    name = f"Known Recipient {uuid.uuid4().hex[:6]}"
    async with session_factory() as session:
        session.add(Recipient(name=name))
        await session.commit()

    patch_extract(monkeypatch, make_outcome(make_metadata(recipient_name=name.lower())))
    document_id = await make_document(session_factory, f"apply-known-{uuid.uuid4().hex[:8]}")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        count = (
            await session.execute(
                select(func.count()).select_from(Recipient).where(Recipient.name == name)
            )
        ).scalar_one()
        assert count == 1  # matched the existing row, no duplicate created
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient is not None and document.recipient.name == name
        assert "recipient_id" in document.extra["extraction"]["fields_set"]


async def test_apply_high_confidence_unmatched_recipient_is_created_and_assigned(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hybrid rung 1: a confident document-stated name that matches nothing is
    created as a new recipient and assigned (the user's requested behaviour)."""
    stated = f"Mr de Vries {uuid.uuid4().hex[:8]}"
    patch_extract(
        monkeypatch, make_outcome(make_metadata(recipient_name=stated, confidence="high"))
    )
    document_id = await make_document(session_factory, f"apply-stated-{uuid.uuid4().hex[:8]}")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        count = (
            await session.execute(
                select(func.count())
                .select_from(Recipient)
                .where(func.lower(Recipient.name) == stated.lower())
            )
        ).scalar_one()
        assert count == 1  # created exactly one plain recipient row
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient is not None and document.recipient.name == stated
        assert document.recipient.user_id is None  # a plain recipient, not a user
        assert "recipient_id" in document.extra["extraction"]["fields_set"]


async def test_apply_addressee_raw_alone_does_not_create_recipient(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """addressee_raw is provenance/validation only — it never creates a recipient.

    The model leaves recipient_name null for a generic greeting ("Beste klant")
    while addressee_raw still holds the verbatim text; honouring that null is what
    stops a junk recipient row (no uploader/To: here, so it stays unset)."""
    raw = f"klant {uuid.uuid4().hex[:8]}"
    patch_extract(
        monkeypatch,
        make_outcome(make_metadata(recipient_name=None, addressee_raw=raw, confidence="high")),
    )
    document_id = await make_document(session_factory, f"apply-raw-{uuid.uuid4().hex[:8]}")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        count = (
            await session.execute(
                select(func.count())
                .select_from(Recipient)
                .where(func.lower(Recipient.name) == raw.lower())
            )
        ).scalar_one()
        assert count == 0  # addressee_raw never seeds a recipient row
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient_id is None


async def test_apply_low_confidence_unmatched_recipient_creates_nothing(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A LOW-confidence unmatched name is not created (no uploader/To: to catch it)."""
    invented = f"Mathews {uuid.uuid4().hex[:8]}"
    patch_extract(
        monkeypatch, make_outcome(make_metadata(recipient_name=invented, confidence="low"))
    )
    document_id = await make_document(session_factory, f"apply-lowconf-{uuid.uuid4().hex[:8]}")

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        count = (
            await session.execute(
                select(func.count())
                .select_from(Recipient)
                .where(func.lower(Recipient.name) == invented.lower())
            )
        ).scalar_one()
        assert count == 0  # low confidence: no junk recipient row created
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient_id is None
        assert "recipient_id" not in document.extra["extraction"]["fields_set"]


async def test_apply_high_confidence_stated_recipient_wins_over_email_to(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rung 1 beats rung 2: a confident document-stated name wins over the To: user."""
    address = f"env-{uuid.uuid4().hex[:8]}@example.com"
    await _make_user_with_forward(
        session_factory,
        username=f"env-{uuid.uuid4().hex[:8]}",
        display_name=f"Envelope User {uuid.uuid4().hex[:6]}",
        forward_addresses=[address],
    )
    stated = f"Mr de Vries {uuid.uuid4().hex[:8]}"
    patch_extract(
        monkeypatch, make_outcome(make_metadata(recipient_name=stated, confidence="high"))
    )
    document_id = await make_document(
        session_factory, f"apply-stated-wins-{uuid.uuid4().hex[:8]}", extra={"email_to": [address]}
    )

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient is not None and document.recipient.name == stated


async def test_apply_low_confidence_unmatched_recipient_falls_back_to_email_to_user(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rung 2: a low-confidence unmatched name is dropped; the To: fallback fills the user."""
    address = f"fb-{uuid.uuid4().hex[:8]}@example.com"
    display_name = f"Fallback Wins {uuid.uuid4().hex[:6]}"
    user_id = await _make_user_with_forward(
        session_factory,
        username=f"fbw-{uuid.uuid4().hex[:8]}",
        display_name=display_name,
        forward_addresses=[address],
    )
    invented = f"Mathews {uuid.uuid4().hex[:8]}"
    patch_extract(
        monkeypatch, make_outcome(make_metadata(recipient_name=invented, confidence="low"))
    )
    document_id = await make_document(
        session_factory, f"apply-invented-fb-{uuid.uuid4().hex[:8]}", extra={"email_to": [address]}
    )

    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)

    async with session_factory() as session:
        # The low-confidence invented name created no recipient row.
        count = (
            await session.execute(
                select(func.count())
                .select_from(Recipient)
                .where(func.lower(Recipient.name) == invented.lower())
            )
        ).scalar_one()
        assert count == 0
        document = await session.get(Document, document_id)
        assert document is not None
        assert document.recipient is not None
        assert document.recipient.user_id == user_id
        assert document.recipient.name == display_name
        assert "recipient_id" in document.extra["extraction"]["fields_set"]


# --- who a background call is for ----------------------------------------------
#
# A document's background stages are sent to the LLM gateway as its uploader's
# opaque id (docs/llm-backends.md §9.7); a document nobody uploaded (mail-in)
# sends no id. The ledger's own user_id stays empty: nobody asked.


def _capture_client(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    clients: list[Any] = []

    async def fake_extract(document: Document, ocr_text: str, **kwargs: Any) -> ExtractionOutcome:
        clients.append(kwargs["client"])
        return make_outcome(make_metadata())

    monkeypatch.setattr(apply_module, "extract", fake_extract)
    return clients


async def test_extraction_is_sent_as_the_documents_uploader(
    session_factory: async_sessionmaker[AsyncSession],
    data_dir: Path,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clients = _capture_client(monkeypatch)
    async with session_factory() as session:
        uploader = User(username=f"up-{uuid.uuid4().hex[:8]}", password_hash="x")
        await _member(session, uploader)
        await session.commit()
        uploader_id = uploader.id
    document_id = await make_document(session_factory, "uploaded", uploader_id=uploader_id)

    async with session_factory() as session:
        document = await session.get_one(Document, document_id)
        await apply_extraction(session, document, settings)

    [client] = clients
    assert client.meter.llm_user == str(uploader_id)
    assert client.meter.user_id is None


async def test_extraction_of_a_document_nobody_uploaded_sends_no_id(
    session_factory: async_sessionmaker[AsyncSession],
    data_dir: Path,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clients = _capture_client(monkeypatch)
    document_id = await make_document(session_factory, "mailed-in")

    async with session_factory() as session:
        document = await session.get_one(Document, document_id)
        await apply_extraction(session, document, settings)

    [client] = clients
    assert client.meter.llm_user is None
