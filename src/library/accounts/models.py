"""The ``account_tokens`` table (migration 0080, docs/accounts.md §1.2).

Not a household table: a token belongs to a user account, which can be in
several households or none.
"""

import enum
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from library.models import Base


class TokenPurpose(enum.StrEnum):
    """What a token lets its holder do, once."""

    VERIFY_EMAIL = "verify_email"
    RESET_PASSWORD = "reset_password"


class AccountToken(Base):
    """A single-use, expiring token mailed to an account's email.

    The mail carries the token; the row keeps only its SHA-256 hex digest.
    ``email`` is the address it was sent to: a verification counts only while
    the account still has that address.
    """

    __tablename__ = "account_tokens"
    __table_args__ = (
        CheckConstraint(
            "purpose IN ('verify_email', 'reset_password')",
            name="purpose",
        ),
        Index("ix_account_tokens_user_id_purpose", "user_id", "purpose"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    purpose: Mapped[str] = mapped_column(String(32))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str] = mapped_column(String(254))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SignupAttempt(Base):
    """One signup that passed its proof of work, for the daily limits (migration 0081).

    ``client_hash`` is an HMAC of the client's address, keyed with the ALTCHA
    secret, so the table holds no address; ``email_domain`` is the part after
    the ``@``. Rows older than two days are deleted by the purge job.
    """

    __tablename__ = "signup_attempts"
    __table_args__ = (
        Index("ix_signup_attempts_created_at", "created_at"),
        Index("ix_signup_attempts_client_hash_created_at", "client_hash", "created_at"),
        Index("ix_signup_attempts_email_domain_created_at", "email_domain", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    client_hash: Mapped[str] = mapped_column(String(64))
    email_domain: Mapped[str] = mapped_column(String(253))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UsedChallenge(Base):
    """An ALTCHA challenge already spent on a signup: a replay is refused (migration 0081)."""

    __tablename__ = "altcha_used_challenges"

    challenge: Mapped[str] = mapped_column(String(128), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
