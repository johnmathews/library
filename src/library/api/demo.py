"""The demo login: ``GET`` and ``POST /api/auth/demo`` (docs/api.md §1.9.10).

On ``login_router``'s side of the gate, as signup is: a visitor has no
account yet, so neither route needs a sign-in or a CSRF header. Both answer
``404`` while ``LIBRARY_DEMO_ENABLED`` is off or there is no demo household,
the way ``GET /api/auth/signup/config`` answers while signup is off, and the
web app shows "Try the demo" only after a ``200`` from the ``GET``.

The accounts themselves (what one is, the ceiling, the per-client bucket)
are ``library.demo.accounts``.
"""

import math
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from library.api.auth import _set_cookie, user_out
from library.auth.deps import CSRF_COOKIE, SESSION_COOKIE
from library.auth.ratelimit import client_key
from library.auth.service import create_session
from library.config import get_settings
from library.db import get_session
from library.demo import accounts
from library.schemas import UserOut
from library.tenancy import HouseholdErasingError

router: APIRouter = APIRouter(tags=["auth"])

#: The ``503`` detail at the ceiling, word for word: the web app shows it.
DEMO_FULL: str = "The demo is full. Try again tomorrow."

#: The ``403`` detail for a cross-site ``POST``, word for word.
CROSS_SITE: str = "Start the demo from Library's own sign-in page."


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


def _demo_on() -> None:
    """Both routes answer 404 while ``LIBRARY_DEMO_ENABLED`` is off (read per request)."""
    if not get_settings().demo_enabled:
        raise _not_found()


async def _demo_household(db: Annotated[AsyncSession, Depends(get_session)]) -> int:
    """The demo household's id; 404 when there is none (``library demo setup`` makes it)."""
    household_id = await accounts.demo_household_id(db)
    if household_id is None:
        raise _not_found()
    return household_id


class DemoConfigOut(BaseModel):
    """Body of ``GET /api/auth/demo`` while the demo is on."""

    enabled: bool


@router.get(
    "/auth/demo",
    dependencies=[Depends(_demo_on), Depends(_demo_household)],
    response_model=DemoConfigOut,
    summary="Whether the public demo is on",
    responses={404: {"description": "The demo is off, or has no demo household"}},
)
async def demo_config() -> DemoConfigOut:
    """200 while the demo is on, 404 while it is off: the web app shows "Try the demo"
    only after a 200. A full demo still answers 200; the ``POST`` says it is full."""
    return DemoConfigOut(enabled=True)


def _too_many(wait: int) -> HTTPException:
    minutes = math.ceil(wait / 60)
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Too many demo sessions were started from your network in the last hour. "
        f"Try again in {minutes} minute{'' if minutes == 1 else 's'}.",
        headers={"Retry-After": str(wait)},
    )


@router.post(
    "/auth/demo",
    dependencies=[Depends(_demo_on)],
    response_model=UserOut,
    summary="Start a demo session as a new throwaway viewer",
    responses={
        403: {"description": "A cross-site request (Sec-Fetch-Site: cross-site)"},
        404: {"description": "The demo is off, or has no demo household"},
        429: {"description": "Too many demo sessions from this client in an hour; see Retry-After"},
        503: {"description": "The demo has as many live accounts as it may hold"},
    },
)
async def start_demo(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_session)],
    household_id: Annotated[int, Depends(_demo_household)],
) -> UserOut:
    """Make a demo account, a viewer of the demo household, and sign this client in as it.

    Sets the session and CSRF cookies as ``POST /api/auth/login`` does (no
    known-device cookie: the account never signs in again). Both limits are
    checked before anything is written: the per-client bucket, then the
    ceiling on live demo accounts. The answer is ``GET /api/auth/me``'s, with
    the demo household active: it is the account's only household.
    """
    # The route needs no CSRF header, so a form on another site could post to
    # it and replace a signed-in member's session with a demo one (SameSite=Lax
    # stops cookies being sent on that POST, not set by its answer). Browsers
    # mark such a request; refuse it before anything is counted or written.
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=CROSS_SITE)
    settings = get_settings()
    client = client_key(request, settings.trusted_client_ip_header, settings.trusted_proxy_cidrs)
    wait = accounts.login_wait(client, settings.demo_logins_per_client_per_hour)
    if wait:
        raise _too_many(wait)
    try:
        user = await accounts.mint_demo_account(
            db, household_id, max_accounts=settings.demo_max_accounts
        )
    except accounts.DemoFullError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=DEMO_FULL
        ) from None
    except HouseholdErasingError:
        await db.rollback()
        raise _not_found() from None
    raw = await create_session(db, user)
    _set_cookie(response, SESSION_COOKIE, raw, httponly=True)
    _set_cookie(response, CSRF_COOKIE, secrets.token_urlsafe(32), httponly=False)
    return await user_out(db, user, None)
