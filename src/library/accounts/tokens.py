"""Single-use, expiring account tokens (docs/accounts.md §1.2).

- **Random:** 256 bits from ``secrets``.
- **Stored hashed:** the row keeps the SHA-256 hex digest. The raw token
  exists only in the mail and in the job's memory while it sends.
- **Found by digest:** a token is looked up by its digest, and the digest the
  row holds is then compared with :func:`hmac.compare_digest`. How long the
  lookup takes depends on the digest, which the caller cannot steer without
  the token, so timing says nothing about a token's characters.
- **Single use:** :func:`consume` sets ``used_at`` in one ``UPDATE ...
  WHERE used_at IS NULL AND expires_at > now()``, so two requests with one
  token cannot both use it.
- **Expiring:** :data:`TTL` per purpose.

Several tokens of one purpose may be open at once (a resend, or a mail job
that retried): each works until it expires or one of them is used, which
:func:`consume` follows by closing the rest.
"""

import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from library.accounts.models import AccountToken, TokenPurpose
from library.auth.service import sha256_hex
from library.models import User

#: How long each kind of token works. A reset link is a password for its
#: lifetime, so it is short (OWASP's forgot-password guidance).
TTL: dict[TokenPurpose, timedelta] = {
    TokenPurpose.VERIFY_EMAIL: timedelta(hours=24),
    TokenPurpose.RESET_PASSWORD: timedelta(hours=1),
}

#: The longest token a route accepts; a real one is 43 characters.
MAX_TOKEN_LENGTH: int = 128

_TOKEN_BYTES: int = 32


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class UsableToken:
    """What a valid token says: whose it is, what for, and the address it was sent to."""

    id: int
    user_id: int
    purpose: TokenPurpose
    email: str


async def mint(session: AsyncSession, user_id: int, purpose: TokenPurpose, email: str) -> str:
    """A new token for ``user_id``; returns the raw token. Flushes; does not commit."""
    raw = secrets.token_urlsafe(_TOKEN_BYTES)
    session.add(
        AccountToken(
            user_id=user_id,
            purpose=purpose.value,
            token_hash=sha256_hex(raw),
            email=email,
            expires_at=_now() + TTL[purpose],
        )
    )
    await session.flush()
    return raw


def _usable(row: AccountToken | None, digest: str, purpose: TokenPurpose) -> UsableToken | None:
    if (
        row is None
        or not hmac.compare_digest(row.token_hash, digest)
        or row.purpose != purpose.value
        or row.used_at is not None
        or row.expires_at <= _now()
    ):
        return None
    return UsableToken(id=row.id, user_id=row.user_id, purpose=purpose, email=row.email)


async def peek(session: AsyncSession, raw: str, purpose: TokenPurpose) -> UsableToken | None:
    """The token ``raw`` opens when it is unused, unexpired and for ``purpose``; else ``None``.

    Uses nothing: a route checks the link before it checks a new password,
    then calls :func:`consume`.
    """
    if not raw or len(raw) > MAX_TOKEN_LENGTH:
        return None
    digest = sha256_hex(raw)
    row = (
        await session.execute(select(AccountToken).where(AccountToken.token_hash == digest))
    ).scalar_one_or_none()
    return _usable(row, digest, purpose)


async def consume(session: AsyncSession, raw: str, purpose: TokenPurpose) -> UsableToken | None:
    """Use the token ``raw``, once; ``None`` when unknown, used, expired or not for ``purpose``.

    Also closes the user's other open tokens of the same purpose: one used
    link retires the rest. Flushes; does not commit, so the caller's change
    and the use of the token commit together.
    """
    if not raw or len(raw) > MAX_TOKEN_LENGTH:
        return None
    digest = sha256_hex(raw)
    owner = (
        await session.execute(select(AccountToken.user_id).where(AccountToken.token_hash == digest))
    ).scalar_one_or_none()
    if owner is None:
        return None
    # Lock the account first. Two of its links used at once would otherwise
    # each mark their own token used, then each wait on the other's row to
    # close it, and Postgres would end one in a deadlock: a 500. Locked, the
    # second waits, then finds its token closed and answers as for a used link.
    await session.execute(select(User.id).where(User.id == owner).with_for_update())
    now = _now()
    row = (
        await session.execute(
            update(AccountToken)
            .where(
                AccountToken.token_hash == digest,
                AccountToken.purpose == purpose.value,
                AccountToken.used_at.is_(None),
                AccountToken.expires_at > now,
            )
            .values(used_at=now)
            .returning(AccountToken)
        )
    ).scalar_one_or_none()
    if row is None or not hmac.compare_digest(row.token_hash, digest):
        return None
    await close_open(session, row.user_id, purpose)
    return UsableToken(id=row.id, user_id=row.user_id, purpose=purpose, email=row.email)


async def close_open(session: AsyncSession, user_id: int, purpose: TokenPurpose) -> None:
    """Delete ``user_id``'s unused tokens of ``purpose``. Flushes; does not commit."""
    await session.execute(
        delete(AccountToken).where(
            AccountToken.user_id == user_id,
            AccountToken.purpose == purpose.value,
            AccountToken.used_at.is_(None),
        )
    )
    await session.flush()
