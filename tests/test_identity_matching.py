"""Matching a name or an address to a user, and a user to a recipient, within one household.

``users`` belongs to no household: a user is in a household through
``household_memberships``, and may be in several. So a name or an address
resolves to a user only among the members of the household worked in, and a
member's recipient is the one linked to them in that household
(docs/ingestion.md, "Applying results").

The actors, as in the isolation harness: household A is household 1, B is
``second_household``. **M** is a member of both. A **twin** is a member of B
only who shares M's display name or address and is made first, so it has the
lower id: the tie-break would pick it if the household did not decide first.

Every test runs on the owner's connection, which row-level security does not
bind, so each assertion is about the app's own filters.
"""

import hashlib
import uuid
from typing import Any

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from library.config import Settings
from library.email_ingest import resolve_sender_owner
from library.extraction import apply as apply_module
from library.extraction.apply import (
    _match_user,
    apply_extraction,
    get_or_create_user_recipient,
    match_existing_recipient,
    match_user_by_email,
    resolve_recipient_from_email,
    resolve_recipient_hint,
    upsert_recipient,
)
from library.models import (
    Document,
    DocumentSource,
    HouseholdMembership,
    HouseholdRole,
    Recipient,
    User,
)
from tests.test_extraction_apply import make_metadata, make_outcome, patch_extract

pytestmark = pytest.mark.integration

#: Household A: the suite's own household.
A: int = 1

#: Extraction settings: a key, and a budget far above any test's spend.
SETTINGS: Settings = Settings(anthropic_api_key="test-key", extraction_daily_budget_usd=1_000.0)


def _in(session: AsyncSession, household_id: int) -> AsyncSession:
    """``session``, now working in ``household_id`` (its app filters only)."""
    session.info["household_id"] = household_id
    return session


@pytest.fixture
def tok() -> str:
    """A token no other test uses, for names and addresses."""
    return uuid.uuid4().hex[:10]


async def _user(
    session: AsyncSession,
    *households: int,
    username: str | None = None,
    display_name: str = "",
    forward: tuple[str, ...] = (),
) -> int:
    """A user who is a member of ``households`` (none: a member of nothing)."""
    preferences: dict[str, Any] = (
        {"notifications": {"email_forward_addresses": list(forward)}} if forward else {}
    )
    user = User(
        username=username or f"user-{uuid.uuid4().hex[:12]}",
        password_hash="x",
        display_name=display_name,
        preferences=preferences,
    )
    session.add(user)
    await session.flush()
    session.add_all(
        HouseholdMembership(household_id=h, user_id=user.id, role=HouseholdRole.MEMBER)
        for h in households
    )
    await session.commit()
    return user.id


async def _load_user(session: AsyncSession, user_id: int) -> User:
    user = await session.get(User, user_id)
    assert user is not None
    return user


async def _recipient(session: AsyncSession, household_id: int, name: str, user_id: int) -> int:
    """A recipient in ``household_id`` linked to ``user_id``, made as the owner."""
    recipient = Recipient(household_id=household_id, name=name, user_id=user_id)
    session.add(recipient)
    await session.commit()
    return recipient.id


async def _recipients_of(session: AsyncSession, user_id: int) -> list[tuple[int, int]]:
    """``(household_id, recipient id)`` of every recipient linked to ``user_id``."""
    rows = await session.execute(
        select(Recipient.household_id, Recipient.id)
        .where(Recipient.user_id == user_id)
        .order_by(Recipient.household_id)
    )
    return [(int(h), int(r)) for h, r in rows.tuples().all()]


def _where(recipient: Recipient | None) -> tuple[int, int | None, int] | None:
    """``(household_id, user_id, id)``, so a failing assertion says which row it found."""
    if recipient is None:
        return None
    return (recipient.household_id, recipient.user_id, recipient.id)


# --- M, a member of A and B ---------------------------------------------------


async def test_ms_name_resolves_to_ms_recipient_in_the_household_worked_in(
    session: AsyncSession, second_household: int, tok: str
) -> None:
    """In A, M's display name and username find M's recipient in A, never the one
    M has in B (made first, so its id is lower); in B, the one in B. One
    recipient per household, so asking for M's own never finds two."""
    b = second_household
    name = f"Member {tok}"
    m = await _user(session, A, b, username=f"m-{tok}", display_name=name)
    in_b = await _recipient(session, b, name, m)

    by_name = await match_existing_recipient(_in(session, A), name)
    assert by_name is not None
    assert _where(by_name) == (A, m, by_name.id)
    assert by_name.id != in_b
    by_username = await match_existing_recipient(_in(session, A), f"M-{tok}")
    assert _where(by_username) == _where(by_name)

    in_b_by_name = await match_existing_recipient(_in(session, b), name.upper())
    assert _where(in_b_by_name) == (b, m, in_b)

    member = await _load_user(session, m)
    assert _where(await get_or_create_user_recipient(_in(session, A), member)) == _where(by_name)
    # The household asked for beats the one the session works in.
    explicit = await get_or_create_user_recipient(_in(session, A), member, household_id=b)
    assert _where(explicit) == (b, m, in_b)
    await session.commit()
    assert await _recipients_of(session, m) == [(A, by_name.id), (b, in_b)]


async def test_ms_recipient_is_made_in_each_household_with_ms_name(
    session: AsyncSession, second_household: int, tok: str
) -> None:
    """Nothing made yet: asking in A and then in B makes one in each, both named
    after M. Asking again in A finds A's, so the second ask makes nothing."""
    b = second_household
    m = await _user(session, A, b, display_name=f"Member {tok}")
    member = await _load_user(session, m)

    in_a = await get_or_create_user_recipient(_in(session, A), member)
    in_b = await get_or_create_user_recipient(_in(session, b), member)
    again = await get_or_create_user_recipient(_in(session, A), member)
    await session.commit()

    assert in_a is not None and in_b is not None and again is not None
    assert (in_a.household_id, in_b.household_id) == (A, b)
    assert in_a.name == in_b.name == f"Member {tok}"
    assert again.id == in_a.id
    assert await _recipients_of(session, m) == [(A, in_a.id), (b, in_b.id)]


async def test_ms_recipient_adopts_only_an_unlinked_one_of_the_household(
    session: AsyncSession, second_household: int, tok: str
) -> None:
    """An unlinked recipient of M's name in A is adopted in A. The one of that
    name in B stays unlinked: adopting looks only in the household asked in."""
    b = second_household
    name = f"Member {tok}"
    session.add_all(
        [Recipient(household_id=b, name=name), Recipient(household_id=A, name=name.upper())]
    )
    await session.commit()
    m = await _user(session, A, b, display_name=name)

    adopted = await get_or_create_user_recipient(_in(session, A), await _load_user(session, m))
    await session.commit()

    assert adopted is not None and adopted.household_id == A
    assert adopted.name == name.upper()
    assert await _recipients_of(session, m) == [(A, adopted.id)]
    unlinked = await session.scalar(
        select(Recipient.user_id).where(Recipient.household_id == b, Recipient.name == name)
    )
    assert unlinked is None


async def test_a_non_member_gets_no_recipient(
    session: AsyncSession, second_household: int, tok: str
) -> None:
    """Asking for the recipient in A of a user who is only in B makes none."""
    outsider = await _user(session, second_household, display_name=f"Outsider {tok}")

    found = await get_or_create_user_recipient(_in(session, A), await _load_user(session, outsider))
    await session.commit()

    assert found is None
    assert await _recipients_of(session, outsider) == []


# --- non-member twins ---------------------------------------------------------


async def test_a_non_member_twin_never_matches(
    session: AsyncSession, second_household: int, tok: str
) -> None:
    """A twin in B only, with M's display name and the lower id, loses to M in A,
    and wins in B, where it is the lower id of two members. A name only a user
    of B holds matches no one in A, though that user is the only one with it."""
    b = second_household
    name = f"Twin Name {tok}"
    twin = await _user(session, b, username=f"twin-{tok}", display_name=name)
    m = await _user(session, A, b, username=f"m-{tok}", display_name=name)
    only_b = await _user(session, b, username=f"only-b-{tok}", display_name=f"Only B {tok}")
    assert twin < m

    async def matched(household_id: int, text: str) -> int | None:
        user = await _match_user(_in(session, household_id), text)
        return None if user is None else user.id

    assert await matched(A, name) == m
    assert await matched(A, f"twin-{tok}") is None
    assert await matched(A, f"Only B {tok}") is None
    assert await matched(A, f"only-b-{tok}") is None
    assert await matched(b, name) == twin
    assert await matched(b, f"only-b-{tok}") == only_b


async def test_a_name_only_another_household_holds_finds_and_links_no_one(
    session: AsyncSession, second_household: int, tok: str
) -> None:
    """In A, B's user's name finds no recipient and makes none; created by hand
    (or by a sure extraction) it is a plain recipient of A, linked to no one."""
    b = second_household
    outsider = await _user(session, b, display_name=f"Only B {tok}")
    await _recipient(session, b, f"Only B {tok}", outsider)
    count = select(func.count()).select_from(Recipient)
    before = await session.scalar(count)

    assert await match_existing_recipient(_in(session, A), f"Only B {tok}") is None
    assert await session.scalar(count) == before

    made = await upsert_recipient(_in(session, A), f"Only B {tok}")
    await session.commit()
    assert (made.household_id, made.user_id) == (A, None)


# --- ties within the household ------------------------------------------------


@pytest.mark.parametrize("lower_matches_by", ["username", "display name"])
async def test_a_tie_between_members_goes_to_the_lower_user_id(
    session: AsyncSession, second_household: int, tok: str, lower_matches_by: str
) -> None:
    """One member's username is another's display name: the lower id wins,
    whichever of the two fields it matched by. A non-member of A with that
    name and the lowest id of all is out of the running, and the lower member
    is rewritten after the higher one is made, so a scan in storage order
    meets it last."""
    key = f"tie-{tok}"
    outsider = await _user(session, second_household, display_name=key)
    if lower_matches_by == "username":
        lower = await _user(session, A, username=key)
        higher = await _user(session, A, display_name=key.upper())
    else:
        lower = await _user(session, A, display_name=key.upper())
        higher = await _user(session, A, username=key)
    await session.execute(update(User).where(User.id == lower).values(password_hash="y"))
    await session.commit()
    assert outsider < lower < higher

    user = await _match_user(_in(session, A), key)

    assert user is not None and user.id == lower


async def test_an_address_two_members_forward_from_goes_to_the_lower_user_id(
    session: AsyncSession, second_household: int, tok: str
) -> None:
    """Three users forward from one address: a twin in B only (the lowest id)
    and two members of A. In A the lower member wins, though it is rewritten
    after the other is made; in B, the twin."""
    b = second_household
    address = f"shared-{tok}@example.com"
    twin = await _user(session, b, forward=(address,))
    lower = await _user(session, A, forward=(address,))
    await _user(session, A, forward=(address.upper(),))
    await session.execute(update(User).where(User.id == lower).values(password_hash="y"))
    await session.commit()

    assert await match_user_by_email(_in(session, A), address) == lower
    assert await match_user_by_email(_in(session, b), f"  {address.upper()} ") == twin
    assert await resolve_sender_owner(_in(session, A), address) == lower


# --- email: addresses and sender ownership ------------------------------------


async def test_an_address_only_another_household_forwards_from_matches_no_one(
    session: AsyncSession, second_household: int, tok: str
) -> None:
    b = second_household
    b_address, a_address = f"b-{tok}@example.com", f"a-{tok}@example.com"
    theirs = await _user(session, b, display_name=f"Theirs {tok}", forward=(b_address,))
    ours = await _user(session, A, display_name=f"Ours {tok}", forward=(a_address,))

    assert await match_user_by_email(_in(session, A), b_address) is None
    assert await match_user_by_email(_in(session, A), a_address) == ours
    assert await match_user_by_email(_in(session, b), b_address) == theirs
    assert await resolve_recipient_from_email(_in(session, A), [b_address]) is None
    assert await resolve_recipient_hint(_in(session, A), [b_address]) is None
    assert await resolve_recipient_hint(_in(session, A), [b_address, a_address]) == f"Ours {tok}"
    assert await _recipients_of(session, theirs) == []


async def test_a_sender_belongs_to_a_member_of_the_messages_household_only(
    session: AsyncSession, second_household: int, tok: str
) -> None:
    """The household passed in decides, not the one the session works in: the
    email poll will route each message before it resolves the owner."""
    b = second_household
    b_address, a_address = f"b-{tok}@example.com", f"a-{tok}@example.com"
    theirs = await _user(session, b, forward=(b_address,))
    ours = await _user(session, A, forward=(a_address,))

    assert await resolve_sender_owner(_in(session, A), b_address) is None
    assert await resolve_sender_owner(_in(session, A), a_address) == ours
    assert await resolve_sender_owner(_in(session, b), b_address, household_id=A) is None
    assert await resolve_sender_owner(_in(session, A), b_address, household_id=b) == theirs
    assert await resolve_sender_owner(_in(session, b), a_address, household_id=A) == ours


async def test_the_default_owner_owns_mail_only_in_a_household_they_are_in(
    session: AsyncSession, second_household: int, tok: str
) -> None:
    b = second_household
    username = f"default-{tok}"
    default = await _user(session, b, username=username)

    owner_in_a = await resolve_sender_owner(
        _in(session, A), "stranger@example.com", default_owner_username=username
    )
    owner_in_b = await resolve_sender_owner(
        _in(session, b), "stranger@example.com", default_owner_username=username
    )

    assert (owner_in_a, owner_in_b) == (None, default)


# --- the three tiers of recipient resolution, each in the household ----------


async def _document(session: AsyncSession, **fields: Any) -> Document:
    """A document of A that extraction has not run on yet."""
    marker = uuid.uuid4().hex
    document = Document(
        household_id=A,
        sha256=hashlib.sha256(marker.encode()).hexdigest(),
        mime_type="application/pdf",
        source=DocumentSource.UPLOAD,
        original_filename=f"{marker}.pdf",
        ocr_text="Factuur",
        **fields,
    )
    session.add(document)
    await session.commit()
    return document


async def _extracted_recipient(
    session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    document: Document,
    **metadata: Any,
) -> tuple[int, int | None, int] | None:
    """Run extraction on ``document`` in A with ``metadata``; the recipient it set."""

    async def no_labels(*args: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(apply_module, "label_and_apply", no_labels)
    # No tags: merging them reads ``document.tags``, which this session never loaded.
    patch_extract(monkeypatch, make_outcome(make_metadata(tags=[], **metadata)))
    await apply_extraction(_in(session, A), document, SETTINGS)
    recipient_id = await session.scalar(
        select(Document.recipient_id).where(Document.id == document.id)
    )
    if recipient_id is None:
        return None
    return _where(await session.get(Recipient, recipient_id))


@pytest.fixture
async def m_and_twin(
    session: AsyncSession, second_household: int, tok: str
) -> tuple[int, int, int, str]:
    """``(M, twin, M's recipient in B, the address both forward from)``.

    The twin (B only) is made first and shares M's display name and address.
    M's recipient in B is made before any in A, so it has the lower id.
    """
    b = second_household
    name, address = f"Member {tok}", f"member-{tok}@example.com"
    twin = await _user(session, b, display_name=name, forward=(address,))
    m = await _user(session, A, b, display_name=name, forward=(address,))
    in_b = await _recipient(session, b, name, m)
    return m, twin, in_b, address


async def test_tier_1_a_stated_name_resolves_among_the_households_members(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch, m_and_twin: tuple[int, int, int, str]
) -> None:
    m, _, in_b, _ = m_and_twin
    name = (await _load_user(session, m)).display_name

    found = await _extracted_recipient(
        session, monkeypatch, await _document(session), recipient_name=name, confidence="low"
    )

    assert found is not None
    assert found[:2] == (A, m)
    assert found[2] != in_b


async def test_tier_1_a_name_only_a_non_member_holds_is_not_assigned(
    session: AsyncSession, second_household: int, monkeypatch: pytest.MonkeyPatch, tok: str
) -> None:
    """Unsure, the name is dropped; there is no To: and no uploader to fall back to."""
    outsider = await _user(session, second_household, username=f"only-b-{tok}")

    found = await _extracted_recipient(
        session,
        monkeypatch,
        await _document(session),
        recipient_name=f"only-b-{tok}",
        confidence="low",
    )

    assert found is None
    assert await _recipients_of(session, outsider) == []


async def test_tier_2_the_to_address_resolves_among_the_households_members(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch, m_and_twin: tuple[int, int, int, str]
) -> None:
    m, twin, in_b, address = m_and_twin

    found = await _extracted_recipient(
        session,
        monkeypatch,
        await _document(session, extra={"email_to": [address]}),
        recipient_name=None,
    )

    assert found is not None
    assert found[:2] == (A, m)
    assert found[2] != in_b
    assert await _recipients_of(session, twin) == []


async def test_tier_2_an_address_only_a_non_member_forwards_from_is_not_used(
    session: AsyncSession, second_household: int, monkeypatch: pytest.MonkeyPatch, tok: str
) -> None:
    address = f"only-b-{tok}@example.com"
    outsider = await _user(session, second_household, forward=(address,))

    found = await _extracted_recipient(
        session,
        monkeypatch,
        await _document(session, extra={"email_to": [address]}),
        recipient_name=None,
    )

    assert found is None
    assert await _recipients_of(session, outsider) == []


async def test_tier_3_the_uploader_gets_their_recipient_in_the_documents_household(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch, m_and_twin: tuple[int, int, int, str]
) -> None:
    m, _, in_b, _ = m_and_twin

    found = await _extracted_recipient(
        session, monkeypatch, await _document(session, uploader_id=m), recipient_name=None
    )

    assert found is not None
    assert found[:2] == (A, m)
    assert found[2] != in_b


async def test_tier_3_an_uploader_who_is_not_a_member_gets_no_recipient(
    session: AsyncSession, second_household: int, monkeypatch: pytest.MonkeyPatch, tok: str
) -> None:
    """A former member (here: a user of B only) uploaded the document: nothing
    is made for them in A, and the recipient stays unset."""
    former = await _user(session, second_household, display_name=f"Former {tok}")

    found = await _extracted_recipient(
        session, monkeypatch, await _document(session, uploader_id=former), recipient_name=None
    )

    assert found is None
    assert await _recipients_of(session, former) == []
