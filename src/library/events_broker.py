"""Process-wide Postgres LISTEN broker that fans NOTIFY out to SSE clients.

The worker emits a Postgres NOTIFY on ``library.jobs.EVENTS_CHANNEL`` as
documents move through the pipeline (see ``library.jobs.notify_document_event``).
Historically the SSE endpoint opened *one dedicated asyncpg connection per
connected client* and held it LISTENing for the stream's lifetime — so every
open browser tab (and, under the e2e suite's rapid navigation, every stale
not-yet-reaped stream) consumed a Postgres connection. Those crossed Postgres's
``max_connections`` and surfaced as ``TooManyConnectionsError`` 500s on *any*
authenticated request (``current_user`` runs on the whole ``/api`` surface).

This broker replaces that with a single shared connection per process: it
LISTENs once for the process lifetime and fans each payload out to an in-process
``asyncio.Queue`` per client. SSE Postgres usage is now capped at exactly one
connection regardless of how many clients are streaming.

**Households.** A ``NOTIFY`` reaches every listener, and row-level security
does not filter it, so the broker does. Each client registers under the
household its request works in, and a payload goes only to the clients of the
household it names (``household_id``). A payload that names none, or is not
JSON, goes to no one and is logged: a worker from before payloads carried the
household can still send one while a deploy rolls over. Each user holds at
most :data:`MAX_STREAMS_PER_USER` streams; a further one ends that user's
oldest.
"""

import asyncio
import contextlib
import json
import logging
from dataclasses import dataclass

import asyncpg

from library.jobs import EVENTS_CHANNEL

logger = logging.getLogger(__name__)

#: How many streams one user may hold open. A further one ends the user's
#: oldest, so a fresh tab always connects and stale streams cannot pile up.
MAX_STREAMS_PER_USER: int = 5

#: What a client's queue holds: a payload to relay, or ``None``, which ends
#: the stream (the broker evicted it).
StreamQueue = asyncio.Queue[str | None]


@dataclass(frozen=True, slots=True)
class _Subscription:
    """Whose a client queue is: the household it receives, and its user."""

    household_id: int
    user_id: int | None


def payload_household(payload: str) -> int | None:
    """The household a NOTIFY payload names, or ``None`` when it names none.

    ``None`` too for a payload that is not a JSON object, and for a
    ``household_id`` that is not an integer (``true`` included).
    """
    try:
        decoded = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(decoded, dict):
        return None
    household_id = decoded.get("household_id")
    if isinstance(household_id, bool) or not isinstance(household_id, int):
        return None
    return household_id


# Per-client queue bound. One slow/stalled consumer must never grow memory
# without limit or block the relay: when a client's queue is full we drop its
# oldest event (it only loses live updates; the pipeline state is in the DB).
_CLIENT_QUEUE_MAXSIZE = 100

# Reconnect backoff bounds for a dropped LISTEN connection.
_RECONNECT_MIN_DELAY = 1.0
_RECONNECT_MAX_DELAY = 30.0


class EventsBroker:
    """One shared Postgres LISTEN connection fanned out to many SSE clients.

    Lifecycle is owned by the FastAPI lifespan: ``start()`` on startup opens the
    shared connection and begins LISTENing; ``stop()`` on shutdown tears it down.
    Each SSE request calls ``register()`` with its household to get its own
    bounded queue and ``unregister()`` (in a ``finally``) on disconnect —
    neither touches Postgres.
    """

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._connection: asyncpg.Connection | None = None
        # Insertion-ordered, so a user's first queue here is their oldest.
        self._subscribers: dict[StreamQueue, _Subscription] = {}
        self._by_household: dict[int, set[StreamQueue]] = {}
        self._closing = False
        self._reconnect_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Open the shared LISTEN connection and begin relaying. Idempotent.

        Resilient by design: a connect failure at startup (e.g. the database is
        not reachable yet) is logged and a background reconnect is scheduled
        rather than raised, so a transient outage never blocks app startup. SSE
        clients can still register; they just receive no live events until the
        connection comes up.
        """
        self._closing = False
        if self._connection is not None:
            return
        try:
            await self._connect()
            logger.info("events broker listening on %s", EVENTS_CHANNEL)
        except Exception:
            logger.warning(
                "events broker could not open LISTEN connection at startup; "
                "will keep retrying in the background",
                exc_info=True,
            )
            self._reconnect_task = asyncio.ensure_future(self._reconnect())

    async def stop(self) -> None:
        """Close the shared connection, cancel any reconnect, drop subscribers."""
        self._closing = True
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reconnect_task
            self._reconnect_task = None
        connection, self._connection = self._connection, None
        if connection is not None:
            try:
                await connection.remove_listener(EVENTS_CHANNEL, self._on_notify)
            except Exception:  # already-dead connection: nothing to remove
                logger.debug("events broker: remove_listener on shutdown failed", exc_info=True)
            finally:
                await connection.close()
        self._subscribers.clear()
        self._by_household.clear()
        logger.info("events broker stopped")

    async def _connect(self) -> None:
        connection = await asyncpg.connect(self._dsn)
        await connection.add_listener(EVENTS_CHANNEL, self._on_notify)
        connection.add_termination_listener(self._on_termination)
        self._connection = connection

    def _on_notify(self, _conn: object, _pid: int, _channel: str, payload: str) -> None:
        """asyncpg NOTIFY callback: hand one payload to its household's client queues.

        Synchronous and non-blocking so it never stalls the LISTEN connection.
        A payload that names no household is dropped and logged, without its
        content: the title is the household's. A full queue means that one
        client is slow: drop its oldest event and enqueue the new one,
        isolating the slowness to that client.
        """
        household_id = payload_household(payload)
        if household_id is None:
            logger.warning(
                "events broker dropped a %s notification that names no household (%d bytes)",
                EVENTS_CHANNEL,
                len(payload),
            )
            return
        for queue in self._by_household.get(household_id, ()):
            _put_dropping_oldest(queue, payload)

    def _on_termination(self, _conn: object) -> None:
        """asyncpg connection-lost callback: log and schedule a reconnect."""
        if self._closing:
            return
        logger.warning("events broker LISTEN connection dropped; reconnecting")
        self._connection = None
        self._reconnect_task = asyncio.ensure_future(self._reconnect())

    async def _reconnect(self) -> None:
        delay = _RECONNECT_MIN_DELAY
        while not self._closing and self._connection is None:
            try:
                await self._connect()
                logger.info("events broker reconnected to %s", EVENTS_CHANNEL)
                return
            except Exception:
                logger.warning(
                    "events broker reconnect failed; retrying in %.0fs", delay, exc_info=True
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, _RECONNECT_MAX_DELAY)

    def register(self, *, household_id: int, user_id: int | None = None) -> StreamQueue:
        """Register a new SSE client of ``household_id`` and return its bounded queue.

        The queue receives the payloads that name ``household_id`` and no
        others. With ``user_id``, a user who already holds
        :data:`MAX_STREAMS_PER_USER` streams loses the oldest: it is
        unregistered and its queue gets ``None``, which ends its stream.
        """
        if user_id is not None:
            held = [q for q, sub in self._subscribers.items() if sub.user_id == user_id]
            for oldest in held[: max(0, len(held) - MAX_STREAMS_PER_USER + 1)]:
                self.unregister(oldest)
                _end(oldest)
                logger.info("events broker ended user %s's oldest stream (limit reached)", user_id)
        queue: StreamQueue = asyncio.Queue(maxsize=_CLIENT_QUEUE_MAXSIZE)
        self._subscribers[queue] = _Subscription(household_id=household_id, user_id=user_id)
        self._by_household.setdefault(household_id, set()).add(queue)
        return queue

    def unregister(self, queue: StreamQueue) -> None:
        """Drop a disconnected client's queue (no effect on the shared conn)."""
        subscription = self._subscribers.pop(queue, None)
        if subscription is None:
            return
        household = self._by_household.get(subscription.household_id)
        if household is not None:
            household.discard(queue)
            if not household:
                del self._by_household[subscription.household_id]

    @property
    def subscriber_count(self) -> int:
        """Number of currently registered SSE clients."""
        return len(self._subscribers)

    def subscriber_count_in(self, household_id: int) -> int:
        """Number of currently registered SSE clients of ``household_id``."""
        return len(self._by_household.get(household_id, ()))

    @property
    def running(self) -> bool:
        """True while the shared LISTEN connection is open."""
        return self._connection is not None


def _put_dropping_oldest(queue: StreamQueue, item: str | None) -> None:
    """Enqueue without blocking; a full queue loses its oldest item first."""
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):  # racing put/get
            queue.get_nowait()
    queue.put_nowait(item)


def _end(queue: StreamQueue) -> None:
    """Tell the stream draining ``queue`` to end."""
    _put_dropping_oldest(queue, None)
