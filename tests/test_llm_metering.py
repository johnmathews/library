"""The AI spend ledger and each household's monthly cap (docs/llm-backends.md §9).

``library.llm.metering`` reserves every model call against its household's
month before the call, settles it from the response's usage, and releases it
when the call got no answer. These run against the real database as the
runtime roles do (``worker_database``): the household's own session for its
reservations, the system role for the sweep and ``eval``.

Each test makes its own bare households and scopes its assertions to them.
"""

import asyncio
import base64
import io
import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import anyio
import httpx
import pypdfium2 as pdfium
import pytest
from alembic import command
from claude_agent_sdk import ClaudeSDKError
from claude_agent_sdk.types import AssistantMessage, ResultMessage, TextBlock
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.config import get_settings
from library.households import erase
from library.jobs import job_app, sweep_llm_reservations
from library.llm import metering
from library.llm.metering import (
    HouseholdBudgetExhausted,
    LlmBackendName,
    Meter,
    MeteredClient,
    Surface,
)
from library.models import LlmSpend
from library.tenancy import household_session
from tests.conftest import APP_ROLE, SYSTEM_ROLE, alembic_config, create_database

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("worker_database")]

MODEL = "claude-haiku-4-5"


# ------------------------------------------------------------------ helpers


async def _owner(url: str, statement: str, **params: object) -> list[Any]:
    """One statement as the owner (no row-level security), committed."""
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(statement), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


async def _household(url: str, cleanup: list[int], *, cap: str | None = None) -> int:
    """A bare household with this monthly cap (``None``: the default), removed after the test."""
    [(household_id,)] = await _owner(
        url,
        "INSERT INTO households (name, monthly_ai_cap_usd) "
        "VALUES (:n, CAST(:cap AS numeric)) RETURNING id",
        n=f"Spend {uuid.uuid4().hex[:8]}",
        cap=cap,
    )
    cleanup.append(int(household_id))
    return int(household_id)


async def _spent(url: str, household_id: int, usd: str, *, status: str = "settled") -> None:
    """A ledger row already in the household's month."""
    column = "cost_usd" if status == "settled" else "reserved_usd"
    await _owner(
        url,
        f"INSERT INTO llm_spend (household_id, surface, model, backend, status, {column}) "
        "VALUES (:h, 'extraction', :m, 'api', :s, CAST(:usd AS numeric))",
        h=household_id,
        m=MODEL,
        s=status,
        usd=usd,
    )


async def _ledger(url: str, household_id: int) -> list[tuple[Any, ...]]:
    return await _owner(
        url,
        "SELECT surface, backend, status, CAST(cost_usd AS text), input_tokens, output_tokens "
        "FROM llm_spend WHERE household_id = :h ORDER BY id",
        h=household_id,
    )


async def _charges(url: str, household_id: int) -> list[tuple[Any, ...]]:
    """Each row's state, what it counts for, and whether that is an estimate."""
    return await _owner(
        url,
        "SELECT status, CAST(CASE status WHEN 'settled' THEN cost_usd ELSE 0 END AS text), "
        "estimated FROM llm_spend WHERE household_id = :h ORDER BY id",
        h=household_id,
    )


class _FakeMessages:
    def __init__(self, calls: list[dict[str, Any]]) -> None:
        self.calls = calls

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        usage = {"input_tokens": 1000, "output_tokens": 100}
        return type("Response", (), {"usage": type("Usage", (), usage)(), "content": []})()


class _FakeClient:
    """Stands in for the Anthropic client: records each call it gets."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.messages = _FakeMessages(self.calls)


def _request(max_tokens: int = 1000) -> dict[str, Any]:
    return {
        "model": MODEL,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": "x" * 400}],
    }


# ---------------------------------------------------------------- the cap


async def test_the_cap_refuses_before_the_call(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """Over the cap the model is never called, and nothing is reserved."""
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    await _spent(api_database_url, household, "0.999")
    fake = _FakeClient()
    client = MeteredClient(fake, Meter(Surface.EXTRACTION, household_id=household))

    with pytest.raises(HouseholdBudgetExhausted) as refused:
        await client.messages.create(**_request())

    assert fake.calls == []
    assert refused.value.code == "household_ai_budget_exhausted"
    assert (refused.value.spent_usd, refused.value.cap_usd) == (pytest.approx(0.999), 1.0)
    assert [row[2] for row in await _ledger(api_database_url, household)] == ["settled"]


async def test_under_the_cap_the_call_is_reserved_then_settled(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    fake = _FakeClient()
    client = MeteredClient(fake, Meter(Surface.MARKDOWN, household_id=household))

    await client.messages.create(**_request())

    assert len(fake.calls) == 1
    # 1000 in at $1/M + 100 out at $5/M.
    assert await _ledger(api_database_url, household) == [
        ("markdown", "api", "settled", "0.001500", 1000, 100)
    ]


async def test_the_default_cap_applies_when_the_household_has_none(
    api_database_url: str, cleanup_households: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARY_HOUSEHOLD_MONTHLY_AI_CAP_USD", "0.5")
    get_settings.cache_clear()
    household = await _household(api_database_url, cleanup_households)
    await _spent(api_database_url, household, "0.5")
    fake = _FakeClient()

    with pytest.raises(HouseholdBudgetExhausted) as refused:
        await MeteredClient(fake, Meter(Surface.ASK, household_id=household)).messages.create(
            **_request()
        )

    assert refused.value.cap_usd == 0.5
    assert fake.calls == []
    get_settings.cache_clear()


async def test_last_months_spend_does_not_count(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    await _owner(
        api_database_url,
        "INSERT INTO llm_spend (household_id, surface, model, backend, status, cost_usd, "
        "created_at) VALUES (:h, 'ask', :m, 'api', 'settled', 50, now() - interval '40 days')",
        h=household,
        m=MODEL,
    )
    fake = _FakeClient()

    await MeteredClient(fake, Meter(Surface.ASK, household_id=household)).messages.create(
        **_request()
    )

    assert len(fake.calls) == 1


# -------------------------------------------------------------- the race


async def _race_two_reservations(household_id: int, estimate: float) -> tuple[bool, list[Any]]:
    """Two sessions reserve ``estimate`` at once; the first holds its transaction open.

    Returns whether the second was still waiting while the first was open,
    and each one's outcome: its row id, or what it raised.
    """
    outcomes: list[Any] = []
    async with AsyncExitStack() as stack:
        one = await stack.enter_async_context(household_session(household_id))
        two = await stack.enter_async_context(household_session(household_id))

        async def reserve(session: AsyncSession) -> Any:
            try:
                row = await metering.reserve_in(
                    session,
                    Meter(Surface.EXTRACTION),
                    household_id,
                    model=MODEL,
                    backend=LlmBackendName.API,
                    estimate=estimate,
                )
            except HouseholdBudgetExhausted as error:
                await session.rollback()
                return error
            await session.commit()
            return row

        first = await metering.reserve_in(
            one,
            Meter(Surface.EXTRACTION),
            household_id,
            model=MODEL,
            backend=LlmBackendName.API,
            estimate=estimate,
        )
        racing = asyncio.create_task(reserve(two))
        await asyncio.sleep(0.5)
        waiting = not racing.done()
        await one.commit()
        outcomes = [first, await racing]
    return waiting, outcomes


async def test_two_calls_at_the_margin_let_exactly_one_through(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """Room for one more call, not two: the second waits for the first's lock,
    then sees its reservation and is refused."""
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    await _spent(api_database_url, household, "0.90")

    waiting, (first, second) = await _race_two_reservations(household, 0.06)

    assert waiting, "the second reservation did not wait for the first's transaction"
    assert isinstance(first, int)
    assert isinstance(second, HouseholdBudgetExhausted)
    assert [row[2] for row in await _ledger(api_database_url, household)] == [
        "settled",
        "reserved",
    ]


async def test_without_the_lock_both_calls_at_the_margin_get_through(
    api_database_url: str, cleanup_households: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control: the race is real. With the lock taken out, neither sees the
    other's reservation, both get through, and the household goes over its cap."""

    async def no_lock(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(metering, "lock_in_household", no_lock)
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    await _spent(api_database_url, household, "0.90")

    waiting, (first, second) = await _race_two_reservations(household, 0.06)

    assert not waiting
    assert isinstance(first, int) and isinstance(second, int)
    assert [row[2] for row in await _ledger(api_database_url, household)] == [
        "settled",
        "reserved",
        "reserved",
    ]


async def test_household_b_at_its_cap_does_not_hold_up_household_a(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """B's lock is B's: A reserves while B's transaction is still open."""
    a = await _household(api_database_url, cleanup_households, cap="1.00")
    b = await _household(api_database_url, cleanup_households, cap="1.00")
    async with household_session(b) as b_session:
        await metering.reserve_in(
            b_session,
            Meter(Surface.EXTRACTION),
            b,
            model=MODEL,
            backend=LlmBackendName.API,
            estimate=0.5,
        )
        # B's lock is held; A's call does not wait for it.
        fake = _FakeClient()
        await asyncio.wait_for(
            MeteredClient(fake, Meter(Surface.EXTRACTION, household_id=a)).messages.create(
                **_request()
            ),
            timeout=5,
        )
        await b_session.rollback()
    assert len(fake.calls) == 1


# --------------------------------------------------- a billed answer that fails


class _Strict(BaseModel):
    answer: int


def _transport(status: int, body: dict[str, Any]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler)


_BILLED_BUT_UNPARSEABLE: dict[str, Any] = {
    "id": "msg_test",
    "type": "message",
    "role": "assistant",
    "model": MODEL,
    "content": [{"type": "text", "text": "this is not the JSON the schema asks for"}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {
        "input_tokens": 2000,
        "output_tokens": 300,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    },
}


async def test_a_billed_answer_that_fails_to_parse_still_records_its_cost(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """N4: the SDK's own validation raises before the caller sees ``usage``;
    the ledger has the cost anyway, read from the response before the parse."""
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    inner = metering.new_anthropic_client(
        "test-key", transport=_transport(200, _BILLED_BUT_UNPARSEABLE)
    )
    client = MeteredClient(inner, Meter(Surface.MATTER_CLASSIFIER, household_id=household))

    with pytest.raises(Exception) as failed:
        await client.messages.parse(**_request(), output_format=_Strict)
    await inner.close()

    assert not isinstance(failed.value, HouseholdBudgetExhausted)
    # 2000 in at $1/M + 300 out at $5/M.
    assert await _ledger(api_database_url, household) == [
        ("matter_classifier", "api", "settled", "0.003500", 2000, 300)
    ]


async def test_a_call_with_no_answer_is_released(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    refusal = {"type": "error", "error": {"type": "invalid_request_error", "message": "no"}}
    inner = metering.new_anthropic_client("test-key", transport=_transport(400, refusal))
    client = MeteredClient(inner, Meter(Surface.EXTRACTION, household_id=household))

    with pytest.raises(Exception, match="no"):
        await client.messages.create(**_request())
    await inner.close()

    assert await _ledger(api_database_url, household) == [
        ("extraction", "api", "released", "0.000000", 0, 0)
    ]


# ------------------------------------------------------------- subscription


async def test_a_subscription_run_is_metered_at_the_api_rate(
    api_database_url: str, cleanup_households: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")

    async def fake_query(*, prompt: Any, options: Any) -> AsyncIterator[Any]:
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s",
            usage={
                "input_tokens": 1000,
                "output_tokens": 100,
                "cache_read_input_tokens": 10_000,
                "cache_creation_input_tokens": 0,
            },
        )

    monkeypatch.setattr(metering, "query", fake_query)
    options = type("Options", (), {"model": MODEL})()

    messages = await metering.agent_run(
        prompt="q",
        options=options,  # type: ignore[arg-type]
        meter=Meter(Surface.FACET_LABEL, household_id=household),
        estimate=0.01,
    )

    assert len(messages) == 1
    # 1000 fresh + 10,000 cache reads at 0.1x = 2000 billable in, 100 out.
    assert await _ledger(api_database_url, household) == [
        ("facet_label", "subscription", "settled", "0.002500", 1000, 100)
    ]


async def test_the_subscription_is_refused_over_the_cap_before_it_runs(
    api_database_url: str, cleanup_households: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="0.00")
    ran: list[str] = []

    async def fake_query(*, prompt: Any, options: Any) -> AsyncIterator[Any]:
        ran.append(prompt)
        yield None

    monkeypatch.setattr(metering, "query", fake_query)
    options = type("Options", (), {"model": MODEL})()

    with pytest.raises(HouseholdBudgetExhausted):
        await metering.agent_run(
            prompt="q",
            options=options,  # type: ignore[arg-type]
            meter=Meter(Surface.ASK, household_id=household),
            estimate=0.01,
        )

    assert ran == []


# ------------------------------------------------------------------ the sweep


@pytest.mark.parametrize(
    "stale_age",
    # Just past the TTL; and a day old, always on an earlier UTC day than now.
    [metering.RESERVATION_TTL + timedelta(minutes=1), timedelta(hours=26)],
    ids=["just-stale", "a-day-old"],
)
async def test_a_stale_reservation_is_swept_and_a_fresh_one_is_not(
    api_database_url: str, cleanup_households: list[int], stale_age: timedelta
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    for age in (stale_age, timedelta(minutes=1)):
        await _owner(
            api_database_url,
            "INSERT INTO llm_spend (household_id, surface, model, backend, status, "
            "reserved_usd, created_at) VALUES (:h, 'ask', :m, 'api', 'reserved', 0.4, "
            "now() - CAST(:age AS interval))",
            h=household,
            m=MODEL,
            age=age,
        )

    swept = await metering.settle_stale_reservations()

    assert swept >= 1
    # Charged at its estimate, marked as an estimate: a call that died mid-way
    # may well have been billed, so it still counts against the month.
    assert await _charges(api_database_url, household) == [
        ("settled", "0.400000", True),
        ("reserved", "0", False),
    ]
    # Both rows then count, whatever the clock: the totals below are per UTC
    # day and month, and a row made 37 minutes or a day ago may sit on the
    # other side of midnight. When a row was made is the sweep's business,
    # tested above; whether a settled estimate counts is these totals'.
    await _owner(
        api_database_url,
        "UPDATE llm_spend SET created_at = now() WHERE household_id = :h",
        h=household,
    )
    async with household_session(household) as session:
        assert await metering.month_to_date_usd(session, household) == pytest.approx(0.8)
        assert await metering.instance_spend_today_usd(session, (Surface.ASK,)) >= 0.8


async def test_the_periodic_task_sweeps_every_five_minutes(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    await _owner(
        api_database_url,
        "INSERT INTO llm_spend (household_id, surface, model, backend, status, reserved_usd, "
        "created_at) VALUES (:h, 'ask', :m, 'api', 'reserved', 0.4, now() - interval '1 hour')",
        h=household,
        m=MODEL,
    )
    periodic = job_app.periodic_registry.periodic_tasks[("library.jobs.sweep_llm_reservations", "")]

    await sweep_llm_reservations(timestamp=0)

    assert periodic.cron == "*/5 * * * *"
    assert await _charges(api_database_url, household) == [("settled", "0.400000", True)]


async def test_a_reservation_swept_while_its_call_ran_is_settled_at_its_real_cost(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    reservation = await metering.reserve(
        Meter(Surface.ASK, household_id=household),
        model=MODEL,
        backend=LlmBackendName.API,
        estimate=0.1,
    )
    assert reservation is not None
    swept = await metering.settle_stale_reservations(
        now=datetime.now(UTC) + metering.RESERVATION_TTL + timedelta(minutes=1)
    )
    assert swept >= 1
    assert await _charges(api_database_url, household) == [("settled", "0.100000", True)]

    await metering.settle(reservation, metering.CallUsage(input_tokens=1000))

    # The real cost replaces the estimate.
    assert await _charges(api_database_url, household) == [("settled", "0.001000", False)]


# ------------------------------------------------------ the instance budgets


async def test_the_daily_budget_reads_every_households_ledger(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """From one household's session, ``llm_spend_today`` sums every household's
    spend on the surfaces named, settled and reserved, and shows no row."""
    a = await _household(api_database_url, cleanup_households)
    b = await _household(api_database_url, cleanup_households)
    await _spent(api_database_url, a, "0.25")
    await _spent(api_database_url, b, "0.5", status="reserved")
    await _owner(
        api_database_url,
        "INSERT INTO llm_spend (household_id, surface, model, backend, status, cost_usd) "
        "VALUES (:h, 'markdown', :m, 'api', 'settled', 7)",
        h=b,
        m=MODEL,
    )

    async with household_session(a) as session:
        before = await metering.instance_spend_today_usd(session, (Surface.EXTRACTION,))
        visible = (await session.execute(text("SELECT count(*) FROM llm_spend"))).scalar_one()
        own = (
            await session.execute(
                text("SELECT count(*) FROM llm_spend WHERE household_id = :h"), {"h": a}
            )
        ).scalar_one()

    assert before >= 0.75
    assert visible == own == 1


# ------------------------------------------------------------------ erasure


async def test_erasure_keeps_the_ledger_and_the_ledger_holds_no_content(
    api_database_url: str, cleanup_households: list[int], tmp_path: Path
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    [(document_id,)] = await _owner(
        api_database_url,
        "INSERT INTO documents (household_id, sha256, mime_type, source) "
        "VALUES (:h, :sha, 'application/pdf', 'upload') RETURNING id",
        h=household,
        sha=uuid.uuid4().hex,
    )
    fake = _FakeClient()
    meter = Meter(Surface.EXTRACTION, household_id=household, document_id=document_id)
    await MeteredClient(fake, meter).messages.create(**_request())
    await _owner(
        api_database_url, "UPDATE households SET erasing_at = now() WHERE id = :h", h=household
    )

    report = await erase.run_erasure(household, data_dir=tmp_path)

    assert report.outcome is erase.ErasureOutcome.ERASED
    assert (
        await _owner(api_database_url, "SELECT id FROM households WHERE id = :h", h=household) == []
    )
    assert await _ledger(api_database_url, household) == [
        ("extraction", "api", "settled", "0.001500", 1000, 100)
    ]
    # The document went with the household; the row no longer names it.
    assert await _owner(
        api_database_url, "SELECT document_id FROM llm_spend WHERE household_id = :h", h=household
    ) == [(None,)]
    # No content: ids, a surface, a model, a backend, a state, numbers and times.
    columns = {column.name: str(column.type) for column in LlmSpend.__table__.columns}
    texts = sorted(name for name, kind in columns.items() if kind == "TEXT")
    assert texts == ["backend", "model", "status", "surface"]


# ------------------------------------------------------------------- eval


async def test_eval_calls_have_no_household_and_no_cap(api_database_url: str) -> None:
    """An evaluation command's call is the system role's row, with no household."""
    [(before,)] = await _owner(api_database_url, "SELECT coalesce(max(id), 0) FROM llm_spend")
    fake = _FakeClient()

    await MeteredClient(fake, Meter(Surface.EVAL)).messages.create(**_request())

    rows = await _owner(
        api_database_url,
        "SELECT household_id, surface, status FROM llm_spend WHERE id > :before",
        before=before,
    )
    assert rows == [(None, "eval", "settled")]


def test_only_eval_may_go_unrecorded() -> None:
    with pytest.raises(ValueError, match="only the eval surface"):
        Meter(Surface.ASK, recorded=False)
    assert Meter(Surface.EVAL, recorded=False).recorded is False


def test_the_estimate_counts_text_images_and_documents() -> None:
    text_only = metering.estimate_usd(MODEL, 0, "x" * 4000)
    with_image = metering.estimate_usd(MODEL, 0, [{"type": "image", "source": {"data": "A" * 9}}])
    with_pdf = metering.estimate_usd(MODEL, 0, [{"type": "document", "source": {}}])
    assert text_only == pytest.approx(1000 / 1_000_000)
    assert with_image == pytest.approx(metering.IMAGE_TOKENS / 1_000_000)
    assert with_pdf == pytest.approx(metering.DOCUMENT_TOKENS / 1_000_000)
    assert metering.estimate_usd(MODEL, 1000, "") == pytest.approx(5000 / 1_000_000)


def test_the_cost_weights_the_cache_as_the_api_does() -> None:
    usage = metering.CallUsage(
        input_tokens=1000,
        output_tokens=0,
        cache_read_tokens=1000,
        cache_write_tokens=2000,
        cache_write_1h_tokens=1000,
    )
    # 1000 + 100 + 1250 + 2000 = 4350 billable at $1/M.
    assert usage.cost_usd(MODEL) == pytest.approx(4350 / 1_000_000)
    assert metering.CallUsage.of(
        json.loads('{"input_tokens": 5, "cache_creation": {"ephemeral_1h_input_tokens": 2}}')
    ) == metering.CallUsage(input_tokens=5, cache_write_1h_tokens=2)
    assert Decimal(str(round(usage.cost_usd(MODEL), 6))) == Decimal("0.00435")


# ------------------------------------------------- how long a reservation lives


def test_a_reservation_outlives_the_longest_call_it_can_hold() -> None:
    """The sweep must never charge a call that is still running: the TTL covers an
    API call's every attempt at its full timeout, and the subscription's run bound."""
    every_attempt = timedelta(seconds=metering.API_TIMEOUT_S * (metering.API_MAX_RETRIES + 1))
    assert every_attempt < metering.RESERVATION_TTL
    assert metering.RESERVATION_TTL > metering.AGENT_RUN_TIMEOUT
    client = metering.new_anthropic_client("test-key")
    assert client.max_retries == metering.API_MAX_RETRIES
    assert client.timeout == metering.API_TIMEOUT_S


async def test_a_subscription_run_that_never_ends_is_stopped_and_released(
    api_database_url: str, cleanup_households: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")

    async def hanging_query(*, prompt: Any, options: Any) -> AsyncIterator[Any]:
        await asyncio.sleep(3600)
        yield None

    monkeypatch.setattr(metering, "query", hanging_query)
    monkeypatch.setattr(metering, "AGENT_RUN_TIMEOUT", timedelta(seconds=0.2))
    options = type("Options", (), {"model": MODEL})()

    with pytest.raises(TimeoutError):
        await metering.agent_run(
            prompt="q",
            options=options,  # type: ignore[arg-type]
            meter=Meter(Surface.ASK, household_id=household),
            estimate=0.05,
        )

    assert await _charges(api_database_url, household) == [("released", "0", False)]


# ------------------------------------------------------- a cancelled call


class _Hanging:
    """A client whose call never returns; with ``usage`` it got its answer first,
    as the response hook records it, and then hangs (a parse, a slow read)."""

    def __init__(self, usage: dict[str, int] | None) -> None:
        self.usage = usage
        self.started = asyncio.Event()
        self.messages = type("Messages", (), {"create": self._create})()

    async def _create(self, **kwargs: Any) -> Any:
        box = metering._captured.get()
        if self.usage is not None and box is not None:
            box.usage = self.usage
        self.started.set()
        await asyncio.sleep(3600)


async def test_a_call_cancelled_after_its_answer_still_settles(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """Ask's client went away (an anyio cancel scope): the answer was billed, so the
    ledger write is shielded from the cancellation and settles."""
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    hanging = _Hanging({"input_tokens": 1000, "output_tokens": 100})
    client = MeteredClient(hanging, Meter(Surface.ASK, household_id=household))

    async def call() -> None:
        await client.messages.create(**_request())

    async with anyio.create_task_group() as group:
        group.start_soon(call)
        await hanging.started.wait()
        group.cancel_scope.cancel()

    assert await _charges(api_database_url, household) == [("settled", "0.001500", False)]


async def test_a_call_cancelled_twice_by_asyncio_still_releases(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """A worker shutting down cancels the task, maybe more than once: the row
    still leaves ``reserved``, and the cancellation still propagates."""
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    hanging = _Hanging(None)
    client = MeteredClient(hanging, Meter(Surface.EXTRACTION, household_id=household))

    task = asyncio.create_task(client.messages.create(**_request()))
    await hanging.started.wait()
    task.cancel()
    await asyncio.sleep(0)  # the task takes the first, and starts its ledger write
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert await _charges(api_database_url, household) == [("released", "0", False)]


# ----------------------------------------------------- an answer with no usage


async def test_an_answer_with_no_usage_is_charged_its_estimate_and_logged(
    api_database_url: str, cleanup_households: list[int], caplog: pytest.LogCaptureFixture
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")

    class _NoUsage:
        def __init__(self) -> None:
            self.messages = type("Messages", (), {"create": self._create})()

        async def _create(self, **kwargs: Any) -> Any:
            return type("Response", (), {"content": []})()

    client = MeteredClient(_NoUsage(), Meter(Surface.MARKDOWN, household_id=household))
    estimate = metering.estimate_usd(MODEL, 1000, [{"role": "user", "content": "x" * 400}])

    with caplog.at_level(logging.WARNING, logger="library.llm.metering"):
        await client.messages.create(**_request())

    [(status, cost, estimated)] = await _charges(api_database_url, household)
    assert (status, estimated) == ("settled", True)
    assert float(cost) == pytest.approx(estimate)
    [record] = [r for r in caplog.records if "estimate" in r.getMessage()]
    assert "markdown" in record.getMessage()
    assert "x" * 20 not in record.getMessage()


def _assistant(message_id: str, usage: dict[str, int] | None) -> AssistantMessage:
    return AssistantMessage(
        content=[TextBlock(text="thinking it over")],
        model=MODEL,
        usage=usage,
        message_id=message_id,
    )


async def test_a_subscription_run_that_fails_after_answering_keeps_its_turns_cost(
    api_database_url: str, cleanup_households: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tool turns were answered, then the run broke before its result message: the
    turns' usage is charged (each API message once), not released at $0."""
    household = await _household(api_database_url, cleanup_households, cap="1.00")

    async def failing_query(*, prompt: Any, options: Any) -> AsyncIterator[Any]:
        turn_one = {"input_tokens": 1000, "output_tokens": 100}
        yield _assistant("msg_1", turn_one)
        yield _assistant("msg_1", turn_one)  # a second block of the same API message
        yield _assistant("msg_2", {"input_tokens": 500, "output_tokens": 50})
        raise ClaudeSDKError("the CLI went away")

    monkeypatch.setattr(metering, "query", failing_query)
    options = type("Options", (), {"model": MODEL})()

    with pytest.raises(ClaudeSDKError):
        await metering.agent_run(
            prompt="q",
            options=options,  # type: ignore[arg-type]
            meter=Meter(Surface.ASK, household_id=household),
            estimate=0.05,
        )

    # 1500 in at $1/M + 150 out at $5/M.
    assert await _charges(api_database_url, household) == [("settled", "0.002250", False)]


async def test_a_subscription_run_that_answered_without_usage_is_charged_its_estimate(
    api_database_url: str, cleanup_households: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")

    async def failing_query(*, prompt: Any, options: Any) -> AsyncIterator[Any]:
        yield _assistant("msg_1", None)
        raise ClaudeSDKError("the CLI went away")

    monkeypatch.setattr(metering, "query", failing_query)
    options = type("Options", (), {"model": MODEL})()

    with pytest.raises(ClaudeSDKError):
        await metering.agent_run(
            prompt="q",
            options=options,  # type: ignore[arg-type]
            meter=Meter(Surface.ASK, household_id=household),
            estimate=0.05,
        )

    assert await _charges(api_database_url, household) == [("settled", "0.050000", True)]


async def test_a_subscription_run_that_fails_before_answering_is_released(
    api_database_url: str, cleanup_households: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")

    async def failing_query(*, prompt: Any, options: Any) -> AsyncIterator[Any]:
        raise ClaudeSDKError("not logged in")
        yield None

    monkeypatch.setattr(metering, "query", failing_query)
    options = type("Options", (), {"model": MODEL})()

    with pytest.raises(ClaudeSDKError):
        await metering.agent_run(
            prompt="q",
            options=options,  # type: ignore[arg-type]
            meter=Meter(Surface.ASK, household_id=household),
            estimate=0.05,
        )

    assert await _charges(api_database_url, household) == [("released", "0", False)]


# ------------------------------------------------------------- the estimate


def _pdf(pages: int) -> str:
    document = pdfium.PdfDocument.new()
    for _ in range(pages):
        document.new_page(200, 200)
    buffer = io.BytesIO()
    document.save(buffer)
    return base64.standard_b64encode(buffer.getvalue()).decode("ascii")


def test_a_pdf_is_estimated_by_its_pages() -> None:
    def block(data: str) -> dict[str, Any]:
        return {
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": data},
        }

    three = metering.estimate_usd(MODEL, 0, [block(_pdf(3))])
    unreadable = metering.estimate_usd(MODEL, 0, [block("bm90IGEgcGRm")])
    assert three == pytest.approx(3 * metering.PDF_PAGE_TOKENS / 1_000_000)
    assert unreadable == pytest.approx(metering.DOCUMENT_TOKENS / 1_000_000)


def test_an_agent_run_is_estimated_for_every_turn() -> None:
    meter = Meter(Surface.ASK, household_id=1)
    one = metering.agent_estimate_usd(meter, MODEL, "x" * 4000)
    eight = metering.agent_estimate_usd(meter, MODEL, "x" * 4000, turns=8)
    assert one == pytest.approx((1000 + 5 * metering.AGENT_OUTPUT_TOKENS) / 1_000_000)
    assert eight == pytest.approx(8 * one)


# ------------------------------------------------------------ the daily sum


async def test_the_daily_sum_has_an_index_on_its_predicate(api_database_url: str) -> None:
    """``llm_spend_today`` filters on the surface and the day."""
    rows = await _owner(
        api_database_url,
        "SELECT indexdef FROM pg_indexes WHERE tablename = 'llm_spend' "
        "AND indexname = 'ix_llm_spend_surface_created_at'",
    )
    assert rows and "(surface, created_at)" in rows[0][0]


# ---------------------------------------- the daily sum's day is Amsterdam's (0092)

#: ``(moment in UTC, the Amsterdam day it counts towards)``, each on both sides of
#: a boundary: midnight in winter (CET, 23:00 UTC) and in summer (CEST, 22:00 UTC),
#: and the two clock-change days, whose Amsterdam days last 23 and 25 hours. A
#: fixed offset of either one or two hours gets at least one of these wrong.
SPEND_DAYS: list[tuple[str, str]] = [
    # A winter day: 23:30 UTC is already the next day in Amsterdam.
    ("2026-01-15 22:59:59+00", "2026-01-15"),
    ("2026-01-15 23:00:00+00", "2026-01-16"),
    ("2026-01-15 23:30:00+00", "2026-01-16"),
    # A summer day: 22:30 UTC likewise.
    ("2026-07-15 21:59:59+00", "2026-07-15"),
    ("2026-07-15 22:00:00+00", "2026-07-16"),
    ("2026-07-15 22:30:00+00", "2026-07-16"),
    # 29 March 2026, clocks forward at 01:00 UTC: the day begins at 23:00 UTC
    # (CET) and ends at 22:00 UTC (CEST), 23 hours later.
    ("2026-03-28 22:59:59+00", "2026-03-28"),
    ("2026-03-28 23:00:00+00", "2026-03-29"),
    ("2026-03-29 21:59:59+00", "2026-03-29"),
    ("2026-03-29 22:00:00+00", "2026-03-30"),
    # 25 October 2026, clocks back at 01:00 UTC: the day begins at 22:00 UTC
    # (CEST) and ends at 23:00 UTC (CET), 25 hours later.
    ("2026-10-24 21:59:59+00", "2026-10-24"),
    ("2026-10-24 22:00:00+00", "2026-10-25"),
    ("2026-10-25 22:30:00+00", "2026-10-25"),
    ("2026-10-25 23:00:00+00", "2026-10-26"),
]


@pytest.mark.parametrize(("moment", "day"), SPEND_DAYS)
async def test_a_moment_counts_towards_its_amsterdam_day(
    api_database_url: str, moment: str, day: str
) -> None:
    """``llm_spend_day_start`` starts the day at midnight in Amsterdam, clock changes included."""
    [(start, local_start, local_day)] = await _owner(
        api_database_url,
        "SELECT s, to_char(s AT TIME ZONE 'Europe/Amsterdam', 'HH24:MI:SS'), "
        "CAST(s AT TIME ZONE 'Europe/Amsterdam' AS date) "
        "FROM (SELECT llm_spend_day_start(:m) AS s) AS d",
        m=datetime.fromisoformat(moment),
    )
    assert local_start == "00:00:00", start
    assert str(local_day) == day
    assert start <= datetime.fromisoformat(moment)


async def test_the_daily_sum_counts_from_midnight_in_amsterdam(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """A row a second before today's Amsterdam midnight is yesterday's, one after is today's.

    Placed around Amsterdam's midnight as the test computes it, not as the
    helper does, so a helper on the wrong day fails here too. It holds at any
    hour: with a UTC day, one of the two rows lands on the wrong side whatever
    the time (before 22:00 or 23:00 UTC the second is dropped, after it the
    first is counted).
    """
    household = await _household(api_database_url, cleanup_households)

    async def today() -> Decimal:
        async with household_session(household) as session:
            return Decimal(
                str(await session.scalar(text("SELECT llm_spend_today(ARRAY['markdown'])")))
            )

    before = await today()
    await _owner(
        api_database_url,
        "INSERT INTO llm_spend (household_id, surface, model, backend, status, cost_usd, "
        "created_at) SELECT :h, 'markdown', :m, 'api', 'settled', cost, "
        "date_trunc('day', now(), 'Europe/Amsterdam') + offset_s * interval '1 second' "
        "FROM (VALUES (CAST(1000 AS numeric), -1), (CAST(0.125 AS numeric), 1)) "
        "AS r(cost, offset_s)",
        h=household,
        m=MODEL,
    )
    assert await today() - before == Decimal("0.125")


async def _function_state(url: str) -> list[Any]:
    return await _owner(
        url,
        "SELECT pg_get_userbyid(f.proowner), f.prosecdef, "
        "has_function_privilege(:app, f.oid, 'EXECUTE'), "
        "has_function_privilege('public', f.oid, 'EXECUTE'), "
        "position('llm_spend_day_start' IN f.prosrc) > 0, position('UTC' IN f.prosrc) > 0, "
        "to_regprocedure('public.llm_spend_day_start(timestamptz)') IS NOT NULL "
        "FROM pg_proc f WHERE f.oid = to_regprocedure('public.llm_spend_today(text[])')",
        app=APP_ROLE,
    )


def test_0092_round_trip_keeps_the_function_s_owner_and_grants(admin_database_url: str) -> None:
    """0092 changes only the day: the owner, ``SECURITY DEFINER`` and the grants stay,
    and the downgrade restores the UTC body and drops the helper."""
    url = create_database(admin_database_url, "library_spend_day")
    config = alembic_config(url)
    amsterdam = [(SYSTEM_ROLE, True, True, False, True, False, True)]
    utc = [(SYSTEM_ROLE, True, True, False, False, True, False)]
    command.upgrade(config, "0092")
    assert asyncio.run(_function_state(url)) == amsterdam
    for _ in range(2):
        command.downgrade(config, "0092-1")
        assert asyncio.run(_function_state(url)) == utc
        command.upgrade(config, "0092")
        assert asyncio.run(_function_state(url)) == amsterdam


# ------------------------------------- the cap's month is Amsterdam's too (W6)

#: ``(moment in UTC, the Amsterdam month it is in, when that month starts and
#: when the next one starts, both in UTC)``. Midnight on the 1st is 23:00 UTC
#: the day before in winter and 22:00 in summer; March and October each hold a
#: clock change, so their two ends have different offsets.
SPEND_MONTHS: list[tuple[str, str, str, str]] = [
    ("2026-01-31 22:59:59+00", "2026-01", "2025-12-31 23:00+00", "2026-01-31 23:00+00"),
    ("2026-01-31 23:00:00+00", "2026-02", "2026-01-31 23:00+00", "2026-02-28 23:00+00"),
    ("2026-06-30 21:59:59+00", "2026-06", "2026-05-31 22:00+00", "2026-06-30 22:00+00"),
    ("2026-06-30 22:00:00+00", "2026-07", "2026-06-30 22:00+00", "2026-07-31 22:00+00"),
    ("2026-03-15 12:00:00+00", "2026-03", "2026-02-28 23:00+00", "2026-03-31 22:00+00"),
    ("2026-10-31 22:59:59+00", "2026-10", "2026-09-30 22:00+00", "2026-10-31 23:00+00"),
    ("2026-10-31 23:00:00+00", "2026-11", "2026-10-31 23:00+00", "2026-11-30 23:00+00"),
    ("2026-12-31 23:00:00+00", "2027-01", "2026-12-31 23:00+00", "2027-01-31 23:00+00"),
]


@pytest.mark.parametrize(("moment", "month", "starts", "ends"), SPEND_MONTHS)
def test_the_cap_s_month_starts_at_midnight_in_amsterdam(
    moment: str, month: str, starts: str, ends: str
) -> None:
    now = datetime.fromisoformat(moment)
    start = metering.month_start(now)
    following = metering.next_month_start(now)
    assert start.strftime("%Y-%m") == month
    assert (start.hour, start.minute, start.day) == (0, 0, 1)
    assert start.astimezone(UTC) == datetime.fromisoformat(starts)
    assert following.astimezone(UTC) == datetime.fromisoformat(ends)
    assert start <= now < following


async def test_the_month_to_date_counts_from_midnight_in_amsterdam(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """A row a second before this month's start in Amsterdam is last month's; one after counts.

    A UTC month starts an hour or two later, so it would leave out the second
    row; and in the hour or two after Amsterdam's midnight on the 1st, when the
    UTC month is still the previous one, it would count both.
    """
    household = await _household(api_database_url, cleanup_households)
    # Computed here, not by month_start, so a month_start on the wrong month fails.
    start = datetime.now(ZoneInfo("Europe/Amsterdam")).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    for usd, moment in (
        ("1000", start - timedelta(seconds=1)),
        ("0.125", start + timedelta(seconds=1)),
    ):
        await _owner(
            api_database_url,
            "INSERT INTO llm_spend (household_id, surface, model, backend, status, cost_usd, "
            "created_at) "
            "VALUES (:h, 'extraction', :m, 'api', 'settled', CAST(:usd AS numeric), :at)",
            h=household,
            m=MODEL,
            usd=usd,
            at=moment,
        )
    async with household_session(household) as session:
        assert await metering.month_to_date_usd(session, household) == pytest.approx(0.125)


def test_the_cap_s_zone_is_the_day_s_zone() -> None:
    """The month (Python) and the day (migration 0092, SQL) start in one time zone."""
    source = (
        Path(__file__).parents[1] / "migrations/versions/0092_spend_day_amsterdam.py"
    ).read_text()
    assert f'TIME_ZONE: str = "{metering.SPEND_TIME_ZONE.key}"' in source


def test_the_cap_notice_names_amsterdam_time() -> None:
    notice = metering.HouseholdBudgetExhausted(7, 5.0, 5.0).notice()
    assert f"{metering.next_month_start():%Y-%m-%d} (Amsterdam time)" in notice


# ------------------------------------------- the household's daily cap (public demo W3)

AMSTERDAM = ZoneInfo("Europe/Amsterdam")


async def _daily_household(
    url: str, cleanup: list[int], *, daily: str | None, monthly: str = "100.00"
) -> int:
    """A bare household with this daily cap (``None``: none) and a monthly cap far above it."""
    household = await _household(url, cleanup, cap=monthly)
    await _owner(
        url,
        "UPDATE households SET daily_ai_cap_usd = CAST(:daily AS numeric) WHERE id = :h",
        daily=daily,
        h=household,
    )
    return household


async def _spent_at(
    url: str, household_id: int, usd: str, at: datetime, *, status: str = "settled"
) -> None:
    """A ledger row created at ``at``."""
    column = "cost_usd" if status == "settled" else "reserved_usd"
    await _owner(
        url,
        f"INSERT INTO llm_spend (household_id, surface, model, backend, status, {column}, "
        "created_at) VALUES (:h, 'ask', :m, 'api', :s, CAST(:usd AS numeric), :at)",
        h=household_id,
        m=MODEL,
        s=status,
        usd=usd,
        at=at,
    )


def _amsterdam_midnight() -> datetime:
    """Today's midnight in Amsterdam, computed here and not by ``metering``.

    One second after it is today in Amsterdam but still yesterday in UTC (23:00
    or 22:00 UTC), so a UTC day leaves a row there out; one second before it is
    within 24 hours of now, so a rolling day counts a row there.
    """
    return datetime.now(AMSTERDAM).replace(hour=0, minute=0, second=0, microsecond=0)


async def _reserve(household_id: int, estimate: float) -> int:
    """Reserve ``estimate`` in the household, committed; the row id, or what it raised."""
    async with household_session(household_id) as session:
        row = await metering.reserve_in(
            session,
            Meter(Surface.ASK),
            household_id,
            model=MODEL,
            backend=LlmBackendName.API,
            estimate=estimate,
        )
        await session.commit()
    return row


async def test_the_daily_cap_refuses_todays_spend_plus_the_estimate(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """$0.09 spent today plus a $0.05 call is over a $0.10 day, with the month far from its cap."""
    household = await _daily_household(api_database_url, cleanup_households, daily="0.10")
    await _spent_at(
        api_database_url, household, "0.09", _amsterdam_midnight() + timedelta(seconds=1)
    )

    with pytest.raises(HouseholdBudgetExhausted) as refused:
        await _reserve(household, 0.05)

    assert refused.value.period == "day"
    assert (refused.value.spent_usd, refused.value.cap_usd) == (pytest.approx(0.09), 0.10)
    assert str(refused.value) == (
        "This household has used its AI budget for today ($0.09 of $0.10). "
        "It starts again at midnight, Amsterdam time; the operator can raise it."
    )
    assert [row[2] for row in await _ledger(api_database_url, household)] == ["settled"]


async def test_yesterdays_spend_does_not_count_towards_the_day(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """The same $0.09 a second before Amsterdam's midnight is yesterday's: the call goes through."""
    household = await _daily_household(api_database_url, cleanup_households, daily="0.10")
    await _spent_at(
        api_database_url, household, "0.09", _amsterdam_midnight() - timedelta(seconds=1)
    )

    assert isinstance(await _reserve(household, 0.05), int)


async def test_an_open_reservation_counts_towards_the_day(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    household = await _daily_household(api_database_url, cleanup_households, daily="0.10")
    await _spent_at(
        api_database_url,
        household,
        "0.09",
        _amsterdam_midnight() + timedelta(seconds=1),
        status="reserved",
    )

    with pytest.raises(HouseholdBudgetExhausted) as refused:
        await _reserve(household, 0.05)
    assert refused.value.period == "day"


async def test_a_call_that_reaches_the_daily_cap_exactly_is_allowed(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """Spent plus estimate equal to the cap goes through, as for the month; a cent more does not.

    Binary-exact amounts, so the equality is not left to float rounding.
    """
    household = await _daily_household(api_database_url, cleanup_households, daily="0.50")
    await _spent_at(
        api_database_url, household, "0.25", _amsterdam_midnight() + timedelta(seconds=1)
    )

    assert isinstance(await _reserve(household, 0.25), int)
    with pytest.raises(HouseholdBudgetExhausted):
        await _reserve(household, 0.01)


async def test_without_a_daily_cap_todays_spend_is_checked_only_against_the_month(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    household = await _daily_household(
        api_database_url, cleanup_households, daily=None, monthly="1.00"
    )
    await _spent_at(
        api_database_url, household, "0.90", _amsterdam_midnight() + timedelta(seconds=1)
    )

    assert isinstance(await _reserve(household, 0.10), int)
    with pytest.raises(HouseholdBudgetExhausted) as refused:
        await _reserve(household, 0.01)
    assert refused.value.period == "month"


async def test_a_lower_monthly_cap_wins_over_the_daily_one(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """Over both, the refusal names the month: its wait is the longer one."""
    household = await _daily_household(
        api_database_url, cleanup_households, daily="0.10", monthly="0.10"
    )
    await _spent_at(
        api_database_url, household, "0.09", _amsterdam_midnight() + timedelta(seconds=1)
    )

    with pytest.raises(HouseholdBudgetExhausted) as refused:
        await _reserve(household, 0.05)

    assert refused.value.period == "month"
    assert "for this month" in str(refused.value)


async def test_two_calls_at_the_daily_margin_let_exactly_one_through(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """The daily sum is read under the ledger's lock, as the month's is."""
    household = await _daily_household(api_database_url, cleanup_households, daily="0.10")
    await _spent_at(
        api_database_url, household, "0.04", _amsterdam_midnight() + timedelta(seconds=1)
    )

    waiting, (first, second) = await _race_two_reservations(household, 0.05)

    assert waiting
    assert isinstance(first, int)
    assert isinstance(second, HouseholdBudgetExhausted) and second.period == "day"


async def test_an_ask_call_over_the_daily_cap_is_never_made(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    """Through the metered client Ask uses: refused before the model is called."""
    household = await _daily_household(api_database_url, cleanup_households, daily="0.10")
    await _spent_at(
        api_database_url, household, "0.10", _amsterdam_midnight() + timedelta(seconds=1)
    )
    fake = _FakeClient()

    with pytest.raises(HouseholdBudgetExhausted) as refused:
        await MeteredClient(fake, Meter(Surface.ASK, household_id=household)).messages.create(
            **_request()
        )

    assert fake.calls == []
    assert "AI budget for today" in str(refused.value)


#: ``(moment in UTC, when its Amsterdam day starts and when the next one starts, in
#: UTC)``: an ordinary winter and summer day, and the four clock-change days of
#: 2026 and 2027, which last 23 hours (March) or 25 (October). Twenty-four hours
#: after the day's start, or the moment's own offset applied to midnight, gets
#: each clock-change day wrong.
SPEND_DAY_SPANS: list[tuple[str, str, str]] = [
    ("2026-01-15 23:30:00+00", "2026-01-15 23:00+00", "2026-01-16 23:00+00"),
    ("2026-07-15 21:59:59+00", "2026-07-14 22:00+00", "2026-07-15 22:00+00"),
    ("2026-03-29 21:30:00+00", "2026-03-28 23:00+00", "2026-03-29 22:00+00"),
    ("2026-10-25 22:30:00+00", "2026-10-24 22:00+00", "2026-10-25 23:00+00"),
    ("2027-03-28 00:30:00+00", "2027-03-27 23:00+00", "2027-03-28 22:00+00"),
    ("2027-03-28 21:59:59+00", "2027-03-27 23:00+00", "2027-03-28 22:00+00"),
    ("2027-10-30 22:00:00+00", "2027-10-30 22:00+00", "2027-10-31 23:00+00"),
    ("2027-10-31 22:59:59+00", "2027-10-30 22:00+00", "2027-10-31 23:00+00"),
]


@pytest.mark.parametrize(("moment", "starts", "ends"), SPEND_DAY_SPANS)
def test_the_cap_s_day_starts_at_midnight_in_amsterdam(moment: str, starts: str, ends: str) -> None:
    now = datetime.fromisoformat(moment)
    start = metering.day_start(now)
    following = metering.next_day_start(now)
    assert (start.hour, start.minute, start.second) == (0, 0, 0)
    assert (following.hour, following.minute, following.second) == (0, 0, 0)
    assert start.astimezone(UTC) == datetime.fromisoformat(starts)
    assert following.astimezone(UTC) == datetime.fromisoformat(ends)
    assert start <= now < following


@pytest.mark.parametrize(
    "moment", sorted({moment for moment, _ in SPEND_DAYS} | {m for m, _, _ in SPEND_DAY_SPANS})
)
async def test_the_cap_s_day_is_the_daily_budgets_day(api_database_url: str, moment: str) -> None:
    """``day_start`` (the refusal's reset time) and ``llm_spend_day_start`` (the sums) agree."""
    at = datetime.fromisoformat(moment)
    [(database,)] = await _owner(api_database_url, "SELECT llm_spend_day_start(:m)", m=at)
    assert metering.day_start(at) == database


@pytest.mark.parametrize(
    ("now", "yesterday", "today"),
    [
        # 28 March 2027, 23 hours: the day starts at 23:00 UTC (CET), and now is CEST.
        ("2027-03-28 21:30:00+00", "2027-03-27 22:59:59+00", "2027-03-27 23:00:01+00"),
        # 25 October 2026, 25 hours: the day starts at 22:00 UTC (CEST), and now is CET.
        ("2026-10-25 22:30:00+00", "2026-10-24 21:59:59+00", "2026-10-24 22:00:01+00"),
    ],
)
async def test_the_day_to_date_counts_from_midnight_in_amsterdam_on_a_clock_change(
    api_database_url: str, cleanup_households: list[int], now: str, yesterday: str, today: str
) -> None:
    """At a moment late on a clock-change day, the sum starts at that day's midnight.

    Now's own offset differs from midnight's, so a start built from now's offset
    lands an hour off and counts the first row or drops the second.
    """
    household = await _daily_household(api_database_url, cleanup_households, daily="2.00")
    await _spent_at(api_database_url, household, "1000", datetime.fromisoformat(yesterday))
    await _spent_at(api_database_url, household, "0.125", datetime.fromisoformat(today))
    async with household_session(household) as session:
        spent = await metering.day_to_date_usd(session, household, now=datetime.fromisoformat(now))
    assert spent == pytest.approx(0.125)


async def test_the_daily_cap_is_read_from_the_household(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    capped = await _daily_household(api_database_url, cleanup_households, daily="2.00")
    uncapped = await _daily_household(api_database_url, cleanup_households, daily=None)
    async with household_session(capped) as session:
        assert await metering.daily_cap_usd(session, capped) == 2.0
    async with household_session(uncapped) as session:
        assert await metering.daily_cap_usd(session, uncapped) is None


def test_the_monthly_refusal_reads_as_before() -> None:
    """``period`` defaults to the month, whose message, detail and notice are unchanged."""
    refusal = HouseholdBudgetExhausted(1, 5.01, 5.0)
    assert refusal.period == "month"
    assert str(refusal) == (
        "This household has used its AI budget for this month ($5.01 of $5.00). "
        "It starts again on the 1st; the operator can raise it."
    )
    assert refusal.skip_detail() == {
        "reason": "household_budget",
        "spent_usd": 5.01,
        "cap_usd": 5.0,
    }
    assert refusal.resets_on == metering.next_month_start()


def test_the_daily_refusal_names_today_and_the_reset() -> None:
    refusal = HouseholdBudgetExhausted(7, 1.99, 2.0, period="day")
    assert "this month" not in str(refusal)
    assert refusal.skip_detail() == {
        "reason": "household_budget",
        "spent_usd": 1.99,
        "cap_usd": 2.0,
        "period": "day",
    }
    assert refusal.resets_on == metering.next_day_start()
    notice = refusal.notice()
    assert "daily AI budget" in notice
    assert f"{metering.next_day_start():%Y-%m-%d %H:%M} (Amsterdam time)" in notice
    assert "daily_ai_cap_usd" in notice


# ------------------------------------------------------- who the call is for
#
# The LLM gateway attributes each call to a person from the Messages API's own
# ``metadata.user_id`` (docs/llm-backends.md §9.7). It is an opaque id, never a
# name or an address, and ``demo`` for the public demo's accounts.


def _recording_transport(bodies: list[dict[str, Any]]) -> httpx.MockTransport:
    """Answers every request with a billed message, keeping each request's JSON body."""

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={**_BILLED_BUT_UNPARSEABLE, "content": [{"type": "text", "text": "ok"}]},
        )

    return httpx.MockTransport(handler)


def test_a_person_is_sent_as_their_user_id_and_a_demo_account_as_demo() -> None:
    assert metering.llm_user_id(42) == "42"
    assert metering.llm_user_id(42, is_demo=True) == "demo"
    assert metering.llm_user_id(None) is None


async def test_a_call_for_a_person_carries_their_id_on_the_wire(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    bodies: list[dict[str, Any]] = []
    inner = metering.new_anthropic_client("test-key", transport=_recording_transport(bodies))
    meter = Meter(Surface.ASK, household_id=household, llm_user=metering.llm_user_id(42))
    client = MeteredClient(inner, meter)

    await client.messages.create(**_request())
    await client.for_surface(Surface.ASK_TITLE).messages.create(**_request())
    await inner.close()

    assert [body.get("metadata") for body in bodies] == [{"user_id": "42"}, {"user_id": "42"}]


async def test_a_demo_accounts_call_carries_demo_on_the_wire(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    bodies: list[dict[str, Any]] = []
    inner = metering.new_anthropic_client("test-key", transport=_recording_transport(bodies))
    meter = Meter(
        Surface.ASK, household_id=household, llm_user=metering.llm_user_id(7, is_demo=True)
    )

    await MeteredClient(inner, meter).messages.create(**_request())
    await inner.close()

    assert [body.get("metadata") for body in bodies] == [{"user_id": "demo"}]


async def test_a_call_for_no_person_carries_no_metadata(
    api_database_url: str, cleanup_households: list[int]
) -> None:
    household = await _household(api_database_url, cleanup_households, cap="1.00")
    bodies: list[dict[str, Any]] = []
    inner = metering.new_anthropic_client("test-key", transport=_recording_transport(bodies))
    meter = Meter(Surface.EMAIL_LABEL, household_id=household)

    await MeteredClient(inner, meter).messages.create(**_request())
    await inner.close()

    assert len(bodies) == 1
    assert "metadata" not in bodies[0]


def test_the_id_on_the_meter_does_not_change_the_ledgers_user() -> None:
    """The ledger's ``user_id`` stays "the person who asked" (§9.1): a document's
    uploader is sent to the gateway without being written as the asker."""
    meter = Meter(Surface.EXTRACTION, household_id=1, llm_user="5")
    assert meter.user_id is None
