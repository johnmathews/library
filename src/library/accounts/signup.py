"""Public signup, behind ``LIBRARY_SIGNUP_ENABLED`` (docs/accounts.md §1.7).

**The flag** is read on every request. Off, the default, every signup route
answers 404 as if it did not exist. The api refuses to start with it on while
a precondition is missing (:func:`signup_refusals`).

**A signup to a pending address replaces it.** When the address belongs to an
account from signup that is still unverified, the newest signup's password,
name and terms replace the old ones and the old links stop working; the mail
cap per address (3 an hour) limits how often. Verifying needs the signup's
password (``accounts.service.verify_email``). So someone who signed up first
with another person's address cannot have that person verify it for them.

**A signup** passes, in order:

1. the ALTCHA proof of work: a challenge this server signed, solved, not
   expired (``400``);
2. the form: an email address, a password that passes the policy and, when
   the operator has set up terms (:func:`terms_apply`), the current version
   of them accepted (``422``);
3. the challenge, recorded as spent, so a replay is refused (``400``);
4. the daily limits, counted in ``signup_attempts`` under a transaction lock:
   per client, per email domain and in all (``429``).

Then it answers the same empty ``202`` whatever the address. The password is
hashed before the answer for every signup, so the answer takes as long for a
known address as for a new one. Finding the address and creating the account
happen after the answer (:func:`complete_signup`): a new address gets an
unverified account and a verification mail, a known one an "already have an
account" mail (or, if it is a signup still unverified, the verification mail
again).

**Verifying** the email of an account from signup creates its household, with
the account as owner (:func:`create_household_on_verify`). An account from
signup cannot sign in before that, and is deleted when it stays unverified
for :data:`UNVERIFIED_TTL` (:func:`purge`).
"""

import hashlib
import hmac
import ipaddress
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import altcha
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from library import legal
from library.accounts import limits, tokens
from library.accounts.models import SignupAttempt, UsedChallenge
from library.accounts.service import is_pending_signup, on_verified, user_by_email
from library.config import Settings, get_settings
from library.households.service import MAX_HOUSEHOLD_NAME, create_household
from library.models import HouseholdMembership, User

logger = logging.getLogger(__name__)

#: How long an account from signup may stay unverified before it is deleted.
UNVERIFIED_TTL: timedelta = timedelta(days=7)

#: How long a signup attempt counts towards the daily limits, and is kept.
ATTEMPT_WINDOW: timedelta = timedelta(days=1)
ATTEMPT_RETENTION: timedelta = timedelta(days=2)

#: The transaction-scoped advisory lock every signup's limit check takes, so
#: two signups cannot both read a count under the limit.
SIGNUP_LOCK_KEY: int = 0x4C49_4253  # "LIBS"

#: The Retry-After a daily-limit 429 carries: the window rolls, so an hour is a fair guess.
LIMIT_RETRY_AFTER: int = 3600

#: The shortest ALTCHA secret the api starts with.
MIN_SECRET_LENGTH: int = 32

#: The instance-wide uniques the households contract migration drops. While one is
#: still in the catalog, a second household cannot hold the same value, and
#: signup would fail strangers in confusing ways.
GLOBAL_UNIQUES: tuple[str, ...] = (
    "uq_senders_name",
    "uq_recipients_name",
    "uq_tags_slug",
    "uq_kinds_slug",
    "uq_projects_slug",
    "uq_matters_slug",
    "facets_key",
    "uq_charts_name",
    "uq_documents_sha256",
    "uq_documents_paperless_id",
    "ix_held_emails_message_id_held",
)


class SignupError(Exception):
    """A signup Library refuses; the message is for the person signing up."""


class ProofOfWorkError(SignupError):
    """The ALTCHA payload is missing, malformed, wrong, expired or already used."""

    def __init__(self) -> None:
        super().__init__(
            "The check that this is a person did not pass, or has expired. "
            "Wait for the check to finish, then send the form again."
        )


class SignupLimitError(SignupError):
    """A daily signup limit is reached."""

    def __init__(self) -> None:
        super().__init__("Too many accounts were created today. Try again tomorrow.")


def _now() -> datetime:
    return datetime.now(UTC)


def _secret(settings: Settings) -> str:
    secret = settings.altcha_hmac_secret
    if secret is None:
        raise RuntimeError("LIBRARY_ALTCHA_HMAC_SECRET is not set")
    return secret.get_secret_value()


# ------------------------------------------------------------------ startup


def static_refusals(settings: Settings) -> list[str]:
    """Why signup may not be on, from the settings alone."""
    refusals: list[str] = []
    if settings.mail_transport == "disabled":
        refusals.append("mail is disabled (LIBRARY_MAIL_TRANSPORT), so nobody could verify")
    secret = settings.altcha_hmac_secret
    if secret is None or len(secret.get_secret_value()) < MIN_SECRET_LENGTH:
        refusals.append(
            f"LIBRARY_ALTCHA_HMAC_SECRET is missing or shorter than {MIN_SECRET_LENGTH} characters"
        )
    if not settings.trusted_client_ip_header or not settings.trusted_proxy_cidrs:
        # Behind the proxy every signup would come from one address and share
        # one daily budget: a handful of strangers would close signup for all.
        refusals.append(
            "the client address is not known behind the proxy "
            "(LIBRARY_TRUSTED_CLIENT_IP_HEADER and LIBRARY_TRUSTED_PROXY_CIDRS)"
        )
    cookies = insecure_cookie_refusal(settings)
    if cookies is not None:
        refusals.append(cookies)
    refusals.extend(legal_refusals(settings))
    return refusals


def terms_apply(settings: Settings) -> bool:
    """Whether a signup must accept terms: any of the three legal settings is set.

    The owner decided on 2026-12-05 that signup may open without terms or a
    privacy notice (docs/accounts.md §1.8, ADR 0001). So with none of
    ``LIBRARY_SIGNUP_TERMS_VERSION``, ``LIBRARY_TERMS_PATH`` and
    ``LIBRARY_PRIVACY_PATH`` set, a signup accepts nothing and its account
    records no terms version. Any one of them set means the operator meant to
    have terms, and then all three must work (:func:`legal_refusals`).
    """
    return bool(
        settings.signup_terms_version
        or settings.terms_path is not None
        or settings.privacy_path is not None
    )


def legal_refusals(settings: Settings) -> list[str]:
    """Why the legal settings stop signup: none when none is set, else what is missing.

    Half set refuses, so a typo or a forgotten line cannot quietly open signup
    without the terms the operator meant to have.
    """
    if not terms_apply(settings):
        return []
    refusals: list[str] = []
    if not settings.signup_terms_version:
        refusals.append(
            "LIBRARY_SIGNUP_TERMS_VERSION is not set, but a legal page is "
            "(set all three legal settings, or none)"
        )
        return refusals
    unset = [
        f"LIBRARY_{page.value.upper()}_PATH"
        for page in legal.LegalPage
        if legal.path_of(page, settings) is None
    ]
    if unset:
        refusals.append(
            f"{' and '.join(unset)} {'is' if len(unset) == 1 else 'are'} not set, "
            "but LIBRARY_SIGNUP_TERMS_VERSION is "
            "(set all three legal settings, or none)"
        )
    unreadable = [
        f"LIBRARY_{page.value.upper()}_PATH"
        for page in legal.LegalPage
        if legal.path_of(page, settings) is not None and legal.load(page, settings) is None
    ]
    if unreadable:
        refusals.append(f"the terms and privacy pages cannot be read ({', '.join(unreadable)})")
    return refusals


def is_local_origin(base_url: str | None) -> bool:
    """Whether ``base_url``'s host is ``localhost`` or a loopback address."""
    host = urlsplit(base_url).hostname if base_url else None
    if host is None:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def insecure_cookie_refusal(settings: Settings) -> str | None:
    """Why signup may not run on these cookies, or ``None``.

    Signup puts sessions and passwords on the public internet, so its cookies
    must be ``Secure``. A local test stack talks plain HTTP: there
    ``LIBRARY_SIGNUP_ALLOW_INSECURE_COOKIES`` lifts this one refusal, but only
    while ``LIBRARY_PUBLIC_BASE_URL`` names this machine, so the flag left in
    a real ``.env`` opens nothing.
    """
    if settings.cookie_secure:
        return None
    if not settings.signup_allow_insecure_cookies:
        return "LIBRARY_COOKIE_SECURE is off, so sessions would travel without TLS"
    if not is_local_origin(settings.public_base_url):
        return (
            "LIBRARY_COOKIE_SECURE is off and LIBRARY_SIGNUP_ALLOW_INSECURE_COOKIES is for "
            "local test stacks only, but LIBRARY_PUBLIC_BASE_URL does not name localhost"
        )
    return None


async def catalog_refusals(session: AsyncSession) -> list[str]:
    """Why signup may not be on, from the database: a global unique still there."""
    present = (
        (
            await session.execute(
                text(
                    "SELECT relname FROM pg_class WHERE relname = ANY(:names) "
                    "AND relnamespace = CAST(current_schema() AS regnamespace) "
                    "UNION SELECT conname FROM pg_constraint WHERE conname = ANY(:names) "
                    "ORDER BY 1"
                ),
                {"names": list(GLOBAL_UNIQUES)},
            )
        )
        .scalars()
        .all()
    )
    return [f"the instance-wide unique {name} is still in the database" for name in present]


async def signup_refusals(settings: Settings, session: AsyncSession) -> list[str]:
    """Every reason signup may not be turned on; empty when it may."""
    return static_refusals(settings) + await catalog_refusals(session)


class SignupRefusedError(RuntimeError):
    """``LIBRARY_SIGNUP_ENABLED`` is on while a precondition is missing."""


async def check_signup_or_refuse(settings: Settings) -> None:
    """At startup: with signup on, refuse to start while a precondition is missing."""
    if not settings.signup_enabled:
        return
    from library.tenancy import no_household_session

    async with no_household_session() as session:
        refusals = await signup_refusals(settings, session)
    if refusals:
        message = "LIBRARY_SIGNUP_ENABLED is on, but " + "; ".join(refusals) + "."
        logger.critical("%s", message)
        raise SignupRefusedError(message)
    if settings.mail_transport == "memory":
        logger.warning("signup is on with LIBRARY_MAIL_TRANSPORT=memory: no mail leaves this host")
    if not settings.cookie_secure:
        logger.warning(
            "signup is on with LIBRARY_COOKIE_SECURE off (LIBRARY_SIGNUP_ALLOW_INSECURE_COOKIES): "
            "a local test stack only"
        )


# ------------------------------------------------------------- proof of work


def new_challenge(settings: Settings | None = None) -> dict[str, object]:
    """A signed ALTCHA challenge, as the widget's ``challengeurl`` expects."""
    settings = settings or get_settings()
    challenge = altcha.create_challenge_v1(
        altcha.ChallengeOptionsV1(
            hmac_key=_secret(settings),
            max_number=settings.altcha_max_number,
            expires=_now() + timedelta(seconds=settings.altcha_challenge_ttl_seconds),
        )
    )
    return dict(challenge.to_dict())


@dataclass(frozen=True)
class Proof:
    """A verified proof of work: its challenge, and until when it was valid."""

    challenge: str
    expires_at: datetime


def verify_proof(payload: str, settings: Settings | None = None) -> Proof:
    """Check an ALTCHA payload (base64 JSON); raises :class:`ProofOfWorkError`."""
    settings = settings or get_settings()
    try:
        ok, _ = altcha.verify_solution_v1(payload, _secret(settings), check_expires=True)
        parsed = altcha.PayloadV1.from_base64(payload) if ok else None
    except Exception:
        raise ProofOfWorkError() from None
    if not ok or parsed is None:
        raise ProofOfWorkError()
    # The expiry is signed into the salt (``...?expires=<unix>&``). Every
    # challenge this server issues has one; keep the spent challenge until
    # then, so a replay is refused for as long as the challenge works.
    expires: datetime | None = None
    salt = str(parsed.salt)
    if "?" in salt:
        for part in salt.split("?", 1)[1].split("&"):
            key, _, value = part.partition("=")
            if key == "expires" and value.isdigit():
                expires = datetime.fromtimestamp(int(value), UTC)
    if expires is None:
        raise ProofOfWorkError()
    return Proof(challenge=str(parsed.challenge), expires_at=expires)


async def spend(session: AsyncSession, proof: Proof) -> None:
    """Record ``proof``'s challenge as used; :class:`ProofOfWorkError` if it was already.

    Flushes inside a savepoint, so a replay leaves the caller's transaction usable.
    """
    try:
        async with session.begin_nested():
            session.add(UsedChallenge(challenge=proof.challenge, expires_at=proof.expires_at))
            await session.flush()
    except IntegrityError:
        raise ProofOfWorkError() from None


# --------------------------------------------------------------- daily limits


def client_hash(client: str, settings: Settings | None = None) -> str:
    """An HMAC of the client's address, so ``signup_attempts`` holds no address."""
    key = _secret(settings or get_settings()).encode()
    return hmac.new(key, client.encode(), hashlib.sha256).hexdigest()


async def count_attempt(session: AsyncSession, client: str, email: str) -> None:
    """Count this signup against the daily limits; :class:`SignupLimitError` over one.

    Takes :data:`SIGNUP_LOCK_KEY` for the rest of the transaction, so the
    counts and the insert happen as one. Flushes; does not commit.
    """
    settings = get_settings()
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SIGNUP_LOCK_KEY})
    since = _now() - ATTEMPT_WINDOW
    hashed = client_hash(client, settings)
    domain = email.rpartition("@")[2]
    counts = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(SignupAttempt.client_hash == hashed),
                func.count().filter(SignupAttempt.email_domain == domain),
            ).where(SignupAttempt.created_at > since)
        )
    ).one()
    total, from_client, to_domain = counts
    if (
        from_client >= settings.signup_daily_per_client
        or to_domain >= settings.signup_daily_per_domain
        or total >= settings.signup_daily_global
    ):
        logger.warning(
            "signup refused by a daily limit (client %s/%s, domain %s/%s, all %s/%s)",
            from_client,
            settings.signup_daily_per_client,
            to_domain,
            settings.signup_daily_per_domain,
            total,
            settings.signup_daily_global,
        )
        raise SignupLimitError()
    session.add(SignupAttempt(client_hash=hashed, email_domain=domain))
    await session.flush()


# ------------------------------------------------------------- the account


@dataclass(frozen=True)
class SignupForm:
    """A signup that passed every check, with its password already hashed."""

    email: str
    password_hash: str
    display_name: str
    #: The terms version accepted, or ``None`` when no terms apply (:func:`terms_apply`).
    terms_version: str | None


def hidden_username() -> str:
    """A username for an account from signup, which signs in by email."""
    return f"signup-{secrets.token_hex(8)}"


async def complete_signup(form: SignupForm) -> None:
    """Create the account, or mail the address's owner; runs after the answer.

    Never raises: the person signing up has had their answer already. Logs
    the account id, never the address.
    """
    from library.accounts.models import TokenPurpose
    from library.accounts.tasks import ACCOUNT_EXISTS, queue_mail_to_user
    from library.tenancy import no_household_session

    try:
        if not limits.address_allows("signup", form.email):
            logger.info("signup: the per-address limit dropped a signup mail")
            return
        async with no_household_session() as session:
            existing = await user_by_email(session, form.email)
            if existing is None:
                now = _now()
                user = User(
                    username=hidden_username(),
                    password_hash=form.password_hash,
                    display_name=form.display_name,
                    email=form.email,
                    signed_up_at=now,
                    terms_version=form.terms_version,
                    terms_accepted_at=now if form.terms_version else None,
                )
                session.add(user)
                try:
                    await session.commit()
                except IntegrityError:
                    # The same address signed up at the same moment.
                    await session.rollback()
                    existing = await user_by_email(session, form.email)
                    if existing is None:
                        raise
                else:
                    logger.info("signup: created unverified account %s", user.id)
                    await queue_mail_to_user(user.id, TokenPurpose.VERIFY_EMAIL)
                    return
            assert existing is not None
            pending = is_pending_signup(existing)
            if pending:
                # The newest signup wins: a squatter who signed up first with
                # this address loses the account to its owner, and every link
                # mailed for the earlier signup stops working.
                existing.password_hash = form.password_hash
                existing.display_name = form.display_name
                existing.terms_version = form.terms_version
                existing.terms_accepted_at = _now() if form.terms_version else None
                await tokens.close_open(session, existing.id, TokenPurpose.VERIFY_EMAIL)
                await session.commit()
                logger.info("signup: a newer signup replaced unverified account %s", existing.id)
            existing_id = existing.id
        kind = TokenPurpose.VERIFY_EMAIL if pending else ACCOUNT_EXISTS
        await queue_mail_to_user(existing_id, kind)
    except Exception as error:
        logger.error("signup: could not finish a signup (%s)", type(error).__name__)


@on_verified
async def create_household_on_verify(session: AsyncSession, user: User) -> None:
    """An account from signup gets its own household when its email is verified.

    Only one: an account already in a household (verified before, or invited
    meanwhile) gets none.
    """
    if user.signed_up_at is None:
        return
    member = (
        await session.execute(
            select(HouseholdMembership.household_id)
            .where(HouseholdMembership.user_id == user.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if member is not None:
        return
    name = f"{user.display_name}'s household"[:MAX_HOUSEHOLD_NAME]
    household = await create_household(session, user.id, name)
    logger.info("signup: account %s verified and owns household %s", user.id, household.id)


# ----------------------------------------------------------------- purging


async def purge(session: AsyncSession) -> tuple[int, int, int]:
    """Delete unverified signups past :data:`UNVERIFIED_TTL`, old attempts and spent
    challenges past their expiry; returns the three counts. Commits.

    An account from signup is in no household until it verifies, so deleting
    it removes nothing but the account and its tokens.
    """
    now = _now()
    accounts = await session.execute(
        delete(User)
        .where(
            User.signed_up_at < now - UNVERIFIED_TTL,
            User.email_verified_at.is_(None),
            ~select(HouseholdMembership.user_id)
            .where(HouseholdMembership.user_id == User.id)
            .exists(),
        )
        .returning(User.id)
    )
    deleted = len(accounts.all())
    attempts = await session.execute(
        delete(SignupAttempt)
        .where(SignupAttempt.created_at < now - ATTEMPT_RETENTION)
        .returning(SignupAttempt.id)
    )
    challenges = await session.execute(
        delete(UsedChallenge)
        .where(UsedChallenge.expires_at < now)
        .returning(UsedChallenge.challenge)
    )
    counts = (deleted, len(attempts.all()), len(challenges.all()))
    await session.commit()
    return counts
