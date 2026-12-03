"""The isolation harness's world: three households, three actors, a hostile twin corpus.

- **Household 1** is the decoy. It holds what the migrations seed (the kinds,
  the founder's recipient) and one decoy document, and no actor belongs to it.
  A row that lands there by default, or a read that reaches it, is a leak.
- **Household A** and **household B** each start as a new household does,
  with the default kinds and facet vocabulary (``seed_household``), and each
  hold the same corpus, row for row: the same sender and recipient names, the
  same tag, kind, project and matter slugs and facet key, the same file bytes (stored
  once under each household's root), the same paperless id on the letter, the
  same Message-ID on the held email, the same money pair (amount, date and
  reference), and their own marker token in every title, OCR text, comment and
  note. A probe that confuses the two households sees the other's marker.
- **Actors.** ``a`` is an owner of A, ``b`` an owner of B, and ``m`` a member of
  both whose token is bound to A. None is an operator. Each signs in with an
  API token, so requests carry no cookie and need no CSRF header. ``m_oauth``
  is M again, over an OAuth connection tied to A (a grant and a live access
  token, as approving on the consent page makes them), for the MCP probes.
- **Per-user rows.** Each household also holds an Ask thread and a saved view
  of its owner's, and another of M's. M's rows in B are what a probe as M
  must never reach while M works in A.
- **More twins.** Each household also has a soft-deleted document, an email
  held for review, a page of markdown and two derived files (a searchable PDF
  and a thumbnail) for its letter, each carrying its marker. The decoy
  household holds a held email too.
- **Taxonomy and money twins.** Each household also has a project and a
  matter holding its letter, a facet with one value (and an alias) labelling
  its letter and its money pair, a pending suggestion for that facet, a saved
  chart of all its spending split by sender, and an email selection trace,
  each carrying its marker where the row has text.

**Twin pending.** While an instance-wide unique stood behind a field, B could
not hold A's value in the same database, and the field was listed in
:data:`TWIN_PENDING`: B's value was A's with :data:`TWIN_PENDING_SUFFIX`.
Every such unique is gone (migrations 0050, 0051 and 0052), so the list is
empty and every B value is A's exact value.

Seeded once per session, as the owner, with ``tenancy.STRICT`` on and no
``DEFAULT`` on any ``household_id`` column, so every row names its household.
"""

import hashlib
import secrets
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.auth.oauth_service import ACCESS_TOKEN_PREFIX
from library.auth.passwords import hash_password
from library.auth.service import API_TOKEN_PREFIX, sha256_hex
from library.households.seed import seed_household
from library.models import (
    AmountKind,
    ApiToken,
    AskThread,
    AskTurn,
    Chart,
    Document,
    DocumentComment,
    DocumentLabel,
    DocumentPage,
    DocumentSource,
    DocumentStatus,
    EmailSelectionTrace,
    Facet,
    FacetValue,
    FacetValueAlias,
    FacetValueSuggestion,
    Grain,
    HeldEmail,
    HeldEmailStatus,
    Household,
    HouseholdMembership,
    HouseholdRole,
    Kind,
    Matter,
    NoteVersion,
    OAuthClient,
    OAuthGrant,
    OAuthToken,
    Project,
    Recipient,
    SavedView,
    Sender,
    Tag,
    User,
)
from library.ocr.tesseract import SEARCHABLE_PDF_NAME
from library.storage import derived_dir, store
from library.tenancy import household_context
from library.thumbnails import THUMBNAIL_NAME

#: The isolation app's public origin. OAuth is on, as in a deployment, so an
#: OAuth access token is accepted at ``/mcp``; it must be for this resource.
ISOLATION_BASE_URL: str = "https://testserver"
ISOLATION_MCP_RESOURCE: str = f"{ISOLATION_BASE_URL}/mcp"

#: Fields B cannot share with A while an instance-wide unique stands behind
#: each. Empty: a document's ``sha256`` and ``paperless_id`` and an open hold's
#: Message-ID left it with migration 0050, a chart's name with 0051, and the
#: sender and recipient names, the tag, kind, project and matter slugs and the
#: facet key with 0052.
TWIN_PENDING: dict[str, str] = {}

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

#: The sender both households' letters and money documents come from.
SENDER_NAME: str = "Twin Energy Co"

#: The facet value both households label their letter and money pair with.
#: Value keys are unique per facet, not across the instance, so B's is A's.
FACET_VALUE_KEY: str = "twin-value"

#: The letter's body: the same bytes in A and B, so the same ``sha256``.
LETTER_BODY: bytes = b"Twin letter about the boiler service contract.\n"

#: The paperless id both households' letters were imported under.
LETTER_PAPERLESS_ID: int = 4242

#: The Message-ID of the email both households hold for review.
HELD_MESSAGE_ID: str = "<held-twin@isolation.invalid>"

#: When every soft-deleted twin was deleted: fixed, so the trash list reads the same each run.
DELETED_AT: datetime = datetime(2026, 2, 5, tzinfo=UTC)


def held_message_id(marker: str, label: str = "held") -> str:
    """A synthetic Message-ID, unique to ``marker`` and ``label``."""
    return f"<{label}-{marker}@isolation.invalid>"


def twin_value(field: str, value: str, letter: str) -> str:
    """``value`` for household A; for B the same, or a marked variant while pending."""
    if letter == "b" and field in TWIN_PENDING:
        return value + TWIN_PENDING_SUFFIX
    return value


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
    #: A soft-deleted document, in the trash.
    deleted_document_id: int
    #: An email held for review, owned by the household's owner.
    held_email_id: int
    #: The owner's Ask thread, with one turn.
    thread_id: int
    turn_id: int
    #: M's Ask thread in this household.
    member_thread_id: int
    #: The owner's saved view, and M's in this household.
    view_id: int
    member_view_id: int
    #: A project and a matter, each holding the letter.
    project_id: int
    project_slug: str
    matter_id: int
    matter_slug: str
    #: A facet whose one value labels the letter and the money pair.
    facet_id: int
    facet_key: str
    facet_value_id: int
    #: A pending suggestion of a new value for that facet, on the letter.
    suggestion_id: int
    #: A saved chart of all the household's spending, split by sender.
    chart_id: int
    chart_name: str
    #: An email selection trace: an email some of whose items were skipped.
    trace_id: int

    @property
    def document_ids(self) -> frozenset[int]:
        return frozenset(
            {
                self.letter_document_id,
                self.note_document_id,
                self.due_document_id,
                self.made_document_id,
                self.deleted_document_id,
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
    #: An email held in the decoy household, which no actor may list.
    decoy_held_email_id: int
    actor_a: Actor
    actor_b: Actor
    actor_m: Actor
    #: M over an OAuth connection tied to A: the same user, an OAuth access token.
    actor_m_oauth: Actor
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


async def _oauth_actor(session: AsyncSession, actor: Actor, household_id: int) -> Actor:
    """``actor`` over an OAuth connection tied to ``household_id``.

    The rows approving on the consent page and exchanging the code leave: a
    client, the user's grant for it, tied to the household, and a live access
    token for :data:`ISOLATION_MCP_RESOURCE`.
    """
    client_id = f"isolation-client-{secrets.token_hex(4)}"
    session.add(OAuthClient(client_id=client_id, client_name="Isolation client", client_info={}))
    await session.flush()
    grant = OAuthGrant(user_id=actor.user_id, client_id=client_id, household_id=household_id)
    session.add(grant)
    await session.flush()
    raw = ACCESS_TOKEN_PREFIX + secrets.token_urlsafe(32)
    session.add(
        OAuthToken(
            grant_id=grant.id,
            kind="access",
            token_hash=sha256_hex(raw),
            family_id=secrets.token_hex(16),
            resource=ISOLATION_MCP_RESOURCE,
            scopes=["library"],
            # Longer than a real access token's hour: the corpus serves a whole run.
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
    )
    await session.flush()
    return Actor(actor.user_id, actor.username, raw, household_id)


def _write_derived(sha256: str, marker: str, household_id: int, data_dir: Path) -> None:
    """A searchable PDF and a thumbnail for the letter, each carrying the marker.

    Neither is a real PDF or WebP: the routes serve the bytes as stored. A and B
    share the letter's ``sha256``, and each household's files are under its own
    root, so each has its own marker.
    """
    directory = derived_dir(sha256, household_id=household_id, data_dir=data_dir)
    (directory / SEARCHABLE_PDF_NAME).write_bytes(f"%PDF-1.4 twin searchable {marker}\n".encode())
    (directory / THUMBNAIL_NAME).write_bytes(f"RIFF twin thumbnail {marker}\n".encode())


async def _household_corpus(
    session: AsyncSession,
    letter: str,
    household_id: int,
    author: Actor,
    member: Actor,
    data_dir: Path,
) -> HouseholdCorpus:
    """Seed one household's half; every row names ``household_id``."""
    marker = MARKERS[letter]
    with household_context(household_id):
        sender = Sender(
            household_id=household_id, name=twin_value("sender.name", SENDER_NAME, letter)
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

        content = LETTER_BODY
        stored = store(content, household_id=household_id, data_dir=data_dir)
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
            paperless_id=LETTER_PAPERLESS_ID,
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
        deleted = Document(
            household_id=household_id,
            sha256=hashlib.sha256(f"twin-deleted-{marker}".encode()).hexdigest(),
            mime_type="text/plain",
            source=DocumentSource.UPLOAD,
            status=DocumentStatus.INDEXED,
            title=f"Twin deleted {marker}",
            ocr_text=f"Twin deleted {marker}",
            uploader_id=author.user_id,
            deleted_at=DELETED_AT,
        )
        project = Project(
            household_id=household_id,
            slug=twin_value("project.slug", "twin-project", letter),
            name=f"Twin project {marker}",
            description=f"Twin project description {marker}",
        )
        matter = Matter(
            household_id=household_id,
            slug=twin_value("matter.slug", "twin-matter", letter),
            name=f"Twin matter {marker}",
            hint=f"Twin matter hint {marker}",
        )
        facet = Facet(
            household_id=household_id,
            key=twin_value("facet.key", "twin-facet", letter),
            label="Twin facet",
        )
        session.add_all([project, matter, facet])
        await session.flush()
        letter_document.projects = [project]
        letter_document.matters = [matter]
        facet_value = FacetValue(
            household_id=household_id,
            facet_id=facet.id,
            key=FACET_VALUE_KEY,
            label=f"Twin value {marker}",
        )
        session.add_all([letter_document, note, *money, deleted, facet_value])
        await session.flush()
        _write_derived(stored.sha256, marker, household_id, data_dir)
        page_text = f"Twin page {marker}"
        held = HeldEmail(
            household_id=household_id,
            message_id=HELD_MESSAGE_ID,
            sender=f"sender-{marker}@isolation.invalid",
            subject=f"Held twin {marker}",
            received_at=datetime(2026, 2, 6, tzinfo=UTC),
            verdict="llm_hold",
            reason=f"Held for review {marker}",
            imap_folder="Held",
            status=HeldEmailStatus.HELD,
            owner_id=author.user_id,
        )
        thread = AskThread(
            household_id=household_id, user_id=author.user_id, title=f"Twin thread {marker}"
        )
        member_thread = AskThread(
            household_id=household_id, user_id=member.user_id, title=f"Member thread {marker}"
        )
        view = SavedView(
            household_id=household_id,
            user_id=author.user_id,
            name=f"Twin view {marker}",
            filter_state={"q": marker},
            sort_order=0,
        )
        member_view = SavedView(
            household_id=household_id,
            user_id=member.user_id,
            name=f"Member view {marker}",
            filter_state={"q": marker},
            sort_order=0,
        )
        chart = Chart(
            household_id=household_id,
            name=twin_value("chart.name", "Twin chart", letter),
            question_text=f"Twin question {marker}",
            rule={"all": []},
            default_grain=Grain.MONTH,
            default_split="sender",
            display_currency="EUR",
        )
        suggestion = FacetValueSuggestion(
            household_id=household_id,
            facet_id=facet.id,
            document_id=letter_document.id,
            suggested_label=f"Twin suggestion {marker}",
            reason=f"Twin reason {marker}",
        )
        trace = EmailSelectionTrace(
            household_id=household_id,
            message_id=held_message_id(marker, "trace"),
            subject=f"Twin trace {marker}",
            from_address=f"trace-{marker}@isolation.invalid",
            decisions=[],
        )
        session.add_all(
            [
                FacetValueAlias(
                    household_id=household_id,
                    facet_value_id=facet_value.id,
                    alias=f"twin alias {marker}",
                ),
                *(
                    DocumentLabel(
                        household_id=household_id,
                        document_id=document.id,
                        facet_id=facet.id,
                        facet_value_id=facet_value.id,
                    )
                    for document in (letter_document, *money)
                ),
                chart,
                suggestion,
                trace,
                DocumentPage(
                    household_id=household_id,
                    document_id=letter_document.id,
                    page_number=1,
                    markdown=page_text,
                    char_count=len(page_text),
                ),
                held,
                thread,
                member_thread,
                view,
                member_view,
            ]
        )
        await session.flush()
        turn = AskTurn(
            household_id=household_id,
            thread_id=thread.id,
            query=f"Twin question {marker}",
            answer=f"Twin answer {marker}",
            model="isolation-model",
        )
        session.add(turn)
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
            deleted_document_id=deleted.id,
            held_email_id=held.id,
            thread_id=thread.id,
            turn_id=turn.id,
            member_thread_id=member_thread.id,
            view_id=view.id,
            member_view_id=member_view.id,
            project_id=project.id,
            project_slug=project.slug,
            matter_id=matter.id,
            matter_slug=matter.slug,
            facet_id=facet.id,
            facet_key=facet.key,
            facet_value_id=facet_value.id,
            suggestion_id=suggestion.id,
            chart_id=chart.id,
            chart_name=chart.name,
            trace_id=trace.id,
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
            # What a new household starts with. As the owner, whom row-level
            # security does not bind, and with household 1 already seeded: the
            # seed must name each household itself.
            for household_id in (a_id, b_id):
                await seed_household(session, household_id)

            actor_a = await _actor(session, "a", {a_id: HouseholdRole.OWNER}, None)
            actor_b = await _actor(session, "b", {b_id: HouseholdRole.OWNER}, None)
            actor_m = await _actor(
                session, "m", {a_id: HouseholdRole.MEMBER, b_id: HouseholdRole.MEMBER}, a_id
            )
            actor_m_oauth = await _oauth_actor(session, actor_m, a_id)

            corpus_a = await _household_corpus(session, "a", a_id, actor_a, actor_m, data_dir)
            corpus_b = await _household_corpus(session, "b", b_id, actor_b, actor_m, data_dir)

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
                decoy_held = HeldEmail(
                    household_id=1,
                    message_id=held_message_id(decoy_marker),
                    sender=f"sender-{decoy_marker}@isolation.invalid",
                    subject=f"Held decoy {decoy_marker}",
                    verdict="llm_hold",
                    imap_folder="Held",
                    status=HeldEmailStatus.HELD,
                )
                session.add_all([decoy_document, decoy_held])
                await session.flush()
            unknown = await session.scalar(text("SELECT max(id) + 1000000 FROM documents"))
            await session.commit()
            return TwinCorpus(
                a=corpus_a,
                b=corpus_b,
                decoy_household_id=1,
                decoy_document_id=decoy_document.id,
                decoy_marker=decoy_marker,
                decoy_held_email_id=decoy_held.id,
                actor_a=actor_a,
                actor_b=actor_b,
                actor_m=actor_m,
                actor_m_oauth=actor_m_oauth,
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
            "actor_m_oauth": Actor(**data["actor_m_oauth"]),
        }
    )
