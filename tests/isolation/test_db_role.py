"""The isolation app connects as the pass's role, and the database has no default household.

A superuser, or a role with ``BYPASSRLS``, sees every row whatever the
policies say, so an isolation suite run as one proves nothing about
row-level security. The ``rls`` pass must run as a role with neither; the
``bypass`` pass deliberately bypasses row-level security, and is never a
superuser either.
"""

import psycopg
import pytest

from library.jobs import procrastinate_conninfo
from tests.isolation.corpus import TwinCorpus
from tests.isolation.passes import IsolationPass
from tests.isolation.recipes import World, as_operator

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


def role_flags(database_url: str) -> tuple[str, bool, bool]:
    """``(role, rolsuper, rolbypassrls)`` of the role ``database_url`` logs in as."""
    with psycopg.connect(procrastinate_conninfo(database_url)) as connection:
        row = connection.execute(
            "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
    assert row is not None
    return str(row[0]), bool(row[1]), bool(row[2])


def test_the_app_connects_as_the_passes_role(
    isolation_world: World, isolation_pass: IsolationPass
) -> None:
    role, superuser, bypassrls = role_flags(isolation_world.app_url)
    assert superuser is False, f"the isolation app connects as {role}, a superuser"
    assert bypassrls is isolation_pass.bypassrls, (
        f"{role} has rolbypassrls={bypassrls} in the {isolation_pass.name} pass"
    )
    assert role == isolation_pass.role
    # What the app's own startup probe read from its engine, as /healthz reports it.
    assert isolation_world.app is not None
    probed = isolation_world.app.state.db_role
    assert (probed.super, probed.bypassrls) == (False, isolation_pass.bypassrls)


def test_the_role_check_sees_the_owner_as_a_superuser(isolation_owner_url: str) -> None:
    """Pin: the check above can fail. The owner is the container's superuser."""
    _, superuser, bypassrls = role_flags(isolation_owner_url)
    assert (superuser, bypassrls) == (True, True)


def test_no_household_column_defaults_to_a_fixed_household(isolation_owner_url: str) -> None:
    """Every default is the transaction's household (migration 0082): a row the
    corpus writes without naming its household is refused, never filed in 1."""
    with psycopg.connect(procrastinate_conninfo(isolation_owner_url)) as connection:
        defaults = connection.execute(
            "SELECT table_name, column_default FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'household_id' "
            "AND column_default IS NOT NULL AND column_default <> 'app_household_id()'"
        ).fetchall()
    assert defaults == []


def test_household_1_is_a_decoy_no_actor_belongs_to(
    isolation_owner_url: str, twin_corpus: TwinCorpus
) -> None:
    with psycopg.connect(procrastinate_conninfo(isolation_owner_url)) as connection:
        members = connection.execute(
            "SELECT household_id, user_id FROM household_memberships ORDER BY 1, 2"
        ).fetchall()
    actors = {twin_corpus.actor_a, twin_corpus.actor_b, twin_corpus.actor_m}
    expected = sorted(
        [
            (twin_corpus.a.household_id, twin_corpus.actor_a.user_id),
            (twin_corpus.a.household_id, twin_corpus.actor_m.user_id),
            (twin_corpus.b.household_id, twin_corpus.actor_b.user_id),
            (twin_corpus.b.household_id, twin_corpus.actor_m.user_id),
        ]
    )
    assert sorted((int(h), int(u)) for h, u in members) == expected
    assert len(actors) == 3
    assert 1 not in {twin_corpus.a.household_id, twin_corpus.b.household_id}


def test_the_api_holds_no_system_role_session(isolation_world: World) -> None:
    """The api never uses ``library_system`` (docs/adr/0002), though this world
    hands it the URL, as a host may: every request runs inside the refusal.

    The operator's cross-household pages are the api's reads that most need
    another household's rows. They answer B's totals to A's owner, made
    operator for the call, through the ``SECURITY DEFINER`` functions of
    migration 0083, with no refusal recorded. In the ``rls`` pass the app
    role sees only the household it works in, so B's totals could come from
    nowhere else.
    """
    from library import db
    from library.app import RefuseSystemRole

    assert isolation_world.app is not None
    assert any(m.cls is RefuseSystemRole for m in isolation_world.app.user_middleware)
    corpus = isolation_world.corpus
    b = corpus.b.household_id
    [(used_bytes, documents)] = isolation_world.owner_rows(
        "SELECT CAST(coalesce(sum(size_bytes), 0) AS bigint), count(*) FROM documents "
        "WHERE household_id = %(b)s",
        {"b": b},
    )
    db.forget_system_role_refusals()
    with as_operator(isolation_world, corpus.actor_a):
        storage = isolation_world.request(corpus.actor_a, "GET", "/api/admin/storage")
        spend = isolation_world.request(corpus.actor_a, "GET", "/api/admin/ai-usage")
    assert db.system_role_refusals() == []
    assert storage.status_code == 200, storage.text[:200]
    entry = next(h for h in storage.json()["households"] if h["household_id"] == b)
    assert (entry["used_bytes"], entry["documents"]) == (used_bytes, documents)
    assert documents > 0
    assert spend.status_code == 200, spend.text[:200]
    assert b in {h["household_id"] for h in spend.json()["households"]}
