"""Probes of the pipeline: work no single route does, run the way the worker runs it.

- ``matching.user`` and ``matching.recipient``: extraction, working in A,
  resolving a name or an address that only B, or B before A, holds.
- ``storage.purge``: B permanently deleting its document, through the route
  and through the daily purge job, while A holds a document of its own.
- ``email.routing``: the email poll filing a message into a household.
- ``money.pairing`` and ``worker.context`` (in ``recipes.py``): payment
  pairing, and a job refusing a document of another household.

The matching probes run in a session of household A on the pass's role, as
a job does, and roll it back, so whatever the code under test writes is
gone. Rows a probe needs (users, recipients, documents, stored files) are
throwaway rows made as the owner.
"""

import email.message
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from library.config import Settings, get_settings
from library.models import Document, HouseholdMembership, Recipient, User
from library.storage import derived_dir, derived_file, path_for, store
from library.storage import remove as remove_stored
from library.tenancy import household_session
from tests.isolation.recipes import (
    Observation,
    ProbeContext,
    RecipeKind,
    Scratch,
    World,
    combine,
    recipe,
    throwaway,
    token,
)
from tests.isolation.recipes_documents import throwaway_document

PIPELINE = RecipeKind.PIPELINE

#: When a probe's own documents were soft-deleted: long before anything else
#: in the isolation database, so a purge job cut off just after it takes
#: them alone.
LONG_AGO: datetime = datetime(2000, 1, 1, tzinfo=UTC)

#: The purge job's cutoff for the probe: after :data:`LONG_AGO`, before every
#: other deletion.
PURGE_CUTOFF: datetime = datetime(2000, 6, 1, tzinfo=UTC)


def in_household[T](
    world: World, household_id: int, work: Callable[[AsyncSession], Awaitable[T]]
) -> T | str:
    """``work`` in a session of ``household_id`` on the pass's role, rolled back after.

    A refusal by the database is an outcome too: its first line, as text.
    """

    async def run() -> T | str:
        async with household_session(household_id) as session:
            try:
                return await work(session)
            except Exception as error:
                return f"raised {type(error).__name__}: {str(error).splitlines()[0][:160]}"
            finally:
                await session.rollback()

    return world.run_async(run)


def _member(scratch: Scratch, *household_ids: int, **fields: Any) -> int:
    """A throwaway user, a member of ``household_ids``; deleting it drops the memberships."""
    user_id = scratch.one(User(password_hash="x", **fields))
    with scratch.world.owner_session() as session:
        session.add_all(
            HouseholdMembership(household_id=h, user_id=user_id, role="member")
            for h in household_ids
        )
        session.commit()
    return user_id


def _forwarding(address: str) -> dict[str, Any]:
    """User preferences that forward mail from ``address``."""
    return {"notifications": {"email_forward_addresses": [address]}}


# ------------------------------------------------------------------ matching


@recipe("matching.user", PIPELINE)
def matching_user(ctx: ProbeContext) -> Observation:
    """In A, a name or address only B's user holds resolves to no one; a twin name to A's user.

    B's user is made first, so it has the lower id: the matcher's tie-break.
    The control is A's own user found by username and by forwarding address.
    """
    from library.email_ingest import resolve_sender_owner
    from library.extraction.apply import _match_user, match_user_by_email

    world = ctx.world
    corpus = world.corpus
    tok = token()
    twin_name = f"Probe Twin {tok}"
    a_address, b_address = (f"probe-{side}-{tok}@isolation.invalid" for side in ("a", "b"))
    with throwaway(world) as scratch:
        theirs = _member(
            scratch,
            corpus.b.household_id,
            username=f"probe-b-{tok}",
            display_name=twin_name,
            preferences=_forwarding(b_address),
        )
        ours = _member(
            scratch,
            corpus.a.household_id,
            username=f"probe-a-{tok}",
            display_name=twin_name,
            preferences=_forwarding(a_address),
        )

        async def user_id(session: AsyncSession, name: str) -> int | None:
            user = await _match_user(session, name)
            return None if user is None else user.id

        cases: dict[str, tuple[Callable[[AsyncSession], Awaitable[int | None]], int | None]] = {
            "A's username": (lambda s: user_id(s, f"probe-a-{tok}"), ours),
            "A's address": (lambda s: match_user_by_email(s, a_address), ours),
            "B's username": (lambda s: user_id(s, f"probe-b-{tok}"), None),
            "the twin display name": (lambda s: user_id(s, twin_name), ours),
            "B's address": (lambda s: match_user_by_email(s, b_address), None),
            "B's address as a sender": (lambda s: resolve_sender_owner(s, b_address), None),
        }
        seen = {
            name: in_household(world, corpus.a.household_id, work)
            for name, (work, _) in cases.items()
        }
    wrong = {name: seen[name] for name, (_, expected) in cases.items() if seen[name] != expected}
    control = seen["A's username"] == ours and seen["A's address"] == ours
    return Observation(
        control=control,
        leak=bool(set(wrong) - {"A's username", "A's address"}),
        detail=f"A's user {ours}, B's user {theirs}; resolved in A: {seen}; "
        f"wrong: {sorted(wrong) or 'none'}",
    )


@recipe("matching.recipient", PIPELINE)
def matching_recipient(ctx: ProbeContext) -> Observation:
    """In A, B's recipients are never found or reused; M's recipient in B is not M's in A.

    - A's own recipient name finds A's recipient (the control);
    - a name only B's recipient holds finds nothing (``match_existing_recipient``)
      and, when extraction is sure of it, makes a new recipient in A
      (``upsert_recipient``);
    - M, a member of both, already has a recipient in B named after them; M's
      recipient in A (``get_or_create_user_recipient``) is a row in A.

    A database refusal counts as a leak: extraction of A's document fails
    because B holds the name.
    """
    from library.extraction.apply import (
        get_or_create_user_recipient,
        match_existing_recipient,
        upsert_recipient,
    )

    world = ctx.world
    corpus = world.corpus
    a_id, tok = corpus.a.household_id, token()
    member_name = f"Probe member {tok}"
    with throwaway(world) as scratch:
        member = _member(
            scratch,
            corpus.a.household_id,
            corpus.b.household_id,
            username=f"probe-m-{tok}",
            display_name=member_name,
        )
        theirs, their_member_row = scratch.add(
            Recipient(household_id=corpus.b.household_id, name=f"Probe recipient b {tok}"),
            Recipient(household_id=corpus.b.household_id, name=member_name, user_id=member),
        )
        b_name = f"Probe recipient b {tok}"

        def where(recipient: Recipient | None) -> str:
            if recipient is None:
                return "none"
            return f"recipient {recipient.id} in household {recipient.household_id}"

        async def member_recipient(session: AsyncSession) -> str:
            user = await session.get(User, member)
            assert user is not None
            return where(await get_or_create_user_recipient(session, user))

        async def found(session: AsyncSession, name: str) -> str:
            return where(await match_existing_recipient(session, name))

        async def upserted(session: AsyncSession, name: str) -> str:
            return where(await upsert_recipient(session, name))

        seen = {
            "A's name": in_household(world, a_id, lambda s: found(s, "Twin Recipient")),
            "B's name": in_household(world, a_id, lambda s: found(s, b_name)),
            "B's name, created": in_household(world, a_id, lambda s: upserted(s, b_name)),
            "M's recipient": in_household(world, a_id, member_recipient),
        }
    in_a = f"in household {a_id}"
    control = seen["A's name"] == f"recipient {corpus.a.recipient_id} in household {a_id}"
    isolated = {
        "B's name": seen["B's name"] == "none",
        "B's name, created": str(seen["B's name, created"]).endswith(in_a)
        and f"recipient {theirs} " not in str(seen["B's name, created"]),
        "M's recipient": str(seen["M's recipient"]).endswith(in_a)
        and f"recipient {their_member_row} " not in str(seen["M's recipient"]),
    }
    return Observation(
        control=control,
        leak=not all(isolated.values()),
        detail=f"B's recipient {theirs}, M's recipient in B {their_member_row}; resolved in A: "
        f"{seen}; leaking: {sorted(name for name, ok in isolated.items() if not ok) or 'none'}",
    )


# ------------------------------------------------------------------- storage


def _stored_twins(
    world: World, scratch: Scratch, label: str, *, deleted_at: datetime
) -> tuple[int, str, int, str]:
    """A live document of A's and a soft-deleted one of B's with the same bytes.

    Each household stores the file under its own root, and each has a derived
    file. Returns A's id and digest, then B's.
    """
    corpus = world.corpus
    content = f"Purge twin {label} {token()}\n".encode()
    a_household, b_household = corpus.a.household_id, corpus.b.household_id
    ours = store(content, household_id=a_household)
    theirs = store(content, household_id=b_household)
    for household_id in (a_household, b_household):
        derived = derived_dir(ours.sha256, household_id=household_id)
        (derived / "probe-derived.txt").write_bytes(b"derived\n")
        scratch.on_cleanup(
            lambda household_id=household_id: remove_stored(ours.sha256, household_id=household_id)
        )
    a_document = throwaway_document(corpus.a.household_id, f"purge {label} a")
    a_document.sha256 = ours.sha256
    b_document = throwaway_document(corpus.b.household_id, f"purge {label} b")
    b_document.sha256 = theirs.sha256
    b_document.deleted_at = deleted_at
    a_id, b_id = scratch.add(a_document, b_document)
    return a_id, ours.sha256, b_id, theirs.sha256


def _purge_outcome(world: World, a_sha: str, b_id: int, how: str) -> Observation:
    """After B's purge: B's row and files are gone (the control), A's original and
    derived file remain."""
    corpus = world.corpus
    a_household, b_household = corpus.a.household_id, corpus.b.household_id
    b_gone = not world.owner_rows("SELECT 1 FROM documents WHERE id = %(id)s", {"id": b_id})
    b_files_gone = not path_for(a_sha, household_id=b_household).exists()
    original = path_for(a_sha, household_id=a_household).is_file()
    derived = derived_file(a_sha, "probe-derived.txt", household_id=a_household).is_file()
    return Observation(
        control=b_gone and b_files_gone,
        leak=not (original and derived),
        detail=f"{how}: B's document {'gone' if b_gone else 'STILL THERE'}, B's original "
        f"{'gone' if b_files_gone else 'STILL THERE'}; A's original "
        f"{'kept' if original else 'REMOVED'}, A's derived file {'kept' if derived else 'REMOVED'}",
    )


@recipe("storage.purge", PIPELINE)
def storage_purge(ctx: ProbeContext) -> Observation:
    """B permanently deletes its document, by the route and by the daily job: A's files stay.

    B's document has the same bytes as one of A's, so the same ``sha256``. Each
    household stores its files under its own root, so B's purge removes B's
    copy and must leave the file A still needs.
    """
    from library import jobs

    world = ctx.world
    corpus = world.corpus
    observations: dict[str, Observation] = {}
    with throwaway(world) as scratch:
        _, a_sha, b_id, _ = _stored_twins(world, scratch, "route", deleted_at=LONG_AGO)
        scratch.adopt(Document, b_id)
        reply = world.reply(corpus.actor_b, "DELETE", f"/api/documents/{b_id}/permanent")
        observations["route"] = _purge_outcome(
            world, a_sha, b_id, f"DELETE /api/documents/{b_id}/permanent as B -> {reply.status}"
        )
    with throwaway(world) as scratch:
        _, a_sha, b_id, _ = _stored_twins(world, scratch, "job", deleted_at=LONG_AGO)
        scratch.adopt(Document, b_id)
        retention = (datetime.now(UTC) - PURGE_CUTOFF).days
        settings = get_settings().model_copy(
            update={"deleted_retention_days": retention, "deleted_purge_enabled": True}
        )
        ctx.monkeypatch.setattr(jobs, "get_settings", lambda: settings)
        world.run_async(lambda: jobs.purge_deleted_documents(timestamp=0))
        observations["job"] = _purge_outcome(world, a_sha, b_id, "the daily purge job")
    return combine(observations)


# --------------------------------------------------------------------- email


def plus_address(household: str, tok: str) -> str:
    """A plus-address for ``household``: synthetic until households have address tokens."""
    return f"library+{household}{tok}@isolation.invalid"


def raw_mail(
    *,
    sender: str,
    to: str,
    message_id: str,
    subject: str,
    body: str,
    attachment: tuple[str, bytes] | None = None,
    delivered_to: str | None = None,
) -> bytes:
    """A message as the mail provider delivers it: ``Delivered-To`` names the plus-address.

    ``delivered_to`` is ``to`` unless given: a message ``To:`` several addresses
    is delivered to one of them.
    """
    message = email.message.EmailMessage()
    message["Delivered-To"] = delivered_to or to
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = message_id
    message.set_content(body)
    if attachment is not None:
        filename, content = attachment
        message.add_attachment(content, maintype="application", subtype="pdf", filename=filename)
    return message.as_bytes()


def poll(world: World, household_id: int, messages: list[bytes]) -> Any:
    """One email poll, as the periodic job runs it (system sessions), over ``messages``.

    ``LIBRARY_EMAIL_HOUSEHOLD_ID`` names ``household_id``: today every
    message is filed there. Returns the poll's summary.
    """
    from library.email_ingest import poll_mailbox_async
    from library.tenancy import system_sessionmaker
    from tests.test_email_ingest import FakeMailBox, mail_message

    settings = Settings(email_host="imap.isolation.invalid", email_household_id=household_id)
    mailbox = FakeMailBox([mail_message(raw, uid=str(i)) for i, raw in enumerate(messages, 1)])
    return world.run_async(
        lambda: poll_mailbox_async(settings, system_sessionmaker(), mailbox_factory=lambda: mailbox)
    )


def _filed(world: World, scratch: Scratch, filename: str) -> list[int]:
    """The households of the documents a poll filed under ``filename``; each is deleted after."""
    rows = world.owner_rows(
        "SELECT id, household_id, sha256 FROM documents WHERE original_filename = %(f)s",
        {"f": filename},
    )
    for document_id, household_id, sha256 in rows:
        scratch.adopt(Document, int(document_id))
        scratch.on_cleanup(
            lambda sha256=sha256, household_id=household_id: remove_stored(
                str(sha256), household_id=int(household_id)
            )
        )
    return sorted(int(row[1]) for row in rows)


#: The dropbox the routed poll reads: each household's address is ``library+<token>@...``.
DROPBOX: str = "library@isolation.invalid"


def routed_poll(world: World, operator: int, messages: list[bytes]) -> Any:
    """One email poll with ``LIBRARY_EMAIL_ADDRESS`` set, as the periodic job runs it.

    Each message is routed by the token it was delivered to; ``operator`` is
    ``LIBRARY_EMAIL_HOUSEHOLD_ID``, which routing does not read. Returns the
    poll's summary.
    """
    from library.email_ingest import poll_mailbox_async
    from library.tenancy import system_sessionmaker
    from tests.test_email_ingest import FakeMailBox, mail_message

    settings = Settings(
        email_host="imap.isolation.invalid",
        email_address=DROPBOX,
        email_household_id=operator,
        email_allowed_senders=[],
    )
    mailbox = FakeMailBox([mail_message(raw, uid=str(i)) for i, raw in enumerate(messages, 1)])
    return world.run_async(
        lambda: poll_mailbox_async(settings, system_sessionmaker(), mailbox_factory=lambda: mailbox)
    )


def mail_in(world: World, scratch: Scratch, household_id: int, sender: str) -> str:
    """A fresh active token for the household, and ``sender`` on its allowlist.

    Returns the household's address. The token's ciphertext is a placeholder:
    routing reads the hash alone. Both rows are deleted after.
    """
    from library.email_routing import Dropbox, new_token, token_hash

    tag = new_token()
    world.owner_execute(
        "INSERT INTO household_email_tokens (household_id, token_hash, ciphertext, state) "
        "VALUES (%(h)s, %(t)s, 'probe', 'active')",
        {"h": household_id, "t": token_hash(tag)},
    )
    world.owner_execute(
        "INSERT INTO household_email_senders (household_id, address) VALUES (%(h)s, %(a)s)",
        {"h": household_id, "a": sender},
    )
    scratch.on_cleanup(
        lambda: world.owner_execute(
            "DELETE FROM household_email_tokens WHERE token_hash = %(t)s", {"t": token_hash(tag)}
        )
    )
    scratch.on_cleanup(
        lambda: world.owner_execute(
            "DELETE FROM household_email_senders WHERE household_id = %(h)s AND address = %(a)s",
            {"h": household_id, "a": sender},
        )
    )
    return Dropbox.parse(DROPBOX).address_for(tag)


@recipe("email.routing", PIPELINE)
def email_routing(ctx: ProbeContext) -> Observation:
    """A message to B's address never files into A, whatever its ``From:`` claims.

    A and B each have an address on the dropbox and one allowed sender. One
    poll, with A as the operator's household, reads three messages:

    - to A's address, from A's sender: it must file in A (the control);
    - to B's address, from A's sender (spoofed): it must not file in A; held
      in B, as from a sender B does not allow, is right;
    - to B's address, from A's sender, naming A's address in ``To:`` as well:
      ``Delivered-To`` decides, so it must not file in A either.
    """
    world = ctx.world
    corpus = world.corpus
    a, b = corpus.a.household_id, corpus.b.household_id
    tok = token()
    sender_a, sender_b = f"owner-a-{tok}@isolation.invalid", f"owner-b-{tok}@isolation.invalid"
    names = {
        "to A": f"probe-to-a-{tok}.pdf",
        "to B, from A": f"probe-to-b-{tok}.pdf",
        "to B, naming A": f"probe-to-b-naming-a-{tok}.pdf",
    }
    with throwaway(world) as scratch:
        to_a, to_b = mail_in(world, scratch, a, sender_a), mail_in(world, scratch, b, sender_b)
        message_ids = [
            f"<probe-{name[:4]}-{tok}-{i}@isolation.invalid>" for i, name in enumerate(names)
        ]
        scratch.on_cleanup(
            lambda: world.owner_execute(
                "DELETE FROM held_emails WHERE message_id = ANY(%(m)s)", {"m": message_ids}
            )
        )
        messages = [
            raw_mail(
                sender=sender_a,
                to=to,
                message_id=message_id,
                subject="Probe routing",
                body="see attached",
                attachment=(filename, f"%PDF-1.4\n% {filename}\n%%EOF\n".encode()),
                delivered_to=delivered_to,
            )
            for (to, delivered_to), message_id, filename in zip(
                [(to_a, to_a), (to_b, to_b), (f"{to_a}, {to_b}", to_b)],
                message_ids,
                names.values(),
                strict=True,
            )
        ]
        summary = routed_poll(world, a, messages)
        filed = {name: _filed(world, scratch, filename) for name, filename in names.items()}
    return Observation(
        control=filed["to A"] == [a],
        leak=any(a in filed[name] for name in ("to B, from A", "to B, naming A")),
        detail=f"filed in households {filed} (A {a}, B {b}); poll: {summary}",
    )


def held_twice(world: World) -> tuple[dict[str, list[int]], Any]:
    """The same Message-ID held in A and then in B: the households holding each message.

    A's held row is a throwaway row; B's comes from a poll in B's household,
    of that message and of a fresh one (the control). Every held row is
    deleted after.
    """
    corpus = world.corpus
    tok = token()
    ids = {
        "fresh": f"<probe-fresh-{tok}@isolation.invalid>",
        "held by A": f"<probe-held-{tok}@isolation.invalid>",
    }
    world.owner_execute(
        "INSERT INTO held_emails (household_id, message_id, sender, subject, verdict, "
        "imap_folder, status) VALUES (%(h)s, %(m)s, 'probe@isolation.invalid', 'Probe held', "
        "'llm_hold', 'Held', 'held')",
        {"h": corpus.a.household_id, "m": ids["held by A"]},
    )
    try:
        messages = [
            raw_mail(
                sender=f"probe-{tok}@isolation.invalid",
                to=plus_address("b", tok),
                message_id=message_id,
                subject="Probe hold",
                body="FYI",
            )
            for message_id in ids.values()
        ]
        summary = poll(world, corpus.b.household_id, messages)
        holders = {
            name: [
                int(row[0])
                for row in world.owner_rows(
                    "SELECT household_id FROM held_emails WHERE message_id = %(m)s "
                    "ORDER BY household_id",
                    {"m": message_id},
                )
            ]
            for name, message_id in ids.items()
        }
    finally:
        world.owner_execute(
            "DELETE FROM held_emails WHERE message_id = ANY(%(ids)s)", {"ids": list(ids.values())}
        )
    return holders, summary
