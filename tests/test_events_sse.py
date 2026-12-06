"""Integration tests for the SSE endpoint GET /api/events and its broker.

The fan-out logic (one shared LISTEN connection → many in-process SSE client
queues) is exercised directly against the test database via ``EventsBroker``
and ``document_event_stream``; the route's auth gate and lifespan wiring are
checked through the app. Driving the open-ended stream through httpx's
ASGITransport is unreliable (it buffers infinite responses), so we test the
generator and broker directly, and the route through its ASGI interface.

Every payload names a household, and a stream receives its own household's
alone; ``tests/isolation/test_sse_isolation.py`` probes that across the
isolation corpus too.
"""

import asyncio
import contextlib
import json
import uuid
from collections.abc import Awaitable, Callable

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport
from procrastinate import PsycopgConnector
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.testclient import TestClient

from library import events_broker
from library.api import events as events_api
from library.api.events import credential_check, document_event_stream, membership_check
from library.auth.deps import CSRF_COOKIE, CSRF_HEADER
from library.db import dispose_engine
from library.events_broker import MAX_STREAMS_PER_USER, EventsBroker
from library.jobs import EVENTS_CHANNEL, job_app, procrastinate_conninfo
from library.models import HouseholdMembership, HouseholdRole, User
from tests.conftest import create_user, fetch_all

pytestmark = pytest.mark.integration


async def _shutdown(pending: "asyncio.Future[object]", stream: object) -> None:
    """Cancel an in-flight __anext__ and then close the generator cleanly.

    aclose() raises if the generator's __anext__ is still running, so the
    pending task must be cancelled and awaited first.
    """
    pending.cancel()
    with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
        await pending
    await stream.aclose()  # type: ignore[attr-defined]


async def _emit(api_database_url: str, payload: dict[str, object]) -> None:
    """Fire one NOTIFY on the events channel from a throwaway connection."""
    connection = await asyncpg.connect(procrastinate_conninfo(api_database_url))
    try:
        await connection.execute("SELECT pg_notify($1, $2)", EVENTS_CHANNEL, json.dumps(payload))
    finally:
        await connection.close()


async def test_document_event_stream_relays_notify(api_database_url: str) -> None:
    payload = {
        "document_id": 7,
        "household_id": 1,
        "event": "status_changed",
        "status": "ocr",
        "title": "Energierekening",
    }
    broker = EventsBroker(procrastinate_conninfo(api_database_url))
    await broker.start()
    stream = document_event_stream(broker, household_id=1)
    # Starting the first __anext__ registers the client queue, then blocks on
    # it. Once registered, the emitted NOTIFY fans out and resolves the event.
    first = asyncio.ensure_future(stream.__anext__())
    try:
        await asyncio.sleep(0.2)
        await _emit(api_database_url, payload)
        event = await asyncio.wait_for(asyncio.shield(first), timeout=5.0)
        assert event == {"event": "document", "data": json.dumps(payload)}
    finally:
        await _shutdown(first, stream)
        await broker.stop()


async def test_single_connection_serves_many_clients(
    api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """N concurrent clients are served by exactly ONE Postgres LISTEN connection.

    This is the whole point of the fix: per-client ``asyncpg.connect`` exhausted
    Postgres ``max_connections`` under the e2e workload. Spy on ``asyncpg.connect``
    to prove the broker opens it once regardless of client count, and that a
    single NOTIFY fans out to every registered client.
    """
    payload = {
        "document_id": 1,
        "household_id": 1,
        "event": "status_changed",
        "status": "ocr",
        "title": "x",
    }
    connect_calls = 0
    real_connect = asyncpg.connect

    async def counting_connect(*args: object, **kwargs: object) -> asyncpg.Connection:
        nonlocal connect_calls
        connect_calls += 1
        return await real_connect(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(events_broker.asyncpg, "connect", counting_connect)

    broker = EventsBroker(procrastinate_conninfo(api_database_url))
    await broker.start()
    streams = [document_event_stream(broker, household_id=1) for _ in range(3)]
    firsts = [asyncio.ensure_future(s.__anext__()) for s in streams]
    try:
        await asyncio.sleep(0.2)  # let all three register their queues
        assert broker.subscriber_count == 3
        # Three concurrent clients opened exactly one Postgres connection — the
        # broker's shared LISTEN. Checked before _emit, which opens its own
        # throwaway connection (counted too, since the spy is module-level).
        assert connect_calls == 1
        await _emit(api_database_url, payload)
        events = await asyncio.wait_for(asyncio.gather(*firsts), timeout=5.0)
        assert all(e == {"event": "document", "data": json.dumps(payload)} for e in events)
    finally:
        for first, stream in zip(firsts, streams, strict=True):
            await _shutdown(first, stream)
        await broker.stop()


async def test_disconnect_unregisters_without_closing_shared_connection(
    api_database_url: str,
) -> None:
    """A client disconnect drops only its queue; the shared connection lives on."""
    broker = EventsBroker(procrastinate_conninfo(api_database_url))
    await broker.start()
    s1 = document_event_stream(broker, household_id=1)
    s2 = document_event_stream(broker, household_id=1)
    f1 = asyncio.ensure_future(s1.__anext__())
    f2 = asyncio.ensure_future(s2.__anext__())
    try:
        await asyncio.sleep(0.2)
        assert broker.subscriber_count == 2

        # Disconnect the first client.
        await _shutdown(f1, s1)
        assert broker.subscriber_count == 1
        assert broker.running  # shared LISTEN connection is NOT closed

        # The surviving client still receives fanned-out events.
        payload = {
            "document_id": 2,
            "household_id": 1,
            "event": "status_changed",
            "status": "embed",
            "title": "y",
        }
        await _emit(api_database_url, payload)
        event = await asyncio.wait_for(asyncio.shield(f2), timeout=5.0)
        assert event == {"event": "document", "data": json.dumps(payload)}
    finally:
        await _shutdown(f2, s2)
        await broker.stop()
    assert not broker.running  # stop() closes the shared connection


async def test_document_event_stream_ignores_other_channels(
    api_database_url: str,
) -> None:
    """A NOTIFY on an unrelated channel must not surface as a document event."""
    broker = EventsBroker(procrastinate_conninfo(api_database_url))
    await broker.start()
    stream = document_event_stream(broker, household_id=1)
    first = asyncio.ensure_future(stream.__anext__())
    try:
        await asyncio.sleep(0.2)
        connection = await asyncpg.connect(procrastinate_conninfo(api_database_url))
        try:
            await connection.execute("SELECT pg_notify('some_other_channel', 'x')")
        finally:
            await connection.close()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(first), timeout=0.5)
    finally:
        await _shutdown(first, stream)
        await broker.stop()


def test_lifespan_starts_and_stops_shared_broker(api_app: FastAPI, api_database_url: str) -> None:
    """The FastAPI lifespan opens one shared broker and tears it down on exit."""
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(api_database_url))
    with job_app.replace_connector(connector), TestClient(api_app):
        broker = api_app.state.events_broker
        assert isinstance(broker, EventsBroker)
        assert broker.running
    # Leaving the TestClient context runs lifespan shutdown.
    assert not broker.running


async def test_events_requires_authentication(api_app: FastAPI) -> None:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=api_app), base_url="http://testserver"
    ) as client:
        response = await asyncio.wait_for(client.get("/api/events"), timeout=5.0)
        assert response.status_code == 401


# --- Households: each stream receives its own household's events alone ---


def _payload(document_id: int, household_id: object = 1, **extra: object) -> dict[str, object]:
    return {
        "document_id": document_id,
        "household_id": household_id,
        "event": "status_changed",
        "status": "ocr",
        "title": f"Document {document_id}",
        **extra,
    }


def _drain(queue: "asyncio.Queue[str | None]") -> list[str | None]:
    found: list[str | None] = []
    while not queue.empty():
        found.append(queue.get_nowait())
    return found


def test_broker_hands_each_event_to_its_households_streams_only() -> None:
    broker = EventsBroker("postgresql://unused")
    in_one = broker.register(household_id=1, user_id=10)
    also_one = broker.register(household_id=1, user_id=11)
    in_two = broker.register(household_id=2, user_id=12)

    one, two = json.dumps(_payload(1, 1)), json.dumps(_payload(2, 2))
    broker._on_notify(None, 0, EVENTS_CHANNEL, one)
    broker._on_notify(None, 0, EVENTS_CHANNEL, two)

    # The positive control: every stream gets its own household's event.
    assert _drain(in_one) == [one]
    assert _drain(also_one) == [one]
    assert _drain(in_two) == [two]
    assert broker.subscriber_count_in(1) == 2
    assert broker.subscriber_count_in(2) == 1


@pytest.mark.parametrize(
    "payload",
    [
        # What a worker from before payloads named a household still sends
        # while a deploy rolls over.
        json.dumps({"document_id": 1, "event": "status_changed", "status": "ocr", "title": "x"}),
        json.dumps(_payload(1, None)),
        json.dumps(_payload(1, "1")),
        json.dumps(_payload(1, True)),
        json.dumps([1, 2]),
        "not json at all",
    ],
    ids=["old-shape", "null", "string", "boolean", "array", "not-json"],
)
def test_a_payload_naming_no_household_reaches_no_one_and_is_logged(
    payload: str, caplog: pytest.LogCaptureFixture
) -> None:
    broker = EventsBroker("postgresql://unused")
    streams = [broker.register(household_id=h, user_id=h) for h in (1, 2)]

    with caplog.at_level("WARNING", logger="library.events_broker"):
        broker._on_notify(None, 0, EVENTS_CHANNEL, payload)

    assert all(stream.empty() for stream in streams)
    assert "names no household" in caplog.text
    assert "Document" not in caplog.text  # nothing of the payload is logged
    # The broker carries on: the next event with a household is delivered.
    good = json.dumps(_payload(2, 2))
    broker._on_notify(None, 0, EVENTS_CHANNEL, good)
    assert [_drain(s) for s in streams] == [[], [good]]


async def test_a_real_notify_reaches_its_household_and_an_old_payload_no_one(
    api_database_url: str,
) -> None:
    """Over a real LISTEN connection: B's and an old-shape event first, then A's.

    Postgres delivers in commit order and each queue is first in, first out,
    so had either earlier event reached A's stream it would come before A's.
    """
    broker = EventsBroker(procrastinate_conninfo(api_database_url))
    await broker.start()
    in_a = document_event_stream(broker, household_id=1)
    in_b = document_event_stream(broker, household_id=2)
    first_a = asyncio.ensure_future(in_a.__anext__())
    first_b = asyncio.ensure_future(in_b.__anext__())
    try:
        await asyncio.sleep(0.2)
        await _emit(api_database_url, _payload(20, 2))
        # No household, as a worker from before this change sends: dropped.
        await _emit(api_database_url, {"document_id": 30, "event": "failed", "status": "failed"})
        await _emit(api_database_url, _payload(10, 1))
        got_a = await asyncio.wait_for(asyncio.shield(first_a), timeout=5.0)
        got_b = await asyncio.wait_for(asyncio.shield(first_b), timeout=5.0)
        assert json.loads(got_a["data"])["document_id"] == 10
        assert json.loads(got_b["data"])["document_id"] == 20
    finally:
        await _shutdown(first_a, in_a)
        await _shutdown(first_b, in_b)
        await broker.stop()


def test_a_user_holds_at_most_five_streams_and_a_sixth_ends_the_oldest() -> None:
    broker = EventsBroker("postgresql://unused")
    other = broker.register(household_id=1, user_id=2)
    mine = [broker.register(household_id=1, user_id=1) for _ in range(MAX_STREAMS_PER_USER)]
    assert broker.subscriber_count == MAX_STREAMS_PER_USER + 1
    assert all(queue.empty() for queue in mine)

    newest = broker.register(household_id=1, user_id=1)

    assert _drain(mine[0]) == [None]  # the oldest is told to end
    assert all(queue.empty() for queue in [*mine[1:], newest, other])
    assert broker.subscriber_count == MAX_STREAMS_PER_USER + 1
    payload = json.dumps(_payload(1))
    broker._on_notify(None, 0, EVENTS_CHANNEL, payload)
    assert _drain(mine[0]) == []  # no longer registered
    survivors = [*mine[1:], newest, other]
    assert [_drain(q) for q in survivors] == [[payload]] * len(survivors)


async def test_an_evicted_stream_ends() -> None:
    broker = EventsBroker("postgresql://unused")
    oldest = document_event_stream(broker, household_id=1, user_id=1)
    pending = asyncio.ensure_future(oldest.__anext__())
    await asyncio.sleep(0)  # registers, then waits on its queue
    others = [broker.register(household_id=1, user_id=1) for _ in range(MAX_STREAMS_PER_USER)]

    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(pending, timeout=2.0)
    assert broker.subscriber_count == len(others)


async def test_a_stream_ends_once_its_user_is_no_longer_a_member(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(events_api, "STREAM_RECHECK_SECONDS", 0.05)
    broker = EventsBroker("postgresql://unused")
    member = True
    checks = 0

    async def still_member() -> bool:
        nonlocal checks
        checks += 1
        return member

    stream = document_event_stream(broker, household_id=1, user_id=1, still_allowed=still_member)
    pending = asyncio.ensure_future(stream.__anext__())
    await asyncio.sleep(0.2)
    # The control: while a member, the stream lives through its checks and relays.
    assert checks >= 2 and not pending.done()
    payload = json.dumps(_payload(1))
    broker._on_notify(None, 0, EVENTS_CHANNEL, payload)
    assert (await asyncio.wait_for(pending, timeout=2.0))["data"] == payload

    member = False
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(stream.__anext__(), timeout=2.0)
    assert broker.subscriber_count == 0


async def test_a_busy_stream_is_still_checked_on_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Events that never pause for a whole interval must not put the check off."""
    monkeypatch.setattr(events_api, "STREAM_RECHECK_SECONDS", 0.1)
    broker = EventsBroker("postgresql://unused")
    allowed = True
    checks = 0

    async def still_allowed() -> bool:
        nonlocal checks
        checks += 1
        return allowed

    stream = document_event_stream(broker, household_id=1, user_id=1, still_allowed=still_allowed)
    received = 0

    async def consume() -> None:
        nonlocal received
        async for _ in stream:
            received += 1

    consumer = asyncio.ensure_future(consume())
    payload = json.dumps(_payload(1))
    loop = asyncio.get_running_loop()
    end = loop.time() + 0.5
    while loop.time() < end:  # an event every 20 ms: never a quiet 100 ms
        broker._on_notify(None, 0, EVENTS_CHANNEL, payload)
        await asyncio.sleep(0.02)
    assert checks >= 3 and received >= 15 and not consumer.done()

    allowed = False
    while not consumer.done() and loop.time() < end + 2.0:
        broker._on_notify(None, 0, EVENTS_CHANNEL, payload)
        await asyncio.sleep(0.02)
    assert consumer.done(), "the stream outlived a failed check while events flowed"
    await consumer
    assert broker.subscriber_count == 0


async def test_the_membership_check_reads_the_household_it_was_given(
    session: AsyncSession, worker_database: None, second_household: int
) -> None:
    user = User(username=f"member-{uuid.uuid4().hex[:10]}", password_hash="x")
    session.add(user)
    await session.flush()
    session.add(HouseholdMembership(household_id=1, user_id=user.id, role=HouseholdRole.MEMBER))
    await session.commit()

    assert await membership_check(user.id, 1)() is True
    assert await membership_check(user.id, second_household)() is False


async def _open_route_stream(
    app: FastAPI, cookie: str, households: list[int]
) -> tuple[int, dict[int, int]]:
    """``GET /api/events`` with a session cookie, straight through the ASGI interface.

    Returns the status and how many streams the broker held in each of
    ``households`` while the stream was open; then disconnects.
    """
    broker: EventsBroker = app.state.events_broker
    closed = asyncio.Event()
    statuses: list[int] = []
    scope = {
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
            (b"cookie", cookie.encode()),
        ],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "state": {},
    }
    requested = False

    async def receive() -> dict[str, object]:
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await closed.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, object]) -> None:
        if message["type"] == "http.response.start":
            statuses.append(int(message["status"]))  # type: ignore[call-overload]

    task = asyncio.ensure_future(app(scope, receive, send))  # type: ignore[arg-type]
    try:
        deadline = asyncio.get_running_loop().time() + 5.0
        while broker.subscriber_count == 0 and not task.done():
            if asyncio.get_running_loop().time() > deadline:
                break
            await asyncio.sleep(0.01)
        held = {h: broker.subscriber_count_in(h) for h in households}
    finally:
        closed.set()
        await asyncio.wait_for(task, timeout=5.0)
    assert broker.subscriber_count == 0
    return (statuses[0] if statuses else 0), held


def test_a_member_who_switches_household_streams_the_new_one_on_reconnect(
    api_app: FastAPI,
    api_database_url: str,
    second_household: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = create_user(api_database_url)
    _execute(
        api_database_url,
        "INSERT INTO household_memberships (household_id, user_id, role) VALUES (:h, :u, 'member')",
        h=second_household,
        u=user.id,
    )
    # No lifespan runs (TestClient is not entered), so a broker that is not
    # connected stands in: registering needs no connection.
    monkeypatch.setattr(
        api_app.state, "events_broker", EventsBroker("postgresql://unused"), raising=False
    )
    client = TestClient(api_app)
    response = client.post(
        "/api/auth/login", json={"username": user.username, "password": user.password}
    )
    assert response.status_code == 200, response.text
    cookie = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
    households = [1, second_household]

    choose = "UPDATE sessions SET active_household_id = :h WHERE user_id = :u"
    _execute(api_database_url, choose, h=1, u=user.id)
    assert asyncio.run(_open_route_stream(api_app, cookie, households)) == (
        200,
        {1: 1, second_household: 0},
    )
    _execute(api_database_url, choose, h=second_household, u=user.id)
    assert asyncio.run(_open_route_stream(api_app, cookie, households)) == (
        200,
        {1: 0, second_household: 1},
    )


async def _stream_ends_after(
    app: FastAPI, headers: list[tuple[bytes, bytes]], act: Callable[[], Awaitable[None]]
) -> bool:
    """Open ``GET /api/events`` with ``headers``, run ``act`` once the stream is
    registered, and answer whether the stream then ended on its own within 3 s.
    Disconnects it otherwise."""
    broker: EventsBroker = app.state.events_broker
    closed = asyncio.Event()
    statuses: list[int] = []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/events",
        "raw_path": b"/api/events",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"testserver"), (b"accept", b"text/event-stream"), *headers],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "state": {},
    }
    requested = False

    async def receive() -> dict[str, object]:
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await closed.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, object]) -> None:
        if message["type"] == "http.response.start":
            statuses.append(int(message["status"]))  # type: ignore[call-overload]

    task = asyncio.ensure_future(app(scope, receive, send))  # type: ignore[arg-type]
    try:
        deadline = asyncio.get_running_loop().time() + 5.0
        while broker.subscriber_count == 0 and not task.done():
            assert asyncio.get_running_loop().time() < deadline, "the stream never opened"
            await asyncio.sleep(0.01)
        assert statuses == [200]
        await act()
        done, _ = await asyncio.wait({task}, timeout=3.0)
        ended = task in done
    finally:
        closed.set()
        await asyncio.wait_for(task, timeout=5.0)
    assert broker.subscriber_count == 0
    return ended


#: What happens to the sign-in while its stream is open: ``(name, how the stream
#: authenticates, the change)``. ``nothing`` is the control: the stream must live.
SIGN_IN_ENDINGS = [
    ("nothing", "cookie", None),
    ("sign-out", "cookie", "logout"),
    (
        "session expired",
        "cookie",
        "UPDATE sessions SET expires_at = now() - interval '1 second' WHERE user_id = :u",
    ),
    ("user disabled", "cookie", "UPDATE users SET is_active = false WHERE id = :u"),
    ("token still good", "bearer", None),
    ("token revoked", "bearer", "revoke-token"),
]


@pytest.mark.parametrize(
    ("ending", "credential", "change"), SIGN_IN_ENDINGS, ids=[e[0] for e in SIGN_IN_ENDINGS]
)
def test_a_stream_ends_within_one_check_once_its_sign_in_ends(
    api_app: FastAPI,
    api_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    ending: str,
    credential: str,
    change: str | None,
) -> None:
    """Signing out, a revoked token, an expired session or a disabled user ends
    an open stream at its next check (#269); a sign-in that stands does not."""
    monkeypatch.setattr(events_api, "STREAM_RECHECK_SECONDS", 0.1)
    monkeypatch.setattr(
        api_app.state, "events_broker", EventsBroker("postgresql://unused"), raising=False
    )
    user = create_user(api_database_url)
    client = TestClient(api_app)
    response = client.post(
        "/api/auth/login", json={"username": user.username, "password": user.password}
    )
    assert response.status_code == 200, response.text
    cookie = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
    csrf = client.cookies[CSRF_COOKIE]
    token = client.post(
        "/api/auth/tokens", json={"name": "sse"}, headers={CSRF_HEADER: csrf}
    ).json()
    headers = (
        [(b"cookie", cookie.encode())]
        if credential == "cookie"
        else [(b"authorization", f"Bearer {token['token']}".encode())]
    )

    async def act() -> None:
        if change is None:
            return
        if change in ("logout", "revoke-token"):
            transport = ASGITransport(app=api_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
                answer = await (
                    http.post("/api/auth/logout", headers={"cookie": cookie, CSRF_HEADER: csrf})
                    if change == "logout"
                    else http.delete(
                        f"/api/auth/tokens/{token['id']}",
                        headers={"cookie": cookie, CSRF_HEADER: csrf},
                    )
                )
            assert answer.status_code == 204, answer.text
            return
        engine = create_async_engine(api_database_url, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(text(change), {"u": user.id})
        finally:
            await engine.dispose()

    async def run() -> bool:
        try:
            return await _stream_ends_after(api_app, headers, act)
        finally:
            # The stream's checks open sessions on the process-wide engines,
            # whose pooled connections belong to this loop; leave none behind
            # for a later test's loop.
            await dispose_engine()

    ended = asyncio.run(run())
    assert ended is (change is not None), ending


async def test_a_credential_of_another_kind_ends_the_stream() -> None:
    """Fail closed: a credential the check cannot read is not trusted."""
    assert await credential_check(None)() is False
    assert await credential_check(object())() is False


def _execute(database_url: str, statement: str, **params: object) -> None:
    async def run() -> None:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(text(statement), params)
        finally:
            await engine.dispose()

    asyncio.run(run())


#: Backends in this database that sit inside an open transaction, doing nothing.
_IDLE_IN_TRANSACTION = (
    "SELECT pid FROM pg_stat_activity "
    "WHERE datname = current_database() AND state = 'idle in transaction'"
)


def test_an_open_stream_holds_no_transaction(
    api_app: FastAPI, api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The request's session ends before the stream starts (#287).

    Its sign-in lookup locks ``users``, ``sessions`` and ``households`` for
    the transaction's life. Left open, a browser tab kept that transaction for
    hours, and a migration's ``ALTER TABLE households`` queued behind it took
    the app down. The stream's own checks open sessions of their own.
    """
    monkeypatch.setattr(
        api_app.state, "events_broker", EventsBroker("postgresql://unused"), raising=False
    )
    user = create_user(api_database_url)
    client = TestClient(api_app)
    response = client.post(
        "/api/auth/login", json={"username": user.username, "password": user.password}
    )
    assert response.status_code == 200, response.text
    cookie = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
    before = {pid for (pid,) in fetch_all(api_database_url, _IDLE_IN_TRANSACTION)}
    during: set[object] = set()

    async def look() -> None:
        engine = create_async_engine(api_database_url, poolclass=NullPool)
        try:
            async with engine.connect() as connection:
                rows = await connection.execute(text(_IDLE_IN_TRANSACTION))
                during.update(pid for (pid,) in rows)
        finally:
            await engine.dispose()

    async def run() -> bool:
        try:
            return await _stream_ends_after(api_app, [(b"cookie", cookie.encode())], look)
        finally:
            await dispose_engine()

    assert asyncio.run(run()) is False, "the stream should stay open while it is looked at"
    assert during - before == set(), "the open stream kept a transaction open"
