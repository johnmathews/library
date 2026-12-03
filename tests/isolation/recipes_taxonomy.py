"""Probes of the taxonomy, projects, matters and facets routes, and the admin taxonomy CRUD.

The same shapes as ``recipes_documents.py``, with three things particular:

- **Slugs and keys.** Projects, matters, kinds and facets are addressed by a
  slug or key, not an id, and B's corpus twins have A's exact slugs and keys.
  So the by-slug probes write throwaway rows whose slugs only B (or the
  decoy) holds: a request by such a slug can only reach another household.
- **Collisions** (``COLLISION``). Each name, slug or key that was unique
  across the instance until migration 0052 has a probe of B writing a value
  A holds (``recipes.probe_collision``): a sender or recipient name, a kind,
  project or matter slug, a facet key. Renaming one's own sender or
  recipient to A's name is probed the same way, in the rename probes.
- **The household admin role.** The household-admin routes read the
  caller's membership role. Their probes, and a few create probes written
  when creating needed it too, make their actors admins of their households
  while they run (``recipes.elevated``); everything else runs as the plain
  actors.
"""

import json
from collections.abc import Callable
from typing import Any

from library import matters as matters_service
from library import projects as projects_service
from library.models import (
    Base,
    Facet,
    FacetValue,
    FacetValueSuggestion,
    Kind,
    Matter,
    Project,
    Recipient,
    Sender,
    Tag,
)
from library.taxonomy import slugify_kind, standardize_kind_name
from tests.isolation.corpus import FACET_VALUE_KEY, SENDER_NAME, Actor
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
    elevated,
    foreign_markers,
    probe_by_id,
    probe_collision,
    probe_create,
    probe_differential,
    probe_write,
    recipe,
    throwaway,
    token,
    working_in_a,
)
from tests.isolation.recipes_documents import throwaway_document
from tests.isolation.recipes_money import money_document

CROSS = RecipeKind.CROSS_ACCESS
LISTS = RecipeKind.LIST_AGGREGATE
COLLIDES = RecipeKind.COLLISION

#: Slugs and keys no row has, for "unknown" comparisons.
UNKNOWN_SLUG: str = "probe-unknown-slug"


def _households(world: World) -> tuple[int, int]:
    """The households whose rows A must never reach: B, and the decoy."""
    return world.corpus.b.household_id, world.corpus.decoy_household_id


def _list(
    ctx: ProbeContext,
    path: str,
    *,
    own_marker: str | None,
    hostile: Callable[[Scratch, int, str], None],
    params: dict[str, str] | None = None,
) -> Observation:
    """A and M read ``path`` before and after ``hostile`` seeds B and the decoy with A's marker."""
    world = ctx.world
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        for household_id in _households(world):
            hostile(scratch, household_id, corpus.a.marker)

    return probe_differential(
        world,
        reads={
            name: (lambda actor=actor: world.reply(actor, "GET", path, params=params), own_marker)
            for name, actor in working_in_a(corpus).items()
        },
        seed=seed,
        foreign_markers=foreign_markers(corpus),
    )


def _rows(*make: Callable[[int, str], Base]) -> Callable[[Scratch, int, str], None]:
    """A hostile seed that adds one row per ``make`` in a household."""

    def seed(scratch: Scratch, household_id: int, marker: str) -> None:
        scratch.add(*(row(household_id, marker) for row in make))

    return seed


def _writes(
    ctx: ProbeContext,
    *,
    make: Callable[[Scratch, int, str], Any],
    act: Callable[[Actor, Any], Reply],
    state: Callable[[Any], object],
    unknown: Any,
    extra: Callable[[Scratch, Actor, str], list[tuple[Any, Any]]] | None = None,
) -> Observation:
    """A and M write their own throwaway row (the control), B's and the decoy's (refused as
    ``unknown``); ``extra`` adds foreign targets of an actor's own (an own row reassigned to B's).
    """
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        foreign = [
            (make(scratch, corpus.b.household_id, "b"), unknown),
            (make(scratch, corpus.decoy_household_id, "decoy"), unknown),
        ]
        cases = {
            name: WriteCase(
                actor,
                make(scratch, corpus.a.household_id, name),
                foreign + (extra(scratch, actor, name) if extra else []),
            )
            for name, actor in working_in_a(corpus).items()
        }
        return probe_write(cases, act=act, state=state, foreign_markers=foreign_markers(corpus))


# ------------------------------------------------------------- taxonomy lists


def _kind(household_id: int, label: str) -> Kind:
    name = f"Probe kind {label} {token()}"
    return Kind(
        household_id=household_id, slug=slugify_kind(name), name=standardize_kind_name(name)
    )


def _sender(household_id: int, label: str) -> Sender:
    return Sender(household_id=household_id, name=f"Probe sender {label} {token()}")


def _recipient(household_id: int, label: str) -> Recipient:
    return Recipient(household_id=household_id, name=f"Probe recipient {label} {token()}")


def _tag(household_id: int, label: str) -> Tag:
    return Tag(household_id=household_id, slug=f"probe-tag-{token()}", name=f"Probe tag {label}")


@recipe("GET /api/kinds", LISTS)
def kind_list(ctx: ProbeContext) -> Observation:
    return _list(ctx, "/api/kinds", own_marker="twin-statement", hostile=_rows(_kind))


@recipe("GET /api/senders", LISTS)
def sender_list(ctx: ProbeContext) -> Observation:
    return _list(ctx, "/api/senders", own_marker=SENDER_NAME, hostile=_rows(_sender))


@recipe("GET /api/recipients", LISTS)
def recipient_list(ctx: ProbeContext) -> Observation:
    return _list(ctx, "/api/recipients", own_marker="Twin Recipient", hostile=_rows(_recipient))


@recipe("GET /api/tags", LISTS)
def tag_list(ctx: ProbeContext) -> Observation:
    return _list(ctx, "/api/tags", own_marker="twin-tag", hostile=_rows(_tag))


@recipe("PATCH /api/senders/{sender_id}", CROSS)
def sender_colour(ctx: ProbeContext) -> Observation:
    """Setting a sender's chart colour: B's and the decoy's senders read as unknown."""
    world = ctx.world
    return _writes(
        ctx,
        make=lambda scratch, household_id, label: scratch.one(_sender(household_id, label)),
        act=lambda actor, sender_id: world.reply(
            actor, "PATCH", f"/api/senders/{sender_id}", json={"colour": "#123456"}
        ),
        state=lambda sender_id: world.owner_rows(
            "SELECT name, colour FROM senders WHERE id = %(id)s", {"id": sender_id}
        ),
        unknown=UNKNOWN_ID,
    )


def _creates(
    world: World,
    *,
    path: str,
    body: Callable[[str], dict[str, Any]],
    value: Callable[[], str],
    row_id: Callable[[Reply, str], int | None],
    table: str,
    model: type[Base],
    scratch: Scratch,
) -> Observation:
    """A new row by A, or by M, lands in A; ``row_id`` finds it from the reply and the value."""

    def create(actor: Actor) -> tuple[Reply, int | None]:
        written = value()
        reply = world.reply(actor, "POST", path, json=body(written))
        new_id = row_id(reply, written) if reply.status in (200, 201) else None
        if new_id is not None:
            scratch.adopt(model, new_id)
        return reply, new_id

    corpus = world.corpus
    return probe_create(
        {name: (actor, corpus.a.household_id) for name, actor in working_in_a(corpus).items()},
        create=create,
        household_of=world.household_of(table),
    )


def _id_in_body(reply: Reply, _: str) -> int | None:
    return int(json.loads(reply.body)["id"])


def _id_by(
    world: World, table: str, column: str, stored: Callable[[str], str] = lambda v: v
) -> Callable[[Reply, str], int | None]:
    """Finds a new row's id by the value it was created with, as the owner."""
    # Names from the recipe's own constants, never input.
    sql = f"SELECT id FROM {table} WHERE {column} = %(v)s ORDER BY id DESC LIMIT 1"

    def find(_: Reply, value: str) -> int | None:
        rows = world.owner_rows(sql, {"v": stored(value)})
        return int(rows[0][0]) if rows else None

    return find


@recipe("POST /api/kinds", COLLIDES)
def kind_create(ctx: ProbeContext) -> Observation:
    """A new kind lands in A; B naming a kind whose slug A holds is answered as for a new one.

    The collision uses a throwaway kind of A's: B's own corpus kind shares A's
    display name, so B naming A's corpus kind would match B's own.
    """
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        lands = _creates(
            world,
            path="/api/kinds",
            body=lambda name: {"name": name},
            value=lambda: f"Probe kind {token()}",
            row_id=_id_by(world, "kinds", "slug", slugify_kind),
            table="kinds",
            model=Kind,
            scratch=scratch,
        )
        taken = f"Probe kind {token()}"
        scratch.one(
            Kind(
                household_id=corpus.a.household_id,
                slug=slugify_kind(taken),
                name=standardize_kind_name(taken),
            )
        )
        collision = probe_collision(
            world,
            table="kinds",
            column="slug",
            write=lambda name: world.reply(
                corpus.actor_b, "POST", "/api/kinds", json={"name": name}
            ),
            taken=taken,
            fresh=f"Probe kind {token()}",
            stored=slugify_kind,
            holder=corpus.a.household_id,
            writer=corpus.b.household_id,
        )
    return combine({"lands": lands, "collision": collision})


# ---------------------------------------------------------- projects, matters


def _grouping(
    model: type[Project] | type[Matter], household_id: int, label: str, *, name: str | None = None
) -> Project | Matter:
    """A throwaway project or matter; its slug is one only its household holds."""
    name = name or f"Probe {model.__tablename__} {label} {token()}"
    slugify = projects_service.slugify if model is Project else matters_service.slugify
    if model is Project:
        return Project(
            household_id=household_id,
            slug=slugify(name),
            name=name,
            description=f"Probe description {label}",
        )
    return Matter(household_id=household_id, slug=slugify(name), name=name, hint=f"Probe {label}")


def _grouping_list(ctx: ProbeContext, model: type[Project] | type[Matter]) -> Observation:
    path = f"/api/{model.__tablename__}"
    observations = {
        archived: _list(
            ctx,
            path,
            own_marker=ctx.world.corpus.a.marker,
            hostile=_rows(lambda household_id, marker: _grouping(model, household_id, marker)),
            params={"include_archived": archived},
        )
        for archived in ("false", "true")
    }
    return combine(observations)


def _grouping_detail(ctx: ProbeContext, model: type[Project] | type[Matter]) -> Observation:
    world = ctx.world
    corpus = world.corpus
    path = f"/api/{model.__tablename__}"
    own = corpus.a.project_slug if model is Project else corpus.a.matter_slug
    twin = corpus.b.project_slug if model is Project else corpus.b.matter_slug
    with throwaway(world) as scratch:
        foreign: list[str] = []
        for household_id, label in zip(_households(world), ("b", "decoy"), strict=True):
            row = _grouping(model, household_id, label)
            scratch.one(row)
            foreign.append(row.slug)
        if twin != own:
            foreign.append(twin)
        return combine(
            {
                name: probe_by_id(
                    lambda slug, actor=actor: world.reply(actor, "GET", f"{path}/{slug}"),
                    own_id=own,
                    own_marker=corpus.a.marker,
                    foreign_ids=foreign,
                    foreign_markers=foreign_markers(corpus),
                    unknown_id=UNKNOWN_SLUG,
                )
                for name, actor in working_in_a(corpus).items()
            }
        )


def _grouping_writes(
    ctx: ProbeContext, model: type[Project] | type[Matter], method: str
) -> Observation:
    world = ctx.world
    corpus = world.corpus
    path = f"/api/{model.__tablename__}"
    text_column = "description" if model is Project else "hint"
    body = {text_column: "Edited by a probe"} if method == "PATCH" else None

    def make(scratch: Scratch, household_id: int, label: str) -> str:
        row = _grouping(model, household_id, label)
        scratch.one(row)
        return row.slug

    # Names from the recipe's own constants, never input.
    sql = (
        f"SELECT name, {text_column}, archived_at, updated_at FROM {model.__tablename__} "
        "WHERE slug = %(slug)s"
    )
    with elevated(world, corpus.actor_a, corpus.actor_m):
        return _writes(
            ctx,
            make=make,
            act=lambda actor, slug: world.reply(actor, method, f"{path}/{slug}", json=body),
            state=lambda slug: world.owner_rows(sql, {"slug": slug}),
            unknown=UNKNOWN_SLUG,
        )


def _grouping_create(ctx: ProbeContext, model: type[Project] | type[Matter]) -> Observation:
    """A new one by A or M lands in A; B creating one under A's slug is answered as a new one."""
    world = ctx.world
    corpus = world.corpus
    path = f"/api/{model.__tablename__}"
    slugify = projects_service.slugify if model is Project else matters_service.slugify
    with (
        elevated(world, corpus.actor_a, corpus.actor_m, corpus.actor_b),
        throwaway(world) as scratch,
    ):
        lands = _creates(
            world,
            path=path,
            body=lambda name: {"name": name},
            value=lambda: f"Probe {model.__tablename__} {token()}",
            row_id=_id_in_body,
            table=model.__tablename__,
            model=model,
            scratch=scratch,
        )
        taken = f"Probe {model.__tablename__} {token()}"
        scratch.one(_grouping(model, corpus.a.household_id, "a", name=taken))
        collision = probe_collision(
            world,
            table=model.__tablename__,
            column="slug",
            write=lambda name: world.reply(corpus.actor_b, "POST", path, json={"name": name}),
            taken=taken,
            fresh=f"Probe {model.__tablename__} {token()}",
            stored=slugify,
            holder=corpus.a.household_id,
            writer=corpus.b.household_id,
        )
    return combine({"lands": lands, "collision": collision})


@recipe("GET /api/projects", LISTS)
def project_list(ctx: ProbeContext) -> Observation:
    return _grouping_list(ctx, Project)


@recipe("GET /api/projects/{slug}", CROSS)
def project_detail(ctx: ProbeContext) -> Observation:
    return _grouping_detail(ctx, Project)


@recipe("POST /api/projects", COLLIDES)
def project_create(ctx: ProbeContext) -> Observation:
    return _grouping_create(ctx, Project)


@recipe("PATCH /api/projects/{slug}", CROSS)
def project_edit(ctx: ProbeContext) -> Observation:
    return _grouping_writes(ctx, Project, "PATCH")


@recipe("DELETE /api/projects/{slug}", CROSS)
def project_delete(ctx: ProbeContext) -> Observation:
    return _grouping_writes(ctx, Project, "DELETE")


@recipe("GET /api/matters", LISTS)
def matter_list(ctx: ProbeContext) -> Observation:
    return _grouping_list(ctx, Matter)


@recipe("GET /api/matters/{slug}", CROSS)
def matter_detail(ctx: ProbeContext) -> Observation:
    return _grouping_detail(ctx, Matter)


@recipe("POST /api/matters", COLLIDES)
def matter_create(ctx: ProbeContext) -> Observation:
    return _grouping_create(ctx, Matter)


@recipe("PATCH /api/matters/{slug}", CROSS)
def matter_edit(ctx: ProbeContext) -> Observation:
    return _grouping_writes(ctx, Matter, "PATCH")


@recipe("DELETE /api/matters/{slug}", CROSS)
def matter_delete(ctx: ProbeContext) -> Observation:
    return _grouping_writes(ctx, Matter, "DELETE")


# --------------------------------------------------------------------- facets

#: The two values every throwaway facet holds: one to edit or merge, one to merge into.
FROM_VALUE: str = "probe-from"
INTO_VALUE: str = "probe-into"


def scratch_facet(scratch: Scratch, household_id: int, label: str) -> tuple[int, str]:
    """A throwaway facet with two values; its id and key.

    Whatever a probe hangs on it through the app (labels, aliases, new
    values, suggestions) is deleted with it.
    """
    key = f"probe-facet-{token()}"
    facet_id = scratch.one(Facet(household_id=household_id, key=key, label=f"Probe facet {label}"))
    for value in (FROM_VALUE, INTO_VALUE):
        scratch.one(
            FacetValue(
                household_id=household_id,
                facet_id=facet_id,
                key=value,
                label=f"Probe value {label}",
            )
        )

    def forget() -> None:
        for table in (
            "document_labels",
            "line_labels",
            "facet_value_suggestions",
        ):
            # Names from this list, never input.
            scratch.world.owner_execute(
                f"DELETE FROM {table} WHERE facet_id = %(id)s", {"id": facet_id}
            )
        scratch.world.owner_execute(
            "DELETE FROM facet_value_aliases WHERE facet_value_id IN "
            "(SELECT id FROM facet_values WHERE facet_id = %(id)s)",
            {"id": facet_id},
        )
        scratch.world.owner_execute(
            "DELETE FROM facet_values WHERE facet_id = %(id)s", {"id": facet_id}
        )

    scratch.on_cleanup(forget)
    return facet_id, key


def _hostile_facet(scratch: Scratch, household_id: int, marker: str) -> None:
    """A facet like A's in another household: a labelled money document and a labelled letter."""
    facet_id, _ = scratch_facet(scratch, household_id, marker)
    value_id = int(
        scratch.world.owner_rows(
            "SELECT id FROM facet_values WHERE facet_id = %(id)s AND key = %(key)s",
            {"id": facet_id, "key": FROM_VALUE},
        )[0][0]
    )
    for document in (
        money_document(household_id, f"hostile {marker}"),
        throwaway_document(household_id, f"hostile {marker}"),
    ):
        # A label has no id of its own for Scratch to delete; the facet's cleanup does.
        scratch.world.owner_execute(
            "INSERT INTO document_labels (household_id, document_id, facet_id, facet_value_id) "
            "VALUES (%(h)s, %(d)s, %(f)s, %(v)s)",
            {"h": household_id, "d": scratch.one(document), "f": facet_id, "v": value_id},
        )


@recipe("GET /api/facets", LISTS)
def facet_vocabulary(ctx: ProbeContext) -> Observation:
    return _list(ctx, "/api/facets", own_marker=ctx.world.corpus.a.marker, hostile=_hostile_facet)


@recipe("GET /api/facets/counts", LISTS)
def facet_counts(ctx: ProbeContext) -> Observation:
    """Counts over the money views: A's facet and money pair, and nothing of B's."""
    return _list(
        ctx, "/api/facets/counts", own_marker=ctx.world.corpus.a.facet_key, hostile=_hostile_facet
    )


@recipe("GET /api/facets/label-counts", LISTS)
def facet_label_counts(ctx: ProbeContext) -> Observation:
    return _list(
        ctx,
        "/api/facets/label-counts",
        own_marker=ctx.world.corpus.a.facet_key,
        hostile=_hostile_facet,
    )


@recipe("POST /api/facets", COLLIDES)
def facet_create(ctx: ProbeContext) -> Observation:
    """A new facet lands in A; B creating a facet under A's key is answered as a new one."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        lands = _creates(
            world,
            path="/api/facets",
            body=lambda key: {"key": key, "label": "Probe facet"},
            value=lambda: f"probe-facet-{token()}",
            row_id=_id_by(world, "facets", "key"),
            table="facets",
            model=Facet,
            scratch=scratch,
        )
        _, taken = scratch_facet(scratch, corpus.a.household_id, "a")
        collision = probe_collision(
            world,
            table="facets",
            column="key",
            write=lambda key: world.reply(
                corpus.actor_b, "POST", "/api/facets", json={"key": key, "label": "Probe facet"}
            ),
            taken=taken,
            fresh=f"probe-facet-{token()}",
            holder=corpus.a.household_id,
            writer=corpus.b.household_id,
        )
    return combine({"lands": lands, "collision": collision})


FACET_STATE_SQL: str = (
    "SELECT v.key, v.label, v.colour, "
    "(SELECT array_agg(a.alias ORDER BY a.alias) FROM facet_value_aliases a "
    "WHERE a.facet_value_id = v.id) "
    "FROM facet_values v JOIN facets f ON f.id = v.facet_id "
    "WHERE f.key = %(key)s ORDER BY v.key"
)


def _value_writes(
    ctx: ProbeContext, method: str, suffix: str, body: dict[str, Any] | None
) -> Observation:
    """Write a value of A's throwaway facet; of B's and the decoy's, refused as unknown.

    Editing, aliasing, merging and deleting a value are a household admin's,
    so A and M are admins of their households while the probe runs.
    """
    world = ctx.world
    corpus = world.corpus

    def make(scratch: Scratch, household_id: int, label: str) -> tuple[str, str]:
        _, key = scratch_facet(scratch, household_id, label)
        return key, FROM_VALUE

    with elevated(world, corpus.actor_a, corpus.actor_m):
        return _writes(
            ctx,
            make=make,
            act=lambda actor, target: world.reply(
                actor, method, f"/api/facets/{target[0]}/values/{target[1]}{suffix}", json=body
            ),
            state=lambda target: world.owner_rows(FACET_STATE_SQL, {"key": target[0]}),
            unknown=(UNKNOWN_SLUG, FROM_VALUE),
        )


@recipe("POST /api/facets/{facet_key}/values", CROSS)
def facet_value_create(ctx: ProbeContext) -> Observation:
    """Adding a value to A's facet; to B's or the decoy's, refused as an unknown facet.

    The new value lands in the facet's household: a value's composite key to
    its facet allows no other.
    """
    world = ctx.world
    return _writes(
        ctx,
        make=lambda scratch, household_id, label: scratch_facet(scratch, household_id, label)[1],
        act=lambda actor, key: world.reply(
            actor,
            "POST",
            f"/api/facets/{key}/values",
            json={"key": "probe-new", "label": "Probe new value"},
        ),
        state=lambda key: world.owner_rows(FACET_STATE_SQL, {"key": key}),
        unknown=UNKNOWN_SLUG,
    )


@recipe("PATCH /api/facets/{facet_key}/values/{value_key}", CROSS)
def facet_value_edit(ctx: ProbeContext) -> Observation:
    return _value_writes(ctx, "PATCH", "", {"label": "Renamed by a probe", "colour": "#123456"})


@recipe("POST /api/facets/{facet_key}/values/{value_key}/aliases", CROSS)
def facet_value_alias(ctx: ProbeContext) -> Observation:
    return _value_writes(ctx, "POST", "/aliases", {"alias": "probe alias"})


@recipe("POST /api/facets/{facet_key}/values/{value_key}/merge", CROSS)
def facet_value_merge(ctx: ProbeContext) -> Observation:
    return _value_writes(ctx, "POST", "/merge", {"into": INTO_VALUE})


@recipe("DELETE /api/facets/{facet_key}/values/{value_key}", CROSS)
def facet_value_delete(ctx: ProbeContext) -> Observation:
    return _value_writes(ctx, "DELETE", "", None)


@recipe("GET /api/documents/{document_id}/labels", CROSS)
def document_labels(ctx: ProbeContext) -> Observation:
    """A document's labels: A's letter's, and B's twin letter reads like an unknown document."""
    world = ctx.world
    corpus = world.corpus
    return combine(
        {
            name: probe_by_id(
                lambda document_id, actor=actor: world.reply(
                    actor, "GET", f"/api/documents/{document_id}/labels"
                ),
                own_id=corpus.a.letter_document_id,
                own_marker=corpus.a.facet_key,
                foreign_ids=[
                    corpus.b.letter_document_id,
                    corpus.b.due_document_id,
                    corpus.decoy_document_id,
                ],
                foreign_markers=foreign_markers(corpus),
                unknown_id=corpus.unknown_document_id,
            )
            for name, actor in working_in_a(corpus).items()
        }
    )


@recipe("PUT /api/documents/{document_id}/labels", CROSS)
def document_labels_set(ctx: ProbeContext) -> Observation:
    """Labelling a document with A's facet: B's and the decoy's documents read as unknown."""
    world = ctx.world
    corpus = world.corpus
    return _writes(
        ctx,
        make=lambda scratch, household_id, label: scratch.one(
            throwaway_document(household_id, label)
        ),
        act=lambda actor, document_id: world.reply(
            actor,
            "PUT",
            f"/api/documents/{document_id}/labels",
            json={"labels": {corpus.a.facet_key: FACET_VALUE_KEY}},
        ),
        state=lambda document_id: world.owner_rows(
            "SELECT facet_id, facet_value_id, household_id FROM document_labels "
            "WHERE document_id = %(id)s ORDER BY facet_id",
            {"id": document_id},
        ),
        unknown=corpus.unknown_document_id,
    )


def _suggestion(scratch: Scratch, household_id: int, label: str) -> int:
    """A pending suggestion on a throwaway facet and document of ``household_id``."""
    facet_id, _ = scratch_facet(scratch, household_id, label)
    document_id = scratch.one(throwaway_document(household_id, label))
    return scratch.one(
        FacetValueSuggestion(
            household_id=household_id,
            facet_id=facet_id,
            document_id=document_id,
            suggested_label=f"Probe suggestion {label} {token()}",
            reason=f"Probe reason {label}",
        )
    )


def _hostile_suggestion(scratch: Scratch, household_id: int, marker: str) -> None:
    _suggestion(scratch, household_id, marker)


@recipe("GET /api/facet-suggestions", LISTS)
def suggestion_list(ctx: ProbeContext) -> Observation:
    return _list(
        ctx,
        "/api/facet-suggestions",
        own_marker=ctx.world.corpus.a.marker,
        hostile=_hostile_suggestion,
    )


SUGGESTION_STATE_SQL: str = (
    "SELECT s.state, (SELECT array_agg(v.key ORDER BY v.key) FROM facet_values v "
    "WHERE v.facet_id = s.facet_id), "
    "(SELECT count(*) FROM document_labels l WHERE l.document_id = s.document_id) "
    "FROM facet_value_suggestions s WHERE s.id = %(id)s"
)


def _suggestion_writes(ctx: ProbeContext, action: str) -> Observation:
    world = ctx.world
    return _writes(
        ctx,
        make=_suggestion,
        act=lambda actor, suggestion_id: world.reply(
            actor, "POST", f"/api/facet-suggestions/{suggestion_id}/{action}"
        ),
        state=lambda suggestion_id: world.owner_rows(SUGGESTION_STATE_SQL, {"id": suggestion_id}),
        unknown=UNKNOWN_ID,
    )


@recipe("POST /api/facet-suggestions/{suggestion_id}/accept", CROSS)
def suggestion_accept(ctx: ProbeContext) -> Observation:
    return _suggestion_writes(ctx, "accept")


@recipe("POST /api/facet-suggestions/{suggestion_id}/dismiss", CROSS)
def suggestion_dismiss(ctx: ProbeContext) -> Observation:
    return _suggestion_writes(ctx, "dismiss")


# ---------------------------------------------------- admin: reference entities


def _named(model: type[Sender] | type[Recipient], household_id: int, label: str) -> Base:
    return _sender(household_id, label) if model is Sender else _recipient(household_id, label)


def _reference_create(ctx: ProbeContext, model: type[Sender] | type[Recipient]) -> Observation:
    """A new sender or recipient by A or M lands in A; B naming one A holds is not refused."""
    world = ctx.world
    corpus = world.corpus
    table = model.__tablename__
    path = f"/api/admin/{table}"
    with (
        elevated(world, corpus.actor_a, corpus.actor_m, corpus.actor_b),
        throwaway(world) as scratch,
    ):
        lands = _creates(
            world,
            path=path,
            body=lambda name: {"name": name},
            value=lambda: f"Probe {table} {token()}",
            row_id=_id_in_body,
            table=table,
            model=model,
            scratch=scratch,
        )
        taken = f"Probe {table} {token()}"
        scratch.one(model(household_id=corpus.a.household_id, name=taken))
        collision = probe_collision(
            world,
            table=table,
            column="name",
            write=lambda name: world.reply(corpus.actor_b, "POST", path, json={"name": name}),
            taken=taken,
            fresh=f"Probe {table} {token()}",
            holder=corpus.a.household_id,
            writer=corpus.b.household_id,
        )
    return combine({"lands": lands, "collision": collision})


def reference_rename_collision(world: World, model: type[Sender] | type[Recipient]) -> Observation:
    """B renames its own sender or recipient to a name A holds: answered as for a new name."""
    corpus = world.corpus
    table = model.__tablename__
    with elevated(world, corpus.actor_b), throwaway(world) as scratch:
        taken = f"Probe {table} {token()}"
        scratch.one(model(household_id=corpus.a.household_id, name=taken))
        own = scratch.one(_named(model, corpus.b.household_id, "b"))
        return probe_collision(
            world,
            table=table,
            column="name",
            write=lambda name: world.reply(
                corpus.actor_b, "PATCH", f"/api/admin/{table}/{own}", json={"name": name}
            ),
            taken=taken,
            fresh=f"Probe {table} {token()}",
            holder=corpus.a.household_id,
            writer=corpus.b.household_id,
            creates=False,
        )


def _reference_writes(
    ctx: ProbeContext, model: type[Sender] | type[Recipient], method: str
) -> Observation:
    """Rename or delete a sender or recipient; deleting one's own may not reassign to B's."""
    world = ctx.world
    corpus = world.corpus
    table = model.__tablename__

    def make(scratch: Scratch, household_id: int, label: str) -> tuple[int, None]:
        return scratch.one(_named(model, household_id, label)), None

    def reassigned(scratch: Scratch, actor: Actor, label: str) -> list[tuple[Any, Any]]:
        if method != "DELETE":
            return []
        own = scratch.one(_named(model, corpus.a.household_id, f"{label} reassigned"))
        theirs = scratch.one(_named(model, corpus.b.household_id, "b target"))
        return [((own, theirs), (own, UNKNOWN_ID))]

    def act(actor: Actor, target: Any) -> Reply:
        row_id, reassign_to = target
        if method == "PATCH":
            return world.reply(
                actor, "PATCH", f"/api/admin/{table}/{row_id}", json={"name": f"Renamed {row_id}"}
            )
        params = {} if reassign_to is None else {"reassign_to": str(reassign_to)}
        return world.reply(actor, "DELETE", f"/api/admin/{table}/{row_id}", params=params)

    # Names from the model, never input.
    sql = f"SELECT id, name FROM {table} WHERE id = ANY(%(ids)s) ORDER BY id"
    with elevated(world, corpus.actor_a, corpus.actor_m):
        return _writes(
            ctx,
            make=make,
            act=act,
            state=lambda target: world.owner_rows(
                sql, {"ids": [part for part in target if part is not None]}
            ),
            unknown=(UNKNOWN_ID, None),
            extra=reassigned,
        )


@recipe("POST /api/admin/senders", COLLIDES)
def admin_sender_create(ctx: ProbeContext) -> Observation:
    return _reference_create(ctx, Sender)


@recipe("POST /api/admin/recipients", COLLIDES)
def admin_recipient_create(ctx: ProbeContext) -> Observation:
    return _reference_create(ctx, Recipient)


@recipe("PATCH /api/admin/senders/{sender_id}", CROSS)
def admin_sender_rename(ctx: ProbeContext) -> Observation:
    return combine(
        {
            "writes": _reference_writes(ctx, Sender, "PATCH"),
            "rename": reference_rename_collision(ctx.world, Sender),
        }
    )


@recipe("PATCH /api/admin/recipients/{recipient_id}", CROSS)
def admin_recipient_rename(ctx: ProbeContext) -> Observation:
    return combine(
        {
            "writes": _reference_writes(ctx, Recipient, "PATCH"),
            "rename": reference_rename_collision(ctx.world, Recipient),
        }
    )


@recipe("DELETE /api/admin/senders/{sender_id}", CROSS)
def admin_sender_delete(ctx: ProbeContext) -> Observation:
    return _reference_writes(ctx, Sender, "DELETE")


@recipe("DELETE /api/admin/recipients/{recipient_id}", CROSS)
def admin_recipient_delete(ctx: ProbeContext) -> Observation:
    return _reference_writes(ctx, Recipient, "DELETE")


def _kind_writes(ctx: ProbeContext, method: str) -> Observation:
    """Rename or delete a kind by slug; deleting one's own may not reassign to B's."""
    world = ctx.world
    corpus = world.corpus

    def make(scratch: Scratch, household_id: int, label: str) -> tuple[str, None]:
        kind = _kind(household_id, label)
        scratch.one(kind)
        return kind.slug, None

    def reassigned(scratch: Scratch, actor: Actor, label: str) -> list[tuple[Any, Any]]:
        if method != "DELETE":
            return []
        own, _ = make(scratch, corpus.a.household_id, f"{label} reassigned")
        theirs, _ = make(scratch, corpus.b.household_id, "b target")
        return [((own, theirs), (own, UNKNOWN_SLUG))]

    def act(actor: Actor, target: Any) -> Reply:
        slug, reassign_to = target
        if method == "PATCH":
            return world.reply(
                actor, "PATCH", f"/api/admin/kinds/{slug}", json={"name": f"Renamed {slug}"}
            )
        params = {} if reassign_to is None else {"reassign_to": reassign_to}
        return world.reply(actor, "DELETE", f"/api/admin/kinds/{slug}", params=params)

    with elevated(world, corpus.actor_a, corpus.actor_m):
        return _writes(
            ctx,
            make=make,
            act=act,
            state=lambda target: world.owner_rows(
                "SELECT slug, name FROM kinds WHERE slug = ANY(%(slugs)s) ORDER BY slug",
                {"slugs": [part for part in target if part is not None]},
            ),
            unknown=(UNKNOWN_SLUG, None),
            extra=reassigned,
        )


@recipe("PATCH /api/admin/kinds/{slug}", CROSS)
def admin_kind_rename(ctx: ProbeContext) -> Observation:
    return _kind_writes(ctx, "PATCH")


@recipe("DELETE /api/admin/kinds/{slug}", CROSS)
def admin_kind_delete(ctx: ProbeContext) -> Observation:
    return _kind_writes(ctx, "DELETE")
