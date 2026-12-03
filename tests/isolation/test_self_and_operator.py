"""The routes no recipe probes: a user's own settings, and the operator's routes.

Neither class holds a household's rows, so neither has a place in the ledger
(``route_classes.py``). What isolation means for them:

- ``OPERATOR``: the instance itself. No household member reaches it as such:
  every actor of the twin corpus (A's owner, B's owner, M) gets a ``403``.
  Today "operator" is ``users.is_admin``, and no household role is read by
  any route: the same bit is what a household's owner needs to rename
  taxonomy, create projects or rewrite currencies. So an owner given what
  their own household needs is the operator too, and sees every household's
  user accounts. ``test_household_admin_bit_is_also_the_operator_bit`` pins
  that until the roles split, and goes red when they do.
- ``SELF`` settings: ``users.preferences``, per user. One user's write
  reaches no other user's row, whatever households they share.

Runs in both passes: neither depends on row-level security.
"""

import json
from collections.abc import Iterator
from typing import Any

import pytest

from tests.isolation.corpus import Actor, TwinCorpus
from tests.isolation.recipes import UNKNOWN_ID, ProbeContext, World, elevated, token

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

#: The username a leaked ``POST /api/admin/users`` would create; cleaned up after.
_PROBE_USERNAME: str = f"probe-operator-{token()}"

#: A currency code no corpus row uses, for a leaked ``POST /api/admin/fx-rates``.
_PROBE_CURRENCY: str = "QQQ"

#: Every ``OPERATOR`` route, with a request that would act if the gate let it.
#: Path ids name nothing, and the LLM surface is unknown, so a leak shows as a
#: ``404`` or a ``2xx`` rather than changing a real row.
OPERATOR_REQUESTS: dict[str, tuple[str, str, dict[str, Any] | None]] = {
    "GET /api/admin/system": ("GET", "/api/admin/system", None),
    "GET /api/admin/architecture": ("GET", "/api/admin/architecture", None),
    "GET /api/admin/coverage": ("GET", "/api/admin/coverage", None),
    "GET /api/admin/users": ("GET", "/api/admin/users", None),
    "POST /api/admin/users": (
        "POST",
        "/api/admin/users",
        {"username": _PROBE_USERNAME, "password": "probe password"},
    ),
    "PATCH /api/admin/users/{user_id}": (
        "PATCH",
        f"/api/admin/users/{UNKNOWN_ID}",
        {"is_active": False},
    ),
    "DELETE /api/admin/users/{user_id}": ("DELETE", f"/api/admin/users/{UNKNOWN_ID}", None),
    "POST /api/admin/fx-rates": (
        "POST",
        "/api/admin/fx-rates",
        {"currency": _PROBE_CURRENCY, "source": "manual", "rate_to_base": "1.0"},
    ),
    "PUT /api/settings/llm-backends/{surface}": (
        "PUT",
        "/api/settings/llm-backends/probe-surface",
        {"backend": "api"},
    ),
    "DELETE /api/settings/llm-backends/{surface}": (
        "DELETE",
        "/api/settings/llm-backends/probe-surface",
        None,
    ),
}


def _actors(corpus: TwinCorpus) -> dict[str, Actor]:
    return {"a": corpus.actor_a, "b": corpus.actor_b, "m": corpus.actor_m}


@pytest.fixture
def world(probe: ProbeContext) -> Iterator[World]:
    """The probe's world; whatever a leaked operator write created is removed after."""
    yield probe.world
    probe.world.owner_execute(
        "DELETE FROM household_memberships WHERE user_id IN "
        "(SELECT id FROM users WHERE username = %(u)s)",
        {"u": _PROBE_USERNAME},
    )
    probe.world.owner_execute("DELETE FROM users WHERE username = %(u)s", {"u": _PROBE_USERNAME})
    probe.world.owner_execute("DELETE FROM fx_rates WHERE currency = %(c)s", {"c": _PROBE_CURRENCY})


def test_every_operator_route_is_listed() -> None:
    from tests.isolation.route_classes import ROUTE_CLASSES, RouteClass

    operator = {key for key, cls in ROUTE_CLASSES.items() if cls is RouteClass.OPERATOR}
    assert operator == set(OPERATOR_REQUESTS)


@pytest.mark.parametrize("route", sorted(OPERATOR_REQUESTS))
def test_operator_route_refuses_household_members(route: str, world: World) -> None:
    """A's owner, B's owner and M, none of them the operator, are each refused."""
    method, path, body = OPERATOR_REQUESTS[route]
    replies = {
        name: world.reply(actor, method, path, json=body)
        for name, actor in _actors(world.corpus).items()
    }
    let_through = {name: (r.status, r.body[:160]) for name, r in replies.items() if r.status != 403}
    assert let_through == {}, f"{route} let a household member through: {let_through}"


def test_operator_refusal_is_the_gate(world: World) -> None:
    """The control: with the admin bit, the same actor is let through."""
    corpus = world.corpus
    with elevated(world, corpus.actor_a):
        reply = world.reply(corpus.actor_a, "GET", "/api/admin/system")
    assert reply.status == 200, reply.body[:200]


def test_household_admin_bit_is_also_the_operator_bit(world: World) -> None:
    """Still leaks: what A's owner needs for A's own taxonomy shows them B's users.

    Today one bit, ``users.is_admin``, opens both the household-admin routes
    (``POST /api/admin/senders`` here) and the operator's user list, which
    holds every household's accounts. ``household_memberships.role`` is read
    by no route. When the operator and household roles split, A's owner gets
    the first without the second, this test goes red, and it is turned round
    to assert the ``403``.
    """
    corpus = world.corpus
    name = f"Probe sender {token()}"
    with elevated(world, corpus.actor_a):
        own = world.reply(corpus.actor_a, "POST", "/api/admin/senders", json={"name": name})
        users = world.reply(corpus.actor_a, "GET", "/api/admin/users")
    world.owner_execute("DELETE FROM senders WHERE name = %(n)s", {"n": name})
    assert own.status == 201, f"the control: A's owner could not create A's sender: {own.body}"
    listed = {row["username"] for row in json.loads(users.body)} if users.status == 200 else set()
    assert corpus.actor_b.username in listed, (
        "no longer leaks: A's admin bit no longer opens the operator's user list "
        f"({users.status} {users.body[:160]}). Turn this test round to assert the 403."
    )


def _preferences(world: World, *actors: Actor) -> dict[str, Any]:
    rows = world.owner_rows(
        "SELECT username, preferences FROM users WHERE id = ANY(%(ids)s)",
        {"ids": [actor.user_id for actor in actors]},
    )
    return {str(username): preferences for username, preferences in rows}


def _jsonb(value: Any) -> str | None:
    """``value`` as a ``jsonb`` parameter, with SQL ``NULL`` for ``None``."""
    return None if value is None else json.dumps(value)


def test_own_settings_reach_no_other_user(world: World) -> None:
    """A writing their own settings changes A's row alone, not B's or M's (who shares A)."""
    corpus = world.corpus
    others = (corpus.actor_b, corpus.actor_m)
    before = _preferences(world, corpus.actor_a, *others)
    text = f"Probe profile {corpus.a.marker} {token()}"
    try:
        reply = world.reply(
            corpus.actor_a, "PUT", "/api/settings/ask-profile", json={"ask_profile": text}
        )
        after = _preferences(world, corpus.actor_a, *others)
        read_by = {
            actor.username: world.reply(actor, "GET", "/api/settings").body for actor in others
        }
    finally:
        world.owner_execute(
            "UPDATE users SET preferences = CAST(%(p)s AS jsonb) WHERE id = %(id)s",
            {"p": _jsonb(before[corpus.actor_a.username]), "id": corpus.actor_a.user_id},
        )
    assert reply.status == 200, reply.body[:200]
    assert (after[corpus.actor_a.username] or {}).get("ask_profile") == text
    changed = [
        actor.username for actor in others if after[actor.username] != before[actor.username]
    ]
    assert changed == [], f"A's settings write changed {changed}"
    shown = [username for username, body in read_by.items() if text in body]
    assert shown == [], f"A's settings are shown to {shown}"
