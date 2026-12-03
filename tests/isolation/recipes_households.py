"""Probes of the household routes: the household worked in, its members, its invites.

Every route here works on the household the request works in, named by no
id of its own. What a leak would look like:

- the household's name, members or invites showing another household's;
- a member's role changed, or a member removed, in another household, given
  a user who is only there (the reply must read like a user id no one has);
- an invite of another household withdrawn by its id;
- leaving, or renaming, touching a household other than the one worked in;
- an invite landing in another household.

The household creation, switching and invite-by-token routes are ``SELF``
(in no household): ``tests/test_households_api.py`` and
``tests/test_household_invites.py`` cover them.
"""

import json
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from library.auth.passwords import hash_password
from library.auth.service import API_TOKEN_PREFIX, sha256_hex
from library.models import ApiToken, HouseholdInvite, User
from tests.isolation.corpus import Actor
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
    probe_create,
    probe_differential,
    probe_write,
    recipe,
    throwaway,
    token,
    working_in_a,
)

LISTS = RecipeKind.LIST_AGGREGATE
CROSS = RecipeKind.CROSS_ACCESS

#: What only household B's or the decoy's household rows show: B's name (the
#: decoy's is the instance's first household's), and the twin markers.
_B_NAME = "Isolation B"


def _user(scratch: Scratch, label: str) -> int:
    """A user of the probe's own, in no household yet."""
    return scratch.one(
        User(
            username=f"probe-{label}-{token()}",
            password_hash=hash_password(secrets.token_hex(8)),
            display_name=f"Probe {label}",
        )
    )


def _join(world: World, scratch: Scratch, user_id: int, household_id: int, role: str) -> None:
    """``user_id`` joins ``household_id``; the membership goes when the scratch does."""
    world.owner_execute(
        "INSERT INTO household_memberships (household_id, user_id, role) "
        "VALUES (%(h)s, %(u)s, %(r)s)",
        {"h": household_id, "u": user_id, "r": role},
    )
    scratch.on_cleanup(
        lambda: world.owner_execute(
            "DELETE FROM household_memberships WHERE household_id = %(h)s AND user_id = %(u)s",
            {"h": household_id, "u": user_id},
        )
    )


def _member_of(world: World, scratch: Scratch, label: str, *household_ids: int) -> int:
    user_id = _user(scratch, label)
    for household_id in household_ids:
        _join(world, scratch, user_id, household_id, "member")
    return user_id


def _invite(household_id: int, label: str) -> HouseholdInvite:
    return HouseholdInvite(
        household_id=household_id,
        email=f"probe-{label}-{token()}@isolation.invalid",
        role="member",
        token_hash=sha256_hex(secrets.token_urlsafe(32)),
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )


def _memberships(world: World, user_id: int) -> list[tuple[Any, ...]]:
    return world.owner_rows(
        "SELECT household_id, role FROM household_memberships WHERE user_id = %(u)s "
        "ORDER BY household_id",
        {"u": user_id},
    )


def _hostile_members_and_invites(world: World) -> Callable[[Scratch], None]:
    """A member and a pending invite in B and in the decoy, each carrying A's marker."""
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            _member_of(world, scratch, f"hostile-{corpus.a.marker}", household_id)
            scratch.add(_invite(household_id, f"hostile-{corpus.a.marker}"))

    return seed


def _reads(
    world: World, path: str, own_marker: str | None
) -> dict[str, tuple[Callable[[], Reply], str | None]]:
    return {
        name: (lambda actor=actor: world.reply(actor, "GET", path), own_marker)
        for name, actor in working_in_a(world.corpus).items()
    }


def _markers(world: World) -> list[str]:
    corpus = world.corpus
    return [*foreign_markers(corpus), _B_NAME, corpus.actor_b.username]


# ----------------------------------------------------------------------- reads


@recipe("GET /api/household", LISTS)
def household(ctx: ProbeContext) -> Observation:
    """A's name and the caller's role there, whatever B holds."""
    world = ctx.world
    return probe_differential(
        world,
        reads=_reads(world, "/api/household", "Isolation A"),
        seed=_hostile_members_and_invites(world),
        foreign_markers=_markers(world),
    )


@recipe("GET /api/household/members", LISTS)
def members(ctx: ProbeContext) -> Observation:
    """A's members (A's owner and M), and none of B's or the decoy's."""
    world = ctx.world
    return probe_differential(
        world,
        reads=_reads(world, "/api/household/members", world.corpus.actor_a.username),
        seed=_hostile_members_and_invites(world),
        foreign_markers=_markers(world),
    )


@recipe("GET /api/household/invites", LISTS)
def invites(ctx: ProbeContext) -> Observation:
    """A's pending invites, and none of B's or the decoy's."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as own, elevated(world, corpus.actor_m):
        own.add(_invite(corpus.a.household_id, f"own-{corpus.a.marker}"))
        return probe_differential(
            world,
            reads=_reads(world, "/api/household/invites", f"own-{corpus.a.marker}"),
            seed=_hostile_members_and_invites(world),
            foreign_markers=_markers(world),
        )


# ---------------------------------------------------------------------- writes


def _names(world: World) -> dict[int, str]:
    return {
        int(household_id): str(name)
        for household_id, name in world.owner_rows("SELECT id, name FROM households", {})
    }


@recipe("PATCH /api/household", CROSS)
def rename(ctx: ProbeContext) -> Observation:
    """Renaming renames the household worked in, A, and no other."""
    world = ctx.world
    corpus = world.corpus
    observations: dict[str, Observation] = {}
    with elevated(world, corpus.actor_m):
        for name, actor in working_in_a(corpus).items():
            before = _names(world)
            new_name = f"Isolation A {token()}"
            try:
                reply = world.reply(actor, "PATCH", "/api/household", json={"name": new_name})
                after = _names(world)
            finally:
                world.owner_execute(
                    "UPDATE households SET name = %(n)s WHERE id = %(h)s",
                    {"n": before[corpus.a.household_id], "h": corpus.a.household_id},
                )
            others = {h: n for h, n in after.items() if h != corpus.a.household_id}
            changed = {h: (before.get(h), n) for h, n in others.items() if before.get(h) != n}
            observations[name] = Observation(
                control=reply.status == 200 and after[corpus.a.household_id] == new_name,
                leak=bool(changed),
                detail=f"{reply.status}; other households renamed: {changed or 'none'}",
            )
    return combine(observations)


@recipe("PATCH /api/household/members/{user_id}", CROSS)
def change_role(ctx: ProbeContext) -> Observation:
    """A user only in B reads like a user no one has; their role in B is unchanged."""
    world = ctx.world
    corpus = world.corpus
    a, b = corpus.a.household_id, corpus.b.household_id
    with throwaway(world) as scratch, elevated(world, corpus.actor_m):
        cases = {
            name: WriteCase(
                actor=actor,
                own=_member_of(world, scratch, f"own-{name}", a),
                foreign=[(_member_of(world, scratch, f"b-{name}", b), UNKNOWN_ID)],
            )
            for name, actor in working_in_a(corpus).items()
        }

        def act(actor: Actor, user_id: Any) -> Reply:
            return world.reply(
                actor, "PATCH", f"/api/household/members/{user_id}", json={"role": "viewer"}
            )

        return probe_write(
            cases,
            act=act,
            state=lambda user_id: _memberships(world, user_id),
            foreign_markers=_markers(world),
        )


@recipe("DELETE /api/household/members/{user_id}", CROSS)
def remove(ctx: ProbeContext) -> Observation:
    """A user only in B reads like a user no one has, and stays in B."""
    world = ctx.world
    corpus = world.corpus
    a, b = corpus.a.household_id, corpus.b.household_id
    with throwaway(world) as scratch, elevated(world, corpus.actor_m):
        cases = {
            name: WriteCase(
                actor=actor,
                own=_member_of(world, scratch, f"own-{name}", a),
                foreign=[(_member_of(world, scratch, f"b-{name}", b), UNKNOWN_ID)],
            )
            for name, actor in working_in_a(corpus).items()
        }

        def act(actor: Actor, user_id: Any) -> Reply:
            return world.reply(actor, "DELETE", f"/api/household/members/{user_id}")

        return probe_write(
            cases,
            act=act,
            state=lambda user_id: _memberships(world, user_id),
            foreign_markers=_markers(world),
        )


@recipe("POST /api/household/leave", CROSS)
def leave(ctx: ProbeContext) -> Observation:
    """Leaving leaves A, the household worked in, and never B.

    A user of the probe's own, a member of A and B with a token bound to A
    (as M is; the corpus actors stay). Naming B in the body is refused and
    leaves both memberships; naming A leaves A only.
    """
    world = ctx.world
    corpus = world.corpus
    a, b = corpus.a.household_id, corpus.b.household_id
    with throwaway(world) as scratch:
        user_id = _member_of(world, scratch, "leaver", a, b)
        raw = API_TOKEN_PREFIX + secrets.token_urlsafe(32)
        scratch.one(
            ApiToken(
                user_id=user_id, name="probe leaver", token_hash=sha256_hex(raw), household_id=a
            )
        )
        leaver = Actor(user_id, "probe-leaver", raw, a)
        wrong = world.reply(leaver, "POST", "/api/household/leave", json={"household_id": b})
        after_wrong = _memberships(world, user_id)
        left = world.reply(leaver, "POST", "/api/household/leave", json={"household_id": a})
        after = _memberships(world, user_id)
    both = [(a, "member"), (b, "member")]
    return Observation(
        control=left.status == 204 and (a, "member") not in after,
        leak=wrong.status != 409 or after_wrong != both or after != [(b, "member")],
        detail=f"naming B -> {wrong.status}, then {after_wrong}; "
        f"naming A -> {left.status}, then {after}",
    )


@recipe("POST /api/household/invites", CROSS)
def create_invite(ctx: ProbeContext) -> Observation:
    """An invite lands in A, the household worked in."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as scratch, elevated(world, corpus.actor_m):

        def create(actor: Actor) -> tuple[Reply, int | None]:
            reply = world.reply(
                actor,
                "POST",
                "/api/household/invites",
                json={"email": f"probe-{token()}@isolation.invalid"},
            )
            if reply.status != 201:
                return reply, None
            invite_id = int(json.loads(reply.body)["id"])
            scratch.adopt(HouseholdInvite, invite_id)
            return reply, invite_id

        return probe_create(
            {name: (actor, corpus.a.household_id) for name, actor in working_in_a(corpus).items()},
            create=create,
            household_of=world.household_of("household_invites"),
        )


@recipe("DELETE /api/household/invites/{invite_id}", CROSS)
def revoke_invite(ctx: ProbeContext) -> Observation:
    """B's invite reads like an id no invite has, and stays pending."""
    world = ctx.world
    corpus = world.corpus
    a, b = corpus.a.household_id, corpus.b.household_id
    with throwaway(world) as scratch, elevated(world, corpus.actor_m):
        cases = {
            name: WriteCase(
                actor=actor,
                own=scratch.one(_invite(a, f"own-{name}")),
                foreign=[(scratch.one(_invite(b, f"b-{name}")), UNKNOWN_ID)],
            )
            for name, actor in working_in_a(corpus).items()
        }

        def act(actor: Actor, invite_id: Any) -> Reply:
            return world.reply(actor, "DELETE", f"/api/household/invites/{invite_id}")

        return probe_write(
            cases,
            act=act,
            state=lambda invite_id: world.owner_rows(
                "SELECT household_id, revoked_at FROM household_invites WHERE id = %(i)s",
                {"i": invite_id},
            ),
            foreign_markers=_markers(world),
        )
