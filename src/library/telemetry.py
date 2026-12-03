"""OpenTelemetry metrics for the LLM surface: Ask turns and MCP tool calls.

WHAT THIS IS FOR
----------------
Ask's cost and behaviour were, until now, only visible by querying `ask_turns`
after the fact. That is fine for archaeology and useless for "is it behaving
right now" — and it could not answer the two questions that actually came up:
*is the prompt cache hitting?* and *did enabling adaptive thinking change what a
turn costs?* Both were answered once, by hand, on a sample of one.

A QUICK MAP OF THE OTel PIECES, since they are easy to conflate
---------------------------------------------------------------
    Instrument  — the thing you call: `counter.add(5, {...})`.
    Meter       — makes instruments. Namespaced ("library.ask").
    Reader      — decides WHEN measurements leave: on scrape (pull), or on a
                  timer (push).
    Exporter    — decides WHERE and in what wire format.
    MeterProvider — owns the readers and hands out meters.

So one provider can carry several readers at once, which is exactly what is
wanted here: Prometheus **pulls** from `GET /metrics`, and an OTLP exporter can
simultaneously **push** to a collector. Same instruments, same measurements, two
destinations, no double-counting — each reader gets its own view of the stream.

WHY METRICS AND NOT TRACES
--------------------------
The questions above are aggregate ones ("what is the cache hit rate this week").
Traces answer per-request questions and cost far more to store. Metrics first;
traces are a later decision, not a prerequisite.

CARDINALITY — the one way to hurt yourself with this file
---------------------------------------------------------
Every distinct combination of attribute values becomes a separate time series in
Prometheus. `backend` (2) x `model` (a handful) x `kind` (4) is fine. Adding
`thread_id`, `question`, or a user identifier would create an unbounded number
of series and eventually take the metrics store down. **Attributes here are
low-cardinality by construction, and any new one must be argued for.**

PRIVACY
-------
Nothing in this module records question text, answer text, document content, or
document identifiers. Ask prompts contain the user's archive, and this app's
stated contract is that document text does not leave the host. Metrics are
counts, sums and durations only. Keep it that way.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from opentelemetry import metrics
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource

from library.tenancy import install_household_log_filter

logger = logging.getLogger(__name__)

_METER_NAME = "library.ask"

# Set once by `configure_telemetry`.
#
# We keep our OWN reference rather than relying solely on OTel's global. The
# global `set_meter_provider` is one-shot per process — a second call logs
# "Overriding of current MeterProvider is not allowed" and is ignored — so any
# component that configures OTel before us would permanently capture our
# instruments. Holding the provider here means this module's metrics behave the
# same whoever else is in the process, and it is what makes the exposition
# testable at all. The global is still set, best-effort, so third-party
# instrumentation lands in the same place.
_configured = False
_provider: MeterProvider | None = None


def configure_telemetry(
    *,
    service_name: str,
    service_version: str,
    prometheus_enabled: bool,
    otlp_endpoint: str | None,
    otlp_headers: str | None = None,
    export_interval_ms: int = 60_000,
) -> None:
    """Install the global MeterProvider. Safe to call twice; the second is a no-op.

    Both exporters are optional. With neither enabled the instruments below
    still exist and still accept measurements — they simply go nowhere. That is
    deliberate: instrumentation must never be conditional on configuration, or
    the call sites grow `if telemetry_enabled` branches and the code that runs
    in production stops being the code that runs in tests.
    """
    global _configured, _provider
    if _configured:
        return

    readers: list[Any] = []

    if prometheus_enabled:
        # Pull-based: this reader keeps the latest values in memory and the
        # /metrics route renders them when Prometheus scrapes. No timer.
        from opentelemetry.exporter.prometheus import PrometheusMetricReader

        # scope_info_enabled=False: since exporter 0.66 the default adds
        # otel_scope_name/version/schema_url labels to every series, which
        # would change the label sets docs/observability.md promises (and
        # start new series on every dashboard). Keep the labels we chose.
        readers.append(PrometheusMetricReader(scope_info_enabled=False))

    if otlp_endpoint:
        # Push-based: a timer flushes to the collector every interval.
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

        headers = _parse_otlp_headers(otlp_headers)
        readers.append(
            PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=otlp_endpoint, headers=headers or None),
                export_interval_millis=export_interval_ms,
            )
        )

    if not readers:
        logger.info("telemetry: no exporter configured; metrics are recorded but not exported")

    _provider = MeterProvider(
        resource=Resource.create(
            {"service.name": service_name, "service.version": service_version}
        ),
        metric_readers=readers,
    )
    # Best-effort: warns and no-ops if something already claimed the global.
    # Our own instruments do not depend on this succeeding.
    metrics.set_meter_provider(_provider)
    _configured = True
    logger.info(
        "telemetry configured: prometheus=%s otlp=%s",
        prometheus_enabled,
        otlp_endpoint or "off",
    )


def _parse_otlp_headers(raw: str | None) -> dict[str, str]:
    """`"k=v,k2=v2"` -> dict, the format the OTEL_EXPORTER_OTLP_HEADERS spec uses.

    Malformed pairs are skipped rather than raised: a typo in an auth header
    should degrade telemetry, never stop the app from serving documents.
    """
    if not raw:
        return {}
    out: dict[str, str] = {}
    for pair in raw.split(","):
        key, sep, value = pair.partition("=")
        if sep and key.strip():
            out[key.strip()] = value.strip()
    return out


def _meter(name: str = _METER_NAME) -> metrics.Meter:
    """Our provider when we have one, else the global (a no-op if unconfigured)."""
    if _provider is not None:
        return _provider.get_meter(name)
    return metrics.get_meter(name)


# --- Instruments ------------------------------------------------------------
#
# Created lazily on first use so that importing this module has no side effects
# and so they bind to whatever provider `configure_telemetry` installed. The
# OTel API returns no-op instruments when no provider is set, which is what
# makes the "always instrument, never branch" rule above safe.

_instruments: dict[str, Any] = {}


def _counter(name: str, unit: str, description: str, *, meter: str = _METER_NAME) -> Any:
    if name not in _instruments:
        _instruments[name] = _meter(meter).create_counter(name, unit=unit, description=description)
    return _instruments[name]


def _histogram(
    name: str,
    unit: str,
    description: str,
    *,
    meter: str = _METER_NAME,
    buckets: Sequence[float] | None = None,
) -> Any:
    if name not in _instruments:
        _instruments[name] = _meter(meter).create_histogram(
            name,
            unit=unit,
            description=description,
            explicit_bucket_boundaries_advisory=buckets,
        )
    return _instruments[name]


def record_tokens(
    *,
    backend: str,
    model: str,
    fresh: int,
    cache_read: int,
    cache_write: int,
    output: int,
) -> None:
    """Token usage split by kind.

    `kind` is the attribute that earns this metric its keep: `cache_read` vs
    `fresh` is the prompt cache working or not, and that ratio was previously
    unobservable — the number was measured once by hand and never again.
    """
    counter = _counter("library.ask.tokens", "{token}", "Tokens consumed by an Ask turn")
    base = {"backend": backend, "model": model}
    for kind, value in (
        ("fresh", fresh),
        ("cache_read", cache_read),
        ("cache_write", cache_write),
        ("output", output),
    ):
        if value:
            counter.add(value, {**base, "kind": kind})


def record_cost(*, backend: str, model: str, usd: float) -> None:
    """Estimated spend. On the subscription backend this is notional — that path
    is not metered — so `backend` is not decoration, it changes what the number
    means."""
    if usd:
        _counter("library.ask.cost", "USD", "Estimated cost of an Ask turn").add(
            usd, {"backend": backend, "model": model}
        )


def record_turn(
    *,
    backend: str,
    model: str,
    duration_s: float,
    tool_calls: int,
    citations: int,
    outcome: str,
) -> None:
    """Shape of one completed turn.

    `tool_calls` exists to answer a specific open question: the loop's ceiling
    was raised from 4 to 8, and nothing shows whether the extra headroom is used
    or whether turns are still bunched at the old limit.
    """
    attrs = {"backend": backend, "model": model, "outcome": outcome}
    _counter("library.ask.turns", "{turn}", "Completed Ask turns").add(1, attrs)
    _histogram("library.ask.duration", "s", "Wall-clock time of an Ask turn").record(
        duration_s, attrs
    )
    _histogram(
        "library.ask.tool_calls", "{call}", "Tool-loop iterations used by an Ask turn"
    ).record(tool_calls, attrs)
    _histogram("library.ask.citations", "{citation}", "Citations returned by an Ask turn").record(
        citations, attrs
    )


# Tokens per model call. A locked-down call sits in the low thousands; the CLI's
# unrestricted tool list once pushed it past 100k (docs/llm-backends.md §3).
_CALL_SIZE_BUCKETS = (500, 1_000, 2_000, 5_000, 10_000, 20_000, 50_000, 100_000, 200_000)


def record_call_size(*, backend: str, model: str, input_tokens: int, model_calls: int) -> None:
    """Average input tokens per model request in one turn.

    Watches the fixed cost every call carries: if it grows (a CLI upgrade that
    offers more tools, a prompt that balloons), the median moves with it. A turn
    with no model call records nothing.
    """
    if model_calls <= 0:
        return
    _histogram(
        "library.ask.input_tokens_per_call",
        "{token}",
        "Input tokens per model call in an Ask turn",
        buckets=_CALL_SIZE_BUCKETS,
    ).record(input_tokens / model_calls, {"backend": backend, "model": model})


def record_error(*, backend: str, kind: str) -> None:
    """Failures by category — currently only visible by grepping container logs.

    `kind` is a short closed-vocabulary slug (`subscription_auth`, `no_api_key`,
    `turn_limit`, `upstream`), never an exception message: messages are
    unbounded and would blow up cardinality.
    """
    _counter("library.ask.errors", "{error}", "Failed Ask turns by category").add(
        1, {"backend": backend, "kind": kind}
    )


#: The MCP tool server's meter scope (OTLP only; Prometheus names ignore it).
_MCP_METER_NAME = "library.mcp"

#: Seconds. The SDK's default boundaries (0, 5, 10, 25 … 10000) are sized for
#: milliseconds, which would put every tool call — tens of milliseconds to a
#: few seconds — into the first bucket and make latency unreadable.
_MCP_DURATION_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)


def record_mcp_call(tool: str, outcome: str, duration_s: float) -> None:
    """One MCP ``tools/call``: a count and a duration, by tool and outcome.

    ``outcome`` is ``ok``, ``tool_error`` (refused with a message written for
    the model: not found, bad arguments, a stale preview) or ``error`` (an
    unexpected exception, masked before it reached the client). ``tool`` must
    be one of the server's own tool names, never a client-supplied string:
    the caller maps unknown names to one placeholder, since a client can send
    anything and each distinct value is a new series. No user, argument or
    result is recorded.
    """
    attrs = {"tool": tool, "outcome": outcome}
    _counter("library.mcp.calls", "{call}", "MCP tool calls", meter=_MCP_METER_NAME).add(1, attrs)
    _histogram(
        "library.mcp.duration",
        "s",
        "Wall-clock time of an MCP tool call",
        meter=_MCP_METER_NAME,
        buckets=_MCP_DURATION_BUCKETS,
    ).record(duration_s, attrs)


def observe_claude_credentials(read_status: Callable[[], str | None]) -> None:
    """Gauge ``library_claude_credentials_healthy``: 1 while the subscription
    credentials are ``healthy``, 0 when a human must log in again, and no
    series at all when OAuth is not in use.

    ``read_status`` runs on every scrape, so the value is never older than the
    scrape itself — it reads a small file, no network. A read that raises
    yields no series rather than breaking the scrape: the alert treats a
    missing series as firing, so the failure still pages.

    Grafana's "Library Ask: Claude login needs renewing" rule reads this
    series (docs/llm-backends.md §5.3).
    """
    name = "library.claude_credentials.healthy"
    if name in _instruments:
        return

    def callback(_options: CallbackOptions) -> Iterable[Observation]:
        try:
            status = read_status()
        except Exception:
            logger.warning("credential health read failed during scrape", exc_info=True)
            return []
        if status is None:
            return []
        return [Observation(1 if status == "healthy" else 0)]

    _instruments[name] = _meter().create_observable_gauge(
        name,
        callbacks=[callback],
        description="1 while Claude subscription credentials are usable, 0 when a login is needed",
    )


@contextmanager
def timed() -> Iterator[dict[str, float]]:
    """Wall-clock timer. Yields a dict that gains `elapsed` on exit.

    A context manager rather than a decorator because the call site needs the
    duration *and* several other values (tokens, tool calls) to record together.
    """
    started = time.perf_counter()
    box: dict[str, float] = {}
    try:
        yield box
    finally:
        box["elapsed"] = time.perf_counter() - started


#: The log line format of the api and the worker. ``household`` is the
#: household the line was logged in, or ``-`` (``library.tenancy``).
LOG_FORMAT: str = "%(asctime)s %(levelname)s %(name)s household=%(household_id)s %(message)s"


def configure_logging(level: int) -> None:
    """Give the root logger a handler in :data:`LOG_FORMAT`, at ``level``.

    ``logging.basicConfig`` does nothing when the root logger already has a
    handler. Either way, every root handler then gets the household filter,
    which :data:`LOG_FORMAT` needs.
    """
    logging.basicConfig(level=level, format=LOG_FORMAT)
    install_household_log_filter(logging.getLogger().handlers)
