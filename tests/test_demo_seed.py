"""The public demo's archive (``library.demo.content``) and its seeder (``library.demo.seed``).

Two halves. The content tests are pure: the data is fictional by
construction (no IBAN but the marked demo one, no address but
``@example.com``), every kind is a starter kind, every string renders in a
PDF core font, and the amounts give Spending a series to chart. The seeder
tests run against the shared test database on the **app role**, so row-level
security holds as it does in production, in a second household seeded as a
new household is. Every seed there runs with the model clients booby-trapped:
constructing one, or reserving AI spend, raises.
"""

import re
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pytest
from procrastinate.testing import InMemoryConnector
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from library.config import get_settings
from library.demo import content
from library.demo.seed import (
    DemoSeedRefusedError,
    SeedReport,
    months_to_shift,
    render_pdf,
    seed_demo_documents,
    shift_date,
)
from library.facets.seed import SEED_VOCABULARY
from library.households.seed import DEFAULT_KINDS
from library.jobs import run_generate_thumbnail
from library.models import (
    SUMMABLE_AMOUNT_KINDS,
    Chart,
    Document,
    DocumentLanguage,
    DocumentSource,
    DocumentStatus,
    HouseholdRole,
    LlmSpend,
    ReviewStatus,
)
from library.ocr.analysis import analyze_pdf
from library.search import DocumentFilters, build_document_query, full_text_refusals
from library.storage import derived_dir, path_for
from library.tenancy import household_context
from tests.conftest import create_user

#: A fixed seeding day, so the shifted dates are known.
TODAY: date = date(2027, 3, 15)

KIND_SLUGS: frozenset[str] = frozenset(slug for slug, _ in DEFAULT_KINDS)

#: An IBAN-shaped string: country, check digits, then groups of four.
IBAN_PATTERN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _strings() -> Iterator[tuple[str, str]]:
    """Every human-readable string of the content, with where it came from."""
    for document in content.DOCUMENTS:
        for name in ("key", "title", "sender", "summary", "body", "recipient", "reference"):
            value = getattr(document, name)
            if value is not None:
                yield f"{document.key}.{name}", value
        for tag in document.tags:
            yield f"{document.key}.tags", tag
    for note in content.NOTES:
        for name in ("key", "title", "summary", "body"):
            yield f"{note.key}.{name}", getattr(note, name)
        for tag in note.tags:
            yield f"{note.key}.tags", tag
    for chart in content.CHARTS:
        yield f"chart {chart.name}", chart.name
        yield f"chart {chart.name}", chart.question_text


# ------------------------------------------------------------------ content


def test_content_has_about_two_dozen_entries_with_unique_keys() -> None:
    keys = [document.key for document in content.DOCUMENTS] + [note.key for note in content.NOTES]
    assert 22 <= len(keys) <= 28
    assert len(content.NOTES) == 2
    assert len(keys) == len(set(keys))


def test_every_kind_is_a_starter_kind() -> None:
    kinds = {document.kind for document in content.DOCUMENTS}
    assert kinds <= KIND_SLUGS
    # The mix the demo shows off.
    assert {"invoice", "receipt", "utility-bill", "contract", "letter", "warranty"} <= kinds
    assert "manual" in kinds


def test_every_category_is_in_the_shipped_vocabulary() -> None:
    category = next(facet for facet in SEED_VOCABULARY if facet.key == "category")
    values = {value.key for value in category.values}
    for document in content.DOCUMENTS:
        assert document.category is None or document.category in values, document.key


def test_half_dutch_half_english() -> None:
    languages = Counter(document.language for document in content.DOCUMENTS)
    languages.update(note.language for note in content.NOTES)
    assert set(languages) == {DocumentLanguage.NLD, DocumentLanguage.ENG}
    assert abs(languages[DocumentLanguage.NLD] - languages[DocumentLanguage.ENG]) <= 2


def test_no_iban_but_the_marked_demo_one() -> None:
    for where, value in _strings():
        for found in IBAN_PATTERN.findall(value):
            assert found == content.DEMO_IBAN, f"{where}: {found!r}"
    assert "DEMO" in content.DEMO_IBAN


def test_every_email_address_is_at_example_com() -> None:
    seen = 0
    for where, value in _strings():
        for found in EMAIL_PATTERN.findall(value):
            seen += 1
            assert found.endswith("@example.com"), f"{where}: {found!r}"
    assert seen > 0


def test_every_string_renders_in_a_pdf_core_font() -> None:
    """Helvetica in fpdf2 takes Latin-1 only: no euro sign, no curly quotes."""
    for where, value in _strings():
        try:
            value.encode("latin-1")
        except UnicodeEncodeError as error:
            raise AssertionError(f"{where}: {error}") from None


def test_dates_lie_in_the_eighteen_months_up_to_the_anchor() -> None:
    dates = [document.document_date for document in content.DOCUMENTS]
    dates += [note.document_date for note in content.NOTES]
    assert max(dates) == content.ANCHOR_DATE
    assert min(dates) >= content.ANCHOR_DATE - timedelta(days=548)


def test_amounts_are_whole_and_consistent() -> None:
    for document in content.DOCUMENTS:
        if document.amount is None:
            continue
        assert document.amount.value > 0, document.key
        assert document.amount.value == document.amount.value.quantize(content.CENT)
        assert document.amount.currency == "EUR"


def test_the_amount_is_written_in_the_body() -> None:
    for document in content.DOCUMENTS:
        if document.amount is not None:
            written = content.format_money(document.amount.value, document.language)
            assert written in document.body, document.key


def test_spending_has_a_monthly_series_and_a_refund() -> None:
    """One sender billed in at least six separate months, and something netted."""
    months_by_sender: dict[str, set[tuple[int, int]]] = {}
    for document in content.DOCUMENTS:
        if document.amount is not None and document.amount.kind in SUMMABLE_AMOUNT_KINDS:
            months_by_sender.setdefault(document.sender, set()).add(
                (document.document_date.year, document.document_date.month)
            )
    assert max(len(months) for months in months_by_sender.values()) >= 6
    assert len(months_by_sender) >= 6
    assert any(
        document.amount is not None and document.amount.kind.value == "refund"
        for document in content.DOCUMENTS
    )


def test_charts_name_only_shipped_facets() -> None:
    assert len(content.CHARTS) == 2
    facets = {facet.key: {value.key for value in facet.values} for facet in SEED_VOCABULARY}
    for chart in content.CHARTS:
        assert chart.default_split in (None, "sender", *facets)
        for clause in chart.rule["all"]:
            assert set(clause["values"]) <= facets[clause["facet"]]


def test_dates_move_by_whole_months_to_end_a_week_or_more_before_today() -> None:
    """Whole months, so a monthly bill stays on its day and in its own month."""
    assert months_to_shift(content.ANCHOR_DATE + timedelta(days=7)) == 0
    assert months_to_shift(content.ANCHOR_DATE + timedelta(days=6)) == -1
    for today in (TODAY, date(2027, 1, 4), date(2028, 2, 29), date(2026, 12, 31)):
        newest = shift_date(content.ANCHOR_DATE, months_to_shift(today))
        assert today - timedelta(days=38) < newest <= today - timedelta(days=7), today
    # Clamped to the end of a shorter month.
    assert shift_date(date(2026, 1, 31), 1) == date(2026, 2, 28)
    monthly = [d.document_date for d in content.DOCUMENTS if d.sender == "Example Energy"]
    for months in range(-3, 30):
        moved = {(shift_date(day, months).year, shift_date(day, months).month) for day in monthly}
        assert len(moved) == len(monthly)


def test_body_dates_follow_the_shifted_date() -> None:
    """A date written in a body moves with the document's date, in its language."""
    assert content.expand("[[date]]", date(2026, 3, 5), DocumentLanguage.NLD) == "5 maart 2026"
    assert content.expand("[[date]]", date(2026, 3, 5), DocumentLanguage.ENG) == "5 March 2026"
    assert content.expand("[[date+30]]", date(2026, 3, 5), DocumentLanguage.ENG) == "4 April 2026"
    assert content.expand("[[month-1]]", date(2026, 1, 20), DocumentLanguage.NLD) == "december 2025"
    assert content.expand("[[year+1]]", date(2026, 1, 20), DocumentLanguage.ENG) == "2027"
    with pytest.raises(ValueError, match="unknown"):
        content.expand("[[when]]", date(2026, 1, 20), DocumentLanguage.ENG)


def test_every_document_renders_a_born_digital_pdf(tmp_path: Path) -> None:
    """Each page carries enough text that the OCR router would trust its text layer."""
    threshold = get_settings().text_layer_min_chars_per_page
    for document in content.DOCUMENTS:
        rendered = render_pdf(document, document.document_date)
        path = tmp_path / f"{document.key}.pdf"
        path.write_bytes(rendered.content)
        analysis = analyze_pdf(path)
        assert analysis.pages == rendered.pages >= 1, document.key
        assert min(analysis.page_chars) >= threshold, document.key
        assert not analysis.scan_like, document.key
        assert "[[" not in rendered.text, document.key


def test_dutch_accents_survive_into_the_text_layer(tmp_path: Path) -> None:
    accented = [document for document in content.DOCUMENTS if "é" in document.body]
    assert accented, "the content should exercise an accented letter"
    rendered = render_pdf(accented[0], accented[0].document_date)
    pdf = pdfium.PdfDocument(rendered.content)
    try:
        layer = "".join(pdf[i].get_textpage().get_text_bounded() for i in range(len(pdf)))
    finally:
        pdf.close()
    assert "é" in layer


# ------------------------------------------------------------------- seeder


class ModelCallError(AssertionError):
    """A model client was built, or AI spend reserved, during a demo seed."""


def _refuse(*_: object, **__: object) -> Any:
    raise ModelCallError("the demo seed must not reach a model")


@pytest.fixture
def no_model_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Building any Anthropic client, or reserving spend for any call, raises."""
    import anthropic

    from library.llm import metering

    monkeypatch.setattr(anthropic.AsyncAnthropic, "__init__", _refuse)
    monkeypatch.setattr(anthropic.Anthropic, "__init__", _refuse)
    monkeypatch.setattr(metering.MeteredClient, "__init__", _refuse)
    for name in ("new_anthropic_client", "metered_client", "agent_run", "reserve", "reserve_in"):
        monkeypatch.setattr(metering, name, _refuse)


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    target = tmp_path / "data"
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(target))
    get_settings.cache_clear()
    yield target
    get_settings.cache_clear()


@pytest.fixture
def demo_owner(api_database_url: str, second_household: int) -> int:
    """The household's non-login owner, as ``library demo setup`` makes one."""
    return create_user(
        api_database_url,
        is_active=False,
        household_id=second_household,
        role=HouseholdRole.OWNER,
    ).id


@pytest.fixture
async def app_sessions(app_database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions on the app role, which row-level security binds."""
    engine = create_async_engine(app_database_url, poolclass=NullPool)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@dataclass(frozen=True)
class Seeded:
    household_id: int
    owner_id: int
    report: SeedReport
    sessions: async_sessionmaker[AsyncSession]
    connector: InMemoryConnector


@pytest.fixture
async def seeded(
    no_model_calls: None,
    data_dir: Path,
    job_connector: InMemoryConnector,
    second_household: int,
    demo_owner: int,
    app_sessions: async_sessionmaker[AsyncSession],
) -> AsyncIterator[Seeded]:
    with household_context(second_household):
        async with app_sessions(info={"household_id": second_household}) as session:
            report = await seed_demo_documents(session, second_household, today=TODAY)
        yield Seeded(second_household, demo_owner, report, app_sessions, job_connector)


async def _documents(seeded: Seeded) -> list[Document]:
    with household_context(seeded.household_id):
        async with seeded.sessions(info={"household_id": seeded.household_id}) as session:
            rows = await session.execute(
                select(Document)
                .where(Document.household_id == seeded.household_id)
                .order_by(Document.id)
            )
            return list(rows.scalars().all())


@pytest.mark.integration
async def test_seed_files_every_document_and_note(seeded: Seeded) -> None:
    documents = await _documents(seeded)
    assert seeded.report.documents == len(content.DOCUMENTS)
    assert seeded.report.notes == len(content.NOTES)
    assert seeded.report.charts == len(content.CHARTS)
    assert len(documents) == len(content.DOCUMENTS) + len(content.NOTES)
    assert sorted(seeded.report.document_ids) == [document.id for document in documents]

    by_key = {document.extra["demo"]["key"]: document for document in documents}
    assert set(by_key) == {d.key for d in content.DOCUMENTS} | {n.key for n in content.NOTES}
    months = months_to_shift(TODAY)
    for document in documents:
        assert document.status is DocumentStatus.INDEXED
        assert document.review_status is ReviewStatus.VERIFIED
        assert document.uploader_id == seeded.owner_id
        assert document.ocr_text and len(document.ocr_text) > 200
        assert document.kind is not None
        assert document.summary
        assert "title" in document.extra["user_edited_fields"]
    for spec in content.DOCUMENTS:
        stored = by_key[spec.key]
        assert stored.source is DocumentSource.IMPORT
        assert stored.mime_type == "application/pdf"
        assert stored.document_date == shift_date(spec.document_date, months)
        assert stored.language is spec.language
        assert stored.kind is not None and stored.kind.slug == spec.kind
        assert stored.sender is not None and stored.sender.name == spec.sender
        assert {tag.slug for tag in stored.tags} == set(spec.tags)
        if spec.amount is None:
            assert stored.amount_total is None and stored.amount_kind is None
        else:
            assert stored.amount_total == spec.amount.value
            assert stored.amount_kind is spec.amount.kind
            assert stored.currency == spec.amount.currency
    for note in content.NOTES:
        stored = by_key[note.key]
        assert stored.source is DocumentSource.NOTE
        assert stored.mime_type == "text/markdown"
        assert stored.pages_markdown
    newest = max(d.document_date for d in documents if d.document_date is not None)
    assert newest == shift_date(content.ANCHOR_DATE, months)
    assert TODAY - timedelta(days=38) < newest <= TODAY - timedelta(days=7)


@pytest.mark.integration
async def test_every_stored_pdf_opens_with_a_text_layer(seeded: Seeded) -> None:
    threshold = get_settings().text_layer_min_chars_per_page
    pdfs = [d for d in await _documents(seeded) if d.mime_type == "application/pdf"]
    assert len(pdfs) == len(content.DOCUMENTS)
    for document in pdfs:
        path = path_for(document.sha256, household_id=seeded.household_id)
        pdf = pdfium.PdfDocument(path)
        try:
            assert len(pdf) == document.page_count
        finally:
            pdf.close()
        analysis = analyze_pdf(path)
        assert min(analysis.page_chars) >= threshold
        assert not analysis.scan_like


@pytest.mark.integration
@pytest.mark.parametrize(
    ("word", "key"), [("descaling", "manual-washer"), ("schoolreis", "school-trip")]
)
async def test_full_text_search_finds_a_seeded_word(seeded: Seeded, word: str, key: str) -> None:
    with household_context(seeded.household_id):
        async with seeded.sessions(info={"household_id": seeded.household_id}) as session:
            query = build_document_query(word, DocumentFilters())
            async with full_text_refusals(session):
                rows = (await session.execute(query.statement)).all()
    assert [row[0].extra["demo"]["key"] for row in rows] == [key]


@pytest.mark.integration
async def test_thumbnail_and_embed_jobs_are_queued_and_nothing_else(seeded: Seeded) -> None:
    documents = await _documents(seeded)
    jobs = list(seeded.connector.jobs.values())
    queued = Counter((job["task_name"], job["args"]["document_id"]) for job in jobs)
    expected: Counter[tuple[str, int]] = Counter()
    for document in documents:
        expected["library.jobs.embed_document", document.id] += 1
        if document.mime_type == "application/pdf":
            expected["library.jobs.generate_thumbnail", document.id] += 1
    assert queued == expected
    assert all(job["args"]["household_id"] == seeded.household_id for job in jobs)
    assert seeded.report.jobs_queued == len(jobs)


@pytest.mark.integration
async def test_a_seeded_pdf_gets_a_thumbnail(seeded: Seeded) -> None:
    document = next(d for d in await _documents(seeded) if d.mime_type == "application/pdf")
    with household_context(seeded.household_id):
        await run_generate_thumbnail(seeded.sessions, document.id)
    derived = derived_dir(document.sha256, household_id=seeded.household_id)
    assert (derived / "thumb.webp").stat().st_size > 0


@pytest.mark.integration
async def test_no_ai_spend_is_written(seeded: Seeded, api_database_url: str) -> None:
    engine = create_async_engine(api_database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine) as session:
            spent = await session.scalar(select(func.count()).select_from(LlmSpend))
    finally:
        await engine.dispose()
    assert spent == 0


@pytest.mark.integration
async def test_charts_are_saved_and_spending_has_data(seeded: Seeded) -> None:
    with household_context(seeded.household_id):
        async with seeded.sessions(info={"household_id": seeded.household_id}) as session:
            mine = select(Chart).where(Chart.household_id == seeded.household_id)
            charts = (await session.execute(mine)).scalars().all()
            months = (
                await session.execute(
                    text(
                        "SELECT count(DISTINCT date_trunc('month', date)) FROM spend_facts "
                        "WHERE amount IS NOT NULL"
                    )
                )
            ).scalar_one()
            labelled = (
                await session.execute(
                    text("SELECT count(*) FROM spend_facts WHERE labels ->> 'category' = 'energy'")
                )
            ).scalar_one()
    assert sorted(chart.name for chart in charts) == sorted(c.name for c in content.CHARTS)
    assert months >= 8
    assert labelled >= 6


@pytest.mark.integration
async def test_seeding_a_household_that_has_documents_is_refused(seeded: Seeded) -> None:
    before = len(await _documents(seeded))
    with household_context(seeded.household_id):
        async with seeded.sessions(info={"household_id": seeded.household_id}) as session:
            with pytest.raises(DemoSeedRefusedError, match="already has"):
                await seed_demo_documents(session, seeded.household_id, today=TODAY)
    assert len(await _documents(seeded)) == before


@pytest.mark.integration
async def test_a_session_in_another_household_is_refused(
    no_model_calls: None,
    data_dir: Path,
    job_connector: InMemoryConnector,
    second_household: int,
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with app_sessions(info={"household_id": 1}) as session:
        with pytest.raises(ValueError, match="works in household 1"):
            await seed_demo_documents(session, second_household, today=TODAY)
    assert job_connector.jobs == {}
