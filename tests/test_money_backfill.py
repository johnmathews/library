"""Selection for the amount backfill, its failure guard, and response handling."""

import asyncio
import hashlib
import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.config import Settings, get_settings
from library.llm import metering
from library.llm.metering import HouseholdBudgetExhausted
from library.models import AmountKind, Document, DocumentSource, DocumentStatus
from library.money import backfill as backfill_module
from library.money.backfill import documents_needing_amount_kind, run_amount_backfill
from library.money.statistics import MONEY_TABLES
from library.tenancy import household_context, system_session

pytestmark = pytest.mark.integration


async def _run[T](database_url: str, work: Callable[[AsyncSession], Awaitable[T]]) -> T:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            result = await work(session)
            await session.commit()
            return result
    finally:
        await engine.dispose()


def _seed(database_url: str, rows: list[tuple[Decimal | None, AmountKind | None]]) -> list[int]:
    async def _work(session: AsyncSession) -> list[int]:
        ids: list[int] = []
        for amount, kind in rows:
            marker = f"backfill:{uuid.uuid4()}"
            doc = Document(
                sha256=hashlib.sha256(marker.encode()).hexdigest(),
                mime_type="application/pdf",
                source=DocumentSource.UPLOAD,
                status=DocumentStatus.INDEXED,
                title=marker,
                amount_total=amount,
                amount_kind=kind,
            )
            session.add(doc)
            await session.flush()
            ids.append(doc.id)
        return ids

    return asyncio.run(_run(database_url, _work))


def test_only_amount_bearing_documents_without_a_kind_are_selected(
    api_database_url: str,
) -> None:
    needs, has_kind, no_amount = _seed(
        api_database_url,
        [
            (Decimal("10.00"), None),
            (Decimal("20.00"), AmountKind.PAYMENT_MADE),
            (None, None),
        ],
    )
    selected = asyncio.run(
        _run(api_database_url, lambda s: documents_needing_amount_kind(s, limit=None))
    )
    assert needs in selected
    assert has_kind not in selected
    assert no_amount not in selected


def test_the_limit_is_respected(api_database_url: str) -> None:
    _seed(api_database_url, [(Decimal("1.00"), None), (Decimal("2.00"), None)])
    selected = asyncio.run(
        _run(api_database_url, lambda s: documents_needing_amount_kind(s, limit=1))
    )
    assert len(selected) == 1


def test_a_classification_error_does_not_abort_the_run(
    api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live network error (or a DataError from an over-long reference)
    from one document must not take the rest of the run — every amount-bearing
    document that still has no ``amount_kind`` — with it. Without the
    per-document SAVEPOINT guard in ``run_amount_backfill``, an exception
    raised while classifying one document propagates straight out of the loop
    and the second, later-inserted document is never reached at all.
    """

    async def _seed_two(session: AsyncSession) -> list[tuple[int, str]]:
        seeded: list[tuple[int, str]] = []
        for amount in (Decimal("10.00"), Decimal("20.00")):
            marker = f"backfill-error:{uuid.uuid4()}"
            doc = Document(
                sha256=hashlib.sha256(marker.encode()).hexdigest(),
                mime_type="application/pdf",
                source=DocumentSource.UPLOAD,
                status=DocumentStatus.INDEXED,
                title=marker,
                amount_total=amount,
            )
            session.add(doc)
            await session.flush()
            seeded.append((doc.id, marker))
        return seeded

    seeded = asyncio.run(_run(api_database_url, _seed_two))
    (failing_id, failing_title), (_other_id, other_title) = seeded
    assert failing_id < _other_id, "the failing document must be inserted (and so processed) first"
    calls: list[str | None] = []

    async def stub(
        settings: Settings,
        *,
        title: str | None,
        sender: str | None,
        kind: str | None,
        amount: str | None,
        currency: str | None,
        excerpt: str | None,
        client: object = None,
        backend: str = "api",
        document_id: int | None = None,
        household_id: int | None = None,
    ) -> tuple[str | None, str | None, int, int] | None:
        calls.append(title)
        if title == failing_title:
            raise RuntimeError("simulated classification failure")
        return "payment_due", None, 10, 5

    monkeypatch.setattr(backfill_module, "classify_amount", stub)
    settings = get_settings()
    classified, empty, skipped = asyncio.run(
        _run(api_database_url, lambda s: run_amount_backfill(s, settings, limit=None))
    )
    assert failing_title in calls, "the failing document must have been attempted"
    assert other_title in calls, "the run must have continued past the failing document"
    assert skipped >= 1
    assert classified >= 1
    assert empty == 0


async def _backfill_statements(
    database_url: str, monkeypatch: pytest.MonkeyPatch, *, kind: str | None
) -> tuple[list[str], tuple[int, int, int]]:
    """Run the backfill with a stub classifier; return the SQL it executed."""

    async def stub(*_args: Any, **_kwargs: Any) -> tuple[str | None, str | None, int, int]:
        return kind, None, 1, 1

    monkeypatch.setattr(backfill_module, "classify_amount", stub)
    engine = create_async_engine(database_url, poolclass=NullPool)
    seen: list[str] = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _capture(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        seen.append(statement)

    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            counts = await run_amount_backfill(session, get_settings(), limit=None)
    finally:
        await engine.dispose()
    return seen, counts


def test_backfill_analyses_the_money_tables_once_after_its_last_commit(
    api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The decided amounts are what the money views join on, and fresh rows have
    no planner statistics: unanalysed, a money question over 4,000 documents ran
    past 120 s (1.34 s after ANALYZE)."""
    _seed(api_database_url, [(Decimal("10.00"), None), (Decimal("20.00"), None)])
    seen, (classified, _empty, _skipped) = asyncio.run(
        _backfill_statements(api_database_url, monkeypatch, kind="payment_due")
    )
    assert classified == 2
    analyses = [i for i, s in enumerate(seen) if s.lstrip().upper().startswith("ANALYZE")]
    assert len(analyses) == 1
    for table in MONEY_TABLES:
        assert table in seen[analyses[0]]
    writes = [i for i, s in enumerate(seen) if s.lstrip().upper().startswith("UPDATE")]
    assert writes
    assert analyses[0] > max(writes), "ANALYZE must follow the last write"


def test_backfill_that_writes_nothing_does_not_analyse(
    api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(api_database_url, [(Decimal("10.00"), None)])
    # The model could not decide: the row stays NULL, nothing is written.
    seen, (classified, empty, _skipped) = asyncio.run(
        _backfill_statements(api_database_url, monkeypatch, kind=None)
    )
    assert classified == 0
    assert empty >= 1
    assert not [s for s in seen if "ANALYZE" in s.upper()]


# --- the amount classifier's response handling -------------------------------
#
# The first live `backfill-amounts --limit 5` against the real archive logged
# "amount classifier returned unparseable JSON" five times out of five and
# classified nothing. The model had wrapped its JSON in a ```json fence while
# the code called `messages.create()` and `json.loads`-ed the raw text. Every
# test below this line exists because none above it could have caught that:
# they all fed `_parse` a hand-written JSON string, and the API call shape was
# never exercised at all.


def test_a_fenced_payload_still_classifies() -> None:
    """The exact production shape: correct JSON inside a ```json fence."""
    payload = '```json\n{"amount_kind": "payment_due", "reference": "INV-1"}\n```'
    assert backfill_module._parse(payload) == ("payment_due", "INV-1")


def test_a_payload_wrapped_in_prose_still_classifies() -> None:
    payload = 'Here is the classification:\n{"amount_kind": "payment_made"}\nHope that helps.'
    assert backfill_module._parse(payload) == ("payment_made", None)


def test_a_payload_that_is_not_json_at_all_stays_undecided() -> None:
    """Undecided, not raised: the document stays in the queue for a later run."""
    assert backfill_module._parse("I could not tell.") == (None, None)


async def test_the_api_backend_asks_for_structured_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pins the fix: the API path must use `messages.parse` with the schema.

    A `messages.create` call returning fenced text is exactly what shipped, so
    this asserts the call shape and not merely the returned tuple — a stub that
    answered both methods would let the defect back in unnoticed.
    """
    seen: dict[str, object] = {}

    class _Messages:
        async def parse(self, **kwargs: object) -> object:
            seen.update(kwargs)
            return SimpleNamespace(
                parsed_output=backfill_module.AmountClassification(
                    amount_kind="payment_due", reference="INV-9"
                ),
                usage=SimpleNamespace(input_tokens=11, output_tokens=3),
            )

        async def create(self, **kwargs: object) -> object:  # pragma: no cover - must not run
            raise AssertionError("the API backend must use messages.parse, not messages.create")

    client = cast(Any, SimpleNamespace(messages=_Messages()))
    result = await backfill_module.classify_amount(
        Settings(),
        title="t",
        sender="s",
        kind="invoice",
        amount="9.99",
        currency="EUR",
        excerpt="x",
        client=client,
    )

    assert result == ("payment_due", "INV-9", 11, 3)
    assert seen["output_format"] is backfill_module.AmountClassification


async def test_an_unparseable_structured_response_raises() -> None:
    """`parsed_output` of None is a real failure, not a silent undecided."""

    class _Messages:
        async def parse(self, **kwargs: object) -> object:
            return SimpleNamespace(
                parsed_output=None, usage=SimpleNamespace(input_tokens=1, output_tokens=1)
            )

    client = cast(Any, SimpleNamespace(messages=_Messages()))
    with pytest.raises(backfill_module.AmountParseError):
        await backfill_module.classify_amount(
            Settings(),
            title="t",
            sender="s",
            kind="invoice",
            amount="9.99",
            currency="EUR",
            excerpt="x",
            client=client,
        )


# ------------------------------------------------ the operator's command, metered


class _ParsingClient:
    """The Anthropic client metering builds, answering every parse with one kind."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.messages = SimpleNamespace(parse=self._parse)

    async def _parse(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return SimpleNamespace(
            parsed_output=backfill_module.AmountClassification(
                amount_kind="payment_due", reference=None
            ),
            usage=SimpleNamespace(input_tokens=100, output_tokens=10),
        )

    async def __aenter__(self) -> "_ParsingClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


async def _household_with_documents(
    url: str, cleanup: list[int], cap: str, count: int
) -> tuple[int, list[int]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            household = (
                await connection.execute(
                    text(
                        "INSERT INTO households (name, monthly_ai_cap_usd) "
                        "VALUES (:n, CAST(:cap AS numeric)) RETURNING id"
                    ),
                    {"n": f"Amounts {uuid.uuid4().hex[:8]}", "cap": cap},
                )
            ).scalar_one()
            cleanup.append(int(household))
            ids = [
                (
                    await connection.execute(
                        text(
                            "INSERT INTO documents (household_id, sha256, mime_type, source, "
                            "status, title, amount_total) VALUES (:h, :sha, 'application/pdf', "
                            "'upload', 'indexed', :t, 10) RETURNING id"
                        ),
                        {
                            "h": household,
                            "sha": uuid.uuid4().hex * 2,
                            "t": f"amount {household} {n}",
                        },
                    )
                ).scalar_one()
                for n in range(count)
            ]
    finally:
        await engine.dispose()
    return int(household), [int(i) for i in ids]


@pytest.mark.usefixtures("runtime_engines")
async def test_the_command_bills_each_document_to_its_own_household(
    api_database_url: str, cleanup_households: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``library backfill-amounts`` runs on a system session with no household set
    (cli._run_system): each call is billed to the document's household, and a
    household over its cap is reported once and passed over, not crashed on."""
    fake = _ParsingClient()
    monkeypatch.setattr(metering, "new_anthropic_client", lambda api_key, **_: fake)
    # The capped household first: its documents come first in the backfill, so
    # stopping at the cap (rather than passing over it) leaves the paying one undone.
    capped, capped_ids = await _household_with_documents(
        api_database_url, cleanup_households, "0.00", 2
    )
    paying, [paid] = await _household_with_documents(
        api_database_url, cleanup_households, "5.00", 1
    )
    reported: list[HouseholdBudgetExhausted] = []
    settings = Settings(anthropic_api_key="test-key")

    with household_context(None):
        async with system_session() as session:
            await run_amount_backfill(session, settings, limit=None, on_capped=reported.append)

    rows = await _owner_rows(
        api_database_url,
        "SELECT household_id, document_id, surface, status FROM llm_spend "
        "WHERE household_id IN (:a, :b) ORDER BY id",
        a=paying,
        b=capped,
    )
    assert rows == [(paying, paid, "amount_backfill", "settled")]
    kinds = await _owner_rows(
        api_database_url,
        "SELECT id, amount_kind FROM documents WHERE household_id IN (:a, :b) ORDER BY id",
        a=paying,
        b=capped,
    )
    assert kinds == [*[(i, None) for i in capped_ids], (paid, "payment_due")]
    assert [exc.household_id for exc in reported] == [capped]
    # One call, for the paying household; the capped one's were refused before the model.
    ours = [call for call in fake.calls if f"amount {paying} " in str(call["messages"])]
    assert len(ours) == 1
    assert not [call for call in fake.calls if f"amount {capped} " in str(call["messages"])]


async def _owner_rows(url: str, statement: str, **params: object) -> list[tuple[Any, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return [tuple(row) for row in (await connection.execute(text(statement), params))]
    finally:
        await engine.dispose()
