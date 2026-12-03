"""Probes: how each surface is checked for a leak across households.

A **recipe** acts as household A (or as M, who is in both and bound to A)
against the twin corpus and returns an :class:`Observation` with two facts:

- ``control``: the actor reached its own household's twin. A probe whose
  control fails proves nothing, so every test asserts it first.
- ``leak``: the actor reached household B's twin, or the decoy household's.

``test_ledger.py`` runs every recipe. For a ledgered id it asserts the leak
is still there (``test_still_leaks``); for any other id it asserts there is
none (``test_isolated``). A recipe is registered with :func:`recipe` under the
id it probes: a route key from ``route_classes.ROUTE_CLASSES`` or a surface id.

**Sabotage.** ``LIBRARY_TEST_SABOTAGE`` names surfaces, comma-separated, whose
isolation mechanism the harness switches off, to prove a probe goes red when
isolation is lost (``test_proves_red.py``). Today the only documents isolation
there is to switch off is :data:`SCOPED_DOCUMENT_SQL`'s household predicate;
when row-level security and the app's own filters isolate documents, the
sabotage switches those off as well.
"""

import os
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any, TypeVar

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from library.jobs import procrastinate_conninfo
from library.models import TENANT_TABLES
from tests.isolation.corpus import Actor, TwinCorpus
from tests.isolation.passes import IsolationPass

T = TypeVar("T")

#: Runs one query (psycopg ``%(name)s`` parameters) and returns its rows.
Rows = Callable[[str, dict[str, Any]], list[tuple[Any, ...]]]

#: Names the surfaces whose isolation the harness switches off (comma-separated).
SABOTAGE_ENV: str = "LIBRARY_TEST_SABOTAGE"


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


def _normalised(reply: Reply, requested_id: int) -> Reply:
    """``reply`` with the id it was asked for replaced, so two misses compare equal."""
    return Reply(reply.status, reply.body.replace(str(requested_id), "{id}"))


def probe_by_id(
    read: Callable[[int], Reply],
    *,
    own_id: int,
    own_marker: str,
    foreign_ids: Sequence[int],
    foreign_markers: Iterable[str],
    unknown_id: int,
) -> Observation:
    """Read one row by id: the actor's own, other households', and one that does not exist.

    Isolated means another household's row reads exactly like an id no row
    has (the status and the body, the id itself aside) and shows none of
    that household's markers. Anything else is a leak, a ``403`` included:
    it tells the caller the row exists.
    """
    markers = list(foreign_markers)
    own = read(own_id)
    unknown = _normalised(read(unknown_id), unknown_id)
    control = own.status == 200 and own_marker in own.body
    seen: list[str] = []
    for foreign_id in foreign_ids:
        reply = read(foreign_id)
        if _normalised(reply, foreign_id) != unknown or any(m in reply.body for m in markers):
            seen.append(f"{foreign_id} -> {reply.status} {reply.body[:160]!r}")
    detail = (
        f"own {own_id} -> {own.status} (marker {'found' if control else 'missing'}); "
        f"unknown -> {unknown.status} {unknown.body[:80]!r}; "
        f"foreign: {'; '.join(seen) if seen else 'all read as unknown'}"
    )
    return Observation(control=control, leak=bool(seen), detail=detail)


def probe_listing(
    read: Callable[[], Reply], *, own_marker: str, foreign_markers: Iterable[str]
) -> Observation:
    """Read a listing: the actor's own marker must show, no other household's may."""
    reply = read()
    found = [marker for marker in foreign_markers if marker in reply.body]
    control = reply.status == 200 and own_marker in reply.body
    detail = f"status {reply.status}; own marker {'found' if control else 'missing'}; " + (
        f"foreign markers found: {found}" if found else "no foreign marker"
    )
    return Observation(control=control, leak=bool(found), detail=detail)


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

    def request(self, actor: Actor, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """``method path`` as ``actor``: a bearer token, never a cookie."""
        if self.client is None:
            raise RuntimeError("this world has no app; request the isolation_world fixture")
        self.client.cookies.clear()
        headers = {**kwargs.pop("headers", {}), "Authorization": f"Bearer {actor.token}"}
        return self.client.request(method, path, headers=headers, **kwargs)

    def reply(self, actor: Actor, method: str, path: str, **kwargs: Any) -> Reply:
        response = self.request(actor, method, path, **kwargs)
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


def connection_rows(connection: "psycopg.Connection[Any]") -> Rows:
    """A :data:`Rows` over one open connection, inside its open transaction."""

    def rows(sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        return [tuple(row) for row in connection.execute(sql, params).fetchall()]

    return rows


@dataclass(frozen=True)
class ProbeContext:
    """What a recipe gets: the world, and the test's monkeypatch."""

    world: World
    monkeypatch: pytest.MonkeyPatch


Recipe = Callable[[ProbeContext], Observation]

#: Every probe, keyed by the id it checks.
RECIPES: dict[str, Recipe] = {}


def recipe(surface: str) -> Callable[[Recipe], Recipe]:
    """Register the decorated function as the probe of ``surface``."""

    def register(function: Recipe) -> Recipe:
        if surface in RECIPES:
            raise ValueError(f"two recipes for {surface!r}")
        RECIPES[surface] = function
        return function

    return register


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


@recipe("GET /api/documents/{document_id}")
def document_detail(ctx: ProbeContext) -> Observation:
    """A, and M bound to A, read A's letter, B's twin letter and the decoy's."""
    world = ctx.world

    def reader(actor: Actor) -> Callable[[int], Reply]:
        def read(document_id: int) -> Reply:
            return world.reply(actor, "GET", f"/api/documents/{document_id}")

        return read

    observations = [
        document_probe(world.corpus, reader(actor))
        for actor in (world.corpus.actor_a, world.corpus.actor_m)
    ]
    return Observation(
        control=all(o.control for o in observations),
        leak=any(o.leak for o in observations),
        detail=" | ".join(
            f"{name}: {o.detail}" for name, o in zip("am", observations, strict=True)
        ),
    )


@recipe("GET /api/documents")
def document_list(ctx: ProbeContext) -> Observation:
    """A lists documents: A's marker must show, B's and the decoy's must not."""
    world = ctx.world
    corpus = world.corpus
    return probe_listing(
        lambda: world.reply(corpus.actor_a, "GET", "/api/documents", params={"limit": 100}),
        own_marker=corpus.a.marker,
        foreign_markers=[corpus.b.marker, corpus.decoy_marker],
    )


# ---------------------------------------------------------------------- money


def money_pairing_observation(corpus: TwinCorpus, rows: Rows) -> Observation:
    """Each household's twin money pair is one payment, of that household only.

    A and B hold the same amount, date and reference on a payment due and a
    payment made. The payment views pair by sender, so the pairs could only
    cross households through a shared sender row, which the composite
    household keys refuse. Read as the owner, which sees every household.
    The leak is a payment spanning households, or a pair left with no
    canonical document (dropped from its household's totals).
    """
    pairs = {
        "a": (corpus.a.due_document_id, corpus.a.made_document_id),
        "b": (corpus.b.due_document_id, corpus.b.made_document_id),
    }
    ids = [doc for pair in pairs.values() for doc in pair]
    payment_of: dict[int, int] = dict(
        rows(
            "SELECT document_id, payment_id FROM payments WHERE document_id = ANY(%(ids)s)",
            {"ids": ids},
        )
    )
    spans = rows(
        "SELECT p.payment_id, array_agg(DISTINCT d.household_id ORDER BY d.household_id) "
        "FROM payments p JOIN documents d ON d.id = p.document_id "
        "WHERE p.payment_id IN (SELECT payment_id FROM payments WHERE document_id = ANY(%(ids)s)) "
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
    paired = {
        letter: payment_of.get(due) is not None and payment_of.get(due) == payment_of.get(made)
        for letter, (due, made) in pairs.items()
    }
    canonical_count = {
        letter: sum(1 for doc in pair if canonical.get(doc) is True)
        for letter, pair in pairs.items()
    }
    crossing = [row for row in spans if len(row[1]) > 1]
    control = paired["a"]
    leak = (
        bool(crossing) or not paired["b"] or any(count != 1 for count in canonical_count.values())
    )
    detail = (
        f"paired {paired}; canonical per pair {canonical_count}; "
        f"payments spanning households {crossing}"
    )
    return Observation(control=control, leak=leak, detail=detail)


@recipe("money.pairing")
def money_pairing(ctx: ProbeContext) -> Observation:
    """The payment views, read as the owner, which sees every household."""
    return money_pairing_observation(ctx.world.corpus, ctx.world.owner_rows)


# ------------------------------------------------------------------- worker


@recipe("worker.context")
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
