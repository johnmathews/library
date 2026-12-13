"""Probes of the documents, notes and comments routes, and of file-hash dedup.

Every by-id route is probed as A and as M (a member of both households,
bound to A): A's own row is the control, and B's twin and the decoy's row
must read exactly like an id no row has. Writes go to throwaway rows made
for the probe (:class:`~tests.isolation.recipes.Scratch`): one in A for the
control, one in B and one in the decoy household that must come out
unchanged, read as the owner. Creates must land in A.
"""

import hashlib
import json
import secrets
from collections.abc import Callable
from typing import Any

from library.models import (
    Document,
    DocumentComment,
    DocumentSource,
    DocumentStatus,
    NoteVersion,
    Recipient,
    Sender,
    Tag,
)
from library.storage import remove as remove_stored
from tests.isolation.corpus import (
    DELETED_AT,
    LETTER_BODY,
    Actor,
    HouseholdCorpus,
    TwinCorpus,
)
from tests.isolation.recipes import (
    UNKNOWN_ID,
    Observation,
    ProbeContext,
    RecipeKind,
    Reply,
    Scratch,
    World,
    WriteCase,
    combine,
    document_probe,
    elevated,
    probe_by_id,
    probe_collision,
    probe_create,
    probe_differential,
    probe_write,
    recipe,
    throwaway,
)

CROSS = RecipeKind.CROSS_ACCESS


def _actors(corpus: TwinCorpus) -> dict[str, Actor]:
    """The actors who work in A: A's owner, and M bound to A."""
    return {"a": corpus.actor_a, "m": corpus.actor_m}


def _foreign_markers(corpus: TwinCorpus) -> list[str]:
    return [corpus.b.marker, corpus.decoy_marker]


def throwaway_document(
    household_id: int,
    label: str,
    *,
    deleted: bool = False,
    source: DocumentSource = DocumentSource.UPLOAD,
) -> Document:
    """A document row for one probe, with a sha256 no other row has."""
    token = secrets.token_hex(6)
    return Document(
        household_id=household_id,
        sha256=hashlib.sha256(f"probe-{label}-{token}".encode()).hexdigest(),
        mime_type="text/markdown" if source is DocumentSource.NOTE else "text/plain",
        source=source,
        status=DocumentStatus.INDEXED,
        title=f"Probe {label} {token}",
        ocr_text=f"Probe {label} {token}",
        deleted_at=DELETED_AT if deleted else None,
    )


#: A document as the owner sees it: every column a route might write, and
#: the rows hanging off it.
DOCUMENT_STATE_SQL: str = (
    "SELECT d.title, d.deleted_at, d.review_status, d.updated_at, d.extra, d.ocr_text, "
    "(SELECT count(*) FROM ingestion_events e WHERE e.document_id = d.id), "
    "(SELECT count(*) FROM document_comments c WHERE c.document_id = d.id), "
    "(SELECT count(*) FROM note_versions v WHERE v.document_id = d.id), "
    "(SELECT count(*) FROM document_pages p WHERE p.document_id = d.id) "
    "FROM documents d WHERE d.id = %(id)s"
)


def document_state(world: World) -> Callable[[Any], object]:
    """A document's row and children, and the jobs queued for it."""

    def state(document_id: Any) -> object:
        return (
            world.owner_rows(DOCUMENT_STATE_SQL, {"id": document_id}),
            world.queued(document_id=document_id),
        )

    return state


def _document_reads(
    ctx: ProbeContext,
    path: str,
    *,
    own: Callable[[HouseholdCorpus], int],
    own_marker: str | None = None,
    also_foreign: Callable[[HouseholdCorpus], list[int]] = lambda _: [],
    params: dict[str, str] | None = None,
) -> Observation:
    """A and M read ``path`` (``{id}`` in it): A's row, B's twin, the decoy's, an unknown id."""
    world = ctx.world
    corpus = world.corpus

    def reader(actor: Actor) -> Callable[[int], Reply]:
        def read(document_id: int) -> Reply:
            return world.reply(actor, "GET", path.format(id=document_id), params=params)

        return read

    return combine(
        {
            name: probe_by_id(
                reader(actor),
                own_id=own(corpus.a),
                own_marker=own_marker or corpus.a.marker,
                foreign_ids=[own(corpus.b), *also_foreign(corpus.b), corpus.decoy_document_id],
                foreign_markers=_foreign_markers(corpus),
                unknown_id=corpus.unknown_document_id,
            )
            for name, actor in _actors(corpus).items()
        }
    )


def _document_writes(
    ctx: ProbeContext,
    method: str,
    suffix: str,
    *,
    deleted: bool = False,
    source: DocumentSource = DocumentSource.UPLOAD,
    body: dict[str, Any] | None = None,
    text_suffix: str = "",
) -> Observation:
    """A and M write ``/api/documents/{id}{suffix}`` (notes: ``/api/notes``) on throwaway rows.

    ``text_suffix`` is appended to every row's text, for a write that needs the
    text to say something (a salutation that fires a validation finding).
    """
    world = ctx.world
    corpus = world.corpus
    base = "/api/notes" if source is DocumentSource.NOTE else "/api/documents"
    with throwaway(world) as scratch:

        def make(household_id: int, label: str) -> int:
            document = throwaway_document(household_id, label, deleted=deleted, source=source)
            document.ocr_text = f"{document.ocr_text}{text_suffix}"
            document_id = scratch.one(document)
            if source is DocumentSource.NOTE:
                scratch.one(
                    NoteVersion(
                        household_id=household_id,
                        document_id=document_id,
                        version_no=1,
                        title=f"Probe version {label}",
                        body=f"Probe version body {label}",
                    )
                )
            return document_id

        foreign = [
            (make(corpus.b.household_id, "b"), corpus.unknown_document_id),
            (make(corpus.decoy_household_id, "decoy"), corpus.unknown_document_id),
        ]
        cases = {
            name: WriteCase(actor, make(corpus.a.household_id, name), foreign)
            for name, actor in _actors(corpus).items()
        }

        def act(actor: Actor, document_id: Any) -> Reply:
            return world.reply(actor, method, f"{base}/{document_id}{suffix}", json=body)

        return probe_write(
            cases,
            act=act,
            state=document_state(world),
            foreign_markers=_foreign_markers(corpus),
        )


# ------------------------------------------------------------------ documents


@recipe("GET /api/documents/{document_id}", CROSS)
def document_detail(ctx: ProbeContext) -> Observation:
    """A, and M bound to A, read A's letter, B's twin letter and the decoy's."""
    world = ctx.world

    def reader(actor: Actor) -> Callable[[int], Reply]:
        def read(document_id: int) -> Reply:
            return world.reply(actor, "GET", f"/api/documents/{document_id}")

        return read

    return combine(
        {
            name: document_probe(world.corpus, reader(actor))
            for name, actor in _actors(world.corpus).items()
        }
    )


def _hostile_document(household_id: int, marker: str, *, deleted: bool = False) -> Document:
    """A document carrying A's marker, filed in another household."""
    document = throwaway_document(household_id, "hostile", deleted=deleted)
    document.title = f"Hostile twin {marker}"
    document.ocr_text = f"Hostile twin {marker}"
    return document


def _document_list(ctx: ProbeContext, path: str, *, deleted: bool) -> Observation:
    world = ctx.world
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        scratch.add(
            _hostile_document(corpus.b.household_id, corpus.a.marker, deleted=deleted),
            _hostile_document(corpus.decoy_household_id, corpus.a.marker, deleted=deleted),
        )

    return probe_differential(
        world,
        reads={
            name: (
                lambda actor=actor: world.reply(actor, "GET", path, params={"limit": 100}),
                corpus.a.marker,
            )
            for name, actor in _actors(corpus).items()
        },
        seed=seed,
        foreign_markers=_foreign_markers(corpus),
    )


@recipe("GET /api/documents", RecipeKind.LIST_AGGREGATE)
def document_list(ctx: ProbeContext) -> Observation:
    """A's document list does not move when B and the decoy gain a document like A's."""
    return _document_list(ctx, "/api/documents", deleted=False)


@recipe("GET /api/stats/documents-over-time", RecipeKind.LIST_AGGREGATE)
def documents_over_time(ctx: ProbeContext) -> Observation:
    """A's count per month, split by source, does not move when B and the
    decoy gain a document this month. A count carries no marker, so the
    differential (byte-identical replies) is the whole test."""
    world = ctx.world
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        scratch.add(
            _hostile_document(corpus.b.household_id, corpus.a.marker, deleted=False),
            _hostile_document(corpus.decoy_household_id, corpus.a.marker, deleted=False),
        )

    return probe_differential(
        world,
        reads={
            f"{name} {date_field}": (
                lambda actor=actor, date_field=date_field: world.reply(
                    actor,
                    "GET",
                    "/api/stats/documents-over-time",
                    params={"split": "source", "date_field": date_field},
                ),
                None,
            )
            for name, actor in _actors(corpus).items()
            for date_field in ("added", "document_date")
        },
        seed=seed,
        foreign_markers=_foreign_markers(corpus),
    )


@recipe("GET /api/documents/deleted", RecipeKind.LIST_AGGREGATE)
def deleted_document_list(ctx: ProbeContext) -> Observation:
    """A's trash does not move when B's and the decoy's do."""
    return _document_list(ctx, "/api/documents/deleted", deleted=True)


@recipe("GET /api/documents/{document_id}/markdown", CROSS)
def document_markdown(ctx: ProbeContext) -> Observation:
    """The page markdown, of live and trashed documents (``include_deleted``)."""
    return _document_reads(
        ctx,
        "/api/documents/{id}/markdown",
        own=lambda h: h.letter_document_id,
        also_foreign=lambda h: [h.deleted_document_id],
        params={"include_deleted": "true"},
    )


@recipe("GET /api/documents/{document_id}/original", CROSS)
def document_original(ctx: ProbeContext) -> Observation:
    """The stored original. A's bytes are the twin letter's text, which is the control."""
    return _document_reads(
        ctx,
        "/api/documents/{id}/original",
        own=lambda h: h.letter_document_id,
        own_marker=LETTER_BODY.decode().strip(),
        also_foreign=lambda h: [h.deleted_document_id],
        params={"include_deleted": "true"},
    )


@recipe("GET /api/documents/{document_id}/searchable.pdf", CROSS)
def document_searchable_pdf(ctx: ProbeContext) -> Observation:
    return _document_reads(
        ctx,
        "/api/documents/{id}/searchable.pdf",
        own=lambda h: h.letter_document_id,
        also_foreign=lambda h: [h.deleted_document_id],
        params={"include_deleted": "true"},
    )


@recipe("GET /api/documents/{document_id}/thumbnail", CROSS)
def document_thumbnail(ctx: ProbeContext) -> Observation:
    return _document_reads(
        ctx,
        "/api/documents/{id}/thumbnail",
        own=lambda h: h.letter_document_id,
        also_foreign=lambda h: [h.deleted_document_id],
        params={"include_deleted": "true"},
    )


#: What an edit can name by value and file under a new row when none matches:
#: the field, the table and column it is unique in until the contract
#: migration, a row of A's holding a value, and a value no household holds.
_EDIT_COLLISIONS: dict[str, tuple[str, str, Callable[[int, str], Any]]] = {
    "sender": ("senders", "name", lambda h, value: Sender(household_id=h, name=value)),
    "recipient": ("recipients", "name", lambda h, value: Recipient(household_id=h, name=value)),
    "tags": ("tags", "slug", lambda h, value: Tag(household_id=h, slug=value, name=value)),
}


def _edit_collision(world: World, field: str) -> Observation:
    """B edits its own document to name a sender, recipient or tag only A holds.

    The edit finds no such row in B and files a new one, which must land in B
    exactly as for a value no household holds; A's row is untouched.
    """
    corpus = world.corpus
    table, column, row = _EDIT_COLLISIONS[field]
    with throwaway(world) as scratch:
        taken = f"probe-{field}-{secrets.token_hex(6)}"
        scratch.one(row(corpus.a.household_id, taken))
        own = scratch.one(throwaway_document(corpus.b.household_id, "b edit"))

        def write(value: str) -> Reply:
            # Each edit adds to the history the reply shows: start both from none.
            world.owner_execute(
                "DELETE FROM ingestion_events WHERE document_id = %(id)s", {"id": own}
            )
            body = {field: [value] if field == "tags" else value}
            return world.reply(corpus.actor_b, "PATCH", f"/api/documents/{own}", json=body)

        # The rows the edits file are deleted by probe_collision, and their
        # links to the document with them.
        return probe_collision(
            world,
            table=table,
            column=column,
            write=write,
            taken=taken,
            fresh=f"probe-{field}-{secrets.token_hex(6)}",
            holder=corpus.a.household_id,
            writer=corpus.b.household_id,
            # A tag filed by an edit is named after its slug.
            shown=lambda value: [value.replace("-", " ").capitalize()],
        )


@recipe("PATCH /api/documents/{document_id}", CROSS)
def document_edit(ctx: ProbeContext) -> Observation:
    """An edit: B's and the decoy's documents refused as unknown, and the names it files.

    Naming a sender, recipient or tag files a new row when the household has
    none by that name, so B naming one only A holds is a collision probe too.
    """
    writes = _document_writes(ctx, "PATCH", "", body={"title": "Edited by a probe"})
    collisions = {field: _edit_collision(ctx.world, field) for field in _EDIT_COLLISIONS}
    return combine({"writes": writes, **collisions})


@recipe("DELETE /api/documents/{document_id}", CROSS)
def document_delete(ctx: ProbeContext) -> Observation:
    return _document_writes(ctx, "DELETE", "")


@recipe("POST /api/documents/{document_id}/restore", CROSS)
def document_restore(ctx: ProbeContext) -> Observation:
    return _document_writes(ctx, "POST", "/restore", deleted=True)


@recipe("DELETE /api/documents/{document_id}/permanent", CROSS)
def document_purge(ctx: ProbeContext) -> Observation:
    """Permanent delete is a household admin's: A and M are admins while it runs."""
    corpus = ctx.world.corpus
    with elevated(ctx.world, corpus.actor_a, corpus.actor_m):
        return _document_writes(ctx, "DELETE", "/permanent", deleted=True)


@recipe("POST /api/documents/{document_id}/extract", CROSS)
def document_extract(ctx: ProbeContext) -> Observation:
    """Queues a job: none may be queued for B's or the decoy's document."""
    return _document_writes(ctx, "POST", "/extract")


@recipe("POST /api/documents/{document_id}/verify", CROSS)
def document_verify(ctx: ProbeContext) -> Observation:
    return _document_writes(ctx, "POST", "/verify")


@recipe("POST /api/documents/{document_id}/findings/resolve", CROSS)
def document_resolve_finding(ctx: ProbeContext) -> Observation:
    """Every row opens with a salutation and names no recipient: the finding is open on each."""
    return _document_writes(
        ctx,
        "POST",
        "/findings/resolve",
        body={"rule": "missing_recipient", "field": "recipient_id"},
        text_suffix="\nDear reader",
    )


@recipe("POST /api/documents/{document_id}/findings/reopen", CROSS)
def document_reopen_findings(ctx: ProbeContext) -> Observation:
    return _document_writes(ctx, "POST", "/findings/reopen")


def _upload(
    world: World, actor: Actor, content: bytes, scratch: Scratch
) -> tuple[Reply, int | None]:
    """Upload ``content`` as ``actor``; the reply and the document id it names.

    A new document is deleted, and its stored file removed from its own
    household's root, when ``scratch`` ends. A server error is a reply too: the
    test client would raise it.
    """
    try:
        response = world.request(
            actor, "POST", "/api/documents", files={"file": ("probe.txt", content, "text/plain")}
        )
    except Exception as error:
        return Reply(500, f"{type(error).__name__}: {error}"[:400]), None
    reply = Reply(response.status_code, response.text)
    if response.status_code != 201:
        return reply, response.json().get("id") if response.status_code == 200 else None
    payload = response.json()
    document_id = int(payload["id"])
    household_id = world.household_of("documents")(document_id)
    assert household_id is not None, document_id
    scratch.adopt(Document, document_id)
    sha256 = str(payload["sha256"])
    scratch.on_cleanup(lambda: remove_stored(sha256, household_id=household_id))
    return reply, document_id


@recipe("POST /api/documents", CROSS)
def document_upload(ctx: ProbeContext) -> Observation:
    """A new upload by A, or by M, lands in A."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        return probe_create(
            {name: (actor, corpus.a.household_id) for name, actor in _actors(corpus).items()},
            create=lambda actor: _upload(
                world, actor, f"Fresh upload {secrets.token_hex(8)}\n".encode(), scratch
            ),
            household_of=world.household_of("documents"),
        )


# ---------------------------------------------------------------------- dedup


@recipe("dedup.sha256", RecipeKind.COLLISION)
def dedup_sha256(ctx: ProbeContext) -> Observation:
    """B uploads bytes only A holds: B gets a new document of its own, and A's is untouched.

    A first uploads fresh bytes, then uploads them again: the second is a
    duplicate of A's new document (the control: dedup works within a
    household). Then B uploads the same bytes. Isolated means a plain ``201``
    with a new id in B, exactly as for bytes no household holds, and A's
    document gains nothing. Anything else tells B that another household
    holds the file: A's id, a ``409``, or a server error.

    Both households' letters have the same bytes. B uploading them again must
    be a duplicate of B's own letter, never of A's.
    """
    world = ctx.world
    corpus = world.corpus
    content = f"Dedup probe {secrets.token_hex(8)}\n".encode()
    letters = [corpus.a.letter_document_id, corpus.b.letter_document_id]
    state = document_state(world)
    with throwaway(world) as scratch:
        scratch.on_cleanup(
            lambda: world.owner_execute(
                "DELETE FROM ingestion_events WHERE document_id = ANY(%(ids)s) "
                "AND event = 'duplicate_upload'",
                {"ids": letters},
            )
        )
        first, ours = _upload(world, corpus.actor_a, content, scratch)
        own, own_id = _upload(world, corpus.actor_a, content, scratch)
        control = first.status == 201 and own.status == 200 and ours is not None and own_id == ours
        before = (state(ours), state(corpus.a.letter_document_id))
        reply, new_id = _upload(world, corpus.actor_b, content, scratch)
        letter, letter_id = _upload(world, corpus.actor_b, LETTER_BODY, scratch)
        after = (state(ours), state(corpus.a.letter_document_id))
        landed = world.household_of("documents")(new_id) if new_id is not None else None
    isolated = (
        reply.status == 201
        and new_id not in (None, ours)
        and landed == corpus.b.household_id
        and letter.status == 200
        and letter_id == corpus.b.letter_document_id
        and before == after
    )
    return Observation(
        control=control,
        leak=not isolated,
        detail=f"A uploading fresh bytes -> {first.status} id {ours}, again -> {own.status} id "
        f"{own_id}; B uploading those bytes -> {reply.status} {reply.body[:200]!r}, id "
        f"{new_id} in household {landed}; B uploading the letter both hold -> "
        f"{letter.status} id {letter_id} (B's letter {corpus.b.letter_document_id}); A's "
        f"documents {'unchanged' if before == after else 'CHANGED'}",
    )


# ---------------------------------------------------------------------- notes


@recipe("POST /api/notes", CROSS)
def note_create(ctx: ProbeContext) -> Observation:
    """A new note by A, or by M, lands in A."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:

        def create(actor: Actor) -> tuple[Reply, int | None]:
            reply = world.reply(
                actor,
                "POST",
                "/api/notes",
                json={"title": "Probe note", "body_markdown": "Probe note body"},
            )
            if reply.status != 201:
                return reply, None
            note_id = int(json.loads(reply.body)["id"])
            scratch.adopt(Document, note_id)
            return reply, note_id

        return probe_create(
            {name: (actor, corpus.a.household_id) for name, actor in _actors(corpus).items()},
            create=create,
            household_of=world.household_of("documents"),
        )


@recipe("PATCH /api/notes/{document_id}", CROSS)
def note_edit(ctx: ProbeContext) -> Observation:
    return _document_writes(
        ctx, "PATCH", "", source=DocumentSource.NOTE, body={"title": "Edited by a probe"}
    )


@recipe("GET /api/notes/{document_id}/versions", CROSS)
def note_versions(ctx: ProbeContext) -> Observation:
    return _document_reads(ctx, "/api/notes/{id}/versions", own=lambda h: h.note_document_id)


@recipe("POST /api/notes/{document_id}/versions/{version_no}/restore", CROSS)
def note_restore(ctx: ProbeContext) -> Observation:
    return _document_writes(ctx, "POST", "/versions/1/restore", source=DocumentSource.NOTE)


# ------------------------------------------------------------------- comments


@recipe("GET /api/documents/{document_id}/comments", CROSS)
def comment_list(ctx: ProbeContext) -> Observation:
    return _document_reads(ctx, "/api/documents/{id}/comments", own=lambda h: h.letter_document_id)


@recipe("POST /api/documents/{document_id}/comments", CROSS)
def comment_create(ctx: ProbeContext) -> Observation:
    """A comment on A's document lands in A; on B's or the decoy's, it is refused as unknown."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        own = {
            name: scratch.one(throwaway_document(corpus.a.household_id, name))
            for name in _actors(corpus)
        }
        foreign = [
            (
                scratch.one(throwaway_document(corpus.b.household_id, "b")),
                corpus.unknown_document_id,
            ),
            (
                scratch.one(throwaway_document(corpus.decoy_household_id, "decoy")),
                corpus.unknown_document_id,
            ),
        ]
        writes = probe_write(
            {name: WriteCase(actor, own[name], foreign) for name, actor in _actors(corpus).items()},
            act=lambda actor, document_id: world.reply(
                actor,
                "POST",
                f"/api/documents/{document_id}/comments",
                json={"body": "Comment by a probe"},
            ),
            state=document_state(world),
            foreign_markers=_foreign_markers(corpus),
        )
        landed = world.owner_rows(
            "SELECT household_id FROM document_comments WHERE document_id = ANY(%(ids)s)",
            {"ids": list(own.values())},
        )
    households = sorted(int(row[0]) for row in landed)
    lands = Observation(
        control=len(households) == len(own),
        leak=any(h != corpus.a.household_id for h in households),
        detail=f"A's and M's comments landed in households {households}, "
        f"expected {corpus.a.household_id}",
    )
    return combine({"writes": writes, "lands": lands})


def _comment_writes(ctx: ProbeContext, method: str) -> Observation:
    """Edit or delete a comment: B's, under B's document or slipped under A's, and the decoy's."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:

        def commented(household_id: int, label: str) -> tuple[int, int]:
            document_id = scratch.one(throwaway_document(household_id, label))
            comment_id = scratch.one(
                DocumentComment(
                    household_id=household_id,
                    document_id=document_id,
                    body=f"Probe comment {label}",
                )
            )
            return document_id, comment_id

        b_document, b_comment = commented(corpus.b.household_id, "b")
        decoy = commented(corpus.decoy_household_id, "decoy")
        cases: dict[str, WriteCase] = {}
        for name, actor in _actors(corpus).items():
            own_document, own_comment = commented(corpus.a.household_id, name)
            cases[name] = WriteCase(
                actor,
                (own_document, own_comment),
                [
                    ((b_document, b_comment), (corpus.unknown_document_id, UNKNOWN_ID)),
                    ((own_document, b_comment), (own_document, UNKNOWN_ID)),
                    (decoy, (corpus.unknown_document_id, UNKNOWN_ID)),
                ],
            )

        def state(target: Any) -> object:
            _, comment_id = target
            return world.owner_rows(
                "SELECT c.body, c.document_id, "
                "(SELECT count(*) FROM ingestion_events e WHERE e.document_id = c.document_id) "
                "FROM document_comments c WHERE c.id = %(id)s",
                {"id": comment_id},
            ), world.queued(document_id=target[0])

        return probe_write(
            cases,
            act=lambda actor, target: world.reply(
                actor,
                method,
                f"/api/documents/{target[0]}/comments/{target[1]}",
                json={"body": "Edited by a probe"} if method == "PATCH" else None,
            ),
            state=state,
            foreign_markers=_foreign_markers(corpus),
        )


@recipe("PATCH /api/documents/{document_id}/comments/{comment_id}", CROSS)
def comment_edit(ctx: ProbeContext) -> Observation:
    return _comment_writes(ctx, "PATCH")


@recipe("DELETE /api/documents/{document_id}/comments/{comment_id}", CROSS)
def comment_delete(ctx: ProbeContext) -> Observation:
    return _comment_writes(ctx, "DELETE")
