"""Probes of the settings reads and the admin currency and FX routes.

What backs each settings route decides what isolation means for it:

- ``users.preferences``: the ``SELF`` routes (``GET``/``PUT /api/settings``
  and its ``PUT`` siblings). Per user, in no household, so not probed here;
  ``test_self_and_operator.py`` checks one user's write never reaches another.
- ``instance_settings`` and the environment: ``GET /api/settings/llm-backends``
  and ``GET /api/settings/email-triage``. Instance-wide, holding no household's
  rows. Their probes show they do not move whatever B holds.
- ``email_selection_traces``, a tenant table: ``GET
  /api/settings/email-triage/recent-skips``.

``household_settings`` exists but has no setting columns yet, and no route reads it.

The currency routes count and rewrite ``documents.currency``, so they are
household data, for the household's admins (``recipes.elevated``). ``fx_rates``
itself is instance-wide reference data; the FX status route joins it with
the household's currency counts.
"""

import json
import random
import string
from collections.abc import Callable
from typing import Any

from library.models import EmailSelectionTrace
from tests.isolation.corpus import Actor
from tests.isolation.recipes import (
    Observation,
    ProbeContext,
    RecipeKind,
    Reply,
    Scratch,
    World,
    combine,
    elevated,
    foreign_markers,
    probe_differential,
    recipe,
    throwaway,
    token,
    working_in_a,
)
from tests.isolation.recipes_money import money_document

LISTS = RecipeKind.LIST_AGGREGATE
CROSS = RecipeKind.CROSS_ACCESS


def _trace(household_id: int, marker: str) -> EmailSelectionTrace:
    return EmailSelectionTrace(
        household_id=household_id,
        message_id=f"<probe-trace-{token()}@isolation.invalid>",
        subject=f"Probe trace {marker}",
        from_address=f"probe-{token()}@isolation.invalid",
        decisions=[],
    )


def _currency_code() -> str:
    """A three-letter code no corpus document uses (they use EUR)."""
    return "Q" + "".join(random.choices(string.ascii_uppercase, k=2))


def _hostile_household_data(world: World) -> Callable[[Scratch], None]:
    """Rows in B and the decoy household that a household read must not show A.

    A trace and two money documents, one in A's currency and one in a code
    only they use, each carrying A's marker.
    """
    corpus = world.corpus
    code = _currency_code()

    def seed(scratch: Scratch) -> None:
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            scratch.add(
                _trace(household_id, corpus.a.marker),
                money_document(household_id, f"hostile {corpus.a.marker}"),
                money_document(household_id, f"hostile {corpus.a.marker}", currency=code),
            )

    return seed


def _reads(
    world: World, path: str, own_marker: str | None
) -> dict[str, tuple[Callable[[], Reply], str | None]]:
    return {
        name: (lambda actor=actor: world.reply(actor, "GET", path), own_marker)
        for name, actor in working_in_a(world.corpus).items()
    }


@recipe("GET /api/settings/email-triage", LISTS)
def email_triage(ctx: ProbeContext) -> Observation:
    """The email triage configuration: the same whatever B holds.

    Read with mail routed by address, so its allowlist count is the household
    worked in's: B's and the decoy's allowed senders must not move it.
    """
    from tests.isolation.recipes_households import _email_sender, _mail_in_on

    world = ctx.world
    corpus = world.corpus
    hostile = _hostile_household_data(world)

    def seed(scratch: Scratch) -> None:
        hostile(scratch)
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            scratch.add(_email_sender(household_id, f"hostile-{corpus.a.marker}"))

    with throwaway(world) as own, _mail_in_on():
        own.add(_email_sender(corpus.a.household_id, f"own-{corpus.a.marker}"))
        return probe_differential(
            world,
            reads=_reads(world, "/api/settings/email-triage", '"count":1'),
            seed=seed,
            foreign_markers=foreign_markers(corpus),
        )


@recipe("GET /api/settings/email-triage/recent-skips", LISTS)
def email_recent_skips(ctx: ProbeContext) -> Observation:
    """A's skipped email items: A's trace, and none of B's or the decoy's."""
    world = ctx.world
    return probe_differential(
        world,
        reads=_reads(world, "/api/settings/email-triage/recent-skips", world.corpus.a.marker),
        seed=_hostile_household_data(world),
        foreign_markers=foreign_markers(world.corpus),
    )


@recipe("GET /api/settings/llm-backends", LISTS)
def llm_backends(ctx: ProbeContext) -> Observation:
    """Which LLM backend each surface uses: instance-wide, the same whatever B holds."""
    world = ctx.world
    return probe_differential(
        world,
        reads=_reads(world, "/api/settings/llm-backends", None),
        seed=_hostile_household_data(world),
        foreign_markers=foreign_markers(world.corpus),
    )


def _own_currencies(world: World) -> dict[str, int]:
    """A's live documents per currency code, read as the owner."""
    rows = world.owner_rows(
        "SELECT currency, count(*) FROM documents WHERE household_id = %(h)s "
        "AND deleted_at IS NULL AND currency IS NOT NULL GROUP BY currency",
        {"h": world.corpus.a.household_id},
    )
    return {str(code): int(count) for code, count in rows}


def _currency_reads(ctx: ProbeContext, path: str, *, code_key: str) -> Observation:
    """A's currency counts: unmoved by B's and the decoy's documents, and A's own exactly.

    B's twin money pair is in EUR, like A's, from the start, so beside the
    differential the counts must equal A's own, read as the owner.
    """
    world = ctx.world
    corpus = world.corpus
    with elevated(world, corpus.actor_a, corpus.actor_m):
        listing = probe_differential(
            world,
            reads=_reads(world, path, "EUR"),
            seed=_hostile_household_data(world),
            foreign_markers=foreign_markers(corpus),
        )
        reply = world.reply(corpus.actor_a, "GET", path)
    own = _own_currencies(world)
    counted = (
        {str(row[code_key]): int(row["document_count"]) for row in json.loads(reply.body)}
        if reply.status == 200
        else {}
    )
    # The FX status lists the base currency too, with whatever A holds of it.
    counted = {code: n for code, n in counted.items() if n or code in own}
    exact = Observation(
        control=reply.status == 200 and bool(own),
        leak=counted != own,
        detail=f"counted {counted}, A's own {own}",
    )
    return combine({"list": listing, "exact": exact})


@recipe("GET /api/admin/currencies", LISTS)
def currency_list(ctx: ProbeContext) -> Observation:
    return _currency_reads(ctx, "/api/admin/currencies", code_key="code")


@recipe("GET /api/admin/fx-rates", LISTS)
def fx_rate_status(ctx: ProbeContext) -> Observation:
    return _currency_reads(ctx, "/api/admin/fx-rates", code_key="code")


@recipe("POST /api/admin/currencies/normalize", CROSS)
def currency_normalize(ctx: ProbeContext) -> Observation:
    """Renaming a currency code rewrites the caller's household's documents only.

    For each actor a fresh code is held by a throwaway document in A, in B
    and in the decoy household. The rename must move A's (the control),
    report one document, and leave B's and the decoy's on the old code.
    """
    world = ctx.world
    corpus = world.corpus
    observations: dict[str, Observation] = {}
    with elevated(world, corpus.actor_a, corpus.actor_m), throwaway(world) as scratch:
        for name, actor in working_in_a(corpus).items():
            observations[name] = _normalize_once(world, scratch, actor)
    return combine(observations)


def _normalize_once(world: World, scratch: Scratch, actor: Actor) -> Observation:
    corpus = world.corpus
    old, new = _currency_code(), _currency_code()
    while new == old:
        new = _currency_code()
    households = (corpus.a.household_id, corpus.b.household_id, corpus.decoy_household_id)
    ids = {
        household_id: scratch.one(money_document(household_id, "normalize", currency=old))
        for household_id in households
    }

    def codes() -> dict[int, Any]:
        rows = world.owner_rows(
            "SELECT household_id, currency FROM documents WHERE id = ANY(%(ids)s)",
            {"ids": list(ids.values())},
        )
        return {int(h): code for h, code in rows}

    reply = world.reply(
        actor, "POST", "/api/admin/currencies/normalize", json={"from_code": old, "to_code": new}
    )
    after = codes()
    counts = json.loads(reply.body).get("counts") if reply.status == 200 else None
    moved_foreign = {h: c for h, c in after.items() if h != corpus.a.household_id and c != old}
    return Observation(
        control=reply.status == 200 and after.get(corpus.a.household_id) == new,
        leak=bool(moved_foreign) or counts != {"documents": 1},
        detail=f"{old} -> {new}: {reply.status} counts {counts}; codes after by household {after}",
    )
