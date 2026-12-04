"""The routes no recipe probes: a user's own settings, and the operator's routes.

Neither class holds a household's rows, so neither has a place in the ledger
(``route_classes.py``). What isolation means for them:

- ``OPERATOR``: the instance itself. No household member reaches it as such:
  every actor of the twin corpus (A's owner, B's owner, M) gets a ``403``.
  The operator is ``users.is_admin``; a household's admin routes read the
  caller's membership role instead. So an owner curates their own
  household's taxonomy without being the operator, and the operator is
  nobody's household admin by that flag alone
  (``test_household_admin_role_is_not_the_operator_flag``).
- ``SELF`` settings: ``users.preferences``, per user. One user's write
  reaches no other user's row, whatever households they share.

Runs in both passes: neither depends on row-level security.
"""

import json
from collections.abc import Iterator
from typing import Any

import pytest

from tests.isolation.corpus import Actor, TwinCorpus
from tests.isolation.recipes import UNKNOWN_ID, ProbeContext, World, as_operator, token

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

#: The username a leaked ``POST /api/admin/users`` would create; cleaned up after.
_PROBE_USERNAME: str = f"probe-operator-{token()}"

#: A currency code no corpus row uses, for a leaked ``POST /api/admin/fx-rates``.
_PROBE_CURRENCY: str = "QQQ"

#: Every ``OPERATOR`` route, with a request that would act if the gate let it.
#: Path ids name nothing, and the LLM surface is unknown, so a leak shows as a
#: ``404`` or a ``2xx`` rather than changing a real row.
OPERATOR_REQUESTS: dict[str, tuple[str, str, dict[str, Any] | None]] = {
    # The API docs, outside /api: they check the operator themselves.
    "GET /openapi.json": ("GET", "/openapi.json", None),
    "GET /docs": ("GET", "/docs", None),
    "GET /redoc": ("GET", "/redoc", None),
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
    "GET /api/admin/ai-usage": ("GET", "/api/admin/ai-usage", None),
    "GET /api/admin/llm-backends": ("GET", "/api/admin/llm-backends", None),
    "PATCH /api/admin/households/{household_id}/ai-cap": (
        "PATCH",
        f"/api/admin/households/{UNKNOWN_ID}/ai-cap",
        {"monthly_ai_cap_usd": 1000.0},
    ),
    "GET /api/admin/storage": ("GET", "/api/admin/storage", None),
    "PATCH /api/admin/households/{household_id}/storage-quota": (
        "PATCH",
        f"/api/admin/households/{UNKNOWN_ID}/storage-quota",
        {"storage_quota_bytes": 0, "document_quota": 0},
    ),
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
    """The control: with the operator flag, the same actor is let through."""
    corpus = world.corpus
    with as_operator(world, corpus.actor_a):
        reply = world.reply(corpus.actor_a, "GET", "/api/admin/system")
    assert reply.status == 200, reply.body[:200]


def test_household_admin_role_is_not_the_operator_flag(world: World) -> None:
    """A's owner curates A's taxonomy by their role, and is refused the operator's routes.

    Until the roles split, one flag, ``users.is_admin``, opened both: what
    A's owner needed for A's own senders also listed every household's user
    accounts. Now the household-admin route (deleting a sender) reads A's
    owner's membership role, and the operator's user list needs the operator
    flag, which A's owner does not hold. The other way round, M with the
    operator flag is still only a member of A, and is refused A's
    household-admin route.
    """
    corpus = world.corpus
    name = f"Probe sender {token()}"
    created = world.reply(corpus.actor_a, "POST", "/api/admin/senders", json={"name": name})
    sender_id = json.loads(created.body).get("id") if created.status == 201 else UNKNOWN_ID
    try:
        with as_operator(world, corpus.actor_m):
            by_operator = world.reply(corpus.actor_m, "DELETE", f"/api/admin/senders/{sender_id}")
        by_owner = world.reply(corpus.actor_a, "DELETE", f"/api/admin/senders/{sender_id}")
        users = world.reply(corpus.actor_a, "GET", "/api/admin/users")
    finally:
        world.owner_execute("DELETE FROM senders WHERE name = %(n)s", {"n": name})
    assert created.status == 201, f"A's owner could not create a sender: {created.body}"
    assert by_operator.status == 403, (
        f"the operator flag made M, a member of A, A's admin: {by_operator.status} "
        f"{by_operator.body[:160]}"
    )
    assert by_owner.status == 204, (
        f"A's owner could not delete A's own sender: {by_owner.status} {by_owner.body[:160]}"
    )
    assert users.status == 403, (
        "A's owner, not the operator, reached the operator's user list: "
        f"{users.status} {users.body[:160]}"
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
