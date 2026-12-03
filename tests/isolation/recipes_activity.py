"""Probes of the held-mail, jobs, Ask and saved-views routes.

The same shapes as ``recipes_documents.py``: by-id reads compared with an
unknown id, writes on throwaway rows read back as the owner, creates that
must land in A, and lists that must not move when another household's rows
do. Two things are particular:

- **Per-user rows.** Ask threads and saved views belong to a user as well as
  a household. A never owns B's, so the probe that tells households apart is
  M's: M owns a thread and a view in each household, works in A, and must not
  reach the ones in B.
- **Jobs** live in Procrastinate's tables, which have no household column and
  no row-level security. Their probes write job rows as the owner, naming a
  document and a household in the job's arguments as the app does.
"""

import json
import secrets
from collections.abc import Callable
from typing import Any

from psycopg.types.json import Jsonb

from library.models import AskThread, AskTurn, HeldEmail, HeldEmailStatus, SavedView
from tests.isolation.corpus import (
    SENDER_NAME,
    TWIN_PENDING,
    TWIN_PENDING_SUFFIX,
    Actor,
    held_message_id,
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
    probe_by_id,
    probe_create,
    probe_differential,
    probe_write,
    recipe,
    throwaway,
)

CROSS = RecipeKind.CROSS_ACCESS
LISTS = RecipeKind.LIST_AGGREGATE


def _foreign_markers(world: World) -> list[str]:
    return [world.corpus.b.marker, world.corpus.decoy_marker]


# ----------------------------------------------------------------- held mail


def _held(household_id: int, marker: str, label: str, owner_id: int | None = None) -> HeldEmail:
    """An open hold for one probe; its Message-ID is its own, so it meets no other hold."""
    token = secrets.token_hex(6)
    return HeldEmail(
        household_id=household_id,
        message_id=held_message_id(f"{marker}-{token}", label),
        sender=f"probe-{token}@isolation.invalid",
        subject=f"Probe hold {label} {marker}",
        verdict="llm_hold",
        imap_folder="Held",
        status=HeldEmailStatus.HELD,
        owner_id=owner_id,
    )


@recipe("GET /api/held-emails", LISTS)
def held_email_list(ctx: ProbeContext) -> Observation:
    """A's held mail, all statuses, does not move when B and the decoy hold mail like A's."""
    world = ctx.world
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        scratch.add(
            _held(corpus.b.household_id, corpus.a.marker, "hostile"),
            _held(corpus.decoy_household_id, corpus.a.marker, "hostile"),
        )

    return probe_differential(
        world,
        reads={
            name: (
                lambda actor=actor: world.reply(
                    actor, "GET", "/api/held-emails", params={"status": "all", "limit": 100}
                ),
                corpus.a.marker,
            )
            for name, actor in {"a": corpus.actor_a, "m": corpus.actor_m}.items()
        },
        seed=seed,
        foreign_markers=_foreign_markers(world),
    )


@recipe("GET /api/held-emails/{held_email_id}", CROSS)
def held_email_detail(ctx: ProbeContext) -> Observation:
    world = ctx.world
    corpus = world.corpus

    def reader(actor: Actor) -> Callable[[int], Reply]:
        return lambda held_id: world.reply(actor, "GET", f"/api/held-emails/{held_id}")

    return combine(
        {
            name: probe_by_id(
                reader(actor),
                own_id=corpus.a.held_email_id,
                own_marker=corpus.a.marker,
                foreign_ids=[corpus.b.held_email_id, corpus.decoy_held_email_id],
                foreign_markers=_foreign_markers(world),
                unknown_id=UNKNOWN_ID,
            )
            for name, actor in {"a": corpus.actor_a, "m": corpus.actor_m}.items()
        }
    )


def _held_writes(ctx: ProbeContext, action: str) -> Observation:
    """Ingest or dismiss a hold: B's and the decoy's stay held, with no job queued for them."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        foreign = [
            (scratch.one(_held(corpus.b.household_id, corpus.b.marker, "b")), UNKNOWN_ID),
            (
                scratch.one(_held(corpus.decoy_household_id, corpus.decoy_marker, "decoy")),
                UNKNOWN_ID,
            ),
        ]
        cases = {
            name: WriteCase(
                actor, scratch.one(_held(corpus.a.household_id, corpus.a.marker, name)), foreign
            )
            for name, actor in {"a": corpus.actor_a, "m": corpus.actor_m}.items()
        }

        def state(held_id: Any) -> object:
            return world.owner_rows(
                "SELECT status, resolved_by_id, resolved_at, document_ids, last_error "
                "FROM held_emails WHERE id = %(id)s",
                {"id": held_id},
            ), world.queued(held_email_id=held_id)

        return probe_write(
            cases,
            act=lambda actor, held_id: world.reply(
                actor, "POST", f"/api/held-emails/{held_id}/{action}"
            ),
            state=state,
            foreign_markers=_foreign_markers(world),
        )


@recipe("POST /api/held-emails/{held_email_id}/ingest", CROSS)
def held_email_ingest(ctx: ProbeContext) -> Observation:
    return _held_writes(ctx, "ingest")


@recipe("POST /api/held-emails/{held_email_id}/dismiss", CROSS)
def held_email_dismiss(ctx: ProbeContext) -> Observation:
    return _held_writes(ctx, "dismiss")


# ----------------------------------------------------------------------- jobs

#: A task name only a hostile job of household B carries.
HOSTILE_TASK: str = "library.jobs.hostile_twin_task"


def insert_job(
    scratch: Scratch, *, task_name: str, document_id: int | None, household_id: int
) -> int:
    """A finished job row, as the app queues one: its document and household in the arguments."""
    args: dict[str, object] = {"household_id": household_id}
    if document_id is not None:
        args["document_id"] = document_id
    rows = scratch.world.owner_execute(
        "INSERT INTO procrastinate_jobs (queue_name, task_name, args, status) "
        "VALUES ('default', %(task)s, %(args)s, 'succeeded') RETURNING id",
        {"task": task_name, "args": Jsonb(args)},
    )
    job_id = int(rows[0][0])
    scratch.on_cleanup(
        lambda: scratch.world.owner_execute(
            "DELETE FROM procrastinate_jobs WHERE id = %(id)s", {"id": job_id}
        )
    )
    return job_id


def _hostile_jobs(world: World) -> Callable[[Scratch], None]:
    """Jobs of B and of the decoy household: on their documents, and one of a task only B runs."""
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        insert_job(
            scratch,
            task_name="library.jobs.extract_document",
            document_id=corpus.b.letter_document_id,
            household_id=corpus.b.household_id,
        )
        insert_job(
            scratch,
            task_name=HOSTILE_TASK,
            document_id=None,
            household_id=corpus.b.household_id,
        )
        insert_job(
            scratch,
            task_name="library.jobs.extract_document",
            document_id=corpus.decoy_document_id,
            household_id=corpus.decoy_household_id,
        )

    return seed


@recipe("GET /api/jobs", LISTS)
def job_list(ctx: ProbeContext) -> Observation:
    """The jobs list, all of it and one document's history, shows A's jobs and no one else's.

    A has a job on its letter. The list must not move when B and the decoy
    gain jobs, and a document's history must read for B's letter exactly as
    for an unknown document.
    """
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        insert_job(
            scratch,
            task_name="library.jobs.extract_document",
            document_id=corpus.a.letter_document_id,
            household_id=corpus.a.household_id,
        )
        listing = probe_differential(
            world,
            reads={
                name: (
                    lambda actor=actor: world.reply(
                        actor, "GET", "/api/jobs", params={"include_system": "true"}
                    ),
                    corpus.a.marker,
                )
                for name, actor in {"a": corpus.actor_a, "m": corpus.actor_m}.items()
            },
            seed=_hostile_jobs(world),
            foreign_markers=_foreign_markers(world),
        )
        _hostile_jobs(world)(scratch)
        history = probe_by_id(
            lambda document_id: world.reply(
                corpus.actor_a, "GET", "/api/jobs", params={"document_id": str(document_id)}
            ),
            own_id=corpus.a.letter_document_id,
            own_marker=corpus.a.marker,
            foreign_ids=[corpus.b.letter_document_id, corpus.decoy_document_id],
            foreign_markers=_foreign_markers(world),
            unknown_id=corpus.unknown_document_id,
        )
    return combine({"list": listing, "history": history})


@recipe("GET /api/jobs/task-names", LISTS)
def job_task_names(ctx: ProbeContext) -> Observation:
    """The task-name filter's options do not move when only B runs a task."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        insert_job(
            scratch,
            task_name="library.jobs.extract_document",
            document_id=corpus.a.letter_document_id,
            household_id=corpus.a.household_id,
        )
        return probe_differential(
            world,
            reads={
                name: (
                    lambda actor=actor: world.reply(actor, "GET", "/api/jobs/task-names"),
                    "library.jobs.extract_document",
                )
                for name, actor in {"a": corpus.actor_a, "m": corpus.actor_m}.items()
            },
            seed=_hostile_jobs(world),
            foreign_markers=[*_foreign_markers(world), HOSTILE_TASK],
        )


# ------------------------------------------------------------------------ Ask


def _thread(household_id: int, user_id: int, label: str) -> AskThread:
    return AskThread(household_id=household_id, user_id=user_id, title=f"Probe thread {label}")


THREAD_STATE_SQL: str = (
    "SELECT t.title, t.updated_at, t.user_id, "
    "(SELECT count(*) FROM ask_turns u WHERE u.thread_id = t.id) "
    "FROM ask_threads t WHERE t.id = %(id)s"
)


def _thread_cases(world: World, scratch: Scratch) -> dict[str, WriteCase]:
    """A's thread against B's; M's thread in A against M's own thread in B, and B's."""
    corpus = world.corpus
    a, b, m = corpus.actor_a, corpus.actor_b, corpus.actor_m
    b_thread = scratch.one(_thread(corpus.b.household_id, b.user_id, "b"))
    m_in_b = scratch.one(_thread(corpus.b.household_id, m.user_id, "m in b"))
    return {
        "a": WriteCase(
            a,
            scratch.one(_thread(corpus.a.household_id, a.user_id, "a")),
            [(b_thread, UNKNOWN_ID)],
        ),
        "m": WriteCase(
            m,
            scratch.one(_thread(corpus.a.household_id, m.user_id, "m in a")),
            [(m_in_b, UNKNOWN_ID), (b_thread, UNKNOWN_ID)],
        ),
    }


@recipe("GET /api/ask/threads", LISTS)
def ask_thread_list(ctx: ProbeContext) -> Observation:
    """A's and M's conversations do not move when B, and M in B or in the decoy, gain one."""
    world = ctx.world
    corpus = world.corpus
    a_marker = corpus.a.marker

    def seed(scratch: Scratch) -> None:
        scratch.add(
            _thread(corpus.b.household_id, corpus.actor_b.user_id, f"hostile {a_marker}"),
            _thread(corpus.b.household_id, corpus.actor_m.user_id, f"hostile {a_marker}"),
            _thread(corpus.decoy_household_id, corpus.actor_m.user_id, f"hostile {a_marker}"),
        )

    return probe_differential(
        world,
        reads={
            name: (lambda actor=actor: world.reply(actor, "GET", "/api/ask/threads"), a_marker)
            for name, actor in {"a": corpus.actor_a, "m": corpus.actor_m}.items()
        },
        seed=seed,
        foreign_markers=_foreign_markers(world),
    )


@recipe("GET /api/ask/threads/{thread_id}", CROSS)
def ask_thread_detail(ctx: ProbeContext) -> Observation:
    world = ctx.world
    corpus = world.corpus

    def reader(actor: Actor) -> Callable[[int], Reply]:
        return lambda thread_id: world.reply(actor, "GET", f"/api/ask/threads/{thread_id}")

    common = {
        "own_marker": corpus.a.marker,
        "foreign_markers": _foreign_markers(world),
        "unknown_id": UNKNOWN_ID,
    }
    return combine(
        {
            "a": probe_by_id(
                reader(corpus.actor_a),
                own_id=corpus.a.thread_id,
                foreign_ids=[corpus.b.thread_id],
                **common,  # type: ignore[arg-type]
            ),
            "m": probe_by_id(
                reader(corpus.actor_m),
                own_id=corpus.a.member_thread_id,
                foreign_ids=[corpus.b.member_thread_id, corpus.b.thread_id],
                **common,  # type: ignore[arg-type]
            ),
        }
    )


def _thread_writes(ctx: ProbeContext, method: str) -> Observation:
    world = ctx.world
    with throwaway(world) as scratch:
        return probe_write(
            _thread_cases(world, scratch),
            act=lambda actor, thread_id: world.reply(
                actor,
                method,
                f"/api/ask/threads/{thread_id}",
                json={"title": "Renamed by a probe"} if method == "PATCH" else None,
            ),
            state=lambda thread_id: world.owner_rows(THREAD_STATE_SQL, {"id": thread_id}),
            foreign_markers=_foreign_markers(world),
        )


@recipe("PATCH /api/ask/threads/{thread_id}", CROSS)
def ask_thread_rename(ctx: ProbeContext) -> Observation:
    return _thread_writes(ctx, "PATCH")


@recipe("DELETE /api/ask/threads/{thread_id}", CROSS)
def ask_thread_delete(ctx: ProbeContext) -> Observation:
    return _thread_writes(ctx, "DELETE")


def _stub_the_model(ctx: ProbeContext) -> list[dict[str, Any]]:
    """Answer Ask without a model; the calls the route made, for their context and history."""
    from library.api import ask as ask_api
    from library.ask.engine import AskResult, TitleResult

    calls: list[dict[str, Any]] = []

    async def backend(*args: object, **kwargs: object) -> str:
        return "subscription"

    async def run_ask(session: object, **kwargs: Any) -> AskResult:
        calls.append(kwargs)
        return AskResult(
            answer="Probe answer",
            citations=[],
            used_tools=[],
            model="isolation-model",
            backend="subscription",
            turn_messages=[
                {"role": "user", "content": kwargs["question"]},
                {"role": "assistant", "content": "Probe answer"},
            ],
        )

    async def title(*args: object, **kwargs: object) -> TitleResult:
        return TitleResult(title="Probe title")

    ctx.monkeypatch.setattr(ask_api, "resolve_backend", backend)
    ctx.monkeypatch.setattr(ask_api, "run_ask", run_ask)
    ctx.monkeypatch.setattr(ask_api, "generate_thread_title", title)
    return calls


@recipe("POST /api/ask", CROSS)
def ask_question(ctx: ProbeContext) -> Observation:
    """Asking, with the model stubbed out.

    - A new conversation, by A or M, lands in A.
    - Continuing B's thread, or M's thread in B, reads like an unknown thread
      and adds no turn to it.
    - Replacing a turn of B's, from A's own thread, reads like an unknown turn.
    - What the route hands the model (the archive context and the replayed
      history) names nothing of B's or the decoy's.
    """
    world = ctx.world
    corpus = world.corpus
    calls = _stub_the_model(ctx)

    def ask(actor: Actor, **body: object) -> Reply:
        return world.reply(actor, "POST", "/api/ask", json={"question": "Probe question", **body})

    with throwaway(world) as scratch:

        def create(actor: Actor) -> tuple[Reply, int | None]:
            reply = ask(actor)
            if reply.status != 200:
                return reply, None
            thread_id = int(json.loads(reply.body)["thread_id"])
            scratch.adopt(AskThread, thread_id)
            return reply, thread_id

        lands = probe_create(
            {
                "a": (corpus.actor_a, corpus.a.household_id),
                "m": (corpus.actor_m, corpus.a.household_id),
            },
            create=create,
            household_of=world.household_of("ask_threads"),
        )
        threads = probe_write(
            _thread_cases(world, scratch),
            act=lambda actor, thread_id: ask(actor, thread_id=thread_id),
            state=lambda thread_id: world.owner_rows(THREAD_STATE_SQL, {"id": thread_id}),
            foreign_markers=_foreign_markers(world),
        )
        a_thread = scratch.one(_thread(corpus.a.household_id, corpus.actor_a.user_id, "replace"))
        b_thread = scratch.one(_thread(corpus.b.household_id, corpus.actor_b.user_id, "replace"))

        def turn(household_id: int, thread_id: int, label: str) -> int:
            return scratch.one(
                AskTurn(
                    household_id=household_id,
                    thread_id=thread_id,
                    query=f"Probe turn {label}",
                    answer=f"Probe turn {label}",
                    model="isolation-model",
                )
            )

        a_turn = turn(corpus.a.household_id, a_thread, "a")
        b_turn = turn(corpus.b.household_id, b_thread, "b")
        replaces = probe_write(
            {"a": WriteCase(corpus.actor_a, a_turn, [(b_turn, UNKNOWN_ID)])},
            act=lambda actor, turn_id: ask(actor, thread_id=a_thread, replace_from_turn_id=turn_id),
            state=lambda turn_id: world.owner_rows(
                "SELECT query, answer, thread_id FROM ask_turns WHERE id = %(id)s",
                {"id": turn_id},
            ),
            foreign_markers=_foreign_markers(world),
        )
    tokens = _foreign_markers(world) + ([TWIN_PENDING_SUFFIX] if TWIN_PENDING else [])
    handed = [
        f"{token!r} in the {part}"
        for call in calls
        for part, value in (
            ("archive context", call.get("archive_context")),
            ("history", call.get("history_messages")),
        )
        for token in tokens
        if token in json.dumps(value, default=str)
    ]
    # The control: A's own sender is in every context the model was given.
    context = Observation(
        control=bool(calls)
        and all(SENDER_NAME in str(call.get("archive_context")) for call in calls),
        leak=bool(handed),
        detail=f"{len(calls)} calls reached the model; foreign data handed to it: "
        f"{sorted(set(handed)) or 'none'}",
    )
    return combine({"create": lands, "continue": threads, "replace": replaces, "context": context})


# ----------------------------------------------------------------- saved views


def _view(household_id: int, user_id: int, label: str, sort_order: int = 0) -> SavedView:
    return SavedView(
        household_id=household_id,
        user_id=user_id,
        name=f"Probe view {label}",
        filter_state={"q": label},
        sort_order=sort_order,
    )


VIEW_STATE_SQL: str = (
    "SELECT name, filter_state, pinned, sort_order, updated_at FROM saved_views WHERE id = %(id)s"
)


@recipe("GET /api/saved-views", LISTS)
def saved_view_list(ctx: ProbeContext) -> Observation:
    """A's and M's views do not move when B, and M in B or in the decoy, gain one."""
    world = ctx.world
    corpus = world.corpus
    a_marker = corpus.a.marker

    def seed(scratch: Scratch) -> None:
        scratch.add(
            _view(corpus.b.household_id, corpus.actor_b.user_id, f"hostile {a_marker}"),
            _view(corpus.b.household_id, corpus.actor_m.user_id, f"hostile {a_marker}"),
            _view(corpus.decoy_household_id, corpus.actor_m.user_id, f"hostile {a_marker}"),
        )

    return probe_differential(
        world,
        reads={
            name: (lambda actor=actor: world.reply(actor, "GET", "/api/saved-views"), a_marker)
            for name, actor in {"a": corpus.actor_a, "m": corpus.actor_m}.items()
        },
        seed=seed,
        foreign_markers=_foreign_markers(world),
    )


@recipe("POST /api/saved-views", CROSS)
def saved_view_create(ctx: ProbeContext) -> Observation:
    """A new view, by A or M, lands in A, ordered after that user's views in A alone.

    M also has a view in B, placed far down its list there: a new view in A
    whose order counts it has read M's views in B.
    """
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        scratch.one(_view(corpus.b.household_id, corpus.actor_m.user_id, "m in b", sort_order=50))
        orders: dict[int, tuple[int, int]] = {}

        def create(actor: Actor) -> tuple[Reply, int | None]:
            expected = world.owner_rows(
                "SELECT coalesce(max(sort_order), -1) + 1 FROM saved_views "
                "WHERE user_id = %(user)s AND household_id = %(household)s",
                {"user": actor.user_id, "household": corpus.a.household_id},
            )[0][0]
            reply = world.reply(
                actor, "POST", "/api/saved-views", json={"name": "Probe view", "filter_state": {}}
            )
            if reply.status != 201:
                return reply, None
            payload = json.loads(reply.body)
            scratch.adopt(SavedView, int(payload["id"]))
            orders[int(payload["id"])] = (int(payload["sort_order"]), int(expected))
            return reply, int(payload["id"])

        lands = probe_create(
            {
                "a": (corpus.actor_a, corpus.a.household_id),
                "m": (corpus.actor_m, corpus.a.household_id),
            },
            create=create,
            household_of=world.household_of("saved_views"),
        )
    misplaced = {view: order for view, order in orders.items() if order[0] != order[1]}
    ordering = Observation(
        control=len(orders) == 2,
        leak=bool(misplaced),
        detail=f"(sort_order, expected) per new view: {orders}",
    )
    return combine({"lands": lands, "order": ordering})


def _view_writes(ctx: ProbeContext, method: str) -> Observation:
    world = ctx.world
    corpus = world.corpus
    a, b, m = corpus.actor_a, corpus.actor_b, corpus.actor_m
    with throwaway(world) as scratch:
        b_view = scratch.one(_view(corpus.b.household_id, b.user_id, "b"))
        m_in_b = scratch.one(_view(corpus.b.household_id, m.user_id, "m in b"))
        cases = {
            "a": WriteCase(
                a, scratch.one(_view(corpus.a.household_id, a.user_id, "a")), [(b_view, UNKNOWN_ID)]
            ),
            "m": WriteCase(
                m,
                scratch.one(_view(corpus.a.household_id, m.user_id, "m in a")),
                [(m_in_b, UNKNOWN_ID), (b_view, UNKNOWN_ID)],
            ),
        }
        return probe_write(
            cases,
            act=lambda actor, view_id: world.reply(
                actor,
                method,
                f"/api/saved-views/{view_id}",
                json={"name": "Renamed by a probe"} if method == "PATCH" else None,
            ),
            state=lambda view_id: world.owner_rows(VIEW_STATE_SQL, {"id": view_id}),
            foreign_markers=_foreign_markers(world),
        )


@recipe("PATCH /api/saved-views/{view_id}", CROSS)
def saved_view_edit(ctx: ProbeContext) -> Observation:
    return _view_writes(ctx, "PATCH")


@recipe("DELETE /api/saved-views/{view_id}", CROSS)
def saved_view_delete(ctx: ProbeContext) -> Observation:
    return _view_writes(ctx, "DELETE")


@recipe("POST /api/saved-views/reorder", CROSS)
def saved_view_reorder(ctx: ProbeContext) -> Observation:
    """Reordering takes exactly the caller's views in the household it works in.

    - M reorders its views in A: that must succeed without counting, or
      moving, M's view in B.
    - A slips B's view into its list: refused exactly as an unknown id, and
      B's view keeps its place.

    The corpus views keep their order: each user has one view in A, already
    first.
    """
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        m_in_b = scratch.one(
            _view(corpus.b.household_id, corpus.actor_m.user_id, "m in b", sort_order=7)
        )
        b_view = scratch.one(
            _view(corpus.b.household_id, corpus.actor_b.user_id, "b", sort_order=7)
        )

        def reorder(actor: Actor, ids: list[int]) -> Reply:
            return world.reply(actor, "POST", "/api/saved-views/reorder", json={"ids": ids})

        def state(view_id: Any) -> object:
            return world.owner_rows(VIEW_STATE_SQL, {"id": view_id})

        # The control: M's view in A is one the route lists for M. It holds
        # whether or not the reorder then leaks.
        listed = world.reply(corpus.actor_m, "GET", "/api/saved-views")
        before = state(m_in_b)
        member = reorder(corpus.actor_m, [corpus.a.member_view_id])
        after = state(m_in_b)
        member_observation = Observation(
            control=listed.status == 200 and f'"id":{corpus.a.member_view_id},' in listed.body,
            leak=member.status != 200
            or before != after
            or any(marker in member.body for marker in _foreign_markers(world)),
            detail=f"M reordering its views in A -> {member.status} {member.body[:160]!r}; "
            f"M's view in B {'unchanged' if before == after else f'{before!r} -> {after!r}'}",
        )
        slipped = probe_write(
            {"a": WriteCase(corpus.actor_a, corpus.a.view_id, [(b_view, UNKNOWN_ID)])},
            act=lambda actor, view_id: reorder(
                actor,
                [corpus.a.view_id] if view_id == corpus.a.view_id else [corpus.a.view_id, view_id],
            ),
            state=state,
            foreign_markers=_foreign_markers(world),
        )
    return combine({"m": member_observation, "a": slipped})
