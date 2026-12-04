"""Rate limits on the account routes (docs/accounts.md §1.5).

They use the process's sliding-window limiter (``library.auth.ratelimit``),
so the same single-process note applies: one api process holds every counter.

- **Per client**, on every anonymous account route: over the limit the route
  answers 429 with ``Retry-After``, before it reads the body's email or token.
- **Per address**, on the two routes that send mail to an address someone
  else typed (resend and forgot-password): over the limit the mail is
  dropped and the answer stays the same 202, so the limit says nothing about
  whether the address has an account, and nobody can flood a stranger's
  inbox.
- **Per account**, on a password change: wrong current passwords are counted,
  so a stolen session cannot guess the password it would need.
- **Per household and per address**, on making an invite: over either the
  route answers 429 before the invite exists, so the inviter knows no mail
  went.
"""

import enum
import hashlib
from typing import NamedTuple

from library.auth.ratelimit import limiter


class Limit(NamedTuple):
    requests: int
    window_seconds: float


class AccountRoute(enum.StrEnum):
    """The anonymous account routes, each with its own per-client bucket."""

    VERIFY_EMAIL = "verify-email"
    RESEND_VERIFICATION = "resend-verification"
    FORGOT_PASSWORD = "forgot-password"
    RESET_PASSWORD = "reset-password"
    SIGNUP_CHALLENGE = "signup-challenge"
    SIGNUP = "signup"


CLIENT_LIMITS: dict[AccountRoute, Limit] = {
    AccountRoute.VERIFY_EMAIL: Limit(20, 15 * 60),
    AccountRoute.RESEND_VERIFICATION: Limit(5, 60 * 60),
    AccountRoute.FORGOT_PASSWORD: Limit(5, 60 * 60),
    AccountRoute.RESET_PASSWORD: Limit(20, 15 * 60),
    AccountRoute.SIGNUP_CHALLENGE: Limit(30, 15 * 60),
    AccountRoute.SIGNUP: Limit(10, 60 * 60),
}

#: Mails to one address per hour, per kind of mail.
ADDRESS_LIMIT: Limit = Limit(3, 60 * 60)

#: Invites one household may make in a day: invite mail must not be a relay.
INVITES_PER_HOUSEHOLD: Limit = Limit(20, 24 * 60 * 60)

#: Invites to one address in a day, from every household together.
INVITES_PER_ADDRESS: Limit = Limit(3, 24 * 60 * 60)

#: Wrong signup passwords on one verification link before it is refused for a while:
#: the link alone must not allow unlimited guessing (docs/accounts.md §1.7).
VERIFY_PASSWORD_FAILURES: Limit = Limit(5, 60 * 60)

#: Wrong current passwords per account in 15 minutes before a change is refused.
PASSWORD_CHANGE_FAILURES: Limit = Limit(5, 15 * 60)


def client_wait(route: AccountRoute, client: str) -> int:
    """Count a request from ``client``; seconds to wait, 0 when it may go ahead."""
    limit = CLIENT_LIMITS[route]
    return limiter.hit(f"account-{route}", client, limit.requests, limit.window_seconds)


def address_allows(kind: str, email: str) -> bool:
    """Count a mail of ``kind`` to ``email``; ``False`` when that address has had enough."""
    return (
        limiter.hit(
            f"account-address-{kind}", email, ADDRESS_LIMIT.requests, ADDRESS_LIMIT.window_seconds
        )
        == 0
    )


def password_change_wait(user_id: int) -> int:
    """Seconds this account must wait before another password change; 0 when it may try."""
    limit = PASSWORD_CHANGE_FAILURES
    return limiter.retry_after(
        "account-password-change", str(user_id), limit.requests, limit.window_seconds
    )


def count_password_change_failure(user_id: int) -> None:
    """Count a wrong current password on ``user_id``'s password change."""
    limiter.record("account-password-change", str(user_id), PASSWORD_CHANGE_FAILURES.window_seconds)


def _link_key(token: str) -> str:
    # The digest, so the limiter's memory holds no working link.
    return hashlib.sha256(token.encode()).hexdigest()


def verify_password_wait(token: str) -> int:
    """Seconds before this link may be tried with a password again; 0 when it may."""
    limit = VERIFY_PASSWORD_FAILURES
    return limiter.retry_after(
        "account-verify-password", _link_key(token), limit.requests, limit.window_seconds
    )


def count_verify_password_failure(token: str) -> None:
    """Count a missing or wrong signup password tried with this verification link."""
    limiter.record(
        "account-verify-password", _link_key(token), VERIFY_PASSWORD_FAILURES.window_seconds
    )


def invite_wait(household_id: int, email: str) -> int:
    """Count an invite from ``household_id`` to ``email``; seconds to wait, 0 when it
    may be made. Checked before the invite exists, so a refused one is never made
    and never mailed; only an allowed one is counted."""
    household, address = str(household_id), email.casefold()
    wait = max(
        limiter.retry_after(
            "account-invite-household",
            household,
            INVITES_PER_HOUSEHOLD.requests,
            INVITES_PER_HOUSEHOLD.window_seconds,
        ),
        limiter.retry_after(
            "account-invite-address",
            address,
            INVITES_PER_ADDRESS.requests,
            INVITES_PER_ADDRESS.window_seconds,
        ),
    )
    if wait == 0:
        limiter.record("account-invite-household", household, INVITES_PER_HOUSEHOLD.window_seconds)
        limiter.record("account-invite-address", address, INVITES_PER_ADDRESS.window_seconds)
    return wait
