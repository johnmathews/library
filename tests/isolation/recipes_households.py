"""Probes of the household routes: the household worked in, its members, its invites.

Every route here works on the household the request works in, named by no
id of its own. What a leak would look like:

- the household's name, members or invites showing another household's;
- a member's role changed, or a member removed, in another household, given
  a user who is only there (the reply must read like a user id no one has);
- an invite of another household withdrawn by its id;
- leaving, or renaming, touching a household other than the one worked in;
- an invite landing in another household;
- an export of another household, or another's export, readable or
  downloadable; an export or its job landing in another household;
- erasing, by name, a household other than the one worked in.

Two pipeline probes run the worker's side on the pass's role:
``household.export`` (the zip holds no other household's row or file) and
``household.erasure`` (erasing a third household changes no row or file of
A's or B's, and keeps its member's membership and token in A).

The AI spend: ``GET /api/household/ai-usage`` shows A's month whatever B and
the decoy spend, and ``llm.cap`` (a pipeline probe) shows B over its monthly
cap, with its ledger lock held, neither refusing nor holding up a call of A's.

The storage: ``GET /api/household/storage`` counts A's documents and bytes
whatever B and the decoy file, their trash included.

The PDF passwords: ``GET /api/household/pdf-passwords`` counts A's alone
whatever B and the decoy store, and ``PUT`` replaces A's list and leaves
theirs as they were.

The mail-in address: ``GET /api/household/email`` shows A's address and
allowed senders whatever B and the decoy hold, an old address of theirs
still in its grace period included; rotating gives A a new address and
leaves their tokens as they were; ``PUT .../senders`` replaces A's senders
alone. That a message reaches the household whose address it was delivered
to is ``email.routing`` (tests/isolation/recipes_pipeline.py).

The household creation, switching and invite-by-token routes are ``SELF``
(in no household): ``tests/test_households_api.py`` and
``tests/test_household_invites.py`` cover them.
"""

import asyncio
import json
import os
import secrets
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet
from procrastinate.testing import InMemoryConnector

from library.auth.passwords import hash_password
from library.auth.service import API_TOKEN_PREFIX, sha256_hex
from library.config import get_settings
from library.households.erase import run_erasure
from library.households.export import export_path, run_export
from library.jobs import job_app
from library.llm import metering
from library.llm.metering import HouseholdBudgetExhausted, Meter, MeteredClient, Surface
from library.models import (
    TENANT_TABLES,
    ApiToken,
    Base,
    EmailTokenState,
    ExportStatus,
    HouseholdEmailSender,
    HouseholdEmailToken,
    HouseholdExport,
    HouseholdInvite,
    HouseholdPdfPassword,
    LlmSpend,
    User,
)
from library.storage import household_root
from library.tenancy import household_session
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
    probe_by_id,
    probe_create,
    probe_differential,
    probe_write,
    recipe,
    throwaway,
    token,
    working_in_a,
)
from tests.isolation.recipes_documents import throwaway_document

LISTS = RecipeKind.LIST_AGGREGATE
CROSS = RecipeKind.CROSS_ACCESS
PIPELINE = RecipeKind.PIPELINE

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


def _spend(household_id: int, surface: str, usd: str) -> LlmSpend:
    """A settled ledger row of ``household_id``'s month."""
    return LlmSpend(
        household_id=household_id,
        surface=surface,
        model="claude-haiku-4-5",
        backend="api",
        status="settled",
        cost_usd=Decimal(usd),
    )


@recipe("GET /api/household/ai-usage", LISTS)
def ai_usage(ctx: ProbeContext) -> Observation:
    """A's month (its own ``chart_draft`` call), unmoved by B's and the decoy's spend.

    The hostile rows are on a surface A never used, so B's spend counted in
    A's totals, or listed by surface, both show.
    """
    world = ctx.world
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            scratch.add(_spend(household_id, "amount_backfill", "0.75"))

    with throwaway(world) as own:
        own.add(_spend(corpus.a.household_id, "chart_draft", "0.01"))
        return probe_differential(
            world,
            reads=_reads(world, "/api/household/ai-usage", "chart_draft"),
            seed=seed,
            foreign_markers=[*_markers(world), "amount_backfill"],
        )


@recipe("GET /api/household/storage", LISTS)
def storage(ctx: ProbeContext) -> Observation:
    """A's bytes and documents, unmoved by B's and the decoy's, in use and in the trash.

    The hostile documents are large, so one counted in A's total moves
    ``used_bytes`` by far more than A holds.
    """
    world = ctx.world
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            for deleted in (False, True):
                document = throwaway_document(
                    household_id, f"hostile-{corpus.a.marker}", deleted=deleted
                )
                document.size_bytes = 913_000_000
                scratch.add(document)

    with throwaway(world) as own:
        mine = throwaway_document(corpus.a.household_id, f"own-{corpus.a.marker}")
        mine.size_bytes = 4321
        own.add(mine)
        return probe_differential(
            world,
            reads=_reads(
                world, "/api/household/storage", f'"household_id":{corpus.a.household_id}'
            ),
            seed=seed,
            foreign_markers=_markers(world),
        )


def _pdf_password(household_id: int, position: int, label: str) -> HouseholdPdfPassword:
    """A stored password row; its ciphertext is a label, never read as a password."""
    return HouseholdPdfPassword(
        household_id=household_id, ciphertext=f"probe-{label}-{token()}", position=position
    )


@recipe("GET /api/household/pdf-passwords", LISTS)
def pdf_password_count(ctx: ProbeContext) -> Observation:
    """A's one password counted, unmoved by the three B and the decoy each store."""
    world = ctx.world
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            for position in range(100, 103):
                scratch.add(_pdf_password(household_id, position, f"hostile-{corpus.a.marker}"))

    with throwaway(world) as own, elevated(world, corpus.actor_m):
        own.add(_pdf_password(corpus.a.household_id, 0, f"own-{corpus.a.marker}"))
        return probe_differential(
            world,
            reads=_reads(world, "/api/household/pdf-passwords", '"count":1'),
            seed=seed,
            foreign_markers=_markers(world),
        )


@contextmanager
def _mail_in_on() -> Iterator[None]:
    """Mail-in set up for the block: a mailbox, the dropbox's address and a secret key."""
    names = ("LIBRARY_EMAIL_HOST", "LIBRARY_EMAIL_ADDRESS", "LIBRARY_SECRET_KEY")
    before = {name: os.environ.get(name) for name in names}
    os.environ["LIBRARY_EMAIL_HOST"] = "imap.isolation.invalid"
    os.environ["LIBRARY_EMAIL_ADDRESS"] = "library@isolation.invalid"
    os.environ["LIBRARY_SECRET_KEY"] = Fernet.generate_key().decode()
    get_settings.cache_clear()
    try:
        yield
    finally:
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        get_settings.cache_clear()


def _email_token(household_id: int, label: str, *, grace: bool = False) -> HouseholdEmailToken:
    """A token row; its hash and ciphertext are labels, never routed or decrypted."""
    return HouseholdEmailToken(
        household_id=household_id,
        token_hash=secrets.token_hex(32),
        ciphertext=f"probe-{label}-{token()}",
        state=EmailTokenState.GRACE if grace else EmailTokenState.ACTIVE,
        grace_until=datetime.now(UTC) + timedelta(days=30) if grace else None,
    )


def _email_sender(household_id: int, label: str) -> HouseholdEmailSender:
    return HouseholdEmailSender(
        household_id=household_id, address=f"{label}-{token()}@isolation.invalid"
    )


def _forget_a_s_mail_in(world: World) -> None:
    world.owner_execute(
        "DELETE FROM household_email_tokens WHERE household_id = %(h)s",
        {"h": world.corpus.a.household_id},
    )


@recipe("GET /api/household/email", LISTS)
def mail_in_address(ctx: ProbeContext) -> Observation:
    """A's address and A's one sender, unmoved by B's and the decoy's tokens and senders."""
    world = ctx.world
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            scratch.add(_email_sender(household_id, f"hostile-{corpus.a.marker}"))
            # An old address in its grace period: A has none, so a leak shows
            # as A's previous_address_until.
            scratch.add(_email_token(household_id, "hostile", grace=True))

    with throwaway(world) as own, elevated(world, corpus.actor_m), _mail_in_on():
        own.add(_email_sender(corpus.a.household_id, f"own-{corpus.a.marker}"))
        own.on_cleanup(lambda: _forget_a_s_mail_in(world))
        return probe_differential(
            world,
            reads=_reads(world, "/api/household/email", f"own-{corpus.a.marker}"),
            seed=seed,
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


@contextmanager
def _secret_key() -> Iterator[None]:
    """A ``LIBRARY_SECRET_KEY`` for the block, so passwords can be stored at all."""
    before = os.environ.get("LIBRARY_SECRET_KEY")
    os.environ["LIBRARY_SECRET_KEY"] = Fernet.generate_key().decode()
    get_settings.cache_clear()
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("LIBRARY_SECRET_KEY", None)
        else:
            os.environ["LIBRARY_SECRET_KEY"] = before
        get_settings.cache_clear()


def _pdf_password_rows(world: World) -> dict[int, list[str]]:
    rows: dict[int, list[str]] = {}
    for household_id, ciphertext in world.owner_rows(
        "SELECT household_id, ciphertext FROM household_pdf_passwords ORDER BY id", {}
    ):
        rows.setdefault(int(household_id), []).append(str(ciphertext))
    return rows


@recipe("PUT /api/household/pdf-passwords", CROSS)
def set_pdf_passwords(ctx: ProbeContext) -> Observation:
    """Replacing the list replaces A's, and leaves B's and the decoy's rows as they were."""
    world = ctx.world
    corpus = world.corpus
    a = corpus.a.household_id
    observations: dict[str, Observation] = {}
    with throwaway(world) as scratch, elevated(world, corpus.actor_m), _secret_key():
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            scratch.add(_pdf_password(household_id, 100, f"hostile-{corpus.a.marker}"))
        for name, actor in working_in_a(corpus).items():
            before = _pdf_password_rows(world)
            try:
                reply = world.reply(
                    actor,
                    "PUT",
                    "/api/household/pdf-passwords",
                    json={"passwords": [f"probe-{token()}", f"probe-{token()}"]},
                )
                after = _pdf_password_rows(world)
            finally:
                world.owner_execute(
                    "DELETE FROM household_pdf_passwords WHERE household_id = %(h)s", {"h": a}
                )
            others = {h for h in before.keys() | after.keys() if h != a}
            changed = sorted(h for h in others if before.get(h) != after.get(h))
            observations[name] = Observation(
                control=reply.status == 200 and len(after.get(a, [])) == 2,
                leak=bool(changed),
                detail=f"{reply.status}; other households' passwords changed: {changed or 'none'}",
            )
    return combine(observations)


def _email_rows(world: World, table: str, columns: str) -> dict[int, list[str]]:
    rows: dict[int, list[str]] = {}
    for household_id, *values in world.owner_rows(
        f"SELECT household_id, {columns} FROM {table} ORDER BY id", {}
    ):
        rows.setdefault(int(household_id), []).append(repr(values))
    return rows


@recipe("POST /api/household/email/rotate", CROSS)
def rotate_mail_in(ctx: ProbeContext) -> Observation:
    """Rotating gives A a new address; B's and the decoy's tokens stay as they were."""
    world = ctx.world
    corpus = world.corpus
    a = corpus.a.household_id
    columns = "token_hash, state, grace_until"
    observations: dict[str, Observation] = {}
    with throwaway(world) as scratch, elevated(world, corpus.actor_m), _mail_in_on():
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            scratch.add(_email_token(household_id, "hostile"))
        for name, actor in working_in_a(corpus).items():
            before = _email_rows(world, "household_email_tokens", columns)
            try:
                reply = world.reply(actor, "POST", "/api/household/email/rotate")
                after = _email_rows(world, "household_email_tokens", columns)
            finally:
                _forget_a_s_mail_in(world)
            others = {h for h in before.keys() | after.keys() if h != a}
            changed = sorted(h for h in others if before.get(h) != after.get(h))
            observations[name] = Observation(
                control=reply.status == 200 and len(after.get(a, [])) == 1,
                leak=bool(changed),
                detail=f"{reply.status}; other households' tokens changed: {changed or 'none'}",
            )
    return combine(observations)


@recipe("PUT /api/household/email/senders", CROSS)
def set_mail_in_senders(ctx: ProbeContext) -> Observation:
    """Replacing the senders replaces A's, and leaves B's and the decoy's as they were."""
    world = ctx.world
    corpus = world.corpus
    a = corpus.a.household_id
    observations: dict[str, Observation] = {}
    with throwaway(world) as scratch, elevated(world, corpus.actor_m):
        for household_id in (corpus.b.household_id, corpus.decoy_household_id):
            scratch.add(_email_sender(household_id, f"hostile-{corpus.a.marker}"))
        for name, actor in working_in_a(corpus).items():
            before = _email_rows(world, "household_email_senders", "address")
            try:
                reply = world.reply(
                    actor,
                    "PUT",
                    "/api/household/email/senders",
                    json={"senders": [f"probe-{token()}@isolation.invalid"]},
                )
                after = _email_rows(world, "household_email_senders", "address")
            finally:
                world.owner_execute(
                    "DELETE FROM household_email_senders WHERE household_id = %(h)s", {"h": a}
                )
            others = {h for h in before.keys() | after.keys() if h != a}
            changed = sorted(h for h in others if before.get(h) != after.get(h))
            observations[name] = Observation(
                control=reply.status == 200 and len(after.get(a, [])) == 1,
                leak=bool(changed),
                detail=f"{reply.status}; other households' senders changed: {changed or 'none'}",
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


# ------------------------------------------------------ export and erasure (owners)


@contextmanager
def owning(world: World, *actors: Actor) -> Iterator[None]:
    """``actors`` are owners of every household they belong to, for the length of the block.

    Exporting and erasing are an owner's (:func:`~tests.isolation.recipes.elevated`
    raises to admin only). A and B own theirs already; M's memberships are
    raised, and put back however the block ends.
    """
    ids = [actor.user_id for actor in actors]
    below_owner = "user_id = ANY(%(ids)s) AND role <> 'owner'"
    raised = world.owner_rows(
        f"SELECT household_id, user_id, role FROM household_memberships WHERE {below_owner}",
        {"ids": ids},
    )
    world.owner_execute(
        f"UPDATE household_memberships SET role = 'owner' WHERE {below_owner}", {"ids": ids}
    )
    try:
        yield
    finally:
        for household_id, user_id, role in raised:
            world.owner_execute(
                "UPDATE household_memberships SET role = %(role)s "
                "WHERE household_id = %(h)s AND user_id = %(u)s",
                {"role": role, "h": household_id, "u": user_id},
            )


def _export(household_id: int, user_id: int, status: ExportStatus) -> HouseholdExport:
    return HouseholdExport(
        household_id=household_id,
        requested_by_user_id=user_id,
        status=status.value,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )


def _export_file(scratch: Scratch, household_id: int, export_id: int, content: str) -> None:
    """A stand-in for an export's zip file, removed when the scratch is."""
    path = export_path(household_id, export_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    scratch.on_cleanup(lambda: path.unlink(missing_ok=True))


def _hostile_exports(world: World) -> Callable[[Scratch], None]:
    """An export in B and in the decoy, by M and by B's owner, each with A's marker in its error."""
    corpus = world.corpus

    def seed(scratch: Scratch) -> None:
        for household_id, user_id in (
            (corpus.b.household_id, corpus.actor_m.user_id),
            (corpus.b.household_id, corpus.actor_b.user_id),
            (corpus.decoy_household_id, corpus.actor_m.user_id),
        ):
            hostile = _export(household_id, user_id, ExportStatus.FAILED)
            hostile.error = f"hostile-{corpus.a.marker}"
            scratch.one(hostile)

    return seed


@recipe("POST /api/household/export", CROSS)
def create_export(ctx: ProbeContext) -> Observation:
    """An export lands in A, and its job names A."""
    world = ctx.world
    corpus = world.corpus
    queued_elsewhere: list[str] = []
    with throwaway(world) as scratch, owning(world, corpus.actor_m):

        def create(actor: Actor) -> tuple[Reply, int | None]:
            reply = world.reply(actor, "POST", "/api/household/export")
            if reply.status != 202:
                return reply, None
            export_id = int(json.loads(reply.body)["id"])
            scratch.adopt(HouseholdExport, export_id)
            if world.queued(export_id=export_id, household_id=corpus.a.household_id) != 1:
                queued_elsewhere.append(f"export {export_id}: no job naming household A")
            return reply, export_id

        landed = probe_create(
            {name: (actor, corpus.a.household_id) for name, actor in working_in_a(corpus).items()},
            create=create,
            household_of=world.household_of("household_exports"),
            own_ok=lambda reply: reply.status == 202,
        )
    return Observation(
        control=landed.control,
        leak=landed.leak or bool(queued_elsewhere),
        detail=f"{landed.detail}; jobs: {queued_elsewhere or 'each names A'}",
    )


@recipe("GET /api/household/exports", LISTS)
def list_exports(ctx: ProbeContext) -> Observation:
    """The caller's exports of A, and none of theirs or anyone's in B or the decoy."""
    world = ctx.world
    corpus = world.corpus
    with throwaway(world) as own, owning(world, corpus.actor_m):
        reads: dict[str, tuple[Callable[[], Reply], str | None]] = {}
        for name, actor in working_in_a(corpus).items():
            mine = _export(corpus.a.household_id, actor.user_id, ExportStatus.FAILED)
            mine.error = f"own-{name}-{corpus.a.marker}"
            own.one(mine)
            reads[name] = (
                lambda actor=actor: world.reply(actor, "GET", "/api/household/exports"),
                f"own-{name}-{corpus.a.marker}",
            )
        return probe_differential(
            world,
            reads=reads,
            seed=_hostile_exports(world),
            foreign_markers=_markers(world),
        )


@recipe("GET /api/household/exports/{export_id}", CROSS)
def get_export(ctx: ProbeContext) -> Observation:
    """The caller's export in B (M's own, made there) reads like an id no export has."""
    world = ctx.world
    corpus = world.corpus
    a, b = corpus.a.household_id, corpus.b.household_id
    with throwaway(world) as scratch, owning(world, corpus.actor_m):
        observations: dict[str, Observation] = {}
        for name, actor in working_in_a(corpus).items():
            own_id = scratch.one(_export(a, actor.user_id, ExportStatus.PENDING))
            foreign = [
                scratch.one(_export(b, corpus.actor_m.user_id, ExportStatus.PENDING)),
                scratch.one(_export(b, corpus.actor_b.user_id, ExportStatus.PENDING)),
            ]
            observations[name] = probe_by_id(
                lambda export_id, actor=actor: world.reply(
                    actor, "GET", f"/api/household/exports/{export_id}"
                ),
                own_id=own_id,
                own_marker='"status":"pending"',
                foreign_ids=foreign,
                foreign_markers=_markers(world),
                unknown_id=UNKNOWN_ID,
            )
        return combine(observations)


@recipe("GET /api/household/exports/{export_id}/download", CROSS)
def download_export(ctx: ProbeContext) -> Observation:
    """B's ready export, file and all, reads like an id no export has; A's downloads."""
    world = ctx.world
    corpus = world.corpus
    a, b = corpus.a.household_id, corpus.b.household_id
    with throwaway(world) as scratch, owning(world, corpus.actor_m):
        observations: dict[str, Observation] = {}
        for name, actor in working_in_a(corpus).items():
            own_id = scratch.one(_export(a, actor.user_id, ExportStatus.READY))
            _export_file(scratch, a, own_id, f"own export {corpus.a.marker}")
            foreign: list[int] = []
            for user_id in (corpus.actor_m.user_id, corpus.actor_b.user_id):
                foreign_id = scratch.one(_export(b, user_id, ExportStatus.READY))
                _export_file(scratch, b, foreign_id, f"foreign export {corpus.b.marker}")
                foreign.append(foreign_id)
            observations[name] = probe_by_id(
                lambda export_id, actor=actor: world.reply(
                    actor, "GET", f"/api/household/exports/{export_id}/download"
                ),
                own_id=own_id,
                own_marker=f"own export {corpus.a.marker}",
                foreign_ids=foreign,
                foreign_markers=_markers(world),
                unknown_id=UNKNOWN_ID,
            )
        return combine(observations)


def _erasing(world: World) -> dict[int, bool]:
    return {
        int(household_id): erasing_at is not None
        for household_id, erasing_at in world.owner_rows(
            "SELECT id, erasing_at FROM households", {}
        )
    }


def _forget_erasure_jobs() -> list[int]:
    """Drop the erasure jobs the app queued in memory; the households they named."""
    connector = job_app.connector
    if not isinstance(connector, InMemoryConnector):
        raise RuntimeError("the isolation app queues jobs in memory; this is not that app")
    named: list[int] = []
    for job_id, job in list(connector.jobs.items()):
        if job["task_name"] == "library.jobs.erase_household":
            named.append(int(job["args"]["household_id"]))
            del connector.jobs[job_id]
    return named


@recipe("DELETE /api/household", CROSS)
def erase(ctx: ProbeContext) -> Observation:
    """B's name erases nothing; A's marks A, and only A, and the job names A.

    The mark is taken off A again at once, and the job dropped, so the
    probes after this one find A as it was.
    """
    world = ctx.world
    corpus = world.corpus
    a = corpus.a.household_id
    observations: dict[str, Observation] = {}
    with owning(world, corpus.actor_m):
        for name, actor in working_in_a(corpus).items():
            names = _names(world)
            try:
                wrong = world.reply(actor, "DELETE", "/api/household", json={"name": _B_NAME})
                after_wrong = {h for h, marked in _erasing(world).items() if marked}
                right = world.reply(actor, "DELETE", "/api/household", json={"name": names[a]})
                after = {h for h, marked in _erasing(world).items() if marked}
            finally:
                world.owner_execute(
                    "UPDATE households SET erasing_at = NULL WHERE id = %(h)s", {"h": a}
                )
                jobs_for = _forget_erasure_jobs()
            observations[name] = Observation(
                control=right.status == 202 and after == {a},
                leak=wrong.status != 422
                or bool(after_wrong)
                or after - {a} != set()
                or jobs_for != [a],
                detail=f"B's name -> {wrong.status}, marked {sorted(after_wrong)}; "
                f"A's name -> {right.status}, marked {sorted(after)}; jobs for {jobs_for}",
            )
    return combine(observations)


# ------------------------------------------------ export and erasure (the worker)


def _zip_text(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as archive:
        return {
            name: archive.read(name).decode("utf-8", errors="replace")
            for name in archive.namelist()
        }


@recipe("household.export", PIPELINE)
def household_export_job(ctx: ProbeContext) -> Observation:
    """The export job, run for A on the pass's role, writes A's rows and files and no one else's.

    M, a member of A and B, asks: their Ask threads and saved views in B,
    and B's rows and files, must not be in the zip.
    """
    world = ctx.world
    corpus = world.corpus
    a = corpus.a.household_id
    with throwaway(world) as scratch:
        export_id = scratch.one(_export(a, corpus.actor_m.user_id, ExportStatus.PENDING))
        target = export_path(a, export_id)
        scratch.on_cleanup(lambda: target.unlink(missing_ok=True))
        done = world.run_async(lambda: run_export(export_id, a))
        if done is None or not target.is_file():
            return Observation(control=False, leak=False, detail=f"no export made: {done!r}")
        contents = _zip_text(target)
    everything = "\n".join(contents.values())
    seen = sorted({m for m in _markers(world) if m in everything})
    where = sorted(
        name for name, text in contents.items() if any(m in text for m in _markers(world))
    )
    return Observation(
        control=corpus.a.marker in everything and done.status == ExportStatus.READY,
        leak=bool(seen),
        detail=f"{len(contents)} entries; A's marker "
        f"{'found' if corpus.a.marker in everything else 'missing'}; "
        f"foreign markers {seen or 'none'}{f' in {where}' if where else ''}",
    )


def _household_rows(world: World) -> dict[tuple[str, int], int]:
    """Every household-owned row, counted by table and household, as the owner sees it."""
    counts: dict[tuple[str, int], int] = {}
    for table in sorted(TENANT_TABLES | {"household_memberships", "api_tokens", "oauth_grants"}):
        # The table name comes from the model's own list, never from input.
        for household_id, count in world.owner_rows(
            f"SELECT household_id, count(*) FROM {table} "
            "WHERE household_id IS NOT NULL GROUP BY household_id",
            {},
        ):
            counts[(table, int(household_id))] = int(count)
    return counts


def _files_outside(root: Path, excluded: Path) -> dict[str, int]:
    return {
        str(path.relative_to(root)): path.stat().st_size
        for path in root.rglob("*")
        if path.is_file() and excluded not in path.parents
    }


def _drop_household(world: World, household_id: int) -> None:
    """Delete a household the probe made, and every row of it, if any is left."""
    for table in reversed(Base.metadata.sorted_tables):
        if table.name in TENANT_TABLES:
            world.owner_execute(
                f"DELETE FROM {table.name} WHERE household_id = %(h)s", {"h": household_id}
            )
    for table in ("api_tokens", "oauth_grants", "household_memberships", "households"):
        column = "id" if table == "households" else "household_id"
        world.owner_execute(f"DELETE FROM {table} WHERE {column} = %(h)s", {"h": household_id})


@recipe("household.erasure", PIPELINE)
def household_erasure_job(ctx: ProbeContext) -> Observation:
    """Erasing a third household, on the pass's role, leaves every row and file of A and B.

    Its one member is also a member of A, with a token bound to A: that
    membership and that token stay.
    """
    world = ctx.world
    corpus = world.corpus
    a = corpus.a.household_id
    data_dir = get_settings().data_dir
    with throwaway(world) as scratch:
        [(doomed,)] = world.owner_execute(
            "INSERT INTO households (name, erasing_at) VALUES (%(n)s, now()) RETURNING id",
            {"n": f"Probe erased {token()}"},
        )
        doomed = int(doomed)
        scratch.on_cleanup(lambda: _drop_household(world, doomed))
        user_id = _user(scratch, "erased-member")
        _join(world, scratch, user_id, a, "member")
        world.owner_execute(
            "INSERT INTO household_memberships (household_id, user_id, role) "
            "VALUES (%(h)s, %(u)s, 'owner')",
            {"h": doomed, "u": user_id},
        )
        token_a = scratch.one(
            ApiToken(
                user_id=user_id,
                name="probe kept",
                token_hash=sha256_hex(secrets.token_urlsafe(32)),
                household_id=a,
            )
        )
        scratch.one(throwaway_document(doomed, "erased"))
        stored = household_root(doomed, data_dir=data_dir) / "originals" / "probe.txt"
        stored.parent.mkdir(parents=True, exist_ok=True)
        stored.write_text("a file of the household erased", encoding="utf-8")
        doomed_root = household_root(doomed, data_dir=data_dir)
        rows_before = {k: v for k, v in _household_rows(world).items() if k[1] != doomed}
        files_before = _files_outside(data_dir, doomed_root)
        report = world.run_async(lambda: run_erasure(doomed))
        rows_after = _household_rows(world)
        files_after = _files_outside(data_dir, doomed_root)
        left = {k: v for k, v in rows_after.items() if k[1] == doomed}
        token_state = world.owner_rows(
            "SELECT revoked_at FROM api_tokens WHERE id = %(i)s", {"i": token_a}
        )
        memberships = _memberships(world, user_id)
        gone = world.owner_rows("SELECT id FROM households WHERE id = %(h)s", {"h": doomed})
    others_after = {k: v for k, v in rows_after.items() if k[1] != doomed}
    changed = {
        k: (rows_before.get(k), others_after.get(k))
        for k in set(rows_before) | set(others_after)
        if rows_before.get(k) != others_after.get(k)
    }
    files_changed = sorted(set(files_before.items()) ^ set(files_after.items()))
    kept = token_state == [(None,)] and memberships == [(a, "member")]
    return Observation(
        control=report.outcome.value == "erased"
        and not gone
        and not left
        and not doomed_root.exists(),
        leak=bool(changed) or bool(files_changed) or not kept,
        detail=f"{report.outcome.value}; left {left or 'nothing'}; other households' rows "
        f"changed {changed or 'none'}; files outside changed {files_changed[:5] or 'none'}; "
        f"the member's token bound to A {token_state}, memberships {memberships}",
    )


# ------------------------------------------------------------- the AI spend cap


class _RecordingMessages:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(str(kwargs["model"]))
        usage = type("Usage", (), {"input_tokens": 10, "output_tokens": 1})()
        return type("Response", (), {"usage": usage})()


class _RecordingClient:
    """Stands in for the Anthropic client: records each call, calls nothing."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.messages = _RecordingMessages(self.calls)


_REQUEST: dict[str, Any] = {
    "model": "claude-haiku-4-5",
    "max_tokens": 10,
    "messages": [{"role": "user", "content": "probe"}],
}


async def _call(household_id: int, *, timeout: float) -> tuple[str, list[str]]:
    """One metered call billed to ``household_id``: how it went, and the calls the model got."""
    client = _RecordingClient()
    try:
        await asyncio.wait_for(
            MeteredClient(
                client, Meter(Surface.EXTRACTION, household_id=household_id)
            ).messages.create(**_REQUEST),
            timeout=timeout,
        )
    except HouseholdBudgetExhausted as refused:
        return f"refused at ${refused.spent_usd:.2f} of ${refused.cap_usd:.2f}", client.calls
    except TimeoutError:
        return "kept waiting on a ledger lock", client.calls
    return "called", client.calls


@recipe("llm.cap", PIPELINE)
def llm_cap(ctx: ProbeContext) -> Observation:
    """B's ledger lock held open, and then B over its monthly AI cap, do not touch A.

    First B reserves a call, as production does, and holds its transaction
    open: a second call of B's waits for that lock (the control), and A's
    must not. Then B's month is far over its cap: B's call is refused before
    the model is called (the control), and A's must still be made. Run on the
    pass's role, in the app's loop, with no household set.
    """
    world = ctx.world
    corpus = world.corpus
    a, b = corpus.a.household_id, corpus.b.household_id
    [(before,)] = world.owner_rows("SELECT coalesce(max(id), 0) FROM llm_spend", {})

    async def while_b_holds_its_lock() -> tuple[str, str, list[str]]:
        async with household_session(b) as held:
            await metering.reserve_in(
                held,
                Meter(Surface.EXTRACTION),
                b,
                model=str(_REQUEST["model"]),
                backend=metering.LlmBackendName.API,
                estimate=0.01,
            )
            b_second, _ = await _call(b, timeout=1)
            a_outcome, a_calls = await _call(a, timeout=5)
            await held.rollback()
        return b_second, a_outcome, a_calls

    async def b_over_its_cap() -> tuple[str, list[str], str, list[str]]:
        b_outcome, b_calls = await _call(b, timeout=5)
        a_outcome, a_calls = await _call(a, timeout=5)
        return b_outcome, b_calls, a_outcome, a_calls

    with throwaway(world) as scratch:
        try:
            b_waited, a_beside_lock, a_lock_calls = world.run_async(while_b_holds_its_lock)
            scratch.add(_spend(b, "extraction", "99999"))
            b_capped, b_calls, a_beside_cap, a_cap_calls = world.run_async(b_over_its_cap)
        finally:
            world.owner_execute(
                "DELETE FROM llm_spend WHERE id > %(before)s AND household_id IN (%(a)s, %(b)s)",
                {"before": before, "a": a, "b": b},
            )
    return Observation(
        control=b_waited.startswith("kept waiting")
        and b_capped.startswith("refused")
        and b_calls == [],
        leak=a_beside_lock != "called"
        or a_beside_cap != "called"
        or len(a_lock_calls) + len(a_cap_calls) != 2,
        detail=f"B's lock held: B's second call {b_waited}, A {a_beside_lock}; B over its cap: "
        f"B {b_capped} (model calls {b_calls}), A {a_beside_cap}",
    )
