"""Per-account limits on the routes and MCP tools that cost work (W29).

Each action counts per signed-in user, and the household actions per
household too, in the process's sliding-window limiter
(:mod:`library.auth.ratelimit`, whose single-process note applies here). A
request over either count is refused with ``429`` and ``Retry-After`` (an MCP
tool call with a ``ToolError``), and a refused request is not counted. The
numbers are settings, and ``0`` turns a bucket off (docs/api.md §1.2.1):

- **ingest**: ``POST /api/documents``, ``POST /api/notes`` and the MCP
  ``ingest_document`` and ``create_note`` tools, per user and per household.
- **ai**: ``POST /api/ask`` and ``POST /api/spending/draft``, per user and per
  household. The household's monthly AI cap still limits what they spend.
- **household-create**: ``POST /api/households``, per user, per day.
- **invite-redeem**: ``POST /api/invites/preview`` and ``/accept``, per user.

Invites themselves keep their own per-household and per-address limits
(:mod:`library.accounts.limits`).
"""

import enum
from collections.abc import Awaitable, Callable
from typing import Annotated, NamedTuple

from fastapi import Depends, HTTPException, status

from library.auth.deps import HouseholdAccess, current_household_access, current_user
from library.auth.ratelimit import limiter
from library.config import Settings, get_settings
from library.models import User

_HOUR: float = 60 * 60
_DAY: float = 24 * _HOUR


class UsageAction(enum.StrEnum):
    INGEST = "ingest"
    AI = "ai"
    HOUSEHOLD_CREATE = "household-create"
    INVITE_REDEEM = "invite-redeem"


class UsageLimit(NamedTuple):
    """Requests per window, per user and per household; ``0`` is no limit."""

    per_user: int
    per_household: int
    window_seconds: float


#: What a refused request is told, per action.
REFUSALS: dict[UsageAction, str] = {
    UsageAction.INGEST: "Too many uploads and notes in the last hour. Try again later.",
    UsageAction.AI: "Too many questions in the last hour. Try again later.",
    UsageAction.HOUSEHOLD_CREATE: "Too many households made today. Try again tomorrow.",
    UsageAction.INVITE_REDEEM: "Too many invite links tried in the last hour. Try again later.",
}


def usage_limit(action: UsageAction, settings: Settings) -> UsageLimit:
    """The limit on ``action`` from the settings."""
    match action:
        case UsageAction.INGEST:
            return UsageLimit(
                settings.ingest_per_user_per_hour, settings.ingest_per_household_per_hour, _HOUR
            )
        case UsageAction.AI:
            return UsageLimit(
                settings.ai_requests_per_user_per_hour,
                settings.ai_requests_per_household_per_hour,
                _HOUR,
            )
        case UsageAction.HOUSEHOLD_CREATE:
            return UsageLimit(settings.households_created_per_user_per_day, 0, _DAY)
        case UsageAction.INVITE_REDEEM:
            return UsageLimit(settings.invite_redemptions_per_user_per_hour, 0, _HOUR)


def usage_wait(action: UsageAction, *, user_id: int, household_id: int | None) -> int:
    """Count one ``action`` by ``user_id`` (in ``household_id``); its ``Retry-After``.

    ``0`` means allowed, and the request is then counted in every bucket it
    goes to. Over any bucket, the longest wait, and nothing is counted. No
    await between the check and the count, so concurrent requests cannot both
    pass on the old count.
    """
    limit = usage_limit(action, get_settings())
    buckets: list[tuple[str, str, int]] = []
    if limit.per_user > 0:
        buckets.append((f"usage-{action}-user", str(user_id), limit.per_user))
    if household_id is not None and limit.per_household > 0:
        buckets.append((f"usage-{action}-household", str(household_id), limit.per_household))
    wait = max(
        (
            limiter.retry_after(bucket, key, count, limit.window_seconds)
            for bucket, key, count in buckets
        ),
        default=0,
    )
    if wait == 0:
        for bucket, key, _count in buckets:
            limiter.record(bucket, key, limit.window_seconds)
    return wait


def too_many(action: UsageAction, wait: int) -> HTTPException:
    """The ``429`` for a request over ``action``'s limit."""
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=REFUSALS[action],
        headers={"Retry-After": str(wait)},
    )


def limit_per_user(action: UsageAction) -> Callable[..., Awaitable[None]]:
    """A route dependency counting ``action`` per signed-in user."""

    async def check(user: Annotated[User, Depends(current_user)]) -> None:
        wait = usage_wait(action, user_id=user.id, household_id=None)
        if wait:
            raise too_many(action, wait)

    return check


def limit_per_user_and_household(action: UsageAction) -> Callable[..., Awaitable[None]]:
    """A route dependency counting ``action`` per user and per household worked in."""

    async def check(
        user: Annotated[User, Depends(current_user)],
        access: Annotated[HouseholdAccess, Depends(current_household_access)],
    ) -> None:
        wait = usage_wait(action, user_id=user.id, household_id=access.household_id)
        if wait:
            raise too_many(action, wait)

    return check
