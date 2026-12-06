"""The one place a model is called from: each call reserved, then settled or released.

See docs/llm-backends.md §9.

Every model call goes through this module, on either backend:

* the API key: :func:`metered_client` yields a :class:`MeteredClient` whose
  ``messages.create`` and ``messages.parse`` meter the real client's;
* the subscription: :func:`agent_query` wraps the Agent SDK's ``query()``,
  which ``library.llm.subscription`` calls through it.

Nothing else constructs an Anthropic client or calls ``query()``
(``tests/test_every_llm_call_site_metered.py``).

**One call.** :func:`reserve` takes ``pg_advisory_xact_lock(LEDGER_KEY,
household)``, adds the household's month to date (settled cost plus open
reservations) to an estimate of this call, and raises
:class:`HouseholdBudgetExhausted` over the cap, before the model is called. A
household with a daily cap (``households.daily_ai_cap_usd``, null for most) is
checked against its day to date the same way, under the same lock.
Otherwise it writes a ``reserved`` row of ``llm_spend`` and commits it, so other
workers see it. The call is made; :func:`settle` prices its ``usage`` and marks
the row ``settled``, or :func:`release` marks it ``released`` when the call
failed with no answer. An answer with no ``usage`` is charged its estimate
(:func:`settle_at_estimate`). The ledger is written in sessions of its own,
never the caller's, so its commits do not commit the caller's work, and each
write is shielded from cancellation (:func:`_durably`): a request whose client
went away, or a worker shutting down, still leaves its row settled or released.

**Settled before the parse.** ``messages.parse`` validates the answer inside
the SDK, so a billed answer that fails validation raises before the caller
sees its ``usage``. The HTTP client's response hook reads ``usage`` from the
response body first (:func:`_capture_usage`), and a call that raises after a
response was captured is settled, not released.

**The calendar.** The household's month, the household's day and the
instance's day start at midnight in Amsterdam (:data:`SPEND_TIME_ZONE`), for
every household. Both days are bounded by ``llm_spend_day_start`` (migration
0092), so the daily cap and the daily budgets cannot disagree on when today began.

**The subscription** is metered the same way, for the API-equivalent cost of
its tokens (docs/llm-backends.md §3.3).

**How long a call can take.** An API call has :data:`API_TIMEOUT_S` per
attempt and :data:`API_MAX_RETRIES` retries; a subscription run is stopped
after :data:`AGENT_RUN_TIMEOUT`. A reservation older than
:data:`RESERVATION_TTL`, which outlasts both, belongs to a call that died with
its worker: :func:`settle_stale_reservations` (the periodic task
``sweep_llm_reservations``) charges it its estimate, since the call may well
have been billed. A late answer still settles it at its real cost.
"""

import asyncio
import base64
import binascii
import enum
import logging
import math
from collections.abc import AsyncIterator, Coroutine, Iterable, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final, Literal, cast
from zoneinfo import ZoneInfo

import anyio
import httpx
import pypdfium2 as pdfium
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient
from anthropic.types import Message, ParsedMessage
from claude_agent_sdk import ClaudeAgentOptions, query
from claude_agent_sdk.types import AssistantMessage, ResultMessage
from claude_agent_sdk.types import Message as AgentMessage
from sqlalchemy import DateTime, case, func, literal, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from library.config import Settings, get_settings
from library.extraction.pricing import estimate_cost_usd
from library.models import Household, LlmBackendName, LlmSpend, SpendStatus
from library.tenancy import (
    household_session,
    lock_in_household,
    require_household,
    system_session,
)

logger = logging.getLogger(__name__)

#: ``pg_advisory_xact_lock(LEDGER_KEY, household)``: one household's
#: reservations are made one at a time, and other households' never wait.
LEDGER_KEY: Final[int] = 0x4C49_424C  # "LIBL"

#: One API attempt's timeout, in seconds (the SDK's own default, set here so the
#: TTL below can be derived from it), and how many times the SDK retries.
API_TIMEOUT_S: Final[float] = 600.0
API_MAX_RETRIES: Final[int] = 2
#: The SDK's back-off between retries is at most 8 s each; this covers it.
API_RETRY_ALLOWANCE: Final[timedelta] = timedelta(minutes=1)
#: The longest an API call can run: every attempt at its full timeout.
API_CALL_BOUND: Final[timedelta] = (
    timedelta(seconds=API_TIMEOUT_S * (API_MAX_RETRIES + 1)) + API_RETRY_ALLOWANCE
)
#: A subscription run (every turn of it) is stopped after this.
AGENT_RUN_TIMEOUT: Final[timedelta] = timedelta(minutes=20)
#: A reservation older than this belongs to a call that died with its worker:
#: it outlasts the longest call of either backend, with a margin.
RESERVATION_TTL: Final[timedelta] = max(API_CALL_BOUND, AGENT_RUN_TIMEOUT) + timedelta(minutes=5)

#: The estimate's tokens for one image, for each page of a PDF (its text and
#: its page image), and for a PDF whose pages cannot be counted.
IMAGE_TOKENS: Final[int] = 1_600
PDF_PAGE_TOKENS: Final[int] = 3_000
DOCUMENT_TOKENS: Final[int] = 5_000
#: Characters of text per token, for the estimate.
CHARS_PER_TOKEN: Final[int] = 4
#: The output an Agent SDK run is assumed to write, for its estimate: it takes no ``max_tokens``.
AGENT_OUTPUT_TOKENS: Final[int] = 4_096

_USD = Decimal("0.000001")


class Surface(enum.StrEnum):
    """What a model call is for (``llm_spend.surface``, docs/llm-backends.md §9.1)."""

    EXTRACTION = "extraction"
    EXTRACTION_REPAIR = "extraction_repair"
    MARKDOWN = "markdown"
    FACET_LABEL = "facet_label"
    MATTER_CLASSIFIER = "matter_classifier"
    EMAIL_LABEL = "email_label"
    CHART_DRAFT = "chart_draft"
    AMOUNT_BACKFILL = "amount_backfill"
    ASK = "ask"
    ASK_TITLE = "ask_title"
    #: The evaluation commands: no household, no cap.
    EVAL = "eval"


#: Which of a household's caps refused a call: its month's or its day's.
CapPeriod = Literal["month", "day"]


class HouseholdBudgetExhausted(Exception):
    """The household's month (or day) of AI spend has reached its cap; the model was not called.

    ``period`` says which cap: ``"month"`` (``households.monthly_ai_cap_usd``,
    the default) or ``"day"`` (``households.daily_ai_cap_usd``). The message,
    which the API answers with and Ask shows as written, names the period and
    when it starts again.
    """

    #: The ``code`` of the ``429`` the API answers with.
    code: Final[str] = "household_ai_budget_exhausted"

    def __init__(
        self,
        household_id: int,
        spent_usd: float,
        cap_usd: float,
        *,
        period: CapPeriod = "month",
    ) -> None:
        self.household_id = household_id
        self.spent_usd = spent_usd
        self.cap_usd = cap_usd
        self.period: CapPeriod = period
        if period == "day":
            message = (
                f"This household has used its AI budget for today "
                f"(${spent_usd:.2f} of ${cap_usd:.2f}). It starts again at midnight, "
                "Amsterdam time; the operator can raise it."
            )
        else:
            message = (
                f"This household has used its AI budget for this month "
                f"(${spent_usd:.2f} of ${cap_usd:.2f}). It starts again on the 1st; "
                "the operator can raise it."
            )
        super().__init__(message)

    def skip_detail(self) -> dict[str, Any]:
        """The detail of the ``*_skipped`` event a background stage records for it.

        A daily refusal adds ``period``; the month's detail is as it always was.
        """
        detail: dict[str, Any] = {
            "reason": "household_budget",
            "spent_usd": self.spent_usd,
            "cap_usd": self.cap_usd,
        }
        if self.period == "day":
            detail["period"] = "day"
        return detail

    @property
    def resets_on(self) -> datetime:
        """When the refusing cap's period restarts: the next midnight in Amsterdam
        for the day, midnight on the 1st of next month for the month."""
        return next_day_start() if self.period == "day" else next_month_start()

    def notice(self) -> str:
        """One line for an operator's log or terminal: the cap, the spend and the reset."""
        if self.period == "day":
            return (
                f"household {self.household_id} has used its daily AI budget "
                f"(${self.spent_usd:.2f} of ${self.cap_usd:.2f}); it starts again at "
                f"{self.resets_on:%Y-%m-%d %H:%M} (Amsterdam time), or the operator can "
                f"raise it in households.daily_ai_cap_usd"
            )
        return (
            f"household {self.household_id} has used its AI budget for this month "
            f"(${self.spent_usd:.2f} of ${self.cap_usd:.2f}); it starts again on "
            f"{self.resets_on:%Y-%m-%d} (Amsterdam time), or the operator can raise it with "
            f"PATCH /api/admin/households/{self.household_id}/ai-cap"
        )


#: The user id a public-demo account's calls carry (docs/llm-backends.md §9.7).
DEMO_LLM_USER: Final[str] = "demo"


def llm_user_id(user_id: int | None, *, is_demo: bool = False) -> str | None:
    """The opaque id a call for this user carries as ``metadata.user_id``.

    The user's database id as a string, :data:`DEMO_LLM_USER` for a demo
    account, ``None`` for no user. Never a name or an address: Anthropic asks
    for no personal information there (docs/llm-backends.md §9.7).
    """
    if is_demo:
        return DEMO_LLM_USER
    return None if user_id is None else str(user_id)


@dataclass(frozen=True)
class Meter:
    """Who a model call is for: its surface, household, user and document.

    ``household_id`` ``None`` means the household worked in when the call is
    made (``tenancy.require_household``). The ``eval`` surface has no
    household. ``recorded=False`` writes no ledger row, and is allowed only for
    ``eval`` with no database at hand (``scripts/record_golden_extractions.py``).

    ``user_id`` is the ledger's: the person who asked, ``None`` for a
    background stage. ``llm_user`` is what an API call sends as
    ``metadata.user_id`` (:func:`llm_user_id`): the asker's id, ``demo`` for a
    demo account, the uploader's for a document's background stage, and
    ``None`` (no metadata) when no person is behind the call.
    """

    surface: Surface
    household_id: int | None = None
    user_id: int | None = None
    document_id: int | None = None
    recorded: bool = True
    llm_user: str | None = None

    def __post_init__(self) -> None:
        if not self.recorded and self.surface is not Surface.EVAL:
            raise ValueError("only the eval surface may go unrecorded")

    def household(self) -> int | None:
        """The household the call is billed to; ``None`` only for ``eval``."""
        if self.surface is Surface.EVAL:
            return None
        return self.household_id if self.household_id is not None else require_household()


@dataclass(frozen=True)
class CallUsage:
    """One call's tokens, priced as the API's rate card does (docs/llm-backends.md §3.3).

    ``input_tokens`` is fresh input only; ``cache_write_tokens`` is every cache
    write, of which ``cache_write_1h_tokens`` went to the 1-hour cache.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cache_write_1h_tokens: int = 0

    @classmethod
    def of(cls, usage: Any) -> "CallUsage":
        """From a response's ``usage``: the SDK's object or the response body's mapping."""

        def read(source: Any, name: str) -> int:
            value = source.get(name) if isinstance(source, Mapping) else getattr(source, name, 0)
            return int(value or 0)

        by_ttl = (
            usage.get("cache_creation")
            if isinstance(usage, Mapping)
            else getattr(usage, "cache_creation", None)
        )
        return cls(
            input_tokens=read(usage, "input_tokens"),
            output_tokens=read(usage, "output_tokens"),
            cache_read_tokens=read(usage, "cache_read_input_tokens"),
            cache_write_tokens=read(usage, "cache_creation_input_tokens"),
            cache_write_1h_tokens=read(by_ttl, "ephemeral_1h_input_tokens") if by_ttl else 0,
        )

    def cost_usd(self, model: str) -> float:
        """Fresh input 1x, cache reads 0.1x, 5-minute cache writes 1.25x, 1-hour 2x."""
        write_1h = min(self.cache_write_1h_tokens, self.cache_write_tokens)
        billable = (
            self.input_tokens
            + round(self.cache_read_tokens * 0.1)
            + round((self.cache_write_tokens - write_1h) * 1.25)
            + write_1h * 2
        )
        return estimate_cost_usd(model, billable, self.output_tokens)


# ------------------------------------------------------------------ estimate


def _pdf_tokens(source: Any) -> int:
    """A base64 PDF's estimate from its page count; :data:`DOCUMENT_TOKENS` when unknown."""
    if not isinstance(source, Mapping) or source.get("media_type") != "application/pdf":
        return DOCUMENT_TOKENS
    try:
        raw = base64.b64decode(str(source.get("data", "")), validate=True)
        document = pdfium.PdfDocument(raw)
        try:
            pages = len(document)
        finally:
            document.close()
    except (binascii.Error, ValueError, pdfium.PdfiumError):
        return DOCUMENT_TOKENS
    return max(pages, 1) * PDF_PAGE_TOKENS


def _estimated_tokens(value: Any) -> int:
    if isinstance(value, str):
        return math.ceil(len(value) / CHARS_PER_TOKEN)
    if isinstance(value, Mapping):
        kind = value.get("type")
        if kind == "image":
            return IMAGE_TOKENS
        if kind == "document":
            return _pdf_tokens(value.get("source"))
        return sum(_estimated_tokens(item) for key, item in value.items() if key != "type")
    if isinstance(value, list | tuple):
        return sum(_estimated_tokens(item) for item in value)
    return 0


def estimate_usd(model: str, max_output_tokens: int, *parts: Any) -> float:
    """What a call may cost: ``max_output_tokens`` of output and the request's input.

    Text counts four characters a token; an image 1,600 tokens; a PDF 3,000 a
    page, or 5,000 when its pages cannot be counted.
    """
    return estimate_cost_usd(model, _estimated_tokens(list(parts)), max_output_tokens)


def agent_estimate_usd(meter: Meter, model: str, *parts: Any, turns: int = 1) -> float:
    """An Agent SDK run's estimate: each of its ``turns`` re-reads the input and writes
    :data:`AGENT_OUTPUT_TOKENS`.

    ``0`` for an unrecorded meter, which reserves nothing.
    """
    if not meter.recorded:
        return 0.0
    rounds = max(turns, 1)
    return estimate_cost_usd(
        model, _estimated_tokens(list(parts)) * rounds, AGENT_OUTPUT_TOKENS * rounds
    )


# -------------------------------------------------------------------- ledger


#: The instance's calendar for AI spend: the household cap's month here, and the
#: daily budgets' day in ``llm_spend_today`` (migration 0092), start at midnight
#: in this zone, for every household.
SPEND_TIME_ZONE: Final[ZoneInfo] = ZoneInfo("Europe/Amsterdam")


def month_start(now: datetime | None = None) -> datetime:
    """Midnight in Amsterdam on the 1st of the month ``now`` is in there, time-zone aware.

    In Amsterdam's own zone, so ``%Y-%m`` names the Amsterdam month, and a
    comparison with a ``timestamptz`` column compares instants. Midnight on the
    1st is never in a clock change, which Amsterdam makes at 02:00 and 03:00.
    """
    moment = (now or datetime.now(UTC)).astimezone(SPEND_TIME_ZONE)
    return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def next_month_start(now: datetime | None = None) -> datetime:
    """Midnight in Amsterdam on the 1st of the month after the one ``now`` is in there."""
    # Arithmetic on an aware datetime is on the wall clock, so the result is
    # midnight there whatever the offset; day 28 plus 4 is always next month.
    return (month_start(now).replace(day=28) + timedelta(days=4)).replace(day=1)


def day_start(now: datetime | None = None) -> datetime:
    """Midnight in Amsterdam on the day ``now`` is in there, time-zone aware.

    The day ``llm_spend_day_start`` (migration 0092) starts, which bounds the
    sums; this one names the reset in a refusal. Midnight is never in a clock
    change, which Amsterdam makes at 02:00 and 03:00.
    """
    moment = (now or datetime.now(UTC)).astimezone(SPEND_TIME_ZONE)
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def next_day_start(now: datetime | None = None) -> datetime:
    """Midnight in Amsterdam on the day after the one ``now`` is in there."""
    # Arithmetic on an aware datetime is on the wall clock, so a day is 23 or 25
    # hours long at a clock change, and the result is midnight there.
    return day_start(now) + timedelta(days=1)


#: What a row counts against the cap: a settled call's cost, an open reservation's estimate.
_CHARGED = case(
    (LlmSpend.status == SpendStatus.SETTLED.value, LlmSpend.cost_usd),
    (LlmSpend.status == SpendStatus.RESERVED.value, LlmSpend.reserved_usd),
    else_=Decimal(0),
)


async def cap_usd(session: AsyncSession, household_id: int) -> tuple[float, bool]:
    """The household's monthly cap, and whether it is the default setting's."""
    own = await session.scalar(
        select(Household.monthly_ai_cap_usd).where(Household.id == household_id)
    )
    if own is None:
        return get_settings().household_monthly_ai_cap_usd, True
    return float(own), False


async def month_to_date_usd(session: AsyncSession, household_id: int) -> float:
    """The household's spend this month: settled cost plus open reservations."""
    total = await session.scalar(
        select(func.coalesce(func.sum(_CHARGED), 0)).where(
            LlmSpend.household_id == household_id, LlmSpend.created_at >= month_start()
        )
    )
    return float(total or 0)


async def daily_cap_usd(session: AsyncSession, household_id: int) -> float | None:
    """The household's daily cap; ``None`` when it has none (most households)."""
    own = await session.scalar(
        select(Household.daily_ai_cap_usd).where(Household.id == household_id)
    )
    return None if own is None else float(own)


async def day_to_date_usd(
    session: AsyncSession, household_id: int, *, now: datetime | None = None
) -> float:
    """The household's spend today in Amsterdam: settled cost plus open reservations.

    The day starts at ``llm_spend_day_start`` of ``now`` (the database's
    ``now()`` when ``None``), the function the instance's daily budgets count
    from (migration 0092), so the two days are one.
    """
    at = func.now() if now is None else literal(now, DateTime(timezone=True))
    total = await session.scalar(
        select(func.coalesce(func.sum(_CHARGED), 0)).where(
            LlmSpend.household_id == household_id,
            LlmSpend.created_at >= func.llm_spend_day_start(at),
        )
    )
    return float(total or 0)


@dataclass(frozen=True)
class Reservation:
    """A ``reserved`` ledger row: settle or release it once the call is done."""

    id: int
    household_id: int | None
    model: str
    backend: LlmBackendName
    surface: Surface


async def reserve_in(
    session: AsyncSession,
    meter: Meter,
    household_id: int,
    *,
    model: str,
    backend: LlmBackendName,
    estimate: float,
) -> int:
    """Lock the household's ledger, check its cap and write the reservation; its id.

    Does not commit: the caller commits, which releases the lock. Raises
    :class:`HouseholdBudgetExhausted` when the month to date plus ``estimate``
    is over the monthly cap, or, for a household with a daily cap, when the
    day to date plus ``estimate`` is over that (``period="day"``). The month is
    checked first, so a household over both is told the longer wait.
    """
    await lock_in_household(session, LEDGER_KEY, household_id=household_id)
    cap, _ = await cap_usd(session, household_id)
    spent = await month_to_date_usd(session, household_id)
    if spent + estimate > cap:
        raise HouseholdBudgetExhausted(household_id, spent, cap)
    daily_cap = await daily_cap_usd(session, household_id)
    if daily_cap is not None:
        spent_today = await day_to_date_usd(session, household_id)
        if spent_today + estimate > daily_cap:
            raise HouseholdBudgetExhausted(household_id, spent_today, daily_cap, period="day")
    row = LlmSpend(
        household_id=household_id,
        user_id=meter.user_id,
        document_id=meter.document_id,
        surface=meter.surface.value,
        model=model,
        backend=backend.value,
        status=SpendStatus.RESERVED.value,
        reserved_usd=_usd(estimate),
    )
    session.add(row)
    await session.flush()
    return int(row.id)


@asynccontextmanager
async def _ledger_session(household_id: int | None) -> AsyncIterator[AsyncSession]:
    """A session that may write the household's rows: its own, or the system role's for ``eval``."""
    if household_id is None:
        async with system_session() as session:
            yield session
    else:
        async with household_session(household_id) as session:
            yield session


def _usd(value: float) -> Decimal:
    return Decimal(str(value)).quantize(_USD, rounding=ROUND_HALF_UP)


async def reserve(
    meter: Meter, *, model: str, backend: LlmBackendName, estimate: float
) -> Reservation | None:
    """Reserve ``estimate`` for one call, committed; ``None`` for an unrecorded meter.

    Raises :class:`HouseholdBudgetExhausted` before any model is called.
    """
    if not meter.recorded:
        return None
    household_id = meter.household()
    async with _ledger_session(household_id) as session:
        if household_id is None:
            row = LlmSpend(
                household_id=None,
                user_id=meter.user_id,
                document_id=meter.document_id,
                surface=meter.surface.value,
                model=model,
                backend=backend.value,
                status=SpendStatus.RESERVED.value,
                reserved_usd=_usd(estimate),
            )
            session.add(row)
            await session.flush()
            row_id = int(row.id)
        else:
            row_id = await reserve_in(
                session, meter, household_id, model=model, backend=backend, estimate=estimate
            )
        await session.commit()
    return Reservation(row_id, household_id, model, backend, meter.surface)


async def _durably(write: Coroutine[Any, Any, None]) -> None:
    """Run a ledger write to the end, whatever cancels the caller meanwhile.

    The write is its own task, awaited under a shielded anyio scope (a request
    whose client went away is cancelled through one) and through
    ``asyncio.shield`` (a worker shutting down cancels the task directly, maybe
    more than once). A cancellation that arrived during the write is raised
    once it is done, so the caller is still cancelled.
    """
    task = asyncio.ensure_future(write)
    cancelled = False
    with anyio.CancelScope(shield=True):
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                if task.cancelled():
                    break
                cancelled = True
    if cancelled:
        raise asyncio.CancelledError


async def _write_settled(reservation: Reservation, usage: CallUsage) -> None:
    try:
        cost = usage.cost_usd(reservation.model)
        async with _ledger_session(reservation.household_id) as session:
            await session.execute(
                update(LlmSpend)
                .where(LlmSpend.id == reservation.id)
                .values(
                    status=SpendStatus.SETTLED.value,
                    cost_usd=_usd(cost),
                    estimated=False,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_read_tokens=usage.cache_read_tokens,
                    cache_write_tokens=usage.cache_write_tokens,
                    finished_at=func.now(),
                )
            )
            await session.commit()
    except Exception:
        # The row stays reserved, and the sweep charges it its estimate.
        logger.exception("could not settle AI spend reservation %s", reservation.id)


async def settle(reservation: Reservation | None, usage: CallUsage) -> None:
    """Record what the call cost, even a reservation the sweep already charged.

    Logs, and never raises, when the ledger cannot be written: the row then
    stays ``reserved`` until the sweep charges it its estimate.
    """
    if reservation is not None:
        await _durably(_write_settled(reservation, usage))


async def _write_estimate(reservation: Reservation) -> None:
    try:
        async with _ledger_session(reservation.household_id) as session:
            await session.execute(
                update(LlmSpend)
                .where(
                    LlmSpend.id == reservation.id,
                    LlmSpend.status == SpendStatus.RESERVED.value,
                )
                .values(
                    status=SpendStatus.SETTLED.value,
                    cost_usd=LlmSpend.reserved_usd,
                    estimated=True,
                    finished_at=func.now(),
                )
            )
            await session.commit()
    except Exception:
        logger.exception("could not settle AI spend reservation %s", reservation.id)


async def settle_at_estimate(reservation: Reservation | None) -> None:
    """Charge a call that answered without a usage block its reservation's estimate.

    Logs a warning naming the surface and the row (no content), and marks the
    row ``estimated``.
    """
    if reservation is None:
        return
    logger.warning(
        "AI spend reservation %s (surface %s, model %s) got an answer with no usage: "
        "charged its estimate",
        reservation.id,
        reservation.surface.value,
        reservation.model,
    )
    await _durably(_write_estimate(reservation))


async def _write_released(reservation: Reservation) -> None:
    try:
        async with _ledger_session(reservation.household_id) as session:
            await session.execute(
                update(LlmSpend)
                .where(
                    LlmSpend.id == reservation.id,
                    LlmSpend.status == SpendStatus.RESERVED.value,
                )
                .values(status=SpendStatus.RELEASED.value, finished_at=func.now())
            )
            await session.commit()
    except Exception:
        logger.exception("could not release AI spend reservation %s", reservation.id)


async def release(reservation: Reservation | None) -> None:
    """Mark a call that got no answer as costing nothing. Logs, and never raises, on failure."""
    if reservation is not None:
        await _durably(_write_released(reservation))


async def settle_stale_reservations(now: datetime | None = None) -> int:
    """Charge each reservation older than :data:`RESERVATION_TTL` its estimate, in every household.

    Such a reservation belongs to a call that died with its worker, or whose
    settle could not be written: it may well have been billed, so it counts
    at its estimate (``estimated``), against the cap and the daily budgets.
    A late answer still settles it at its real cost (:func:`settle`).
    Returns how many were charged.
    """
    cutoff = (now or datetime.now(UTC)) - RESERVATION_TTL
    async with system_session() as session:
        result = await session.execute(
            update(LlmSpend)
            .where(
                LlmSpend.status == SpendStatus.RESERVED.value,
                LlmSpend.created_at < cutoff,
            )
            .values(
                status=SpendStatus.SETTLED.value,
                cost_usd=LlmSpend.reserved_usd,
                estimated=True,
                finished_at=func.now(),
            )
        )
        await session.commit()
    return int(cast(Any, result).rowcount or 0)


#: ``llm_spend_today(surfaces)``, migration 0057. ``CAST``, not ``::text[]``.
_TODAY = text("SELECT llm_spend_today(CAST(:surfaces AS text[]))")


async def instance_spend_today_usd(session: AsyncSession, surfaces: Iterable[Surface]) -> float:
    """Today's spend on ``surfaces`` in every household, settled plus reserved.

    For the instance's daily budgets, whose day starts at midnight in Amsterdam
    (:data:`SPEND_TIME_ZONE`, migration 0092). Reads through ``llm_spend_today``,
    so a household's session gets the instance's total without seeing any rows.
    """
    total = await session.scalar(_TODAY, {"surfaces": [surface.value for surface in surfaces]})
    return float(total or 0)


# --------------------------------------------------------------------- usage


@dataclass(frozen=True)
class SurfaceSpend:
    surface: str
    calls: int
    settled_usd: float
    reserved_usd: float


@dataclass(frozen=True)
class HouseholdSpend:
    """One household's month: what it spent, holds in reservations, and may spend."""

    household_id: int
    cap_usd: float
    cap_is_default: bool
    settled_usd: float
    reserved_usd: float
    by_surface: list[SurfaceSpend] = field(default_factory=list)

    @property
    def remaining_usd(self) -> float:
        return max(self.cap_usd - self.settled_usd - self.reserved_usd, 0.0)


def _sums() -> tuple[Any, Any, Any]:
    settled = func.coalesce(
        func.sum(case((LlmSpend.status == SpendStatus.SETTLED.value, LlmSpend.cost_usd))), 0
    )
    reserved = func.coalesce(
        func.sum(case((LlmSpend.status == SpendStatus.RESERVED.value, LlmSpend.reserved_usd))),
        0,
    )
    calls = func.count().filter(LlmSpend.status != SpendStatus.RELEASED.value)
    return settled, reserved, calls


async def household_spend(session: AsyncSession, household_id: int) -> HouseholdSpend:
    """The household's month so far, by surface. On its own session or a system one."""
    settled, reserved, calls = _sums()
    rows = (
        await session.execute(
            select(LlmSpend.surface, calls, settled, reserved)
            .where(LlmSpend.household_id == household_id, LlmSpend.created_at >= month_start())
            .group_by(LlmSpend.surface)
            .order_by(LlmSpend.surface)
        )
    ).all()
    by_surface = [
        SurfaceSpend(str(surface), int(count), float(paid), float(held))
        for surface, count, paid, held in rows
        if count
    ]
    cap, is_default = await cap_usd(session, household_id)
    return HouseholdSpend(
        household_id=household_id,
        cap_usd=cap,
        cap_is_default=is_default,
        settled_usd=sum(item.settled_usd for item in by_surface),
        reserved_usd=sum(item.reserved_usd for item in by_surface),
        by_surface=by_surface,
    )


# -------------------------------------------------------------- the API key


@dataclass
class _Captured:
    """The ``usage`` of the response the current call got, read before the SDK parses it."""

    usage: Mapping[str, Any] | None = None


_captured: ContextVar[_Captured | None] = ContextVar("llm_metering_captured", default=None)


async def _capture_usage(response: httpx.Response) -> None:
    """The HTTP client's response hook: keep a ``/v1/messages`` answer's ``usage``.

    Runs before the SDK reads the body, so a billed answer that then fails
    the SDK's validation still has its cost (:meth:`MeteredMessages._call`).
    """
    box = _captured.get()
    if box is None or response.status_code >= 400 or response.request.method != "POST":
        return
    if not response.request.url.path.endswith("/v1/messages"):
        return
    await response.aread()
    try:
        body = response.json()
    except ValueError:
        return
    usage = body.get("usage") if isinstance(body, dict) else None
    if isinstance(usage, Mapping):
        box.usage = usage


def new_anthropic_client(
    api_key: str,
    *,
    base_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncAnthropic:
    """The one construction of an Anthropic client: its HTTP client captures each answer's usage.

    Its timeout and retries are this module's, from which :data:`RESERVATION_TTL`
    is derived. ``base_url`` is ``LIBRARY_ANTHROPIC_BASE_URL`` (an
    Anthropic-compatible gateway); ``None`` leaves the SDK's default, Anthropic's
    own API. ``transport`` is for tests, which answer from a
    ``httpx.MockTransport``.
    """
    http_client = DefaultAsyncHttpxClient(
        event_hooks={"response": [_capture_usage]}, transport=transport
    )
    # base_url only when set: passing None would still be "unset" to the SDK,
    # but leaving it out keeps the default path byte-for-byte what it was.
    extra: dict[str, Any] = {"base_url": base_url} if base_url else {}
    return AsyncAnthropic(
        api_key=api_key,
        http_client=http_client,
        timeout=API_TIMEOUT_S,
        max_retries=API_MAX_RETRIES,
        **extra,
    )


class MeteredMessages:
    """``client.messages``, metered: ``create`` and ``parse`` as the SDK's take them."""

    def __init__(self, client: "MeteredClient") -> None:
        self._client = client

    async def create(self, **kwargs: Any) -> Message:
        return cast(Message, await self._call("create", kwargs))

    async def parse[T](self, *, output_format: type[T], **kwargs: Any) -> ParsedMessage[T]:
        return cast(
            "ParsedMessage[T]",
            await self._call("parse", {**kwargs, "output_format": output_format}),
        )

    async def _call(self, method: str, kwargs: dict[str, Any]) -> Any:
        llm_user = self._client.meter.llm_user
        if llm_user is not None and "metadata" not in kwargs:
            kwargs = {**kwargs, "metadata": {"user_id": llm_user}}
        model = str(kwargs["model"])
        estimate = estimate_usd(
            model,
            int(kwargs.get("max_tokens", 0)),
            kwargs.get("system"),
            kwargs.get("messages"),
            kwargs.get("tools"),
        )
        reservation = await reserve(
            self._client.meter, model=model, backend=LlmBackendName.API, estimate=estimate
        )
        box = _Captured()
        token = _captured.set(box)
        try:
            response = await getattr(self._client.inner.messages, method)(**kwargs)
        except BaseException:
            # A billed answer whose parsing failed still costs what it cost.
            if box.usage is not None:
                await settle(reservation, CallUsage.of(box.usage))
            else:
                await release(reservation)
            raise
        finally:
            _captured.reset(token)
        usage = getattr(response, "usage", None) or box.usage
        if usage is None:
            await settle_at_estimate(reservation)
        else:
            await settle(reservation, CallUsage.of(usage))
        return response


class MeteredClient:
    """An Anthropic client whose every call is reserved, settled or released under ``meter``."""

    def __init__(self, inner: Any, meter: Meter) -> None:
        #: The client the calls go to: an ``AsyncAnthropic``, or a test's fake.
        self.inner = inner
        self.meter = meter
        self.messages = MeteredMessages(self)

    def for_surface(self, surface: Surface) -> "MeteredClient":
        """The same client, billing ``surface`` (an Ask turn's title, say).

        An evaluation's client stays on ``eval``: its calls belong to no
        household, whatever they are for.
        """
        if self.meter.surface is Surface.EVAL:
            return self
        return MeteredClient(self.inner, replace(self.meter, surface=surface))


@asynccontextmanager
async def metered_client(
    settings: Settings, meter: Meter, *, api_key: str | None = None
) -> AsyncIterator[MeteredClient]:
    """A :class:`MeteredClient` on the API key (``settings``' unless ``api_key`` is given).

    Raises ``ValueError`` when there is no key: callers check for one first.
    """
    if api_key is None:
        if settings.anthropic_api_key is None:
            raise ValueError("no Anthropic API key is configured (LIBRARY_ANTHROPIC_API_KEY)")
        api_key = settings.anthropic_api_key.get_secret_value()
    async with new_anthropic_client(api_key=api_key, base_url=settings.anthropic_base_url) as inner:
        yield MeteredClient(inner, meter)


# ------------------------------------------------------------- subscription


def _turns_usage(messages: list[AgentMessage]) -> CallUsage | None:
    """The run's usage from its assistant messages, each API message counted once.

    ``None`` when none carries a usage. For a run that broke before its result
    message, which is what carries the run's total.
    """
    by_message: dict[str, Any] = {}
    for index, message in enumerate(messages):
        if isinstance(message, AssistantMessage) and message.usage:
            by_message[message.message_id or f"#{index}"] = message.usage
    if not by_message:
        return None
    calls = [CallUsage.of(usage) for usage in by_message.values()]
    return CallUsage(
        input_tokens=sum(call.input_tokens for call in calls),
        output_tokens=sum(call.output_tokens for call in calls),
        cache_read_tokens=sum(call.cache_read_tokens for call in calls),
        cache_write_tokens=sum(call.cache_write_tokens for call in calls),
        cache_write_1h_tokens=sum(call.cache_write_1h_tokens for call in calls),
    )


async def _finish_run(reservation: Reservation | None, messages: list[AgentMessage]) -> None:
    """Settle or release a run from what it yielded.

    From its result message's usage; else, when it broke after answering, from
    its turns' usage, or its estimate when those carry none; else (no answer at
    all) it is released.
    """
    result = next((m for m in messages if isinstance(m, ResultMessage)), None)
    if result is not None and result.usage:
        await settle(reservation, CallUsage.of(result.usage))
        return
    turns = _turns_usage(messages)
    if turns is not None:
        await settle(reservation, turns)
    elif result is not None or any(isinstance(m, AssistantMessage) for m in messages):
        await settle_at_estimate(reservation)
    else:
        await release(reservation)


async def agent_run(
    *,
    prompt: str | AsyncIterator[dict[str, Any]],
    options: ClaudeAgentOptions,
    meter: Meter,
    estimate: float,
) -> list[AgentMessage]:
    """The Agent SDK's ``query()``, metered and bounded; every message it yielded.

    Reserved before; settled once the run ends, for what its tokens would have
    cost on the API (docs/llm-backends.md §3.3). Stopped with ``TimeoutError``
    after :data:`AGENT_RUN_TIMEOUT`. A run that raises is settled from what it
    already answered (:func:`_finish_run`), or released when it answered
    nothing, and the error propagates.
    """
    model = str(options.model)
    reservation = await reserve(
        meter, model=model, backend=LlmBackendName.SUBSCRIPTION, estimate=estimate
    )
    messages: list[AgentMessage] = []
    try:
        with anyio.fail_after(AGENT_RUN_TIMEOUT.total_seconds()):
            async for message in query(prompt=prompt, options=options):
                messages.append(message)
    except BaseException:
        await _finish_run(reservation, messages)
        raise
    await _finish_run(reservation, messages)
    return messages
