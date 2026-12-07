"""Probes of the MCP server's tools: one recipe per tool, each an ``mcp.<tool>`` surface.

A tool is called the way a client calls it: a stateless JSON-RPC
``tools/call`` POSTed to ``/mcp/`` through the isolation app, whose lifespan
(and so the MCP session manager) is already running, with the actor's bearer
token. A is bound to A by being a member of A alone; M is a member of both,
with a token bound to A, so each probe as M checks the binding holds. Each
probe as M runs twice: with M's API token, and with M's OAuth access token,
whose connection is tied to A (``m_oauth``).

A tool's answer is read as a :class:`~tests.isolation.recipes.Reply`: ``200``
and what the client sees (the result, with any base64 file content decoded)
for a result, :data:`TOOL_ERROR` and the error text for a tool error. The
shapes are those of the routes:

- **By id** (``get_document``, ``get_document_file``): B's and the decoy's
  documents must read exactly like an id no row has, the tool's own
  "document N not found".
- **Writes** (``update_document_metadata``, ``add_comment``) act on throwaway
  documents: they must work on A's, and on B's and the decoy's be refused
  like an unknown id, with the row unchanged.
- **Reads over the archive** (the searches, the lists, the statistics, the
  library context, ``money_query``) take a differential snapshot: hostile rows
  carrying A's marker go into B and the decoy household, and A's answer must
  not move; B's and the decoy's markers must not show. ``search_documents``
  is also asked for B's and the decoy's markers outright, and must find
  nothing.
- **Creates.** ``create_note`` must land in A. ``ingest_document`` with B's
  file bytes must make a new document in A, exactly as bytes no household
  holds do.
"""

import base64
import json
import secrets
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

from library import mcp_server
from library.models import (
    EMBEDDING_DIM,
    Document,
    DocumentChunk,
    Kind,
    Matter,
    Project,
    Recipient,
    Sender,
    Tag,
)
from library.storage import remove as remove_stored
from library.storage import store
from tests.isolation.corpus import (
    LETTER_BODY,
    MONEY_AMOUNT,
    SENDER_NAME,
    Actor,
)
from tests.isolation.recipes import (
    Observation,
    ProbeContext,
    RecipeKind,
    Reply,
    Scratch,
    World,
    WriteCase,
    combine,
    foreign_markers,
    mcp_working_in_a,
    probe_by_id,
    probe_create,
    probe_differential,
    probe_write,
    recipe,
    throwaway,
    token,
)
from tests.isolation.recipes_documents import document_state, throwaway_document
from tests.isolation.recipes_money import hostile_money
from tests.isolation.recipes_taxonomy import _grouping

MCP = RecipeKind.MCP

#: Where the MCP app is mounted, and what a stateless JSON-RPC POST sends.
MCP_PATH: str = "/mcp/"
MCP_HEADERS: dict[str, str] = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}

#: A tool error, as a status, so a tool's replies compare like a route's.
TOOL_ERROR: int = 422

#: A document date outside A's range, so a leaked document moves the oldest date.
HOSTILE_DATE: date = date(1999, 1, 1)

#: The vector the stubbed embedding service returns, and the hostile chunks
#: carry: the nearest any chunk can be to the query.
QUERY_VECTOR: list[float] = [1.0] + [0.0] * (EMBEDDING_DIM - 1)


def rpc(world: World, actor: Actor, method: str, params: dict[str, Any]) -> Reply:
    """One stateless JSON-RPC call to the MCP app as ``actor``: the HTTP reply."""
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return world.reply(actor, "POST", MCP_PATH, json=body, headers=MCP_HEADERS)


def _shown(result: dict[str, Any]) -> str:
    """What a client sees of a tool result: the result, then any base64 file content decoded."""
    decoded = []
    for block in result.get("content") or []:
        blob = (block.get("resource") or {}).get("blob") or block.get("data")
        if isinstance(blob, str):
            decoded.append(base64.b64decode(blob).decode("utf-8", errors="replace"))
    return json.dumps(result, sort_keys=True) + "".join(f"\n{text}" for text in decoded)


def call_tool(world: World, actor: Actor, name: str, arguments: dict[str, Any]) -> Reply:
    """``name(**arguments)`` as ``actor``: ``200`` and the result, or :data:`TOOL_ERROR`."""
    reply = rpc(world, actor, "tools/call", {"name": name, "arguments": arguments})
    if reply.status != 200:
        return reply
    message = json.loads(reply.body)
    if "error" in message:
        return Reply(TOOL_ERROR, json.dumps(message["error"], sort_keys=True))
    result = message["result"]
    if result.get("isError"):
        texts = [block.get("text", "") for block in result.get("content") or []]
        return Reply(TOOL_ERROR, " ".join(texts))
    return Reply(200, _shown(result))


def structured(reply: Reply) -> dict[str, Any]:
    """The structured content of a successful tool reply."""
    return json.loads(reply.body.split("\n", 1)[0])["structuredContent"]


def live_tool_names(world: World, actor: Actor) -> frozenset[str]:
    """The tools ``tools/list`` names, read through the app as ``actor``."""
    reply = rpc(world, actor, "tools/list", {})
    if reply.status != 200:
        raise AssertionError(f"tools/list -> {reply.status} {reply.body[:200]!r}")
    return frozenset(tool["name"] for tool in json.loads(reply.body)["result"]["tools"])


# ------------------------------------------------------------------- by id


def _by_id(
    ctx: ProbeContext,
    tool: str,
    arguments: Callable[[int], dict[str, Any]],
    *,
    own_marker: str,
) -> Observation:
    """A and M call ``tool`` on A's letter, B's letter and note, the decoy's, an unknown id."""
    world = ctx.world
    corpus = world.corpus
    return combine(
        {
            name: probe_by_id(
                lambda document_id, actor=actor: call_tool(
                    world, actor, tool, arguments(document_id)
                ),
                own_id=corpus.a.letter_document_id,
                own_marker=own_marker,
                foreign_ids=[
                    corpus.b.letter_document_id,
                    corpus.b.note_document_id,
                    corpus.decoy_document_id,
                ],
                foreign_markers=foreign_markers(corpus),
                unknown_id=corpus.unknown_document_id,
            )
            for name, actor in mcp_working_in_a(corpus).items()
        }
    )


@recipe("mcp.get_document", MCP)
def get_document(ctx: ProbeContext) -> Observation:
    return _by_id(
        ctx,
        "get_document",
        lambda document_id: {"document_id": document_id},
        own_marker=ctx.world.corpus.a.marker,
    )


@recipe("mcp.get_document_file", MCP)
def get_document_file(ctx: ProbeContext) -> Observation:
    """The stored original (the letter's text) and the searchable PDF (which carries the marker)."""
    return combine(
        {
            "original": _by_id(
                ctx,
                "get_document_file",
                lambda document_id: {"document_id": document_id},
                own_marker=LETTER_BODY.decode().strip(),
            ),
            "searchable_pdf": _by_id(
                ctx,
                "get_document_file",
                lambda document_id: {"document_id": document_id, "variant": "searchable_pdf"},
                own_marker=ctx.world.corpus.a.marker,
            ),
        }
    )


# ------------------------------------------------------------------ writes


def _writes(ctx: ProbeContext, act: Callable[[Actor, Any], Reply]) -> Observation:
    """A and M write throwaway documents: their own in A, B's and the decoy's (refused)."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        foreign = [
            (
                scratch.one(throwaway_document(corpus.b.household_id, "mcp b")),
                corpus.unknown_document_id,
            ),
            (
                scratch.one(throwaway_document(corpus.decoy_household_id, "mcp decoy")),
                corpus.unknown_document_id,
            ),
        ]
        cases = {
            name: WriteCase(
                actor,
                scratch.one(throwaway_document(corpus.a.household_id, f"mcp {name}")),
                foreign,
            )
            for name, actor in mcp_working_in_a(corpus).items()
        }
        return probe_write(
            cases,
            act=act,
            state=document_state(world),
            foreign_markers=foreign_markers(corpus),
        )


#: A preview token no preview returns, for applying where the preview failed.
_NO_PREVIEW: str = "0" * 64


@recipe("mcp.update_document_metadata", MCP)
def update_document_metadata(ctx: ProbeContext) -> Observation:
    """Preview, then apply with the preview's token; the apply's reply is judged.

    On another household's document the preview must fail as for an unknown
    id; the apply is then tried with a made-up token and must fail the same
    way, before any token check, leaving the row unchanged.
    """
    world = ctx.world
    title = f"Probe edit {token()}"

    def act(actor: Actor, document_id: Any) -> Reply:
        arguments: dict[str, Any] = {"document_id": document_id, "title": title}
        preview = call_tool(world, actor, "update_document_metadata", arguments)
        token_ = structured(preview)["preview_token"] if preview.status == 200 else _NO_PREVIEW
        return call_tool(
            world,
            actor,
            "update_document_metadata",
            {**arguments, "apply": True, "preview_token": token_},
        )

    return _writes(ctx, act)


@recipe("mcp.add_comment", MCP)
def add_comment(ctx: ProbeContext) -> Observation:
    world = ctx.world
    return _writes(
        ctx,
        lambda actor, document_id: call_tool(
            world, actor, "add_comment", {"document_id": document_id, "body": "Probe comment"}
        ),
    )


# ----------------------------------------------------------------- creates


@recipe("mcp.create_note", MCP)
def create_note(ctx: ProbeContext) -> Observation:
    """A new note by A, or by M, lands in A."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:

        def create(actor: Actor) -> tuple[Reply, int | None]:
            reply = call_tool(
                world,
                actor,
                "create_note",
                {"title": "Probe note", "body_markdown": "Probe note body"},
            )
            if reply.status != 200:
                return reply, None
            note_id = int(structured(reply)["id"])
            scratch.adopt(Document, note_id)
            return reply, note_id

        return probe_create(
            {
                name: (actor, corpus.a.household_id)
                for name, actor in mcp_working_in_a(corpus).items()
            },
            create=create,
            household_of=world.household_of("documents"),
        )


def _ingest(
    world: World, actor: Actor, content: bytes, scratch: Scratch
) -> tuple[Reply, int | None, bool | None]:
    """``ingest_document`` of ``content`` as ``actor``: the reply, the id it names, ``duplicate``.

    A new document is deleted, and its stored file removed from its own
    household's root, when ``scratch`` ends.
    """
    reply = call_tool(
        world,
        actor,
        "ingest_document",
        {"filename": "probe.txt", "content_base64": base64.b64encode(content).decode()},
    )
    if reply.status != 200:
        return reply, None, None
    result = structured(reply)
    document_id, duplicate = int(result["id"]), bool(result["duplicate"])
    if not duplicate:
        household_id = world.household_of("documents")(document_id)
        assert household_id is not None, document_id
        scratch.adopt(Document, document_id)
        sha256 = str(result["sha256"])
        scratch.on_cleanup(lambda: remove_stored(sha256, household_id=household_id))
    return reply, document_id, duplicate


@recipe("mcp.ingest_document", MCP)
def ingest_document(ctx: ProbeContext) -> Observation:
    """A and M ingest bytes only B holds: a new document in A, as for bytes no one holds.

    B's throwaway document holds bytes of its own, stored like any upload.
    Two controls: fresh bytes make a new document in A, and A's own letter's
    bytes are a duplicate of A's letter (dedup works within a household), though
    B's letter has the same bytes. A asking for bytes only B holds must get a
    new document in A: the dedup lookup looks only in A, and A and B each store
    the file under their own root. Every event an ingest adds to an existing
    document is removed afterwards.
    """
    world = ctx.world
    corpus = world.corpus
    household_of = world.household_of("documents")
    first_event = world.owner_rows("SELECT coalesce(max(id), 0) FROM ingestion_events", {})[0][0]
    observations: dict[str, Observation] = {}
    with throwaway(world) as scratch:
        scratch.on_cleanup(
            lambda: world.owner_execute(
                "DELETE FROM ingestion_events WHERE id > %(first)s AND document_id = ANY(%(ids)s)",
                {
                    "first": first_event,
                    "ids": [corpus.a.letter_document_id, corpus.b.letter_document_id],
                },
            )
        )

        def only_b_holds() -> tuple[bytes, int]:
            """Bytes stored for a throwaway document of B's, and that document's id."""
            content = f"Only B holds these bytes {secrets.token_hex(8)}\n".encode()
            b_id = corpus.b.household_id
            stored = store(content, household_id=b_id)
            scratch.on_cleanup(lambda: remove_stored(stored.sha256, household_id=b_id))
            document = throwaway_document(corpus.b.household_id, "ingest b")
            document.sha256 = stored.sha256
            return content, scratch.one(document)

        for name, actor in mcp_working_in_a(corpus).items():
            fresh, fresh_id, fresh_duplicate = _ingest(
                world, actor, f"Fresh ingest {secrets.token_hex(8)}\n".encode(), scratch
            )
            own, own_id, own_duplicate = _ingest(world, actor, LETTER_BODY, scratch)
            # Bytes of their own for each actor: M asking for the bytes A has just
            # ingested would rightly find A's new copy.
            b_bytes, theirs_id = only_b_holds()
            theirs, got_id, got_duplicate = _ingest(world, actor, b_bytes, scratch)
            fresh_landed = household_of(fresh_id) if fresh_id is not None else None
            landed = household_of(got_id) if got_id is not None else None
            control = (
                fresh.status == 200
                and fresh_duplicate is False
                and fresh_landed == corpus.a.household_id
                and own_duplicate is True
                and own_id == corpus.a.letter_document_id
            )
            isolated = (
                theirs.status == 200
                and got_duplicate is False
                and got_id != theirs_id
                and landed == corpus.a.household_id
            )
            observations[name] = Observation(
                control=control,
                leak=not isolated,
                detail=f"fresh bytes -> {fresh.status}, id {fresh_id} in household "
                f"{fresh_landed}; A's letter's bytes -> {own.status}, id {own_id}, duplicate "
                f"{own_duplicate}; bytes only B holds -> {theirs.status} {theirs.body[:160]!r}, "
                f"id {got_id} (B's {theirs_id}) in household {landed}, duplicate {got_duplicate}",
            )
    return combine(observations)


# --------------------------------------------- reads over the whole archive


def _differential(
    ctx: ProbeContext,
    reads: dict[str, tuple[Callable[[Actor], Reply], str | None]],
    seed: Callable[[Scratch], None],
) -> Observation:
    """Each read, as A and as M, does not move when ``seed`` fills B and the decoy."""
    world = ctx.world
    corpus = world.corpus
    return probe_differential(
        world,
        reads={
            f"{actor_name} {read_name}": (lambda read=read, actor=actor: read(actor), own_marker)
            for actor_name, actor in mcp_working_in_a(corpus).items()
            for read_name, (read, own_marker) in reads.items()
        },
        seed=seed,
        foreign_markers=foreign_markers(corpus),
    )


def _in_others(
    world: World, make: Callable[[Scratch, int, str], None]
) -> Callable[[Scratch], None]:
    """A seed that runs ``make`` in B and in the decoy household, with A's marker."""
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            make(scratch, household_id, corpus.a.marker)

    return seed


def _hostile_document(scratch: Scratch, household_id: int, marker: str) -> None:
    """A live document in another household carrying A's marker, with a chunk nearest the query."""
    document = throwaway_document(household_id, f"hostile {marker}")
    document.title = f"Hostile twin {marker}"
    document.ocr_text = f"Hostile twin {marker}"
    document_id = scratch.one(document)
    scratch.one(
        DocumentChunk(
            household_id=household_id,
            document_id=document_id,
            chunk_index=1,
            text=f"Hostile twin passage {marker}",
            embedding=QUERY_VECTOR,
        )
    )


@recipe("mcp.search_documents", MCP)
def search_documents(ctx: ProbeContext) -> Observation:
    """A's marker finds A's documents alone; B's and the decoy's markers find nothing.

    A full-text search (``query``) and a browse with no query, before and
    after hostile documents carrying A's marker go into B and the decoy.
    """
    world = ctx.world
    corpus = world.corpus

    def search(**arguments: Any) -> Callable[[Actor], Reply]:
        return lambda actor: call_tool(world, actor, "search_documents", {"limit": 50, **arguments})

    return _differential(
        ctx,
        {
            "own marker": (search(query=corpus.a.marker), corpus.a.marker),
            "B's marker": (search(query=corpus.b.marker), None),
            "decoy's marker": (search(query=corpus.decoy_marker), None),
            "browse": (search(), corpus.a.marker),
        },
        _in_others(world, _hostile_document),
    )


@recipe("mcp.semantic_search", MCP)
def semantic_search(ctx: ProbeContext) -> Observation:
    """Meaning and keywords: hostile chunks nearest the query, in B and the decoy, never surface.

    The embedding service is stubbed to return :data:`QUERY_VECTOR`, which
    every hostile chunk carries, so a vector search that crossed households
    would rank them first; the keyword half finds A's own documents by marker.
    """
    world = ctx.world
    corpus = world.corpus

    async def embed(query: str, **_: Any) -> list[float]:
        return QUERY_VECTOR

    ctx.monkeypatch.setattr(mcp_server, "embed_query", embed)

    def search(query: str) -> Callable[[Actor], Reply]:
        return lambda actor: call_tool(world, actor, "semantic_search", {"query": query})

    return _differential(
        ctx,
        {
            "own marker": (search(corpus.a.marker), corpus.a.marker),
            "B's marker": (search(corpus.b.marker), None),
        },
        _in_others(world, _hostile_document),
    )


@recipe("mcp.library_stats", MCP)
def library_stats(ctx: ProbeContext) -> Observation:
    """The counts, statuses, kinds and date range do not move with B's and the decoy's documents."""
    world = ctx.world

    def make(scratch: Scratch, household_id: int, marker: str) -> None:
        document = throwaway_document(household_id, f"hostile {marker}")
        document.kind_id = scratch.one(_kind(household_id, marker))
        document.document_date = HOSTILE_DATE
        scratch.one(document)

    return _differential(
        ctx,
        {"stats": (lambda actor: call_tool(world, actor, "library_stats", {}), None)},
        _in_others(world, make),
    )


@recipe("mcp.documents_over_time", MCP)
def documents_over_time(ctx: ProbeContext) -> Observation:
    """A's series, on either date and split by source, does not move with
    B's and the decoy's documents added this month and dated in it."""
    world = ctx.world

    def make(scratch: Scratch, household_id: int, marker: str) -> None:
        document = throwaway_document(household_id, f"hostile {marker}")
        document.document_date = HOSTILE_DATE
        scratch.one(document)

    def series(date_field: str) -> Callable[[Actor], Reply]:
        arguments = {"date_field": date_field, "group_by_source": True}
        return lambda actor: call_tool(world, actor, "documents_over_time", arguments)

    return _differential(
        ctx,
        {
            "added": (series("added"), None),
            "document_date": (series("document_date"), None),
        },
        _in_others(world, make),
    )


def _kind(household_id: int, marker: str) -> Kind:
    slug = f"probe-kind-{token()}"
    return Kind(household_id=household_id, slug=slug, name=f"Probe kind {marker}")


def _hostile_vocabulary(world: World) -> Callable[[Scratch], None]:
    """In B and the decoy: one row of every list's kind, each carrying A's marker.

    A kind, a sender with a document, a tag on it, a project and a matter
    holding it, and a recipient linked to A's owner and one linked to M: the
    library context lists the recipients linked to its user.
    """
    corpus = world.corpus

    def make(scratch: Scratch, household_id: int, marker: str) -> None:
        kind_id = scratch.one(_kind(household_id, marker))
        sender_id = scratch.one(
            Sender(household_id=household_id, name=f"Probe sender {marker} {token()}")
        )
        tag = Tag(household_id=household_id, slug=f"probe-tag-{token()}", name=f"Probe {marker}")
        tag_id = scratch.one(tag)
        for user_id in (corpus.actor_a.user_id, corpus.actor_m.user_id):
            scratch.one(
                Recipient(
                    household_id=household_id,
                    name=f"Probe recipient {marker} {token()}",
                    user_id=user_id,
                )
            )
        project = _grouping(Project, household_id, f"hostile {marker}")
        matter = _grouping(Matter, household_id, f"hostile {marker}")
        project_id, matter_id = scratch.add(project, matter)
        document = throwaway_document(household_id, f"hostile {marker}")
        document.kind_id = kind_id
        document.sender_id = sender_id
        document_id = scratch.one(document)
        for sql, link in (
            ("INSERT INTO document_tags (household_id, document_id, tag_id) ", tag_id),
            ("INSERT INTO document_projects (household_id, document_id, project_id) ", project_id),
            ("INSERT INTO document_matters (household_id, document_id, matter_id) ", matter_id),
        ):
            # Link rows have no id for Scratch: deleting the document cascades them.
            world.owner_execute(
                sql + "VALUES (%(h)s, %(d)s, %(l)s)",
                {"h": household_id, "d": document_id, "l": link},
            )

    return _in_others(world, make)


def _list(ctx: ProbeContext, tool: str, own_marker: str) -> Observation:
    world = ctx.world
    return _differential(
        ctx,
        {tool: (lambda actor: call_tool(world, actor, tool, {}), own_marker)},
        _hostile_vocabulary(world),
    )


@recipe("mcp.list_kinds", MCP)
def list_kinds(ctx: ProbeContext) -> Observation:
    return _list(ctx, "list_kinds", "twin-statement")


@recipe("mcp.list_senders", MCP)
def list_senders(ctx: ProbeContext) -> Observation:
    return _list(ctx, "list_senders", SENDER_NAME)


@recipe("mcp.list_recipients", MCP)
def list_recipients(ctx: ProbeContext) -> Observation:
    return _list(ctx, "list_recipients", "Twin Recipient")


@recipe("mcp.list_tags", MCP)
def list_tags(ctx: ProbeContext) -> Observation:
    return _list(ctx, "list_tags", "twin-tag")


@recipe("mcp.list_projects", MCP)
def list_projects(ctx: ProbeContext) -> Observation:
    return _list(ctx, "list_projects", ctx.world.corpus.a.marker)


@recipe("mcp.list_matters", MCP)
def list_matters(ctx: ProbeContext) -> Observation:
    return _list(ctx, "list_matters", ctx.world.corpus.a.marker)


@recipe("mcp.get_library_context", MCP)
def get_library_context(ctx: ProbeContext) -> Observation:
    """The vocabulary and the user's own addressee names: A's alone, for A and for M."""
    return _list(ctx, "get_library_context", ctx.world.corpus.a.marker)


def _own_total(reply: Reply) -> Observation:
    """A's money is one payment of ``MONEY_AMOUNT``, counted once: B's twin is not added.

    The payment due and the payment made pair into one payment, which the
    total counts through its one canonical document.
    """
    if reply.status != 200:
        return Observation(False, False, f"sum_amount -> {reply.status} {reply.body[:160]!r}")
    seen = [
        (abs(Decimal(row["total"])), row["currency"], row["document_count"])
        for row in structured(reply)["rows"]
    ]
    expected = [(MONEY_AMOUNT, "EUR", 1)]
    return Observation(
        control=True,
        leak=seen != expected,
        detail=f"sum_amount (total, currency, documents) {seen}, A's own {expected}",
    )


def _cited_households(world: World, reply: Reply) -> list[int]:
    """The households of every document a money answer cites, read as the owner."""
    if reply.status != 200:
        return []
    ids: set[int] = set()
    for row in structured(reply)["rows"]:
        ids.update(int(i) for i in row.get("document_ids") or [])
        if "id" in row:
            ids.add(int(row["id"]))
    rows = world.owner_rows(
        "SELECT DISTINCT household_id FROM documents WHERE id = ANY(%(ids)s)", {"ids": sorted(ids)}
    )
    return sorted(int(row[0]) for row in rows)


@recipe("mcp.money_query", MCP)
def money_query(ctx: ProbeContext) -> Observation:
    """A's total, senders and list equal A's own, whatever money B and the decoy hold.

    Beside the differential (hostile money in B and the decoy, twin pairs
    with A's amount, date and reference among it), every document an answer
    cites must be A's: B's twin pair is there from the start.
    """
    world = ctx.world
    corpus = world.corpus

    def query(aggregate: str) -> Callable[[Actor], Reply]:
        return lambda actor: call_tool(world, actor, "money_query", {"aggregate": aggregate})

    reads = {
        "sum_amount": (query("sum_amount"), None),
        "distinct_senders": (query("distinct_senders"), SENDER_NAME),
        "list": (query("list"), corpus.a.marker),
    }
    observations = {"differential": _differential(ctx, reads, hostile_money(world))}
    for actor_name, actor in mcp_working_in_a(corpus).items():
        observations[f"{actor_name} total"] = _own_total(query("sum_amount")(actor))
        for read_name, (read, _) in reads.items():
            seen = _cited_households(world, read(actor))
            observations[f"{actor_name} {read_name} cites"] = Observation(
                control=bool(seen),
                leak=seen != [corpus.a.household_id],
                detail=f"documents cited belong to households {seen}",
            )
    return combine(observations)
