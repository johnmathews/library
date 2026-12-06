"""Server-Sent Events: stream document pipeline lifecycle to the browser.

The worker emits a Postgres NOTIFY on ``library.jobs.EVENTS_CHANNEL`` as
documents move through the pipeline (see ``library.jobs.notify_document_event``).
A single process-wide ``EventsBroker`` (``library.events_broker``) holds *one*
asyncpg connection LISTENing on that channel and hands each notification to
the connected clients of the household it names — this endpoint just drains a
per-client queue and relays each payload as an SSE ``document`` event. No
per-client Postgres connection: SSE usage is capped at one connection per
process.

A stream works in the household its request resolved (``current_household``)
and keeps it until it closes: a member who switches household gets the new
one's events on the next connect. Every :data:`STREAM_RECHECK_SECONDS`, events
flowing or not, the stream checks that the sign-in it was opened with is still
good (the browser session not signed out, revoked or expired; the API token
not revoked; the user not disabled) and that its user is still a member of
that household, and ends when either is no longer so (#269).

Authentication and CSRF-exemption come from the ``/api`` include-level
dependencies in ``app.py``: a GET is CSRF-safe, so ``EventSource`` — which can
only send cookies, not headers — authenticates with the session cookie exactly
like any other GET. Unauthenticated requests get a 401 before the stream opens.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette import EventSourceResponse

from library.auth.deps import current_household, current_user
from library.config import get_settings
from library.db import get_session, get_sessionmaker
from library.events_broker import EventsBroker
from library.models import ApiToken, HouseholdMembership, User
from library.models import Session as SessionModel

logger = logging.getLogger(__name__)

router: APIRouter = APIRouter(tags=["events"])

# How often sse-starlette emits a keep-alive comment when no event is flowing,
# so proxies and the browser don't time the idle connection out.
_PING_SECONDS = 15

#: How often an open stream checks that its sign-in is still good and its user
#: still a member of its household. Read on every wait, so a test can shorten it.
STREAM_RECHECK_SECONDS: float = 30.0

#: Answers whether a stream may go on.
StreamCheck = Callable[[], Awaitable[bool]]


async def document_event_stream(
    broker: EventsBroker,
    *,
    household_id: int,
    user_id: int | None = None,
    still_allowed: StreamCheck | None = None,
) -> AsyncIterator[dict[str, str]]:
    """Yield one SSE event per document NOTIFY of ``household_id``, for the stream's lifetime.

    Registers a per-client queue with the shared ``broker`` under
    ``household_id`` (and ``user_id``, which counts the stream towards that
    user's limit) and relays each payload as an SSE ``document`` event whose
    data is the raw JSON (``{document_id, household_id, event, status,
    title}``).

    The stream ends when the broker ends it (the user opened one stream too
    many), or when ``still_allowed``, awaited every
    :data:`STREAM_RECHECK_SECONDS`, answers ``False``. The check is due by
    the clock, not by a quiet spell: a household whose events never pause
    still has its streams checked on time. The queue is always
    unregistered in the ``finally`` — when the client disconnects,
    sse-starlette cancels this generator, which drops the queue; the shared
    LISTEN connection is untouched.
    """
    queue = broker.register(household_id=household_id, user_id=user_id)
    loop = asyncio.get_running_loop()
    check_at = loop.time() + STREAM_RECHECK_SECONDS
    try:
        while True:
            payload: str | None
            try:
                payload = await asyncio.wait_for(
                    queue.get(), timeout=max(check_at - loop.time(), 0.0)
                )
                arrived = True
            except TimeoutError:
                payload, arrived = None, False
            if loop.time() >= check_at:
                if still_allowed is not None and not await still_allowed():
                    logger.info(
                        "SSE stream of user %s in household %s ended: its sign-in ended "
                        "or the user is no longer a member",
                        user_id,
                        household_id,
                    )
                    return
                check_at = loop.time() + STREAM_RECHECK_SECONDS
            if not arrived:
                continue
            if payload is None:
                return
            yield {"event": "document", "data": payload}
    finally:
        broker.unregister(queue)
        logger.debug("SSE client disconnected; queue unregistered")


def membership_check(user_id: int, household_id: int) -> StreamCheck:
    """A check that ``user_id`` is still a member of ``household_id``, on a short session.

    ``household_memberships`` is read across households (it is not a tenant
    table), so the app role reads it without a household set.
    """

    async def still_member() -> bool:
        async with get_sessionmaker()() as session:
            found = await session.execute(
                select(HouseholdMembership.user_id).where(
                    HouseholdMembership.user_id == user_id,
                    HouseholdMembership.household_id == household_id,
                )
            )
            return found.first() is not None

    return still_member


def _credential_alive(credential: object) -> Select[tuple[int]] | None:
    """A query that finds ``credential``'s row while it still signs its user in.

    The same conditions as ``auth.service``'s validation, read only (no
    touch): a browser session not deleted (signed out, revoked, a password
    change), not expired, and within its absolute lifetime; an API token not
    revoked; either way, a user not disabled. ``None`` for a credential of
    any other kind.
    """
    if isinstance(credential, SessionModel):
        now = datetime.now(UTC)
        oldest = now - timedelta(days=get_settings().session_absolute_days)
        return (
            select(SessionModel.id)
            .join(User, User.id == SessionModel.user_id)
            .where(
                SessionModel.id == credential.id,
                SessionModel.expires_at > now,
                SessionModel.created_at >= oldest,
                User.is_active.is_(True),
            )
        )
    if isinstance(credential, ApiToken):
        return (
            select(ApiToken.id)
            .join(User, User.id == ApiToken.user_id)
            .where(
                ApiToken.id == credential.id,
                ApiToken.revoked_at.is_(None),
                User.is_active.is_(True),
            )
        )
    return None


def credential_check(credential: object) -> StreamCheck:
    """A check that the sign-in a stream was opened with still signs its user in.

    ``credential`` is the session or token row ``current_user`` validated
    (``request.state.credential``). A credential of an unknown kind fails
    the check, so a stream never outlives a sign-in it cannot verify.
    """

    async def still_signed_in() -> bool:
        query = _credential_alive(credential)
        if query is None:
            return False
        async with get_sessionmaker()() as session:
            return (await session.execute(query)).first() is not None

    return still_signed_in


def stream_check(credential: object, user_id: int, household_id: int) -> StreamCheck:
    """Both checks a stream runs: its sign-in, then its user's membership."""
    signed_in = credential_check(credential)
    member = membership_check(user_id, household_id)

    async def still_allowed() -> bool:
        return await signed_in() and await member()

    return still_allowed


@router.get("/events")
async def stream_events(
    request: Request,
    user: Annotated[User, Depends(current_user)],
    household_id: Annotated[int, Depends(current_household)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> EventSourceResponse:
    """Stream the household's document-pipeline lifecycle events to the client over SSE.

    ``db`` is the request's session, the one ``current_user`` signed the
    request in with. It is closed before the stream starts: FastAPI keeps a
    dependency's session open until the response ends, which for a stream is
    when the tab closes, and its transaction held locks on ``users``,
    ``sessions`` and ``households`` all that time (#287). The stream's checks
    open sessions of their own.
    """
    await db.close()
    broker: EventsBroker = request.app.state.events_broker
    return EventSourceResponse(
        document_event_stream(
            broker,
            household_id=household_id,
            user_id=user.id,
            still_allowed=stream_check(
                getattr(request.state, "credential", None), user.id, household_id
            ),
        ),
        ping=_PING_SECONDS,
        # Defensive: stop any reverse proxy (nginx) from buffering the stream.
        headers={"X-Accel-Buffering": "no"},
    )
