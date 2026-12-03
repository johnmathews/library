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
one's events on the next connect. Every :data:`MEMBERSHIP_RECHECK_SECONDS`
the stream checks its user is still a member of that household, and ends when
not.

Authentication and CSRF-exemption come from the ``/api`` include-level
dependencies in ``app.py``: a GET is CSRF-safe, so ``EventSource`` — which can
only send cookies, not headers — authenticates with the session cookie exactly
like any other GET. Unauthenticated requests get a 401 before the stream opens.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sse_starlette import EventSourceResponse

from library.auth.deps import current_household, current_user
from library.db import get_sessionmaker
from library.events_broker import EventsBroker
from library.models import HouseholdMembership, User

logger = logging.getLogger(__name__)

router: APIRouter = APIRouter(tags=["events"])

# How often sse-starlette emits a keep-alive comment when no event is flowing,
# so proxies and the browser don't time the idle connection out.
_PING_SECONDS = 15

#: How often an open stream checks that its user is still a member of its
#: household. Read on every wait, so a test can shorten it.
MEMBERSHIP_RECHECK_SECONDS: float = 30.0

#: Answers whether a stream may go on: its user is still a member of its household.
MembershipCheck = Callable[[], Awaitable[bool]]


async def document_event_stream(
    broker: EventsBroker,
    *,
    household_id: int,
    user_id: int | None = None,
    still_member: MembershipCheck | None = None,
) -> AsyncIterator[dict[str, str]]:
    """Yield one SSE event per document NOTIFY of ``household_id``, for the stream's lifetime.

    Registers a per-client queue with the shared ``broker`` under
    ``household_id`` (and ``user_id``, which counts the stream towards that
    user's limit) and relays each payload as an SSE ``document`` event whose
    data is the raw JSON (``{document_id, household_id, event, status,
    title}``).

    The stream ends when the broker ends it (the user opened one stream too
    many), or when ``still_member``, awaited every
    :data:`MEMBERSHIP_RECHECK_SECONDS`, answers ``False``. The queue is always
    unregistered in the ``finally`` — when the client disconnects,
    sse-starlette cancels this generator, which drops the queue; the shared
    LISTEN connection is untouched.
    """
    queue = broker.register(household_id=household_id, user_id=user_id)
    try:
        while True:
            try:
                payload = await asyncio.wait_for(queue.get(), timeout=MEMBERSHIP_RECHECK_SECONDS)
            except TimeoutError:
                if still_member is not None and not await still_member():
                    logger.info(
                        "SSE stream of user %s ended: no longer a member of household %s",
                        user_id,
                        household_id,
                    )
                    return
                continue
            if payload is None:
                return
            yield {"event": "document", "data": payload}
    finally:
        broker.unregister(queue)
        logger.debug("SSE client disconnected; queue unregistered")


def membership_check(user_id: int, household_id: int) -> MembershipCheck:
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


@router.get("/events")
async def stream_events(
    request: Request,
    user: Annotated[User, Depends(current_user)],
    household_id: Annotated[int, Depends(current_household)],
) -> EventSourceResponse:
    """Stream the household's document-pipeline lifecycle events to the client over SSE."""
    broker: EventsBroker = request.app.state.events_broker
    return EventSourceResponse(
        document_event_stream(
            broker,
            household_id=household_id,
            user_id=user.id,
            still_member=membership_check(user.id, household_id),
        ),
        ping=_PING_SECONDS,
        # Defensive: stop any reverse proxy (nginx) from buffering the stream.
        headers={"X-Accel-Buffering": "no"},
    )
