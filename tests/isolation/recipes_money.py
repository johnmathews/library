"""Probes of the payments, spending (charts) and spend-lines routes.

Money is where a leak is silent: another household's payment does not show
up as a row with its marker, it moves a total. So beyond the shapes of
``recipes_documents.py`` (by id, writes, creates, differential lists):

- **A's snapshot is A's alone.** B holds a twin money pair (the same amount,
  date and reference) from the start, so a differential before and after
  more hostile rows cannot see B's twin if it is already counted. The
  aggregates are also checked against A's own money, read as the owner:
  one payment of :data:`~tests.isolation.corpus.MONEY_AMOUNT`.
- **Hostile money** is a further twin pair, in B and in the decoy household,
  with A's amount, date and reference, joined by a ``MERGE`` override, and a
  payment of another amount: whatever pairs or sums across households moves
  A's answer.
- **Charts** are by id, like documents. A chart's name is unique within its
  household (migration 0051), and creating or renaming one under a name only
  A holds is also a collision probe: B must get its ``2xx``.

Spend lines and payment overrides are written on throwaway money documents,
never on the corpus pair, whose pairing the ``money.pairing`` probe reads.
"""

import hashlib
import json
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

from library.charts.draft import DraftResult
from library.charts.rule import Rule
from library.models import (
    AmountKind,
    Chart,
    Document,
    DocumentSource,
    DocumentStatus,
    PaymentOverride,
    SpendLine,
)
from tests.isolation.corpus import MONEY_AMOUNT, MONEY_DATE, MONEY_REFERENCE, SENDER_NAME, Actor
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

CROSS = RecipeKind.CROSS_ACCESS
LISTS = RecipeKind.LIST_AGGREGATE
COLLIDES = RecipeKind.COLLISION


def money_document(
    household_id: int,
    label: str,
    *,
    amount: Decimal = Decimal("10.00"),
    amount_kind: AmountKind = AmountKind.PAYMENT_MADE,
    document_date: date | None = MONEY_DATE,
    reference: str | None = None,
    sender_id: int | None = None,
    currency: str = "EUR",
) -> Document:
    """A live document with an amount: a payment of its own unless something pairs it."""
    marker = f"{label} {token()}"
    return Document(
        household_id=household_id,
        sha256=hashlib.sha256(f"probe-money-{marker}".encode()).hexdigest(),
        mime_type="application/pdf",
        source=DocumentSource.UPLOAD,
        status=DocumentStatus.INDEXED,
        title=f"Probe money {marker}",
        ocr_text=f"Probe money {marker}",
        sender_id=sender_id,
        document_date=document_date,
        amount_total=amount,
        currency=currency,
        amount_kind=amount_kind,
        reference=reference if reference is not None else f"PROBE-{token()}",
    )


def hostile_money(world: World) -> Callable[[Scratch], None]:
    """Money in B and in the decoy household that would move A's answer if it leaked.

    In each: a twin pair with A's amount, date and reference (B's on B's
    sender), a ``MERGE`` override joining it, a payment of another amount and
    an undated one (which a chart's footer counts), each titled with A's
    marker so a leak cannot hide as A's own row.
    """
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        for household_id, sender_id in (
            (corpus.b.household_id, corpus.b.sender_id),
            (corpus.decoy_household_id, None),
        ):
            pair = [
                money_document(
                    household_id,
                    f"hostile {corpus.a.marker}",
                    amount=MONEY_AMOUNT,
                    amount_kind=kind,
                    reference=MONEY_REFERENCE,
                    sender_id=sender_id,
                )
                for kind in (AmountKind.PAYMENT_DUE, AmountKind.PAYMENT_MADE)
            ]
            ids = scratch.add(
                *pair,
                money_document(household_id, f"hostile {corpus.a.marker}", amount=Decimal("7.31")),
                money_document(household_id, f"hostile {corpus.a.marker}", document_date=None),
            )
            low, high = sorted(ids[:2])
            scratch.one(
                PaymentOverride(household_id=household_id, kind="MERGE", doc_a=low, doc_b=high)
            )

    return seed


def _own_money_is_alone(world: World, reply: Reply, *, what: str) -> Observation:
    """A's aggregate counts A's one twin payment and nothing else.

    A's corpus money is one payment of ``MONEY_AMOUNT``: the payment due and
    the payment made, paired. B's twin pair is there from the start, so a
    total, payment count or document count above A's own is B's money.
    """
    if reply.status != 200:
        return Observation(False, False, f"{what} -> {reply.status} {reply.body[:160]!r}")
    body = json.loads(reply.body)
    answer = body.get("preview") or body
    seen = (Decimal(str(answer["total"])), answer["payments"], answer["documents"])
    expected = (MONEY_AMOUNT, 1, 2)
    return Observation(
        control=True,
        leak=seen != expected,
        detail=f"{what}: (total, payments, documents) {seen}, A's own {expected}",
    )


# ------------------------------------------------------------------ payments


@recipe("GET /api/documents/{document_id}/payment", CROSS)
def document_payment(ctx: ProbeContext) -> Observation:
    """The payment a document belongs to: A's due document, B's twins and the decoy's."""
    world = ctx.world
    corpus = world.corpus
    return combine(
        {
            name: probe_by_id(
                lambda document_id, actor=actor: world.reply(
                    actor, "GET", f"/api/documents/{document_id}/payment"
                ),
                own_id=corpus.a.due_document_id,
                own_marker=corpus.a.marker,
                foreign_ids=[
                    corpus.b.due_document_id,
                    corpus.b.made_document_id,
                    corpus.decoy_document_id,
                ],
                foreign_markers=foreign_markers(corpus),
                unknown_id=corpus.unknown_document_id,
            )
            for name, actor in working_in_a(corpus).items()
        }
    )


OVERRIDE_STATE_SQL: str = (
    "SELECT kind, doc_a, doc_b FROM payment_overrides "
    "WHERE doc_a = ANY(%(ids)s) OR doc_b = ANY(%(ids)s) ORDER BY id"
)


def _override_writes(ctx: ProbeContext, path: str) -> Observation:
    """Merge or split two documents: never one of B's or the decoy's, alone or beside A's."""
    world = ctx.world
    corpus = world.corpus
    unknown = corpus.unknown_document_id
    with throwaway(world) as scratch:

        def doc(household_id: int, label: str) -> int:
            return scratch.one(money_document(household_id, label))

        b_pair = (doc(corpus.b.household_id, "b"), doc(corpus.b.household_id, "b"))
        decoy_pair = (
            doc(corpus.decoy_household_id, "decoy"),
            doc(corpus.decoy_household_id, "decoy"),
        )
        cases: dict[str, WriteCase] = {}
        for name, actor in working_in_a(corpus).items():
            mixed = doc(corpus.a.household_id, name)
            cases[name] = WriteCase(
                actor,
                (doc(corpus.a.household_id, name), doc(corpus.a.household_id, name)),
                [
                    ((mixed, b_pair[0]), (mixed, unknown)),
                    (b_pair, (unknown, unknown + 1)),
                    (decoy_pair, (unknown, unknown + 1)),
                ],
            )

        def state(target: Any) -> object:
            return world.owner_rows(OVERRIDE_STATE_SQL, {"ids": list(target)})

        try:
            return probe_write(
                cases,
                act=lambda actor, pair: world.reply(
                    actor, "POST", path, json={"doc_a": pair[0], "doc_b": pair[1]}
                ),
                state=state,
                foreign_markers=foreign_markers(corpus),
            )
        finally:
            ids = [*b_pair, *decoy_pair]
            for case in cases.values():
                ids += [*case.own, case.foreign[0][0][0]]
            world.owner_execute(
                "DELETE FROM payment_overrides WHERE doc_a = ANY(%(ids)s) OR doc_b = ANY(%(ids)s)",
                {"ids": ids},
            )


@recipe("POST /api/payments/merge", CROSS)
def payment_merge(ctx: ProbeContext) -> Observation:
    return _override_writes(ctx, "/api/payments/merge")


@recipe("POST /api/payments/split", CROSS)
def payment_split(ctx: ProbeContext) -> Observation:
    return _override_writes(ctx, "/api/payments/split")


@recipe("GET /api/payments/duplicates", LISTS)
def payment_duplicates(ctx: ProbeContext) -> Observation:
    """The payments with several documents: A's twin pair, and nothing of B's.

    The list carries document ids only, so beside the differential every id
    it names must be one of A's documents.
    """
    world = ctx.world
    corpus = world.corpus
    reads = {
        name: (lambda actor=actor: world.reply(actor, "GET", "/api/payments/duplicates"), None)
        for name, actor in working_in_a(corpus).items()
    }
    listing = probe_differential(
        world, reads=reads, seed=hostile_money(world), foreign_markers=foreign_markers(corpus)
    )
    reply = world.reply(corpus.actor_a, "GET", "/api/payments/duplicates")
    named = [i for group in json.loads(reply.body)["groups"] for i in group["document_ids"]]
    households = world.owner_rows(
        "SELECT DISTINCT household_id FROM documents WHERE id = ANY(%(ids)s)", {"ids": named}
    )
    seen = sorted(int(row[0]) for row in households)
    ids = Observation(
        control=corpus.a.due_document_id in named,
        leak=seen != [corpus.a.household_id],
        detail=f"documents named belong to households {seen}",
    )
    return combine({"list": listing, "ids": ids})


# --------------------------------------------------------------------- charts


def _chart(household_id: int, label: str, *, name: str | None = None) -> Chart:
    return Chart(
        household_id=household_id,
        name=name or f"Probe chart {label} {token()}",
        question_text=f"Probe question {label}",
        rule={"all": []},
        default_split="sender",
        display_currency="EUR",
    )


@recipe("GET /api/spending", LISTS)
def chart_list(ctx: ProbeContext) -> Observation:
    """A's saved questions do not move when B and the decoy save one like A's."""
    world = ctx.world
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            scratch.one(_chart(household_id, f"hostile {corpus.a.marker}"))

    return probe_differential(
        world,
        reads={
            name: (
                lambda actor=actor: world.reply(
                    actor, "GET", "/api/spending", params={"limit": 100}
                ),
                corpus.a.marker,
            )
            for name, actor in working_in_a(corpus).items()
        },
        seed=seed,
        foreign_markers=foreign_markers(corpus),
    )


def _chart_reads(
    ctx: ProbeContext, suffix: str, *, own_marker: str, params: dict[str, str] | None = None
) -> Observation:
    """A and M read ``/api/spending/{id}{suffix}``: A's chart, B's twin, a decoy chart, unknown."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        decoy = scratch.one(_chart(corpus.decoy_household_id, "decoy"))
        return combine(
            {
                name: probe_by_id(
                    lambda chart_id, actor=actor: world.reply(
                        actor, "GET", f"/api/spending/{chart_id}{suffix}", params=params
                    ),
                    own_id=corpus.a.chart_id,
                    own_marker=own_marker,
                    foreign_ids=[corpus.b.chart_id, decoy],
                    foreign_markers=foreign_markers(corpus),
                    unknown_id=UNKNOWN_ID,
                )
                for name, actor in working_in_a(corpus).items()
            }
        )


@recipe("GET /api/spending/{chart_id}", CROSS)
def chart_detail(ctx: ProbeContext) -> Observation:
    return _chart_reads(ctx, "", own_marker=ctx.world.corpus.a.marker)


def _aggregate(
    ctx: ProbeContext,
    read: Callable[[Actor], Reply],
    *,
    what: str,
    own_marker: str | None,
    alone: bool,
) -> Observation:
    """A's aggregate: unmoved by hostile money, no foreign marker, and (``alone``) A's own sum."""
    world = ctx.world
    corpus = world.corpus
    observations = {
        "differential": probe_differential(
            world,
            reads={
                name: (lambda actor=actor: read(actor), own_marker)
                for name, actor in working_in_a(corpus).items()
            },
            seed=hostile_money(world),
            foreign_markers=foreign_markers(corpus),
        )
    }
    if alone:
        for name, actor in working_in_a(corpus).items():
            observations[f"{name} alone"] = _own_money_is_alone(world, read(actor), what=what)
    return combine(observations)


@recipe("GET /api/spending/{chart_id}/data", CROSS)
def chart_data(ctx: ProbeContext) -> Observation:
    """A chart's answer: B's chart reads as unknown, and A's counts A's money alone."""
    corpus = ctx.world.corpus
    by_id = _chart_reads(ctx, "/data", own_marker=SENDER_NAME)
    answer = _aggregate(
        ctx,
        lambda actor: ctx.world.reply(actor, "GET", f"/api/spending/{corpus.a.chart_id}/data"),
        what="A's chart",
        own_marker=SENDER_NAME,
        alone=True,
    )
    return combine({"by id": by_id, "answer": answer})


#: The cell of A's twin payment: its month, with no split axis.
_CELL_PARAMS: dict[str, str] = {"period": MONEY_DATE.replace(day=1).isoformat(), "split": ""}


@recipe("GET /api/spending/{chart_id}/cell", CROSS)
def chart_cell(ctx: ProbeContext) -> Observation:
    """The payments behind A's cell are A's: B's chart reads as unknown, B's twins never show."""
    world = ctx.world
    corpus = world.corpus
    by_id = _chart_reads(ctx, "/cell", own_marker=corpus.a.marker, params=_CELL_PARAMS)
    cell = _aggregate(
        ctx,
        lambda actor: world.reply(
            actor, "GET", f"/api/spending/{corpus.a.chart_id}/cell", params=_CELL_PARAMS
        ),
        what="A's cell",
        own_marker=corpus.a.marker,
        alone=False,
    )
    return combine({"by id": by_id, "cell": cell})


#: The footer group of money with no date: A gets a document in it for the probe.
_FOOTER_PATH: str = "/footer/undated"


@recipe("GET /api/spending/{chart_id}/footer/{bucket}", CROSS)
def chart_footer(ctx: ProbeContext) -> Observation:
    """The documents behind a footer count: A's, and B's chart reads as unknown.

    A's corpus money is all dated and counted, so A gets an undated payment
    for the length of the probe; hostile money includes undated payments too.
    """
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        scratch.one(money_document(corpus.a.household_id, corpus.a.marker, document_date=None))
        by_id = _chart_reads(ctx, _FOOTER_PATH, own_marker=corpus.a.marker)
        footer = _aggregate(
            ctx,
            lambda actor: world.reply(
                actor, "GET", f"/api/spending/{corpus.a.chart_id}{_FOOTER_PATH}"
            ),
            what="A's footer",
            own_marker=corpus.a.marker,
            alone=False,
        )
    return combine({"by id": by_id, "footer": footer})


#: An unsaved rule over all spending, split by sender, as A's chart asks.
_PREVIEW_BODY: dict[str, Any] = {"rule": {"all": []}, "display_currency": "EUR", "split": "sender"}


@recipe("POST /api/spending/preview", LISTS)
def chart_preview(ctx: ProbeContext) -> Observation:
    """An unsaved rule's answer counts A's money alone, whatever B and the decoy hold."""
    return _aggregate(
        ctx,
        lambda actor: ctx.world.reply(actor, "POST", "/api/spending/preview", json=_PREVIEW_BODY),
        what="the preview",
        own_marker=SENDER_NAME,
        alone=True,
    )


@recipe("POST /api/spending/draft", LISTS)
def chart_draft(ctx: ProbeContext) -> Observation:
    """A drafted rule's preview counts A's money alone. The model is stubbed out.

    The stub drafts "all spending, by sender", so the preview is the whole of
    what the caller's household spent.
    """
    from library.api import spending

    async def draft_rule(*args: object, **kwargs: object) -> DraftResult:
        return DraftResult(rule=Rule(), proposed_split="sender")

    ctx.monkeypatch.setattr(spending, "draft_rule", draft_rule)
    return _aggregate(
        ctx,
        lambda actor: ctx.world.reply(
            actor,
            "POST",
            "/api/spending/draft",
            json={"question": "Everything we spent", "display_currency": "EUR"},
        ),
        what="the draft's preview",
        own_marker=SENDER_NAME,
        alone=True,
    )


def _chart_writes(ctx: ProbeContext, method: str, body: dict[str, Any] | None) -> Observation:
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        foreign = [
            (scratch.one(_chart(corpus.b.household_id, "b")), UNKNOWN_ID),
            (scratch.one(_chart(corpus.decoy_household_id, "decoy")), UNKNOWN_ID),
        ]
        cases = {
            name: WriteCase(actor, scratch.one(_chart(corpus.a.household_id, name)), foreign)
            for name, actor in working_in_a(corpus).items()
        }
        return probe_write(
            cases,
            act=lambda actor, chart_id: world.reply(
                actor, method, f"/api/spending/{chart_id}", json=body
            ),
            state=lambda chart_id: world.owner_rows(
                "SELECT name, question_text, rule, ordinal, updated_at FROM charts "
                "WHERE id = %(id)s",
                {"id": chart_id},
            ),
            foreign_markers=foreign_markers(corpus),
        )


def chart_name_collision(world: World, *, rename: bool) -> Observation:
    """B saves, or renames its own chart to, the name of a chart A holds."""
    corpus = world.corpus
    with throwaway(world) as scratch:
        taken = f"Probe chart {token()}"
        scratch.one(_chart(corpus.a.household_id, "a", name=taken))
        if rename:
            b_chart = scratch.one(_chart(corpus.b.household_id, "b"))

            def write(name: str) -> Reply:
                return world.reply(
                    corpus.actor_b, "PATCH", f"/api/spending/{b_chart}", json={"name": name}
                )

        else:

            def write(name: str) -> Reply:
                return world.reply(
                    corpus.actor_b,
                    "POST",
                    "/api/spending",
                    json={"name": name, "display_currency": "EUR"},
                )

        return probe_collision(
            world,
            table="charts",
            column="name",
            write=write,
            taken=taken,
            fresh=f"Probe chart {token()}",
            holder=corpus.a.household_id,
            writer=corpus.b.household_id,
            creates=not rename,
        )


@recipe("PATCH /api/spending/{chart_id}", CROSS)
def chart_edit(ctx: ProbeContext) -> Observation:
    """Editing a chart: B's and the decoy's refused as unknown; renaming one's own to A's name."""
    return combine(
        {
            "writes": _chart_writes(ctx, "PATCH", {"question_text": "Edited by a probe"}),
            "rename": chart_name_collision(ctx.world, rename=True),
        }
    )


@recipe("DELETE /api/spending/{chart_id}", CROSS)
def chart_delete(ctx: ProbeContext) -> Observation:
    return _chart_writes(ctx, "DELETE", None)


@recipe("POST /api/spending", COLLIDES)
def chart_create(ctx: ProbeContext) -> Observation:
    """A new chart by A or M lands in A; B saving a chart under A's chart's name is not refused."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:

        def create(actor: Actor) -> tuple[Reply, int | None]:
            reply = world.reply(
                actor,
                "POST",
                "/api/spending",
                json={"name": f"Probe chart {token()}", "display_currency": "EUR"},
            )
            if reply.status != 201:
                return reply, None
            chart_id = int(json.loads(reply.body)["id"])
            scratch.adopt(Chart, chart_id)
            return reply, chart_id

        lands = probe_create(
            {name: (actor, corpus.a.household_id) for name, actor in working_in_a(corpus).items()},
            create=create,
            household_of=world.household_of("charts"),
        )
    return combine({"lands": lands, "collision": chart_name_collision(world, rename=False)})


# ---------------------------------------------------------------- spend lines


def _with_line(scratch: Scratch, household_id: int, label: str) -> int:
    """A money document of 10.00 with one spend line of 10.00, its note carrying ``label``."""
    document_id = scratch.one(money_document(household_id, label))
    scratch.one(
        SpendLine(
            household_id=household_id,
            document_id=document_id,
            amount=Decimal("10.00"),
            note=f"Probe line {label}",
        )
    )
    return document_id


SPEND_LINES_STATE_SQL: str = (
    "SELECT d.amount_total, d.updated_at, "
    "(SELECT array_agg(ARRAY[l.amount::text, coalesce(l.note, '')] ORDER BY l.id) "
    "FROM spend_lines l WHERE l.document_id = d.id) "
    "FROM documents d WHERE d.id = %(id)s"
)


@recipe("GET /api/documents/{document_id}/spend-lines", CROSS)
def spend_lines_read(ctx: ProbeContext) -> Observation:
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        own = _with_line(scratch, corpus.a.household_id, corpus.a.marker)
        foreign = [
            _with_line(scratch, corpus.b.household_id, corpus.b.marker),
            _with_line(scratch, corpus.decoy_household_id, corpus.decoy_marker),
        ]
        return combine(
            {
                name: probe_by_id(
                    lambda document_id, actor=actor: world.reply(
                        actor, "GET", f"/api/documents/{document_id}/spend-lines"
                    ),
                    own_id=own,
                    own_marker=corpus.a.marker,
                    foreign_ids=foreign,
                    foreign_markers=foreign_markers(corpus),
                    unknown_id=corpus.unknown_document_id,
                )
                for name, actor in working_in_a(corpus).items()
            }
        )


def _spend_line_writes(ctx: ProbeContext, method: str, body: dict[str, Any] | None) -> Observation:
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch:
        foreign = [
            (_with_line(scratch, corpus.b.household_id, "b"), corpus.unknown_document_id),
            (_with_line(scratch, corpus.decoy_household_id, "decoy"), corpus.unknown_document_id),
        ]
        cases = {
            name: WriteCase(actor, _with_line(scratch, corpus.a.household_id, name), foreign)
            for name, actor in working_in_a(corpus).items()
        }
        return probe_write(
            cases,
            act=lambda actor, document_id: world.reply(
                actor, method, f"/api/documents/{document_id}/spend-lines", json=body
            ),
            state=lambda document_id: world.owner_rows(SPEND_LINES_STATE_SQL, {"id": document_id}),
            foreign_markers=foreign_markers(corpus),
        )


@recipe("PUT /api/documents/{document_id}/spend-lines", CROSS)
def spend_lines_replace(ctx: ProbeContext) -> Observation:
    return _spend_line_writes(
        ctx,
        "PUT",
        {
            "lines": [
                {"amount": "6.00", "note": "Probe part one"},
                {"amount": "4.00", "note": "Probe part two"},
            ]
        },
    )


@recipe("DELETE /api/documents/{document_id}/spend-lines", CROSS)
def spend_lines_clear(ctx: ProbeContext) -> Observation:
    return _spend_line_writes(ctx, "DELETE", None)
