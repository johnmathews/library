"""The account mail job, and how a route asks for one (docs/accounts.md §1.3).

**Nothing secret leaves the job.** A route queues the job with the account's
id and the purpose only. The job mints the token itself and puts it in the
mail, so neither the token nor the address is in the job's arguments, which
the job table keeps and the worker logs.

**The answer does not depend on the address.** The routes that take an
address someone typed (resend, forgot-password) answer 202 at once and hand
the address to :func:`queue_account_mail`, which runs after the response has
gone (a FastAPI background task). Finding the account and queueing the job
happen there, so how long the answer takes says nothing about whether the
address has an account.

**Retries.** A transient SMTP failure (a 4xx reply, a dropped connection, a
timeout) retries with backoff; each attempt mints a fresh token. Anything
else fails at once. With mail disabled the job logs that and succeeds.
"""

import logging
import smtplib

from procrastinate import RetryStrategy
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from library.accounts import limits, mail, templates, tokens
from library.accounts.models import TokenPurpose
from library.accounts.service import user_by_email, wants_mail
from library.config import get_settings
from library.households.invites import INVITE_TTL, invite_link
from library.jobs import PERIODIC_PRIORITY, defer_in_household, job_app
from library.models import Household, User
from library.tenancy import no_household_session, system_session, system_sessionmaker

logger = logging.getLogger(__name__)

#: The job's name in the queue.
TASK_NAME: str = "library.accounts.send_account_email"

#: Failures worth another attempt: the server or the network, not the message.
TRANSIENT_MAIL_ERRORS: tuple[type[Exception], ...] = (
    mail.TransientMailError,
    smtplib.SMTPServerDisconnected,
    smtplib.SMTPConnectError,
    ConnectionError,
    TimeoutError,
)

MAIL_RETRY: RetryStrategy = RetryStrategy(
    max_attempts=5, exponential_wait=4, retry_exceptions=TRANSIENT_MAIL_ERRORS
)

#: A mail that carries no token: a signup with an address that has an account.
ACCOUNT_EXISTS: str = "account_exists"

#: What the job can send: a token mail, or the "account exists" mail.
AccountMail = TokenPurpose | str

#: The purge of unverified signups, run each night (docs/accounts.md §1.7).
PURGE_TASK_NAME: str = "library.accounts.purge_signups"

_PATHS: dict[TokenPurpose, str] = {
    TokenPurpose.VERIFY_EMAIL: templates.VERIFY_EMAIL_PATH,
    TokenPurpose.RESET_PASSWORD: templates.RESET_PASSWORD_PATH,
}


def _message(purpose: TokenPurpose, to: str, raw: str) -> mail.MailMessage:
    url = templates.link(get_settings().public_base_url, _PATHS[purpose], raw)
    ttl = tokens.TTL[purpose]
    if purpose is TokenPurpose.VERIFY_EMAIL:
        return templates.verify_email(to, url, ttl)
    return templates.reset_password(to, url, ttl)


def _wants(user: User | None, purpose: AccountMail) -> bool:
    if purpose == ACCOUNT_EXISTS:
        return user is not None and user.is_active and user.email is not None
    return wants_mail(user, TokenPurpose(purpose))


async def deliver_account_mail(
    user_id: int,
    purpose: AccountMail,
    *,
    sessionmaker: async_sessionmaker[AsyncSession] | None = None,
) -> bool:
    """Mint a ``purpose`` token for ``user_id`` and mail it; ``True`` when a mail went.

    :data:`ACCOUNT_EXISTS` mints nothing: it mails the sign-in page. Nothing
    is sent when the account no longer wants that mail (it was verified
    meanwhile, disabled, deleted, or lost its address), or when mail is
    disabled. Runs on the system role: an account is in no household.
    """
    factory = sessionmaker or system_sessionmaker()
    async with factory() as session:
        user = await session.get(User, user_id)
        if not _wants(user, purpose):
            logger.info("account mail: user %s no longer wants a %s mail", user_id, purpose)
            return False
        assert user is not None and user.email is not None
        if purpose == ACCOUNT_EXISTS:
            login_url = templates.page(get_settings().public_base_url, templates.LOGIN_PATH)
            message = templates.account_exists(user.email, login_url)
        else:
            token_purpose = TokenPurpose(purpose)
            raw = await tokens.mint(session, user.id, token_purpose, user.email)
            await session.commit()
            message = _message(token_purpose, user.email, raw)
    try:
        await mail.send(message)
    except mail.MailDisabledError:
        return False
    logger.info("account mail: sent a %s mail to user %s", purpose, user_id)
    return True


@job_app.task(name=TASK_NAME, retry=MAIL_RETRY)
async def send_account_email(*, user_id: int, purpose: str) -> None:
    """On-demand task: mint a token and mail it to an account (see the module docstring)."""
    await deliver_account_mail(
        user_id, purpose if purpose == ACCOUNT_EXISTS else TokenPurpose(purpose)
    )


async def queue_account_mail(email: str, purpose: TokenPurpose) -> None:
    """Queue a ``purpose`` mail for the account with ``email``, if it should get one.

    Meant to run after the response (a background task): see the module
    docstring. Over the per-address limit nothing is queued. Never raises:
    the person who typed the address has had their answer already.
    """
    try:
        if not limits.address_allows(purpose.value, email):
            logger.info("account mail: the per-address limit dropped a %s mail", purpose)
            return
        async with no_household_session() as session:
            user = await user_by_email(session, email)
            if not wants_mail(user, purpose):
                return
            assert user is not None
            user_id = user.id
        await _defer(user_id, purpose)
    except Exception as error:
        # The type only: a database error's text can quote the address.
        logger.error("account mail: could not queue a %s mail (%s)", purpose, type(error).__name__)


async def queue_mail_to_user(user_id: int, purpose: AccountMail) -> None:
    """Queue a ``purpose`` mail for ``user_id`` (the CLI, and signup's own flows)."""
    await _defer(user_id, purpose)


async def _defer(user_id: int, purpose: AccountMail) -> None:
    # Through the one queueing helper; an account is in no household.
    await defer_in_household(
        send_account_email, household_id=None, user_id=user_id, purpose=str(purpose)
    )


@job_app.periodic(cron="23 4 * * *")
@job_app.task(
    name=PURGE_TASK_NAME,
    queueing_lock=PURGE_TASK_NAME,
    lock=PURGE_TASK_NAME,
    priority=PERIODIC_PRIORITY,
)
async def purge_signups(timestamp: int) -> None:
    """Periodic task: delete accounts from signup left unverified for 7 days, and the
    signup attempts and spent challenges no limit needs any more (docs/accounts.md §1.7).

    Runs whether or not signup is on, so turning it off still cleans up.
    """
    from library.accounts.signup import purge

    async with system_session() as session:
        accounts, attempts, challenges = await purge(session)
    if accounts or attempts or challenges:
        logger.info(
            "purge_signups (scheduled for %s): deleted %s unverified account(s), "
            "%s signup attempt(s), %s spent challenge(s)",
            timestamp,
            accounts,
            attempts,
            challenges,
        )


async def send_invite_mail(email: str, token: str, household_id: int) -> None:
    """Mail an invite's link to the address it is for (docs/accounts.md §1.3).

    Runs after the create response, in the api process: the invite's token is
    shown once and kept only as a digest, so no job could send it later. No
    retry: the inviter has the link and can pass it on. The route caps invites
    per household and per address before it makes one (``limits.invite_wait``),
    so invites cannot be used to mail strangers in bulk. Never raises.
    """
    try:
        async with no_household_session() as session:
            household = await session.get(Household, household_id)
        name = household.name if household is not None else "a household"
        url = invite_link(token, get_settings().public_base_url)
        await mail.send(templates.invite(email, url, name, INVITE_TTL))
    except mail.MailDisabledError:
        return
    except Exception as error:
        logger.error("account mail: could not send an invite mail (%s)", type(error).__name__)
