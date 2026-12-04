"""Which household a mailed-in message belongs to: its plus-address (docs/ingestion.md).

Every household has its own address on the dropbox: ``local+<token>@domain``,
where ``local@domain`` is ``LIBRARY_EMAIL_ADDRESS`` and ``<token>`` is 128
random bits in 26 base32 characters. The token is the only thing that picks a
household. ``From:`` never does: anyone can write any ``From:``.

The recipients are read from the headers the receiving server wrote first,
``Delivered-To``, then ``X-Original-To``, and only then from ``To:`` and
``Cc:``, which the sender wrote. The first of those that names a household's
address on the dropbox decides, so a message delivered to one household's
address cannot pick another by naming it in ``To:``. Two different tokens
there, or the bare dropbox beside a token, make the message ambiguous, and it
is rejected rather than guessed. A header naming only the bare dropbox does
not decide: some servers write the delivered address with its ``+tag``
stripped, so the next header is read. Bare in every header, it has no token.

This module is the pure half: parsing addresses, making and hashing tokens.
``library.households.email_in`` keeps them in the database and resolves a
token to its household.
"""

import base64
import hashlib
import secrets
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from email.utils import getaddresses
from enum import StrEnum
from typing import Protocol

#: A token is this many random bytes: 128 bits.
TOKEN_BYTES: int = 16
#: ... which base32 writes in this many characters, padding dropped.
TOKEN_LENGTH: int = 26

#: The headers read for the recipients, in order; the first group that names
#: a household's address on the dropbox decides (one naming only the bare
#: dropbox does not). The first two are the receiving
#: server's, the last the sender's.
RECIPIENT_HEADERS: tuple[tuple[str, ...], ...] = (
    ("Delivered-To",),
    ("X-Original-To",),
    ("To", "Cc"),
)


class Rejection(StrEnum):
    """Why a message was not routed to any household. Logged; never the address."""

    NOT_ADDRESSED = "not_addressed"  # no recipient on the dropbox at all
    NO_TOKEN = "no_token"  # the dropbox's bare address, with no household's token
    AMBIGUOUS = "ambiguous"  # two households' tokens in the deciding header
    UNKNOWN_TOKEN = "unknown_token"  # no household has this token, or it expired
    HOUSEHOLD_CLOSED = "household_closed"  # the household is being erased


@dataclass(frozen=True, slots=True)
class Dropbox:
    """The dropbox's base address, ``local@domain``, lowercased."""

    local: str
    domain: str

    @classmethod
    def parse(cls, address: str) -> "Dropbox":
        """``LIBRARY_EMAIL_ADDRESS``: a plain address, without a ``+`` tag."""
        local, at, domain = address.strip().lower().rpartition("@")
        if not at or not local or not domain or "+" in local:
            raise ValueError(
                "LIBRARY_EMAIL_ADDRESS must be the dropbox's plain address, local@domain, "
                "without a +tag"
            )
        return cls(local, domain)

    def address_for(self, token: str) -> str:
        """The household's own address for ``token``."""
        return f"{self.local}+{token}@{self.domain}"

    def tag_of(self, address: str) -> str | None:
        """The ``+tag`` of ``address`` when it is on this dropbox.

        ``""`` for the bare address, ``None`` for an address elsewhere.
        """
        local, at, domain = address.strip().lower().rpartition("@")
        if not at or domain != self.domain:
            return None
        base, plus, tag = local.partition("+")
        if base != self.local:
            return None
        return tag if plus else ""


class HeaderSource(Protocol):
    """What :func:`addressed_tag` reads of a message: ``email.message.Message.get_all``."""

    def get_all(self, name: str) -> Sequence[str] | None: ...


@dataclass(frozen=True, slots=True)
class Addressed:
    """The tag a message was delivered to, or why there is none to route by."""

    tag: str | None
    rejection: Rejection | None
    header: str | None  # the header group that decided, for the log


def new_token() -> str:
    """128 random bits as 26 lowercase base32 characters."""
    token = base64.b32encode(secrets.token_bytes(TOKEN_BYTES)).decode().rstrip("=").lower()
    assert len(token) == TOKEN_LENGTH
    return token


def token_hash(tag: str) -> str:
    """The stored form of a token: what a lookup compares, never the token itself."""
    return hashlib.sha256(tag.strip().lower().encode()).hexdigest()


def _addresses(values: Iterable[str]) -> list[str]:
    return [address for _, address in getaddresses([str(value) for value in values]) if address]


def addressed_tag(headers: HeaderSource, dropbox: Dropbox) -> Addressed:
    """The tag the message was delivered to, read as the module docstring says."""
    first_bare: str | None = None
    for group in RECIPIENT_HEADERS:
        values: list[str] = []
        for name in group:
            values += headers.get_all(name) or []
        tags = {tag for tag in (dropbox.tag_of(a) for a in _addresses(values)) if tag is not None}
        if not tags:
            continue
        label = "+".join(group)
        if tags == {""}:
            # The bare dropbox alone: perhaps the server stripped the tag here.
            first_bare = first_bare or label
            continue
        if len(tags) > 1:
            return Addressed(None, Rejection.AMBIGUOUS, label)
        [tag] = tags
        return Addressed(tag, None, label)
    if first_bare is not None:
        return Addressed(None, Rejection.NO_TOKEN, first_bare)
    return Addressed(None, Rejection.NOT_ADDRESSED, None)
