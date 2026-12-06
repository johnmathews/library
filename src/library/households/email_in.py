"""A household's mail-in address and the senders it takes mail from (migration 0061).

The address is the dropbox's, ``LIBRARY_EMAIL_ADDRESS``, with the household's
token as its ``+tag`` (``library.email_routing``). The token is stored twice:
as a hash, which is what an incoming message is looked up by, and encrypted
with ``LIBRARY_SECRET_KEY`` (``library.secret_box``), so the household's
members can be shown their address again. Without the key no token can be
made or shown, and the mail-in address stays blank.

Rotating makes a new token and keeps the old one working for
:data:`GRACE`, so mail already on its way still arrives.

The senders are the household's allowlist, and it denies by default: a message
from anyone else is held for review in the household as ``sender_unknown``.
``LIBRARY_EMAIL_ALLOWED_SENDERS``, the instance-wide list from before, still
counts for the operator's household (``LIBRARY_EMAIL_HOUSEHOLD_ID``) alone, for
one release; ``library household import-email-senders`` moves it.

Every function here names its household rather than leave it to row-level
security: the mail poll runs on the system role, which sees every household's
rows.
"""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from library import email_routing, secret_box
from library.config import Settings
from library.models import (
    EmailTokenState,
    Household,
    HouseholdEmailSender,
    HouseholdEmailToken,
    HouseholdMembership,
    HouseholdRole,
    User,
)
from library.tenancy import lock_in_household

#: How long a rotated-out token still routes mail.
GRACE: timedelta = timedelta(days=7)

#: At most this many allowed senders per household.
MAX_SENDERS: int = 100

#: ``pg_advisory_xact_lock(TOKEN_LOCK_KEY, household)``: two rotations of one
#: household's token take turns, so it never has two active tokens.
TOKEN_LOCK_KEY: int = 0x4C49_4245  # "LIBE"

#: A tag ``--adopt`` takes: the ``+tag`` of an address in use before
#: households, lowercased; what a mail provider allows after the ``+``.
ADOPTABLE_TAG: re.Pattern[str] = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class TagInUse(Exception):
    """The tag to adopt is another household's address already."""


class TooManySenders(Exception):
    """Importing the env list would take the household past :data:`MAX_SENDERS`."""


@dataclass(frozen=True, slots=True)
class MailIn:
    """What a household's members see of its mail-in set-up (contract C6)."""

    enabled: bool
    address: str | None
    previous_address_until: datetime | None
    senders: list[str]


@dataclass(frozen=True, slots=True)
class TokenOwner:
    """The household a token routes to, and whether it can take mail now."""

    household_id: int
    closed: bool  # being erased
    token_id: int  # the token's row, which the routing log names instead of the tag


logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def _token_of(settings: Settings, active: HouseholdEmailToken) -> str | None:
    """The active token in clear, or ``None`` when this key did not make it.

    An unreadable token is no address: mail sent to it still routes by its
    hash, but nobody can be shown it. That happens when ``LIBRARY_SECRET_KEY``
    changed and the tokens were not issued again (docs/deployment.md §1.7.6).
    """
    token = secret_box.decrypt(settings, active.ciphertext)
    if token is None:
        logger.warning(
            "household %s has a mail-in address this LIBRARY_SECRET_KEY cannot read, so it "
            "shows none; a household admin's Get a new address on the Email-in tab issues "
            "one (docs/deployment.md §1.7.6)",
            active.household_id,
        )
    return token


async def _active(session: AsyncSession, household_id: int) -> HouseholdEmailToken | None:
    return await session.scalar(
        select(HouseholdEmailToken).where(
            HouseholdEmailToken.household_id == household_id,
            HouseholdEmailToken.state == EmailTokenState.ACTIVE,
        )
    )


async def has_address(session: AsyncSession, household_id: int) -> bool:
    """Whether the household has an active token: an address mail reaches it at."""
    return await _active(session, household_id) is not None


async def _store_token(
    session: AsyncSession, household_id: int, token: str, settings: Settings
) -> None:
    session.add(
        HouseholdEmailToken(
            household_id=household_id,
            token_hash=email_routing.token_hash(token),
            ciphertext=secret_box.encrypt(settings, token),
            state=EmailTokenState.ACTIVE,
        )
    )
    await session.flush()


async def ensure_token(session: AsyncSession, household_id: int, settings: Settings) -> None:
    """Give the household a token when it has none. The caller commits.

    Does nothing for the public demo's household (``households.is_demo``):
    strangers use it, so it has no address for anyone to mail, and its
    members read a null one.

    Raises ``secret_box.SecretKeyMissing`` without ``LIBRARY_SECRET_KEY``.
    """
    if await session.scalar(select(Household.is_demo).where(Household.id == household_id)):
        return
    if settings.secret_key is None:
        raise secret_box.SecretKeyMissing()
    await lock_in_household(session, TOKEN_LOCK_KEY, household_id=household_id)
    if await _active(session, household_id) is None:
        await _store_token(session, household_id, email_routing.new_token(), settings)


async def rotate_token(
    session: AsyncSession,
    household_id: int,
    settings: Settings,
    *,
    adopt: str | None = None,
    now: datetime | None = None,
) -> None:
    """A new token for the household; the old one works for :data:`GRACE` more.

    ``adopt`` stores that tag instead of a new random one: how the operator's
    household keeps the dropbox's plus-address it had before households.
    Tokens past their grace stay, routing nothing (:func:`owner_of`): held
    mail routed by one is still the household's to ingest
    (:func:`token_hashes`), and its tag stays the household's, so no other
    household adopts it. The caller commits.
    """
    if settings.secret_key is None:
        raise secret_box.SecretKeyMissing()
    moment = now or _now()
    await lock_in_household(session, TOKEN_LOCK_KEY, household_id=household_id)
    await session.execute(
        update(HouseholdEmailToken)
        .where(
            HouseholdEmailToken.household_id == household_id,
            HouseholdEmailToken.state == EmailTokenState.ACTIVE,
        )
        .values(state=EmailTokenState.GRACE, grace_until=moment + GRACE)
    )
    if adopt is None:
        token = email_routing.new_token()
    else:
        token = adopt.strip().lower()
        if not ADOPTABLE_TAG.match(token):
            raise ValueError(
                "a tag to adopt is 1 to 64 letters, digits, dots, hyphens or underscores, "
                "starting with a letter or digit"
            )
        holder = await tag_holder(session, token)
        if holder is not None and holder != household_id:
            raise TagInUse(f"that tag is household {holder}'s address")
        # Adopting the household's own tag again: it becomes the active one.
        await session.execute(
            delete(HouseholdEmailToken).where(
                HouseholdEmailToken.household_id == household_id,
                HouseholdEmailToken.token_hash == email_routing.token_hash(token),
            )
        )
    await _store_token(session, household_id, token, settings)


async def tag_holder(session: AsyncSession, tag: str) -> int | None:
    """The household holding ``tag``, in any state, or ``None``."""
    return await session.scalar(
        select(HouseholdEmailToken.household_id).where(
            HouseholdEmailToken.token_hash == email_routing.token_hash(tag)
        )
    )


async def address_of(session: AsyncSession, household_id: int, settings: Settings) -> str | None:
    """The household's address now, or ``None`` without one or without the key or dropbox."""
    if settings.email_address is None or settings.secret_key is None:
        return None
    active = await _active(session, household_id)
    if active is None:
        return None
    token = _token_of(settings, active)
    if token is None:
        return None
    return email_routing.Dropbox.parse(settings.email_address).address_for(token)


async def owner_of(
    session: AsyncSession, tag: str, *, now: datetime | None = None
) -> TokenOwner | None:
    """The household ``tag`` routes to: its active token, or one still in grace."""
    moment = now or _now()
    row = (
        await session.execute(
            select(HouseholdEmailToken.household_id, Household.erasing_at, HouseholdEmailToken.id)
            .join(Household, Household.id == HouseholdEmailToken.household_id)
            .where(
                HouseholdEmailToken.token_hash == email_routing.token_hash(tag),
                (HouseholdEmailToken.state == EmailTokenState.ACTIVE)
                | (HouseholdEmailToken.grace_until > moment),
            )
        )
    ).one_or_none()
    if row is None:
        return None
    return TokenOwner(household_id=int(row[0]), closed=row[1] is not None, token_id=int(row[2]))


async def token_hashes(session: AsyncSession, household_id: int) -> frozenset[str]:
    """Every token hash the household holds, in any state, its grace past or not.

    What its held mail was routed by: ingest-anyway takes the copy of a
    message delivered to one of these, never another household's copy.
    """
    rows = await session.scalars(
        select(HouseholdEmailToken.token_hash).where(
            HouseholdEmailToken.household_id == household_id
        )
    )
    return frozenset(rows)


def enabled(settings: Settings) -> bool:
    """Mail-in works: a mailbox to poll, its address, and the key the tokens need."""
    return bool(settings.email_host and settings.email_address and settings.secret_key)


async def mail_in(
    session: AsyncSession, household_id: int, settings: Settings, *, now: datetime | None = None
) -> MailIn:
    """The household's address, when the previous one stops working, and its senders."""
    moment = now or _now()
    address: str | None = None
    previous_until: datetime | None = None
    if enabled(settings):
        assert settings.email_address is not None
        dropbox = email_routing.Dropbox.parse(settings.email_address)
        active = await _active(session, household_id)
        if active is not None:
            token = _token_of(settings, active)
            address = dropbox.address_for(token) if token is not None else None
        previous_until = await previous_address_until(session, household_id, now=moment)
    return MailIn(
        enabled(settings), address, previous_until, await stored_senders(session, household_id)
    )


async def previous_address_until(
    session: AsyncSession, household_id: int, *, now: datetime | None = None
) -> datetime | None:
    """When the household's last rotated-out address stops routing, if one still does."""
    return await session.scalar(
        select(HouseholdEmailToken.grace_until)
        .where(
            HouseholdEmailToken.household_id == household_id,
            HouseholdEmailToken.state == EmailTokenState.GRACE,
            HouseholdEmailToken.grace_until > (now or _now()),
        )
        .order_by(HouseholdEmailToken.grace_until.desc())
        .limit(1)
    )


async def stored_senders(session: AsyncSession, household_id: int) -> list[str]:
    """The household's own allowed senders, sorted."""
    rows = await session.scalars(
        select(HouseholdEmailSender.address)
        .where(HouseholdEmailSender.household_id == household_id)
        .order_by(HouseholdEmailSender.address)
    )
    return list(rows)


async def replace_senders(
    session: AsyncSession, household_id: int, senders: Sequence[str]
) -> list[str]:
    """Make ``senders`` the household's whole allowlist; return it, sorted. The caller commits."""
    wanted = sorted({sender.strip().lower() for sender in senders if sender.strip()})
    await lock_in_household(session, TOKEN_LOCK_KEY, household_id=household_id)
    await session.execute(
        delete(HouseholdEmailSender).where(HouseholdEmailSender.household_id == household_id)
    )
    session.add_all(
        HouseholdEmailSender(household_id=household_id, address=address) for address in wanted
    )
    await session.flush()
    return wanted


async def import_env_senders(
    session: AsyncSession, household_id: int, settings: Settings
) -> tuple[int, int]:
    """Add ``LIBRARY_EMAIL_ALLOWED_SENDERS`` to the household's senders: (added, total).

    Run again, it adds nothing. The caller commits. Raises
    :class:`TooManySenders` when the household would pass :data:`MAX_SENDERS`.
    """
    stored = await stored_senders(session, household_id)
    wanted = sorted(
        set(stored)
        | {sender.strip().lower() for sender in settings.email_allowed_senders if sender.strip()}
    )
    if len(wanted) > MAX_SENDERS:
        raise TooManySenders(
            f"household {household_id} would have {len(wanted)} allowed senders; "
            f"at most {MAX_SENDERS} are kept"
        )
    total = await replace_senders(session, household_id, wanted)
    return len(total) - len(stored), len(total)


async def member_addresses(session: AsyncSession, household_id: int) -> list[str]:
    """The household's members' verified email addresses, which also pass.

    Only an address the account has proved it receives mail at
    (``users.email_verified_at``, docs/accounts.md), of an active account,
    whose role in this household may file documents: a viewer's does not
    pass, as a viewer cannot upload. The self-declared forwarding addresses
    in a member's preferences never pass: anyone can type any address there.
    """
    rows = await session.scalars(
        select(func.lower(User.email))
        .join(HouseholdMembership, HouseholdMembership.user_id == User.id)
        .where(
            HouseholdMembership.household_id == household_id,
            HouseholdMembership.role != HouseholdRole.VIEWER.value,
            User.is_active.is_(True),
            User.email.is_not(None),
            User.email_verified_at.is_not(None),
        )
        .order_by(func.lower(User.email))
    )
    return [str(address) for address in rows]


async def sender_allowed(
    session: AsyncSession, household_id: int, sender: str, settings: Settings
) -> bool:
    """Whether the household takes mail from ``sender`` (its ``From:``)."""
    address = sender.strip().lower()
    if not address:
        return False
    allowed = set(await stored_senders(session, household_id))
    allowed |= set(await member_addresses(session, household_id))
    if household_id == settings.email_household_id:
        allowed |= set(settings.email_allowed_senders)
    return address in allowed
