"""Probes of the live event stream: ``GET /api/events``, and the fan-out behind it (``sse``).

The worker announces each step of a document's processing with a Postgres
``NOTIFY`` (``jobs.notify_document_event``), sent in the household of the
document's job. One process-wide broker (``events_broker.EventsBroker``)
LISTENs and hands each payload to the queue of every open stream. A probe:

1. opens its streams and waits until each is registered with the broker;
2. emits, as the pipeline does, an event for the decoy's document, then one
   for B's letter (each in its own household), then one for A's letter last;
3. waits until every stream has received its own household's event (the
   control, bounded by :data:`CONTROL_TIMEOUT_S`), then for
   :data:`QUIET_WINDOW_S` more;
4. closes every stream (a disconnect), and checks the broker holds no queue
   of the probe's.

Isolated means no stream received an event for another household's
document, nor any payload carrying another household's marker.

**Why the quiet window can be short.** Postgres delivers notifications to a
listener in commit order, each emission commits before the next starts, the
broker's callback puts a payload on every queue in one synchronous pass, and
a stream relays its queue first in, first out. So when a stream shows the
event emitted last, everything emitted before it that was ever going to
reach that stream already has. A's event is emitted last on purpose: by the
time the control holds, B's and the decoy's events have had their chance.
The window only covers a delivery that is not first in, first out, such as a
filter that checks membership asynchronously; measured delivery here takes a
few milliseconds, so one second is several hundred times that.
"""

import asyncio
import contextlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from library.events_broker import EventsBroker
from library.tenancy import household_context
from tests.isolation.corpus import Actor
from tests.isolation.recipes import (
    Observation,
    ProbeContext,
    RecipeKind,
    World,
    combine,
    foreign_markers,
    recipe,
)

STREAM = RecipeKind.STREAM

#: How long a stream may take to receive its own household's event: the
#: control. Generous, since a slow machine must not fail it; it is spent only
#: when the control fails.
CONTROL_TIMEOUT_S: float = 5.0

#: How long every stream keeps listening once each has its own event (see the
#: module docstring for why this bound is enough).
QUIET_WINDOW_S: float = 1.0

#: How long a stream may take to register with the broker, or to close.
SETUP_TIMEOUT_S: float = 5.0


@dataclass
class Emission:
    """One event the probe emits, as the pipeline would for one household's document."""

    household_id: int
    document_id: int
    title: str


@dataclass
class Received:
    """What one stream received: each payload, and when its own household's event came."""

    payloads: list[dict[str, Any]] = field(default_factory=list)
    own_at: float | None = None


async def _emit(world: World, emission: Emission) -> None:
    """``jobs.notify_document_event`` for the document, in its household, on the app's pool."""
    from library.db import get_sessionmaker
    from library.jobs import notify_document_event

    with household_context(emission.household_id):
        await notify_document_event(
            get_sessionmaker(),
            emission.document_id,
            "status_changed",
            "indexed",
            household_id=emission.household_id,
            title=emission.title,
        )


def _broker(world: World) -> EventsBroker:
    if world.app is None:
        raise RuntimeError("this world has no app; request the isolation_world fixture")
    broker: EventsBroker = world.app.state.events_broker
    return broker


async def _wait_for(condition: Callable[[], bool], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.01)
    return True


def _payloads_of(chunk: bytes) -> list[dict[str, Any]]:
    """The ``data:`` lines of an SSE chunk, as JSON."""
    found = []
    for line in chunk.decode().splitlines():
        if line.startswith("data:"):
            found.append(json.loads(line.removeprefix("data:").strip()))
    return found


def _route_stream(
    world: World, actor: Actor, received: Received, own_document_id: int, closed: asyncio.Event
) -> Callable[[], Awaitable[int]]:
    """``GET /api/events`` as ``actor`` straight through the app's ASGI interface; its status.

    The test client and httpx buffer an endless response, so the probe plays
    the server's part itself: one request message, then a disconnect once
    ``closed`` is set.
    """
    if world.app is None:
        raise RuntimeError("this world has no app; request the isolation_world fixture")
    app = world.app
    status: list[int] = []
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/events",
        "raw_path": b"/api/events",
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"host", b"testserver"),
            (b"accept", b"text/event-stream"),
            (b"authorization", f"Bearer {actor.token}".encode()),
        ],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "state": {},
    }
    requested = False

    async def receive() -> dict[str, Any]:
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await closed.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            status.append(int(message["status"]))
        elif message["type"] == "http.response.body":
            for payload in _payloads_of(message.get("body", b"")):
                received.payloads.append(payload)
                if payload.get("document_id") == own_document_id and received.own_at is None:
                    received.own_at = time.monotonic()

    async def run() -> int:
        await app(scope, receive, send)  # type: ignore[arg-type]
        return status[0] if status else 0

    return run


def _broker_stream(
    world: World, household_id: int, received: Received, own_document_id: int, closed: asyncio.Event
) -> Callable[[], Awaitable[int]]:
    """The stream's generator over the shared broker, run in ``household_id``, as a request is."""
    from library.api.events import document_event_stream

    async def run() -> int:
        with household_context(household_id):
            stream = document_event_stream(_broker(world), household_id=household_id)
            try:
                while not closed.is_set():
                    next_event = asyncio.ensure_future(stream.__anext__())
                    stop = asyncio.ensure_future(closed.wait())
                    done, _ = await asyncio.wait(
                        {next_event, stop}, return_when=asyncio.FIRST_COMPLETED
                    )
                    stop.cancel()
                    if next_event not in done:
                        next_event.cancel()
                        with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                            await next_event
                        break
                    for payload in _payloads_of(f"data: {next_event.result()['data']}".encode()):
                        received.payloads.append(payload)
                        if payload.get("document_id") == own_document_id:
                            received.own_at = received.own_at or time.monotonic()
            finally:
                await stream.aclose()
        return 200

    return run


@dataclass(frozen=True)
class Subscriber:
    """One stream the probe watches: whose it is, and the household it must keep to."""

    name: str
    household_id: int
    own_document_id: int
    #: What only another household's events carry.
    foreign_markers: list[str]
    open: Callable[[Received, asyncio.Event], Callable[[], Awaitable[int]]]


def _probe_streams(world: World, subscribers: list[Subscriber]) -> Observation:
    """Open every stream, emit the decoy's, B's and A's events in that order, and judge each."""
    corpus = world.corpus
    emissions = [
        Emission(
            corpus.decoy_household_id, corpus.decoy_document_id, f"Decoy {corpus.decoy_marker}"
        ),
        Emission(corpus.b.household_id, corpus.b.letter_document_id, f"Twin {corpus.b.marker}"),
        Emission(corpus.a.household_id, corpus.a.letter_document_id, f"Twin {corpus.a.marker}"),
    ]
    household_of_document = {e.document_id: e.household_id for e in emissions}

    async def run() -> tuple[dict[str, Received], dict[str, int], dict[str, Any]]:
        broker = _broker(world)
        before = broker.subscriber_count
        closed = asyncio.Event()
        received = {s.name: Received() for s in subscribers}
        tasks = {
            s.name: asyncio.ensure_future(s.open(received[s.name], closed)()) for s in subscribers
        }
        facts: dict[str, Any] = {}
        try:
            facts["registered"] = await _wait_for(
                lambda: broker.subscriber_count >= before + len(subscribers), SETUP_TIMEOUT_S
            )
            started = last_started = time.monotonic()
            for emission in emissions:
                last_started = time.monotonic()
                await _emit(world, emission)
            emitted = time.monotonic()
            facts["controls"] = await _wait_for(
                lambda: all(r.own_at is not None for r in received.values()), CONTROL_TIMEOUT_S
            )
            arrivals = [r.own_at for r in received.values() if r.own_at is not None]
            facts["latency_ms"] = (
                round((max(arrivals) - last_started) * 1000, 1) if arrivals else None
            )
            facts["emit_ms"] = round((emitted - started) * 1000, 1)
            await asyncio.sleep(QUIET_WINDOW_S)
        finally:
            closed.set()
            _, pending = await asyncio.wait(tasks.values(), timeout=SETUP_TIMEOUT_S)
            for task in pending:
                task.cancel()
            facts["closed"] = not pending
            facts["unregistered"] = await _wait_for(
                lambda: broker.subscriber_count == before, SETUP_TIMEOUT_S
            )
        statuses = {
            name: task.result() if task.done() and not task.cancelled() else 0
            for name, task in tasks.items()
        }
        return received, statuses, facts

    received, statuses, facts = world.run_async(run)
    observations: dict[str, Observation] = {}
    for subscriber in subscribers:
        got = received[subscriber.name]
        foreign = [
            p
            for p in got.payloads
            if household_of_document.get(p.get("document_id"))
            not in (None, subscriber.household_id)
            or any(marker in json.dumps(p) for marker in subscriber.foreign_markers)
        ]
        observations[subscriber.name] = Observation(
            control=statuses[subscriber.name] == 200 and got.own_at is not None,
            leak=bool(foreign),
            detail=f"status {statuses[subscriber.name]}; own event "
            f"{'received' if got.own_at is not None else 'MISSING'}; "
            f"other households' events: {[p.get('document_id') for p in foreign] or 'none'}",
        )
    setup = Observation(
        control=bool(facts["registered"] and facts["closed"] and facts["unregistered"]),
        leak=False,
        detail=f"streams registered {facts['registered']}, closed {facts['closed']}, "
        f"unregistered {facts['unregistered']}; emitting all took {facts['emit_ms']} ms; the last "
        f"stream had its own event {facts['latency_ms']} ms after the last emission began; "
        f"quiet window "
        f"{QUIET_WINDOW_S} s",
    )
    return combine({**observations, "streams": setup})


@recipe("GET /api/events", STREAM)
def event_route(ctx: ProbeContext) -> Observation:
    """A's stream and M's (bound to A), opened through the route with each one's token."""
    world = ctx.world
    corpus = world.corpus
    return _probe_streams(
        world,
        [
            Subscriber(
                name,
                corpus.a.household_id,
                corpus.a.letter_document_id,
                foreign_markers(corpus),
                lambda received, closed, actor=actor: _route_stream(
                    world, actor, received, corpus.a.letter_document_id, closed
                ),
            )
            for name, actor in {"a": corpus.actor_a, "m": corpus.actor_m}.items()
        ],
    )


@recipe("sse", STREAM)
def event_fan_out(ctx: ProbeContext) -> Observation:
    """The broker's fan-out: a stream in A and one in B, each sees its own household's alone."""
    world = ctx.world
    corpus = world.corpus
    others = {
        corpus.a.household_id: [corpus.b.marker, corpus.decoy_marker],
        corpus.b.household_id: [corpus.a.marker, corpus.decoy_marker],
    }
    return _probe_streams(
        world,
        [
            Subscriber(
                letter,
                household.household_id,
                household.letter_document_id,
                others[household.household_id],
                lambda received, closed, h=household: _broker_stream(
                    world, h.household_id, received, h.letter_document_id, closed
                ),
            )
            for letter, household in {"in A": corpus.a, "in B": corpus.b}.items()
        ],
    )
