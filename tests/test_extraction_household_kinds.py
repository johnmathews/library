"""A household's own kinds reach extraction, end to end against the database.

The model call is faked at the client: ``messages.parse`` validates the fake
model's answer with the ``output_format`` it was handed, as the SDK does. So a
kind the output schema does not offer fails here the way it fails for real.
"""

import hashlib
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from library.config import Settings
from library.extraction import apply as apply_module
from library.extraction import kinds as kinds_module
from library.extraction.apply import apply_extraction
from library.extraction.extractor import SYSTEM_PROMPT, system_prompt_for
from library.extraction.kinds import load_offered_kinds, metadata_model_for
from library.extraction.schema import KIND_SLUGS, ExtractedMetadata
from library.households.seed import seed_household
from library.models import Document, DocumentSource, Household, IngestionEvent, Kind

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
def settings() -> Settings:
    return Settings(anthropic_api_key="test-key", extraction_daily_budget_usd=1_000.0)


def _answer(kind_slug: str | None) -> dict[str, Any]:
    return {
        "kind_slug": kind_slug,
        "sender_name": None,
        "recipient_name": None,
        "title": "Salary statement for March",
        "summary": "A monthly salary statement.",
        "document_date": "2031-03-25",
        "amount_total": None,
        "currency": None,
        "due_date": None,
        "expiry_date": None,
        "language": "eng",
        "tags": [],
        "confidence": "high",
        "reasoning_note": None,
    }


class FakeModel:
    """Stands in for the metered Anthropic client. Records each call and
    answers with ``kind_slug``, validated by the schema the call offered."""

    def __init__(self, kind_slug: str | None) -> None:
        self.kind_slug = kind_slug
        self.calls: list[dict[str, Any]] = []
        self.messages = SimpleNamespace(parse=self._parse)

    async def _parse(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        parsed = kwargs["output_format"].model_validate(_answer(self.kind_slug))
        return SimpleNamespace(
            parsed_output=parsed, usage=SimpleNamespace(input_tokens=900, output_tokens=120)
        )


def _use(monkeypatch: pytest.MonkeyPatch, model: FakeModel) -> None:
    @asynccontextmanager
    async def fake_metered_client(*args: Any, **kwargs: Any) -> AsyncIterator[FakeModel]:
        yield model

    monkeypatch.setattr(apply_module, "metered_client", fake_metered_client)


async def _document(session_factory: async_sessionmaker[AsyncSession], marker: str) -> int:
    async with session_factory() as session:
        document = Document(
            sha256=hashlib.sha256(marker.encode()).hexdigest(),
            mime_type="application/pdf",
            source=DocumentSource.UPLOAD,
            original_filename=f"{marker}.pdf",
            ocr_text="Salary statement March. Gross pay, deductions, net pay.",
        )
        session.add(document)
        await session.commit()
        return document.id


async def _extract(
    session_factory: async_sessionmaker[AsyncSession], settings: Settings, document_id: int
) -> Document:
    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        await apply_extraction(session, document, settings)
    async with session_factory() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        return document


async def _events(session_factory: async_sessionmaker[AsyncSession], document_id: int) -> list[str]:
    async with session_factory() as session:
        rows = await session.execute(
            select(IngestionEvent.event).where(IngestionEvent.document_id == document_id)
        )
        return list(rows.scalars())


async def test_a_household_kind_is_offered_to_the_model_and_assigned(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Issue #307: a kind the household added is offered by name with its hint,
    the schema accepts it, and the document ends up with it."""
    slug = f"payslip-{uuid.uuid4().hex[:8]}"
    async with session_factory() as session:
        kind = Kind(
            household_id=1,
            slug=slug,
            name="Payslip",
            hint="Monthly salary statements from an employer.",
        )
        session.add(kind)
        await session.commit()
        kind_id = kind.id
    try:
        model = FakeModel(slug)
        _use(monkeypatch, model)
        document_id = await _document(session_factory, f"household-kind-{slug}")

        document = await _extract(session_factory, settings, document_id)

        assert "extraction_completed" in await _events(session_factory, document_id)
        assert document.kind_id == kind_id
        [call] = model.calls
        assert f"{slug} (Payslip): Monthly salary statements from an employer." in call["system"]
        enum = call["output_format"].model_json_schema()["properties"]["kind_slug"]["enum"]
        # The suite's household may hold other tests' kinds too.
        assert enum[: len(KIND_SLUGS)] == list(KIND_SLUGS)
        assert slug in enum
        assert slug in document.extra["extraction"]["household_kinds"]
    finally:
        async with session_factory() as session:
            await session.execute(delete(Kind).where(Kind.id == kind_id))
            await session.commit()


async def test_a_newly_seeded_household_gets_the_plain_prompt_and_model(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Pin: a household with the seeded kinds and no hints is offered what
    every household was offered before, byte for byte."""
    async with session_factory() as session:
        household = Household(name=f"Seeded {uuid.uuid4().hex[:8]}")
        session.add(household)
        await session.flush()
        await seed_household(session, household.id)
        kinds = await load_offered_kinds(session, household.id)
        await session.rollback()

    assert [kind.slug for kind in kinds] == list(KIND_SLUGS)
    assert system_prompt_for(kinds) == SYSTEM_PROMPT
    assert metadata_model_for(kinds) is ExtractedMetadata


async def test_kinds_are_loaded_for_one_household_only(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Another household's kind is never offered, and a household that lacks a
    built-in kind is not offered it (a household can delete any kind)."""
    marker = uuid.uuid4().hex[:8]
    async with session_factory() as session:
        other = Household(name=f"Kinds {marker}")
        session.add(other)
        await session.flush()
        session.add_all(
            [
                Kind(household_id=other.id, slug="invoice", name="Invoice"),
                Kind(household_id=other.id, slug=f"deed-{marker}", name="Deed", hint="  "),
            ]
        )
        await session.commit()
        other_id = other.id
    try:
        async with session_factory() as session:
            theirs = await load_offered_kinds(session, other_id)
            ours = await load_offered_kinds(session, 1)
        assert [kind.slug for kind in theirs] == ["invoice", f"deed-{marker}"]
        assert f"deed-{marker}" not in {kind.slug for kind in ours}
        assert {kind.slug for kind in ours} >= set(KIND_SLUGS)
    finally:
        async with session_factory() as session:
            await session.execute(delete(Kind).where(Kind.household_id == other_id))
            await session.execute(delete(Household).where(Household.id == other_id))
            await session.commit()


async def test_only_the_first_own_kinds_are_offered_past_the_cap(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A household can add any number of kinds, and each one adds a line to
    every extraction prompt. Past the cap the oldest own kinds are offered, the
    built-in ones always are, and the log says how many were left out."""
    monkeypatch.setattr(kinds_module, "MAX_OWN_KINDS", 2)
    marker = uuid.uuid4().hex[:8]
    async with session_factory() as session:
        household = Household(name=f"Many kinds {marker}")
        session.add(household)
        await session.flush()
        # Added newest-name-first, so the order by slug differs from the order
        # of creation: the cap keeps the first two made, not the first two by name.
        for name in ("zebra", "yak", "invoice", "ant"):
            session.add(Kind(household_id=household.id, slug=name, name=name.title()))
            await session.flush()
        with caplog.at_level("WARNING", logger=kinds_module.__name__):
            offered = await load_offered_kinds(session, household.id)
        await session.rollback()

    assert [kind.slug for kind in offered] == ["invoice", "yak", "zebra"]
    assert "1 of its own kinds" in caplog.text
