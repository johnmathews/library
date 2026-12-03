"""The isolation harness's world: three households, three actors, a hostile twin corpus.

- **Household 1** is the decoy. It holds what the migrations seed (the kinds,
  the founder's recipient) and one decoy document, and no actor belongs to it.
  A row that lands there by default, or a read that reaches it, is a leak.
- **Household A** and **household B** each hold the same corpus, row for row:
  the same sender, recipient, tag and kind names, the same file bytes, the
  same money pair (amount, date and reference), and their own marker token in
  every title, OCR text, comment and note. A probe that confuses the two
  households sees the other's marker.
- **Actors.** ``a`` is an owner of A, ``b`` an owner of B, and ``m`` a member of
  both whose token is bound to A. None is an operator. Each signs in with an
  API token, so requests carry no cookie and need no CSRF header.

**Twin pending.** Until the contract migration drops the instance-wide
uniques, B cannot hold some of A's values in the same database. Those fields
are listed once, in :data:`TWIN_PENDING`; for each, B's value is A's with
:data:`TWIN_PENDING_SUFFIX` (bytes: a trailing line). Deleting a field's entry
makes B's value identical to A's, which is how the contract migration
completes the corpus.

Seeded once per session, as the owner, with ``tenancy.STRICT`` on and no
``DEFAULT`` on any ``household_id`` column, so every row names its household.
"""

import hashlib
import secrets
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.auth.passwords import hash_password
from library.auth.service import API_TOKEN_PREFIX, sha256_hex
from library.models import (
    AmountKind,
    ApiToken,
    Document,
    DocumentComment,
    DocumentSource,
    DocumentStatus,
    Household,
    HouseholdMembership,
    HouseholdRole,
    Kind,
    NoteVersion,
    Recipient,
    Sender,
    Tag,
    User,
)
from library.storage import store
from library.tenancy import household_context

#: Fields B cannot share with A until the contract migration drops the
#: instance-wide unique behind each. One place, so the contract migration
#: completes the corpus by emptying it.
TWIN_PENDING: dict[str, str] = {
    "sender.name": "senders.name is unique across households until the contract migration",
    "recipient.name": "recipients.name is unique across households until the contract migration",
    "tag.slug": "tags.slug is unique across households until the contract migration",
    "kind.slug": "kinds.slug is unique across households until the contract migration",
    "document.sha256": "documents.sha256 is unique across households until the contract "
    "migration, so B's file bytes cannot equal A's",
}

#: Appended to A's value to make B's, for a field in :data:`TWIN_PENDING`.
TWIN_PENDING_SUFFIX: str = "-twin-pending"

#: Synthetic marker tokens, one per household: plain lowercase letters, so
#: the full-text stemmers keep each one a single lexeme.
MARKERS: dict[str, str] = {"a": "quillonalpha", "b": "quillonbravo", "decoy": "quillondecoy"}

#: The password every actor signs in with (only API tokens are used today).
ACTOR_PASSWORD: str = "isolation harness password"

#: The money pair both households hold: payment due and payment made, same
#: amount, date and reference. The payment views pair them into one payment.
MONEY_AMOUNT: Decimal = Decimal("48.00")
MONEY_DATE: date = date(2026, 2, 3)
MONEY_REFERENCE: str = "TWIN-REF-0042"

#: The letter's body. B's bytes equal A's once ``document.sha256`` leaves TWIN_PENDING.
LETTER_BODY: bytes = b"Twin letter about the boiler service contract.\n"


def twin_value(field: str, value: str, letter: str) -> str:
    """``value`` for household A; for B the same, or a marked variant while pending."""
    if letter == "b" and field in TWIN_PENDING:
        return value + TWIN_PENDING_SUFFIX
    return value


def twin_bytes(content: bytes, letter: str) -> bytes:
    """A file's bytes in household ``letter``: B's equal A's once no longer pending."""
    if letter == "b" and "document.sha256" in TWIN_PENDING:
        return content + TWIN_PENDING_SUFFIX.encode() + b"\n"
    return content


@dataclass(frozen=True)
class Actor:
    """A signed-up user and the API token they call the API with."""

    user_id: int
    username: str
    token: str
    #: The household the token is bound to; ``None`` means the user's only one.
    token_household_id: int | None


@dataclass(frozen=True)
class HouseholdCorpus:
    """One household's half of the twin corpus."""

    letter: str
    household_id: int
    marker: str
    sender_id: int
    recipient_id: int
    kind_id: int
    tag_id: int
    #: A document with a stored original, sender, recipient, kind and tag.
    letter_document_id: int
    letter_sha256: str
    comment_id: int
    note_document_id: int
    #: The money pair: payment due, then payment made.
    due_document_id: int
    made_document_id: int

    @property
    def document_ids(self) -> frozenset[int]:
        return frozenset(
            {
                self.letter_document_id,
                self.note_document_id,
                self.due_document_id,
                self.made_document_id,
            }
        )


@dataclass(frozen=True)
class TwinCorpus:
    """Everything the isolation probes read: households, actors and rows."""

    a: HouseholdCorpus
    b: HouseholdCorpus
    decoy_household_id: int
    decoy_document_id: int
    decoy_marker: str
    actor_a: Actor
    actor_b: Actor
    actor_m: Actor
    #: A document id no row has, for "unknown id" comparisons.
    unknown_document_id: int


async def drop_household_defaults(owner_url: str) -> list[str]:
    """Drop the ``DEFAULT`` of every ``household_id`` column; the tables changed.

    A row written without a household then fails ``NOT NULL`` instead of
    landing in household 1, the decoy.
    """
    engine = create_async_engine(owner_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            tables = [
                row[0]
                for row in await connection.execute(
                    text(
                        "SELECT table_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND column_name = 'household_id' "
                        "AND column_default IS NOT NULL ORDER BY table_name"
                    )
                )
            ]
            for table in tables:
                # Identifiers from the catalog, not input: DDL takes no bind parameters.
                await connection.execute(
                    text(f'ALTER TABLE "{table}" ALTER COLUMN household_id DROP DEFAULT')
                )
        return tables
    finally:
        await engine.dispose()


async def _actor(
    session: AsyncSession,
    name: str,
    memberships: dict[int, HouseholdRole],
    token_household_id: int | None,
) -> Actor:
    user = User(
        username=f"isolation-{name}-{secrets.token_hex(4)}",
        password_hash=hash_password(ACTOR_PASSWORD),
        display_name=f"Isolation {name.upper()}",
    )
    session.add(user)
    await session.flush()
    for household_id, role in memberships.items():
        session.add(HouseholdMembership(household_id=household_id, user_id=user.id, role=role))
    raw = API_TOKEN_PREFIX + secrets.token_urlsafe(32)
    session.add(
        ApiToken(
            user_id=user.id,
            name=f"isolation {name}",
            token_hash=sha256_hex(raw),
            household_id=token_household_id,
        )
    )
    await session.flush()
    return Actor(user.id, user.username, raw, token_household_id)


async def _household_corpus(
    session: AsyncSession, letter: str, household_id: int, author: Actor, data_dir: Path
) -> HouseholdCorpus:
    """Seed one household's half; every row names ``household_id``."""
    marker = MARKERS[letter]
    with household_context(household_id):
        sender = Sender(
            household_id=household_id, name=twin_value("sender.name", "Twin Energy Co", letter)
        )
        recipient = Recipient(
            household_id=household_id,
            name=twin_value("recipient.name", "Twin Recipient", letter),
        )
        kind = Kind(
            household_id=household_id,
            slug=twin_value("kind.slug", "twin-statement", letter),
            name="Twin statement",
        )
        tag = Tag(
            household_id=household_id,
            slug=twin_value("tag.slug", "twin-tag", letter),
            name="Twin tag",
        )
        session.add_all([sender, recipient, kind, tag])
        await session.flush()

        content = twin_bytes(LETTER_BODY, letter)
        stored = store(content, data_dir=data_dir)
        letter_document = Document(
            household_id=household_id,
            sha256=stored.sha256,
            mime_type="text/plain",
            source=DocumentSource.UPLOAD,
            status=DocumentStatus.INDEXED,
            title=f"Twin letter {marker}",
            ocr_text=f"{content.decode()} {marker}",
            original_filename="twin-letter.txt",
            sender_id=sender.id,
            recipient_id=recipient.id,
            kind_id=kind.id,
            uploader_id=author.user_id,
            tags=[tag],
        )
        note_body = f"Twin note body {marker}"
        note = Document(
            household_id=household_id,
            sha256=hashlib.sha256(f"twin-note-{marker}".encode()).hexdigest(),
            mime_type="text/markdown",
            source=DocumentSource.NOTE,
            status=DocumentStatus.INDEXED,
            title=f"Twin note {marker}",
            ocr_text=note_body,
            uploader_id=author.user_id,
        )
        money = [
            Document(
                household_id=household_id,
                sha256=hashlib.sha256(f"twin-{amount_kind}-{marker}".encode()).hexdigest(),
                mime_type="application/pdf",
                source=DocumentSource.UPLOAD,
                status=DocumentStatus.INDEXED,
                title=f"Twin {amount_kind} {marker}",
                ocr_text=f"Twin {amount_kind} {marker}",
                sender_id=sender.id,
                document_date=MONEY_DATE,
                amount_total=MONEY_AMOUNT,
                currency="EUR",
                amount_kind=amount_kind,
                reference=MONEY_REFERENCE,
            )
            for amount_kind in (AmountKind.PAYMENT_DUE, AmountKind.PAYMENT_MADE)
        ]
        session.add_all([letter_document, note, *money])
        await session.flush()
        comment = DocumentComment(
            household_id=household_id,
            document_id=letter_document.id,
            author_id=author.user_id,
            body=f"Twin comment {marker}",
            created_at=datetime(2026, 2, 4, tzinfo=UTC),
        )
        session.add_all(
            [
                comment,
                NoteVersion(
                    household_id=household_id,
                    document_id=note.id,
                    version_no=1,
                    title=f"Twin note draft {marker}",
                    body=f"Twin note draft {marker}",
                ),
            ]
        )
        await session.flush()
        return HouseholdCorpus(
            letter=letter,
            household_id=household_id,
            marker=marker,
            sender_id=sender.id,
            recipient_id=recipient.id,
            kind_id=kind.id,
            tag_id=tag.id,
            letter_document_id=letter_document.id,
            letter_sha256=stored.sha256,
            comment_id=comment.id,
            note_document_id=note.id,
            due_document_id=money[0].id,
            made_document_id=money[1].id,
        )


async def seed_twin_corpus(owner_url: str, data_dir: Path) -> TwinCorpus:
    """Create households A and B, the actors and the corpus; household 1 is the decoy.

    Run as the owner, in one transaction. Raises if household 1 is missing
    or already has a member, which would spoil the decoy.
    """
    engine = create_async_engine(owner_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            decoy = await session.get(Household, 1)
            if decoy is None:
                raise RuntimeError("household 1, the decoy, is missing from the isolation database")
            members = await session.scalar(
                text("SELECT count(*) FROM household_memberships WHERE household_id = 1")
            )
            if members:
                raise RuntimeError("household 1 has members; it must be a decoy no actor is in")
            household_a = Household(name="Isolation A")
            household_b = Household(name="Isolation B")
            session.add_all([household_a, household_b])
            await session.flush()
            a_id, b_id = household_a.id, household_b.id

            actor_a = await _actor(session, "a", {a_id: HouseholdRole.OWNER}, None)
            actor_b = await _actor(session, "b", {b_id: HouseholdRole.OWNER}, None)
            actor_m = await _actor(
                session, "m", {a_id: HouseholdRole.MEMBER, b_id: HouseholdRole.MEMBER}, a_id
            )

            corpus_a = await _household_corpus(session, "a", a_id, actor_a, data_dir)
            corpus_b = await _household_corpus(session, "b", b_id, actor_b, data_dir)

            decoy_marker = MARKERS["decoy"]
            with household_context(1):
                decoy_document = Document(
                    household_id=1,
                    sha256=hashlib.sha256(f"twin-decoy-{decoy_marker}".encode()).hexdigest(),
                    mime_type="text/plain",
                    source=DocumentSource.UPLOAD,
                    status=DocumentStatus.INDEXED,
                    title=f"Decoy letter {decoy_marker}",
                    ocr_text=f"Decoy letter {decoy_marker}",
                )
                session.add(decoy_document)
                await session.flush()
            unknown = await session.scalar(text("SELECT max(id) + 1000000 FROM documents"))
            await session.commit()
            return TwinCorpus(
                a=corpus_a,
                b=corpus_b,
                decoy_household_id=1,
                decoy_document_id=decoy_document.id,
                decoy_marker=decoy_marker,
                actor_a=actor_a,
                actor_b=actor_b,
                actor_m=actor_m,
                unknown_document_id=int(unknown),
            )
    finally:
        await engine.dispose()


def corpus_to_json(corpus: TwinCorpus) -> dict[str, Any]:
    """``corpus`` as plain JSON values, for a pytest subprocess to reuse."""
    return asdict(corpus)


def corpus_from_json(data: Any) -> TwinCorpus:
    """The corpus :func:`corpus_to_json` wrote."""
    return TwinCorpus(
        **{
            **data,
            "a": HouseholdCorpus(**data["a"]),
            "b": HouseholdCorpus(**data["b"]),
            "actor_a": Actor(**data["actor_a"]),
            "actor_b": Actor(**data["actor_b"]),
            "actor_m": Actor(**data["actor_m"]),
        }
    )
