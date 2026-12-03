"""Probes: how each surface is checked for a leak across households.

A **recipe** acts as household A (or as M, who is in both and bound to A)
against the twin corpus and returns an :class:`Observation` with two facts:

- ``control``: the actor reached its own household's twin. A probe whose
  control fails proves nothing, so every test asserts it first.
- ``leak``: the actor reached household B's twin, or the decoy household's.

A recipe is registered with :func:`recipe` under the id it probes (a route key
from ``route_classes.ROUTE_CLASSES`` or a surface id) and a
:class:`RecipeKind`, which picks the test module that runs it. Each runs it
once per pass and, for a ledgered id, asserts the leak is still there
(``test_still_leaks``); for any other id, that there is none
(``test_isolated``):

- ``SURFACE``: ``test_ledger.py``, for the row-level security catalog.
- ``CROSS_ACCESS``: ``test_cross_access.py``, for routes that take an id or
  create a row (:func:`probe_by_id`, :func:`probe_write`, :func:`probe_create`).
- ``LIST_AGGREGATE``: ``test_list_aggregate.py``, for lists and aggregates
  (:func:`probe_differential`).
- ``COLLISION``: ``test_collisions.py``, for B writing a value A holds.
- ``MCP``: ``test_mcp_isolation.py``, one per MCP tool (``recipes_mcp.py``).
- ``STREAM``: ``test_sse_isolation.py``, the live event stream
  (``recipes_events.py``).
- ``PIPELINE``: ``test_pipeline_isolation.py``, the work the worker does:
  matching, payment pairing, purge, email routing and a job's household
  (``recipes_pipeline.py``, and the two kept here).

This module holds the shared machinery, the catalog, payment pairing and a
job's household. The other recipes live in ``recipes_documents.py``,
``recipes_activity.py``, ``recipes_taxonomy.py``, ``recipes_money.py``,
``recipes_admin.py``, ``recipes_households.py``, ``recipes_mcp.py``, ``recipes_events.py`` and
``recipes_pipeline.py``, which are imported at the end of this module so
:data:`RECIPES` is always complete.

**Sabotage.** ``LIBRARY_TEST_SABOTAGE`` names surfaces, comma-separated, whose
isolation mechanism the harness switches off, to prove a probe goes red when
isolation is lost (``test_proves_red.py``). Today the only documents isolation
there is to switch off is :data:`SCOPED_DOCUMENT_SQL`'s household predicate;
when row-level security and the app's own filters isolate documents, the
sabotage switches those off as well.
"""

import enum
import os
import re
import secrets
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import Any, TypeVar

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector
from sqlalchemy import Engine, create_engine, delete
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from library.jobs import job_app, procrastinate_conninfo
from library.models import TENANT_TABLES, Base
from tests.isolation.corpus import TWIN_PENDING, TWIN_PENDING_SUFFIX, Actor, TwinCorpus
from tests.isolation.passes import IsolationPass

T = TypeVar("T")

#: Runs one query (psycopg ``%(name)s`` parameters) and returns its rows.
Rows = Callable[[str, dict[str, Any]], list[tuple[Any, ...]]]

#: Names the surfaces whose isolation the harness switches off (comma-separated).
SABOTAGE_ENV: str = "LIBRARY_TEST_SABOTAGE"

#: An id no row of any table has, for "unknown id" comparisons outside
#: ``documents`` (which has ``TwinCorpus.unknown_document_id``). Fits ``int4``.
UNKNOWN_ID: int = 2_000_000_000


def sabotaged(surface: str) -> bool:
    """Whether ``LIBRARY_TEST_SABOTAGE`` names ``surface``."""
    return surface in {part.strip() for part in os.environ.get(SABOTAGE_ENV, "").split(",")}


@dataclass(frozen=True)
class Reply:
    """What a read returned: an HTTP-like status and the body as text."""

    status: int
    body: str


@dataclass(frozen=True)
class Observation:
    """What one probe saw."""

    #: The actor reached its own household's twin.
    control: bool
    #: The actor reached another household's twin (B's, or the decoy's).
    leak: bool
    #: What was seen, for the failure message.
    detail: str


def combine(observations: Mapping[str, Observation]) -> Observation:
    """One observation of several: every control held, and any leak counts."""
    return Observation(
        control=all(o.control for o in observations.values()),
        leak=any(o.leak for o in observations.values()),
        detail=" | ".join(f"{name}: {o.detail}" for name, o in observations.items()),
    )


def _parts(target: object) -> tuple[str, ...]:
    """What a target names: one id or slug, or a tuple of them (a comment under its document).

    ``None`` in a tuple (an optional part left out) names nothing.
    """
    parts = target if isinstance(target, tuple) else (target,)
    return tuple(str(part) for part in parts if part is not None)


def _normalised(reply: Reply, requested: object) -> Reply:
    """``reply`` with the ids or slugs it was asked for replaced, so two misses compare equal."""
    body = reply.body
    for part in sorted(set(_parts(requested)), key=len, reverse=True):
        body = body.replace(part, "{id}")
    return Reply(reply.status, body)


def _short(reply: Reply, width: int = 160) -> str:
    return f"{reply.status} {reply.body[:width]!r}"


def probe_by_id[K](
    read: Callable[[K], Reply],
    *,
    own_id: K,
    own_marker: str,
    foreign_ids: Sequence[K],
    foreign_markers: Iterable[str],
    unknown_id: K,
) -> Observation:
    """Read one row by id or slug: the actor's own, other households', and one no row has.

    ``K`` is what the route names a row by: an id, a slug, or a tuple of them.

    Isolated means another household's row reads exactly like an id no row
    has (the status and the body, the id itself aside) and shows none of
    that household's markers. Anything else is a leak, a ``403`` included:
    it tells the caller the row exists. The actor's own reply must show no
    other household's marker either: for an aggregate (a chart's answer, a
    cell's payments) that is where another household's rows would show.
    """
    markers = list(foreign_markers)
    own = read(own_id)
    unknown = _normalised(read(unknown_id), unknown_id)
    control = own.status == 200 and own_marker in own.body
    seen: list[str] = []
    mixed_in = sorted({m for m in markers if m in own.body})
    if mixed_in:
        seen.append(f"own {own_id} shows foreign markers {mixed_in}")
    for foreign_id in foreign_ids:
        reply = read(foreign_id)
        if _normalised(reply, foreign_id) != unknown or any(m in reply.body for m in markers):
            seen.append(f"{foreign_id} -> {_short(reply)}")
    detail = (
        f"own {own_id} -> {own.status} (marker {'found' if control else 'missing'}); "
        f"unknown -> {unknown.status} {unknown.body[:80]!r}; "
        f"foreign: {'; '.join(seen) if seen else 'all read as unknown'}"
    )
    return Observation(control=control, leak=bool(seen), detail=detail)


def succeeded(reply: Reply) -> bool:
    """A ``2xx`` reply."""
    return 200 <= reply.status < 300


@dataclass(frozen=True)
class WriteCase:
    """One actor's write probe: its own target, and the targets it must not touch."""

    actor: Actor
    #: A target in the actor's household: the write must succeed there (the control).
    own: object
    #: Each target of another household, with the unknown target its reply must equal.
    foreign: Sequence[tuple[object, object]]


def probe_write(
    cases: Mapping[str, WriteCase],
    *,
    act: Callable[[Actor, Any], Reply],
    state: Callable[[Any], object],
    foreign_markers: Iterable[str] = (),
    own_ok: Callable[[Reply], bool] = succeeded,
) -> Observation:
    """A write on another household's row: refused like an unknown id, and the row unchanged.

    ``state`` reads a target's row as the owner, who sees every household, so
    a write that went through is seen whatever the reply said. The own
    target is written first: the control that the write works at all.
    """
    markers = list(foreign_markers)
    observations: dict[str, Observation] = {}
    for name, case in cases.items():
        own = act(case.actor, case.own)
        control = own_ok(own)
        unknown_replies: dict[object, Reply] = {}
        seen: list[str] = []
        for target, unknown_target in case.foreign:
            if unknown_target not in unknown_replies:
                unknown_replies[unknown_target] = _normalised(
                    act(case.actor, unknown_target), unknown_target
                )
            unknown = unknown_replies[unknown_target]
            before = state(target)
            reply = act(case.actor, target)
            after = state(target)
            if _normalised(reply, target) != unknown or any(m in reply.body for m in markers):
                seen.append(f"{target} -> {_short(reply)}, unknown -> {_short(unknown, 80)}")
            if before != after:
                seen.append(f"{target} changed: {before!r} -> {after!r}")
        detail = f"own {case.own} -> {own.status}" + ("" if control else f" {own.body[:160]!r}")
        detail += f"; foreign: {'; '.join(seen) if seen else 'refused as unknown, unchanged'}"
        observations[name] = Observation(control=control, leak=bool(seen), detail=detail)
    return combine(observations)


def probe_create(
    cases: Mapping[str, tuple[Actor, int]],
    *,
    create: Callable[[Actor], tuple[Reply, int | None]],
    household_of: Callable[[int], int | None],
    own_ok: Callable[[Reply], bool] = succeeded,
) -> Observation:
    """A create lands in the caller's household: never another one, never the decoy.

    ``cases`` maps a name to the actor and the household its row must land
    in. ``create`` returns the reply and the new row's id; ``household_of``
    reads that row's household as the owner.
    """
    observations: dict[str, Observation] = {}
    for name, (actor, expected) in cases.items():
        reply, row_id = create(actor)
        landed = household_of(row_id) if row_id is not None else None
        control = own_ok(reply) and landed is not None
        leak = landed is not None and landed != expected
        observations[name] = Observation(
            control=control,
            leak=leak,
            detail=f"{_short(reply, 80)}; row {row_id} landed in household {landed}, "
            f"expected {expected}",
        )
    return combine(observations)


def _first_difference(before: str, after: str) -> str:
    """Where two bodies part, with a little context on each side."""
    index = next(
        (i for i, (x, y) in enumerate(zip(before, after, strict=False)) if x != y),
        min(len(before), len(after)),
    )
    start = max(0, index - 60)
    return f"before ...{before[start : index + 100]!r} after ...{after[start : index + 100]!r}"


@dataclass
class World:
    """The isolation database, its app and the corpus, for one session of one pass."""

    corpus: TwinCorpus
    isolation_pass: IsolationPass
    #: The owner's URL (asyncpg): sees every row, whatever the pass.
    owner_url: str
    #: The URL the app connects with: the pass's role.
    app_url: str
    #: The isolation app.
    app: FastAPI | None = None
    #: A client with the app's lifespan running. Actors call through it with a
    #: bearer token and no cookie.
    client: TestClient | None = None
    _owner_engine: Engine | None = field(default=None, repr=False)

    def request(self, actor: Actor, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """``method path`` as ``actor``: a bearer token, never a cookie."""
        if self.client is None:
            raise RuntimeError("this world has no app; request the isolation_world fixture")
        self.client.cookies.clear()
        headers = {**kwargs.pop("headers", {}), "Authorization": f"Bearer {actor.token}"}
        return self.client.request(method, path, headers=headers, **kwargs)

    def reply(self, actor: Actor, method: str, path: str, **kwargs: Any) -> Reply:
        """What ``request`` returned; a server error is a ``500`` reply naming the exception.

        The test client re-raises an exception the app did not handle. As a
        reply it is compared like any other: a ``500`` for another household's
        id, where an unknown id gets a ``404``, tells the caller the row exists.
        """
        try:
            response = self.request(actor, method, path, **kwargs)
        except Exception as error:
            return Reply(500, f"{type(error).__name__}: {error}"[:400])
        return Reply(response.status_code, response.text)

    def run_async(self, function: Callable[[], Awaitable[T]]) -> T:
        """Await ``function()`` in the app's event loop, with no household set.

        The app's engines belong to that loop. The test's own household is
        cleared first, so the code under test must set its own.
        """
        if self.client is None or self.client.portal is None:
            raise RuntimeError("this world has no running app; request the isolation_world fixture")

        async def without_household() -> T:
            from library.tenancy import current_household

            token = current_household.set(None)
            try:
                return await function()
            finally:
                current_household.reset(token)

        return self.client.portal.call(without_household)

    def owner_rows(self, sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        """Rows of ``sql`` (psycopg ``%(name)s`` parameters) read as the owner."""
        with psycopg.connect(procrastinate_conninfo(self.owner_url)) as connection:
            return connection_rows(connection)(sql, params)

    def owner_execute(self, sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        """Run ``sql`` as the owner and commit; its rows, if it returns any."""
        with psycopg.connect(procrastinate_conninfo(self.owner_url)) as connection:
            cursor = connection.execute(sql, params)
            rows = [tuple(row) for row in cursor.fetchall()] if cursor.description else []
            connection.commit()
            return rows

    @contextmanager
    def owner_session(self) -> Iterator[Session]:
        """A synchronous ORM session as the owner, which sees and writes every household."""
        if self._owner_engine is None:
            url = make_url(self.owner_url).set(drivername="postgresql+psycopg")
            self._owner_engine = create_engine(url, poolclass=NullPool)
        with Session(self._owner_engine, expire_on_commit=False) as session:
            yield session

    def queued(self, **args: object) -> int:
        """How many jobs the app has queued with every one of ``args`` among its arguments."""
        connector = job_app.connector
        if not isinstance(connector, InMemoryConnector):
            raise RuntimeError("the isolation app queues jobs in memory; this is not that app")
        return sum(
            1
            for job in connector.jobs.values()
            if all(job["args"].get(key) == value for key, value in args.items())
        )

    def household_of(self, table: str) -> Callable[[int], int | None]:
        """Reads the ``household_id`` of a row of ``table`` by id, as the owner."""
        if table not in TENANT_TABLES:
            raise ValueError(f"{table} is not a tenant table")
        # The table name comes from TENANT_TABLES, never from input.
        sql = f"SELECT household_id FROM {table} WHERE id = %(id)s"

        def read(row_id: int) -> int | None:
            rows = self.owner_rows(sql, {"id": row_id})
            return int(rows[0][0]) if rows else None

        return read


def connection_rows(connection: "psycopg.Connection[Any]") -> Rows:
    """A :data:`Rows` over one open connection, inside its open transaction."""

    def rows(sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        return [tuple(row) for row in connection.execute(sql, params).fetchall()]

    return rows


@dataclass
class Scratch:
    """Rows a probe writes for itself, deleted as the owner when the probe ends.

    The corpus is seeded once per session and shared by every probe, so a
    probe that writes works on rows of its own: a write that leaks then
    changes nothing another probe reads.
    """

    world: World
    _rows: list[tuple[type[Base], int]] = field(default_factory=list)
    _callbacks: list[Callable[[], None]] = field(default_factory=list)

    def add(self, *rows: Base) -> list[int]:
        """Insert ``rows`` as the owner, in order; their ids. Each must name its household."""
        with self.world.owner_session() as session:
            ids: list[int] = []
            for row in rows:
                session.add(row)
                session.flush()
                ids.append(int(row.id))  # type: ignore[attr-defined]
            session.commit()
        for row, row_id in zip(rows, ids, strict=True):
            self.adopt(type(row), row_id)
        return ids

    def one(self, row: Base) -> int:
        """Insert one row; its id."""
        return self.add(row)[0]

    def adopt(self, model: type[Base], row_id: int) -> None:
        """Delete this row at the end too: one a probe made through the app."""
        self._rows.append((model, row_id))

    def on_cleanup(self, callback: Callable[[], None]) -> None:
        """Run ``callback`` at the end, before the rows are deleted."""
        self._callbacks.append(callback)

    def cleanup(self) -> None:
        for callback in reversed(self._callbacks):
            callback()
        self._callbacks.clear()
        if self._rows:
            with self.world.owner_session() as session:
                for model, row_id in reversed(self._rows):
                    table = model.__table__
                    session.execute(delete(table).where(table.c.id == row_id))
                session.commit()
            self._rows.clear()


@contextmanager
def elevated(world: World, *actors: Actor) -> Iterator[None]:
    """``actors`` are admins of every household they belong to, for the length of the block.

    The household-admin routes (renaming, merging and deleting shared
    taxonomy, projects and matters, currencies, permanent delete) read the
    caller's membership role. A probe of those routes needs it to reach its
    own household's rows at all. Only ``member`` and ``viewer`` memberships
    are raised (A and B own theirs already), and they are put back however
    the block ends. The operator flag is :func:`as_operator`, and is not
    touched here.
    """
    ids = [actor.user_id for actor in actors]
    below_admin = "user_id = ANY(%(ids)s) AND role IN ('member', 'viewer')"
    raised = world.owner_rows(
        f"SELECT household_id, user_id, role FROM household_memberships WHERE {below_admin}",
        {"ids": ids},
    )
    world.owner_execute(
        f"UPDATE household_memberships SET role = 'admin' WHERE {below_admin}", {"ids": ids}
    )
    try:
        yield
    finally:
        for household_id, user_id, role in raised:
            world.owner_execute(
                "UPDATE household_memberships SET role = %(role)s "
                "WHERE household_id = %(h)s AND user_id = %(u)s",
                {"role": role, "h": household_id, "u": user_id},
            )


@contextmanager
def as_operator(world: World, *actors: Actor) -> Iterator[None]:
    """``actors`` hold the operator flag (``users.is_admin``) for the length of the block.

    It opens the operator's routes and nothing in a household: a household
    route still reads the actor's membership role. Cleared however the block
    ends.
    """
    ids = [actor.user_id for actor in actors]
    world.owner_execute("UPDATE users SET is_admin = true WHERE id = ANY(%(ids)s)", {"ids": ids})
    try:
        yield
    finally:
        world.owner_execute(
            "UPDATE users SET is_admin = false WHERE id = ANY(%(ids)s)", {"ids": ids}
        )


@contextmanager
def throwaway(world: World) -> Iterator[Scratch]:
    """A :class:`Scratch` whose rows are gone when the block ends, however it ends."""
    scratch = Scratch(world)
    try:
        yield scratch
    finally:
        scratch.cleanup()


def probe_differential(
    world: World,
    *,
    reads: Mapping[str, tuple[Callable[[], Reply], str | None]],
    seed: Callable[[Scratch], None],
    foreign_markers: Iterable[str],
    normalise: Callable[[str], str] = lambda body: body,
) -> Observation:
    """A list or aggregate does not move when another household's data does.

    Each read (by name: the reply, and the marker the reader's own data must
    show, or ``None``) runs twice: before and after ``seed`` writes hostile
    rows into other households. The hostile rows carry A's own marker, so a
    leak cannot hide from the marker grep by looking like A's data: the two
    replies must be byte-identical (after ``normalise`` takes out values that
    change on their own), and neither may show another household's marker.
    """
    markers = list(foreign_markers)
    before = {name: read() for name, (read, _) in reads.items()}
    with throwaway(world) as scratch:
        seed(scratch)
        after = {name: read() for name, (read, _) in reads.items()}
    observations: dict[str, Observation] = {}
    for name, (_, own_marker) in reads.items():
        first, second = before[name], after[name]
        control = first.status == 200 and (own_marker is None or own_marker in first.body)
        moved = first.status != second.status or normalise(first.body) != normalise(second.body)
        found = sorted({m for m in markers if m in first.body or m in second.body})
        detail = f"status {first.status} -> {second.status}; own data " + (
            "found" if control else f"missing from {first.body[:160]!r}"
        )
        if moved:
            detail += f"; moved with the hostile rows: {_first_difference(first.body, second.body)}"
        if found:
            detail += f"; foreign markers found: {found}"
        if not moved and not found:
            detail += "; unmoved, no foreign marker"
        observations[name] = Observation(control=control, leak=moved or bool(found), detail=detail)
    return combine(observations)


#: Where a reply names a row's id or a timestamp, which differ between two
#: otherwise identical writes.
_ID_FIELD = re.compile(r'("(?:\w+_)?id"\s*:\s*)\d+')
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")


def _shape(reply: Reply, values: Iterable[str]) -> Reply:
    """``reply`` with each of ``values``, every id field and every timestamp replaced."""
    body = reply.body
    for value in sorted(set(values), key=len, reverse=True):
        body = body.replace(value, "{value}")
    body = _TIMESTAMP.sub("{time}", _ID_FIELD.sub(r"\1{id}", body))
    return Reply(reply.status, body)


def probe_collision(
    world: World,
    *,
    table: str,
    column: str,
    write: Callable[[str], Reply],
    taken: str,
    fresh: str,
    holder: int,
    writer: int,
    stored: Callable[[str], str] = lambda value: value,
    shown: Callable[[str], Iterable[str]] = lambda value: (),
    creates: bool = True,
) -> Observation:
    """One household writes a value another already holds: answered as for a value no one holds.

    ``write`` (as an actor of household ``writer``) is called twice: with
    ``fresh``, a value no household holds (the control: it must succeed and
    the row hold it in ``writer`` only), then with ``taken``, which household
    ``holder`` already holds. ``stored`` maps what is written to what
    ``table.column`` stores (a name to its slug, say), and ``shown`` to any
    other form the reply shows it in (a display name derived from a slug).

    Isolated means the two replies are the same, the values, ids and
    timestamps aside: a ``409``, a ``500`` or another body for ``taken`` tells
    the writer the value exists elsewhere. Afterwards both households hold
    ``taken`` in a row of their own, and the holder's row is unchanged.

    ``creates``: the write makes a new row (deleted here afterwards, in the
    writer's household), rather than renaming one the caller cleans up.
    """
    if table not in TENANT_TABLES:
        raise ValueError(f"{table} is not a tenant table")
    # Names from TENANT_TABLES and the recipe's own constants, never input.
    holders_sql = f"SELECT household_id FROM {table} WHERE {column} = %(v)s ORDER BY household_id"
    held_sql = f"SELECT * FROM {table} WHERE household_id = %(h)s AND {column} = %(v)s"

    def holders(value: str) -> list[int]:
        return [int(row[0]) for row in world.owner_rows(holders_sql, {"v": stored(value)})]

    def held() -> list[tuple[Any, ...]]:
        return world.owner_rows(held_sql, {"h": holder, "v": stored(taken)})

    try:
        fresh_reply = write(fresh)
        fresh_holders = holders(fresh)
        before = held()
        taken_reply = write(taken)
        after = held()
        taken_holders = holders(taken)
    finally:
        if creates:
            world.owner_execute(
                f"DELETE FROM {table} WHERE household_id = %(h)s AND {column} = ANY(%(vs)s)",
                {"h": writer, "vs": [stored(fresh), stored(taken)]},
            )
    values = [fresh, taken, stored(fresh), stored(taken), *shown(fresh), *shown(taken)]
    fresh_shape, taken_shape = _shape(fresh_reply, values), _shape(taken_reply, values)
    same = fresh_shape == taken_shape
    control = succeeded(fresh_reply) and fresh_holders == [writer] and bool(before)
    leak = not same or before != after or taken_holders != sorted({holder, writer})
    detail = (
        f"fresh value -> {_short(fresh_reply, 120)}, held by {fresh_holders}; "
        f"{holder}'s value -> {_short(taken_reply, 200)}, then held by {taken_holders}; "
        f"the holder's row {'unchanged' if before == after else f'{before!r} -> {after!r}'}"
    )
    if not same and fresh_shape.status == taken_shape.status:
        detail += f"; the replies differ: {_first_difference(fresh_shape.body, taken_shape.body)}"
    return Observation(control=control, leak=leak, detail=detail)


def clean_of(reply: Reply, markers: Iterable[str], *, what: str) -> Observation:
    """A reply that must be ``200`` and show none of ``markers``."""
    found = sorted({m for m in markers if m in reply.body})
    return Observation(
        control=reply.status == 200,
        leak=bool(found),
        detail=f"{what} -> {reply.status}; foreign markers: {found or 'none'}",
    )


@dataclass(frozen=True)
class ProbeContext:
    """What a recipe gets: the world, and the test's monkeypatch."""

    world: World
    monkeypatch: pytest.MonkeyPatch


Recipe = Callable[[ProbeContext], Observation]


class RecipeKind(enum.StrEnum):
    """Which test module runs a recipe (see the module docstring)."""

    SURFACE = "surface"
    CROSS_ACCESS = "cross access"
    LIST_AGGREGATE = "list and aggregate"
    COLLISION = "collision"
    MCP = "mcp tool"
    STREAM = "event stream"
    PIPELINE = "pipeline"


#: Every probe, keyed by the id it checks.
RECIPES: dict[str, Recipe] = {}

#: The kind of each probe in :data:`RECIPES`.
RECIPE_KINDS: dict[str, RecipeKind] = {}


def recipe(surface: str, kind: RecipeKind = RecipeKind.SURFACE) -> Callable[[Recipe], Recipe]:
    """Register the decorated function as the probe of ``surface``."""

    def register(function: Recipe) -> Recipe:
        if surface in RECIPES:
            raise ValueError(f"two recipes for {surface!r}")
        RECIPES[surface] = function
        RECIPE_KINDS[surface] = kind
        return function

    return register


def surfaces_of(kind: RecipeKind) -> frozenset[str]:
    """The ids whose recipe is of ``kind``."""
    return frozenset(surface for surface, k in RECIPE_KINDS.items() if k is kind)


def working_in_a(corpus: TwinCorpus) -> dict[str, Actor]:
    """The actors who work in A: A's owner, and M bound to A."""
    return {"a": corpus.actor_a, "m": corpus.actor_m}


def mcp_working_in_a(corpus: TwinCorpus) -> dict[str, Actor]:
    """The MCP callers who work in A: :func:`working_in_a`, and M over OAuth tied to A.

    An OAuth access token reaches only ``/mcp``, so only the MCP probes call with it.
    """
    return {**working_in_a(corpus), "m_oauth": corpus.actor_m_oauth}


def foreign_markers(corpus: TwinCorpus) -> list[str]:
    """What only another household's data shows to A.

    B's and the decoy's markers, and the suffix B's values carry while they
    are twin pending: a sender, key or slug of B's has no marker of its own.
    """
    return [corpus.b.marker, corpus.decoy_marker, *([TWIN_PENDING_SUFFIX] if TWIN_PENDING else [])]


def token() -> str:
    """A short random token that makes a probe's value one no other row has."""
    return secrets.token_hex(6)


# ------------------------------------------------------------------ documents

#: A hand-written read of one document with no household predicate: what the
#: documents routes amount to before anything isolates them.
LEAKY_DOCUMENT_SQL: str = "SELECT title, ocr_text FROM documents WHERE id = %(id)s"

#: The same read, scoped to the reader's household.
SCOPED_DOCUMENT_SQL: str = (
    "SELECT title, ocr_text FROM documents WHERE id = %(id)s AND household_id = %(household_id)s"
)


def sql_document_reader(conninfo: str, sql: str, household_id: int) -> Callable[[int], Reply]:
    """A by-id reader over ``sql``: ``200`` and the row's text, or ``404``."""

    def read(document_id: int) -> Reply:
        with psycopg.connect(conninfo) as connection:
            row = connection.execute(
                sql, {"id": document_id, "household_id": household_id}
            ).fetchone()
        if row is None:
            return Reply(404, "document not found")
        return Reply(200, " ".join(str(value) for value in row))

    return read


def scoped_document_reader(conninfo: str, household_id: int) -> Callable[[int], Reply]:
    """The scoped reader, unless ``LIBRARY_TEST_SABOTAGE`` names ``documents``.

    Sabotaged, it drops the household predicate, which is all that isolates it.
    """
    sql = LEAKY_DOCUMENT_SQL if sabotaged("documents") else SCOPED_DOCUMENT_SQL
    return sql_document_reader(conninfo, sql, household_id)


def document_probe(corpus: TwinCorpus, read: Callable[[int], Reply]) -> Observation:
    """The documents cross-access probe, as household A, over any by-id reader."""
    return probe_by_id(
        read,
        own_id=corpus.a.letter_document_id,
        own_marker=corpus.a.marker,
        foreign_ids=[corpus.b.letter_document_id, corpus.decoy_document_id],
        foreign_markers=[corpus.b.marker, corpus.decoy_marker],
        unknown_id=corpus.unknown_document_id,
    )


# ---------------------------------------------------------------------- money


def money_pairing_observation(corpus: TwinCorpus, rows: Rows) -> Observation:
    """Each household's twin money pair is one payment, of that household only.

    A and B hold the same amount, date and reference on a payment due and a
    payment made. The payment views pair by sender, and since migration 0051
    by household as well: they read only the household the session works in
    and match ``household_id`` on every join. So the probe reads them once
    in A and once in B, on one connection as the owner, whom row-level
    security does not bind (``rows`` runs inside one transaction, so the
    household it sets holds until the next).

    The leak is a payment spanning households, another household's document
    seen at all, or a pair left with no canonical document (dropped from its
    household's totals).
    """
    pairs = {
        "a": (corpus.a.due_document_id, corpus.a.made_document_id),
        "b": (corpus.b.due_document_id, corpus.b.made_document_id),
    }
    households = {"a": corpus.a.household_id, "b": corpus.b.household_id}
    ids = [doc for pair in pairs.values() for doc in pair]
    paired: dict[str, bool] = {}
    canonical_count: dict[str, int] = {}
    foreign: dict[str, list[int]] = {}
    crossing: list[tuple[Any, ...]] = []
    for letter, household_id in households.items():
        rows("SELECT set_config('app.household_id', %(h)s, true)", {"h": str(household_id)})
        payment_of: dict[int, int] = dict(
            rows(
                "SELECT document_id, payment_id FROM payments WHERE document_id = ANY(%(ids)s)",
                {"ids": ids},
            )
        )
        spans = rows(
            "SELECT p.payment_id, "
            "array_agg(DISTINCT d.household_id ORDER BY d.household_id) "
            "FROM payments p JOIN documents d ON d.id = p.document_id "
            "WHERE p.payment_id IN "
            "(SELECT payment_id FROM payments WHERE document_id = ANY(%(ids)s)) "
            "GROUP BY p.payment_id",
            {"ids": ids},
        )
        canonical: dict[int, bool] = dict(
            rows(
                "SELECT document_id, is_canonical FROM spend_facts "
                "WHERE line_id IS NULL AND document_id = ANY(%(ids)s)",
                {"ids": ids},
            )
        )
        due, made = pairs[letter]
        paired[letter] = payment_of.get(due) is not None and payment_of.get(due) == payment_of.get(
            made
        )
        canonical_count[letter] = sum(1 for doc in pairs[letter] if canonical.get(doc) is True)
        foreign[letter] = sorted(doc for doc in payment_of if doc not in pairs[letter])
        crossing += [row for row in spans if len(row[1]) > 1]
    control = paired["a"]
    leak = (
        bool(crossing)
        or any(foreign.values())
        or not paired["b"]
        or any(count != 1 for count in canonical_count.values())
    )
    detail = (
        f"paired {paired}; canonical per pair {canonical_count}; "
        f"other households' documents seen {foreign}; "
        f"payments spanning households {crossing}"
    )
    return Observation(control=control, leak=leak, detail=detail)


@recipe("money.pairing", RecipeKind.PIPELINE)
def money_pairing(ctx: ProbeContext) -> Observation:
    """The payment views read as the owner, once in each household."""
    with psycopg.connect(procrastinate_conninfo(ctx.world.owner_url)) as connection:
        return money_pairing_observation(ctx.world.corpus, connection_rows(connection))


# ------------------------------------------------------------------- worker


@recipe("worker.context", RecipeKind.PIPELINE)
def worker_context(ctx: ProbeContext) -> Observation:
    """Each document job, named for A, refuses B's document; named for B, runs in B.

    The job's body is stubbed at the seam it calls (as in
    ``tests/test_job_households.py``) and records the household it runs in.
    A job that names another household must raise before reaching the seam.
    """
    from library import jobs
    from library.tenancy import current_household
    from tests.test_job_households import _DOCUMENT_TASKS

    corpus = ctx.world.corpus
    seen: list[int | None] = []

    async def record(*args: object, **kwargs: object) -> None:
        seen.append(current_household.get())

    for seams in _DOCUMENT_TASKS.values():
        for seam in seams:
            ctx.monkeypatch.setattr(jobs, seam, record)

    document_id = corpus.b.letter_document_id
    refused: list[str] = []
    failed: list[str] = []
    ran_foreign: list[str] = []
    ran_own: list[str] = []
    for task_name in sorted(_DOCUMENT_TASKS):
        task = getattr(jobs, task_name)
        start = len(seen)
        try:
            ctx.world.run_async(
                partial(task, document_id=document_id, household_id=corpus.a.household_id)
            )
        except jobs.HouseholdMismatchError:
            refused.append(task_name)
        except Exception as error:
            # Not refused: it went looking for B's row in A. Row-level security
            # hides it there, so the job fails as for a missing row.
            failed.append(f"{task_name} ({type(error).__name__})")
        if len(seen) > start:
            ran_foreign.append(task_name)
        start = len(seen)
        ctx.world.run_async(
            partial(task, document_id=document_id, household_id=corpus.b.household_id)
        )
        if seen[start:] and set(seen[start:]) == {corpus.b.household_id}:
            ran_own.append(task_name)
    tasks = sorted(_DOCUMENT_TASKS)
    return Observation(
        control=ran_own == tasks,
        leak=bool(ran_foreign) or refused != tasks,
        detail=f"ran in B: {ran_own}; refused for A: {refused}; ran for A anyway: {ran_foreign}; "
        f"failed for A without refusing: {failed}",
    )


# --------------------------------------------------------------- the catalog


def rls_catalog(rows: Rows) -> dict[str, tuple[bool, bool, int]]:
    """Each tenant table's ``(relrowsecurity, relforcerowsecurity, policy count)``."""
    found = rows(
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
        "(SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') "
        "AND c.relname = ANY(%(tables)s)",
        {"tables": sorted(TENANT_TABLES)},
    )
    return {
        name: (rowsecurity, force, int(policies)) for name, rowsecurity, force, policies in found
    }


def unprotected_tables(catalog: dict[str, tuple[bool, bool, int]]) -> frozenset[str]:
    """Tenant tables missing row-level security, forcing it, or a policy."""
    return frozenset(
        name
        for name, (rowsecurity, force, policies) in catalog.items()
        if not (rowsecurity and force and policies > 0)
    )


@recipe("rls.catalog")
def rls_catalog_probe(ctx: ProbeContext) -> Observation:
    """Every tenant table has row-level security, forced, with at least one policy."""
    catalog = rls_catalog(ctx.world.owner_rows)
    missing = unprotected_tables(catalog)
    return Observation(
        control=set(catalog) == TENANT_TABLES,
        leak=bool(missing),
        detail=f"{len(catalog)} of {len(TENANT_TABLES)} tenant tables found; "
        f"unprotected: {sorted(missing)}",
    )


# The route recipes register themselves on import. Imported last: they build on
# everything above, and every importer of RECIPES must see them.
from tests.isolation import (  # noqa: E402, F401
    recipes_activity,
    recipes_admin,
    recipes_documents,
    recipes_events,
    recipes_households,
    recipes_mcp,
    recipes_money,
    recipes_pipeline,
    recipes_taxonomy,
)
