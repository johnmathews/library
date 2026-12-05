"""Auth endpoints: login/logout, current user, deleting your account, API-token management,
and the account's email and password (docs/accounts.md).

Two routers: ``login_router`` is mounted without the auth gate (it IS the
way in, and holds the anonymous account routes: verify an email, ask for
another verification mail, forgot and reset a password); ``router`` carries
everything else and is included in the protected ``/api`` router in app.py.
See docs/api.md §1.9.
"""

import math
import secrets
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from library import legal
from library.accounts import limits as account_limits
from library.accounts import service as account_service
from library.accounts import signup
from library.accounts.models import TokenPurpose
from library.accounts.tasks import queue_account_mail
from library.accounts.tokens import MAX_TOKEN_LENGTH
from library.api.admin._base import _ADMIN_MUTATION_LOCK_KEY
from library.auth import password_policy
from library.auth.deps import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    choose_household,
    current_household,
    current_user,
    memberships_of,
)
from library.auth.password_policy import password_problem
from library.auth.passwords import hash_password, verify_password
from library.auth.ratelimit import begin_login_attempt, client_key, forget_login_attempt
from library.auth.service import (
    DEVICE_COOKIE,
    DEVICE_TTL,
    check_login,
    create_api_token,
    create_session,
    find_known_device,
    login_name,
    remember_device,
    revoke_api_token,
    revoke_session,
    user_for_login,
)
from library.config import get_settings
from library.db import get_session
from library.households import erase as erase_service
from library.households.invites import MAX_EMAIL_LENGTH, normalise_email
from library.jobs import defer_erasure
from library.models import ApiToken, Household, User
from library.models import Session as SessionModel
from library.schemas import (
    ActiveHouseholdIn,
    ActiveHouseholdOut,
    LoginRequest,
    TokenCreatedResponse,
    TokenCreateRequest,
    TokenInfo,
    UserOut,
    resolve_preferences,
)
from library.tenancy import no_household_session

login_router: APIRouter = APIRouter(tags=["auth"])
router: APIRouter = APIRouter(tags=["auth"])

#: The known-device cookie is only ever read by the auth routes.
DEVICE_COOKIE_PATH: str = "/api/auth"


async def _active_household(
    db: AsyncSession, user: User, credential: object
) -> ActiveHouseholdOut | None:
    """The household ``credential``'s requests work in, and the user's role there.

    The same choice the household routes make (``choose_household``); ``None``
    where they would refuse, so ``/api/auth/me`` still answers a user with no
    household, or with several and none chosen.
    """
    members = await memberships_of(db, user.id)
    try:
        household_id = choose_household(members, credential)
    except HTTPException:
        return None
    household = await db.get(Household, household_id)
    if household is None:
        return None
    return ActiveHouseholdOut(id=household.id, name=household.name, role=members[household_id])


async def user_out(db: AsyncSession, user: User, credential: object) -> UserOut:
    return UserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_operator=user.is_operator,
        is_admin=user.is_operator,
        active_household=await _active_household(db, user, credential),
        preferences=resolve_preferences(user.preferences),
        email=user.email,
        email_verified=user.email is not None and user.email_verified_at is not None,
        is_demo=user.is_demo,
    )


def _set_cookie(response: Response, name: str, value: str, *, httponly: bool) -> None:
    settings = get_settings()
    response.set_cookie(
        name,
        value,
        max_age=settings.session_ttl_days * 24 * 60 * 60,
        path="/",
        httponly=httponly,
        secure=settings.cookie_secure,
        samesite="lax",
    )


@login_router.post(
    "/auth/login",
    response_model=UserOut,
    summary="Log in",
    responses={
        401: {"description": "Invalid credentials (generic; no enumeration)"},
        403: {"description": "Right password, but the account's email is not confirmed yet"},
        429: {"description": "Too many failed attempts; see Retry-After"},
    },
)
async def login(
    request: Request,
    payload: LoginRequest,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> UserOut:
    """Verify credentials; set the session, CSRF and known-device cookies.

    Unknown username, wrong password, and disabled account all return the
    same generic 401. An account from signup whose email is not confirmed yet
    gets a 403 that says so, only when its password is right. Failed attempts
    are throttled (``library.auth.ratelimit``):
    from a known device of this username in that device's own bucket,
    otherwise per username and per client. Over the limit every request gets
    the same 429 whatever the username, before any credential is checked.
    Successful logins are neither counted nor do they reset a counter.
    """
    settings = get_settings()
    client = client_key(request, settings.trusted_client_ip_header, settings.trusted_proxy_cidrs)
    # Counted under the account's username however it was named (username or
    # email), so the two share one lockout budget.
    account = await user_for_login(db, payload.username)
    name = login_name(account, payload.username)
    device_raw = request.cookies.get(DEVICE_COOKIE)
    device = await find_known_device(db, device_raw, name) if device_raw else None
    device_key = str(device.id) if device is not None else None
    # Counted before the password check awaits, so simultaneous attempts
    # cannot all read the old count; a success is uncounted afterwards.
    wait, stamp = begin_login_attempt(name, client, device_key)
    if wait:
        minutes = math.ceil(wait / 60)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "Too many failed sign-in attempts. Try again in "
                f"{minutes} minute{'' if minutes == 1 else 's'}, or sign in from a device "
                "you have signed in on before."
            ),
            headers={"Retry-After": str(wait)},
        )
    user = check_login(account, payload.password)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
    forget_login_attempt(name, client, device_key, stamp)
    if account_service.is_pending_signup(user):
        # Only with the right password, so it says nothing to anyone else.
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=SIGNUP_UNVERIFIED)
    raw = await create_session(db, user)
    device_token = await remember_device(db, user, device, device_raw)
    _set_cookie(response, SESSION_COOKIE, raw, httponly=True)
    _set_cookie(response, CSRF_COOKIE, secrets.token_urlsafe(32), httponly=False)
    response.set_cookie(
        DEVICE_COOKIE,
        device_token,
        max_age=int(DEVICE_TTL.total_seconds()),
        path=DEVICE_COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    # A new session has chosen no household yet: the user's only one, if any.
    return await user_out(db, user, None)


@router.post(
    "/auth/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Log out",
)
async def logout(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_session)],
    _user: Annotated[User, Depends(current_user)],
) -> None:
    """Delete the session row (immediate server-side death) and clear cookies."""
    raw = request.cookies.get(SESSION_COOKIE)
    if raw:
        await revoke_session(db, raw)
    _clear_cookies(response)


@router.get("/auth/me", response_model=UserOut, summary="The authenticated user")
async def me(
    request: Request,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> UserOut:
    """Works with either credential: session cookie or bearer token.

    Also with no household to work in: ``active_household`` is then null.
    """
    return await user_out(db, user, getattr(request.state, "credential", None))


class AccountDeleteIn(BaseModel):
    """Body of DELETE /api/auth/me: your password again, so a browser left open cannot do it."""

    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=1024)


def _clear_cookies(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        SESSION_COOKIE, path="/", httponly=True, secure=settings.cookie_secure, samesite="lax"
    )
    response.delete_cookie(CSRF_COOKIE, path="/", secure=settings.cookie_secure, samesite="lax")


@router.delete(
    "/auth/me",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete your account",
    responses={
        403: {"description": "The password is wrong"},
        409: {
            "description": "You are the only owner of a household with other members, or "
            "the last active operator"
        },
    },
)
async def delete_me(
    payload: AccountDeleteIn,
    response: Response,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Delete your account for good (docs/api.md §1.9.7, docs/admin.md §1.1.5).

    Each household you are the only member of is erased; your Ask
    conversations, saved views, exports, sessions, tokens, MCP connections and
    memberships go everywhere; in the households that remain, what you filed
    stays, with no author.
    """
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="That is not your password, so your account was not deleted.",
        )
    if user.is_admin and user.is_active:
        # The operator's mutations take this lock (api/admin/users.py), so two
        # operators cannot both step down at once.
        await db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ADMIN_MUTATION_LOCK_KEY}
        )
        if await erase_service.active_operator_count(db) <= 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You are the only operator of this Library, so your account was not "
                "deleted. Make someone else the operator first.",
            )
    try:
        erased = await erase_service.delete_account(db, user.id)
    except erase_service.AccountDeletionRefused as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    except erase_service.ErasureRefused as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    await db.commit()
    for household_id in erased:
        await defer_erasure(household_id)
    _clear_cookies(response)


@router.post(
    "/auth/active-household",
    response_model=UserOut,
    summary="Choose the household this browser session works in",
    responses={
        403: {"description": "You are not a member of that household"},
        409: {"description": "An API token is bound to its household and cannot switch"},
    },
)
async def choose_active_household(
    request: Request,
    payload: ActiveHouseholdIn,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> UserOut:
    """Switch this browser session to another of your households; returns ``/auth/me``.

    Only a member switches to a household, and only a browser session
    switches: an API token works in the one household it was issued for, so
    it gets a ``409``. The web app reloads after switching (docs/frontend.md).
    """
    credential = getattr(request.state, "credential", None)
    if not isinstance(credential, SessionModel):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An API token works in the one household it was issued for and cannot "
            "switch. Create a token while working in the household you want.",
        )
    members = await memberships_of(db, user.id)
    if payload.household_id not in members:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of that household, so you cannot work in it. "
            "Ask one of its owners or admins for an invite.",
        )
    credential.active_household_id = payload.household_id
    await db.commit()
    return await user_out(db, user, credential)


@router.get(
    "/auth/tokens",
    response_model=list[TokenInfo],
    summary="List your API tokens",
)
async def list_tokens(
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(current_user)],
) -> list[TokenInfo]:
    """Your tokens, newest first — names and timestamps only, never secrets."""
    tokens = (
        (
            await db.execute(
                select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return [
        TokenInfo(
            id=token.id,
            name=token.name,
            created_at=token.created_at,
            last_used_at=token.last_used_at,
            revoked_at=token.revoked_at,
            household_id=token.household_id,
        )
        for token in tokens
    ]


@router.post(
    "/auth/tokens",
    response_model=TokenCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an API token",
    responses={
        403: {"description": "The user belongs to no household"},
        409: {"description": "The user belongs to several and this session chose none"},
    },
)
async def create_token(
    payload: TokenCreateRequest,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(current_user)],
    household_id: Annotated[int, Depends(current_household)],
) -> TokenCreatedResponse:
    """Returns the bearer secret — the only time it is ever shown.

    The token is tied to the household this request works in
    (``current_household``: the session's chosen household or the user's only
    one), and reads and writes only that household. With none to use, the
    dependency answers 403 or 409 and nothing is created.
    """
    raw, token = await create_api_token(db, user, payload.name, household_id=household_id)
    return TokenCreatedResponse(
        id=token.id,
        name=token.name,
        token=raw,
        created_at=token.created_at,
        household_id=household_id,
    )


@router.delete(
    "/auth/tokens/{token_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an API token",
    responses={404: {"description": "No such token of yours"}},
)
async def delete_token(
    token_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(current_user)],
) -> None:
    """Sets revoked_at; takes effect immediately. Other users' tokens 404."""
    if not await revoke_api_token(db, user, token_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="token not found")


# ------------------------------------------------- the account's email and password


class EmailIn(BaseModel):
    """Body of the routes that mail an address: resend a verification, forgot a password."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=1, max_length=MAX_EMAIL_LENGTH)


class TokenIn(BaseModel):
    """Body of ``POST /api/auth/verify-email``: the token from the mail's link.

    ``password`` is needed only for an account from signup (docs/accounts.md §1.7).
    """

    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=MAX_TOKEN_LENGTH)
    password: str | None = Field(default=None, min_length=1, max_length=1024)


class PasswordResetIn(BaseModel):
    """Body of ``POST /api/auth/reset-password``."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=MAX_TOKEN_LENGTH)
    password: str = Field(min_length=1, max_length=1024)


class PasswordChangeIn(BaseModel):
    """Body of ``POST /api/auth/password``."""

    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


def _too_many(wait: int) -> HTTPException:
    minutes = math.ceil(wait / 60)
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"Too many requests. Try again in {minutes} minute{'' if minutes == 1 else 's'}.",
        headers={"Retry-After": str(wait)},
    )


def _limit(request: Request, route: account_limits.AccountRoute) -> None:
    """Count the request against its per-client limit; 429 over it."""
    settings = get_settings()
    client = client_key(request, settings.trusted_client_ip_header, settings.trusted_proxy_cidrs)
    wait = account_limits.client_wait(route, client)
    if wait:
        raise _too_many(wait)


def _address(raw: str) -> str:
    email = normalise_email(raw)
    if email is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="That does not look like an email address.",
        )
    return email


async def _password_or_422(password: str) -> None:
    problem = await password_problem(password)
    if problem is not None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=problem)


_MAILED: dict[int | str, dict[str, Any]] = {
    202: {"description": "Accepted, whether or not the address has an account"},
    422: {"description": "Not an email address"},
    429: {"description": "Too many requests from this client; see Retry-After"},
}


@login_router.post(
    "/auth/verify-email",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Confirm an account's email address",
    responses={
        400: {"description": "The link was used, has expired, or is not a link Library sent"},
        403: {"description": "An account from signup: the password chosen at signup is needed"},
        429: {"description": "Too many requests, or wrong passwords on this link; see Retry-After"},
    },
)
async def verify_email(
    request: Request,
    payload: TokenIn,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Use the token from a verification mail (docs/accounts.md §1.2). Signs no one in.

    An account from signup also needs ``password``, the one chosen at signup:
    without it, or with a wrong one, the answer is 403 and the link keeps
    working. Five wrong passwords on one link in an hour, and it answers 429
    until the hour is up. Verifying such an account creates its household (§1.7).
    """
    _limit(request, account_limits.AccountRoute.VERIFY_EMAIL)
    wait = account_limits.verify_password_wait(payload.token)
    if wait:
        raise _too_many(wait)
    try:
        await account_service.verify_email(db, payload.token, payload.password)
    except account_service.InvalidLinkError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from None
    except account_service.SignupPasswordError as error:
        if payload.password is not None:
            # Asking without a password is the page's first step; a wrong one counts.
            account_limits.count_verify_password_failure(payload.token)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error)) from None


@login_router.post(
    "/auth/verify-email/resend",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Send another verification mail",
    responses=_MAILED,
)
async def resend_verification(
    request: Request, payload: EmailIn, background: BackgroundTasks
) -> Response:
    """The same 202 for every address. A mail goes only to an account with this
    address still unverified, and at most 3 an hour (docs/accounts.md §1.5)."""
    _limit(request, account_limits.AccountRoute.RESEND_VERIFICATION)
    background.add_task(queue_account_mail, _address(payload.email), TokenPurpose.VERIFY_EMAIL)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@login_router.post(
    "/auth/forgot-password",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ask for a password reset mail",
    responses=_MAILED,
)
async def forgot_password(
    request: Request, payload: EmailIn, background: BackgroundTasks
) -> Response:
    """The same 202 for every address (OWASP). A mail goes only to an active account
    with this address verified, and at most 3 an hour (docs/accounts.md §1.5)."""
    _limit(request, account_limits.AccountRoute.FORGOT_PASSWORD)
    background.add_task(queue_account_mail, _address(payload.email), TokenPurpose.RESET_PASSWORD)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@login_router.post(
    "/auth/reset-password",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Choose a new password with a reset link",
    responses={
        400: {"description": "The link was used, has expired, or is not a link Library sent"},
        422: {"description": "The password fails the password policy"},
        429: {"description": "Too many requests from this client; see Retry-After"},
    },
)
async def reset_password(
    request: Request,
    payload: PasswordResetIn,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Set the password, then sign the account out everywhere: every session, API
    token and connected app is revoked, and its sign-in lockouts lifted.

    The link is checked before the password, and used only when the password
    passes, so a refused password leaves the link working.
    """
    _limit(request, account_limits.AccountRoute.RESET_PASSWORD)
    try:
        await account_service.check_reset_link(db, payload.token)
        await _password_or_422(payload.password)
        await account_service.reset_password(db, payload.token, payload.password)
    except account_service.InvalidLinkError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from None


@router.post(
    "/auth/password",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Change your password",
    responses={
        403: {"description": "The current password is wrong, or the request used an API token"},
        422: {"description": "The new password fails the password policy"},
        429: {"description": "Too many wrong current passwords; see Retry-After"},
    },
)
async def change_password(
    request: Request,
    payload: PasswordChangeIn,
    user: Annotated[User, Depends(current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Change the password of a browser session's account. This session stays signed in;
    every other session, API token and connected app is revoked."""
    credential = getattr(request.state, "credential", None)
    if not isinstance(credential, SessionModel):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Change the password in the web app: an API token cannot.",
        )
    wait = account_limits.password_change_wait(user.id)
    if wait:
        raise _too_many(wait)
    await _password_or_422(payload.new_password)
    try:
        await account_service.change_password(
            db,
            user,
            payload.current_password,
            payload.new_password,
            keep_session_id=credential.id,
        )
    except account_service.WrongPasswordError as error:
        account_limits.count_password_change_failure(user.id)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error)) from None


# ------------------------------------------------------------------ public signup

#: The login answer for an account from signup with its email not confirmed.
SIGNUP_UNVERIFIED: str = (
    "Confirm your email address first: open the link in the mail Library sent. "
    "No mail? Ask for another one from the signup page."
)

#: Where the web app finds the operator's terms and privacy notice.
TERMS_URL: str = "/api/legal/terms"
PRIVACY_URL: str = "/api/legal/privacy"


class LegalOut(BaseModel):
    """A legal page: the version a signup accepts, and the operator's Markdown."""

    version: str
    markdown: str


def _legal_page(page: legal.LegalPage) -> LegalOut:
    text = legal.load(page, get_settings())
    if text is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    return LegalOut(version=text.version, markdown=text.markdown)


@login_router.get(
    "/legal/terms",
    response_model=LegalOut,
    tags=["legal"],
    summary="The operator's terms of use",
    responses={404: {"description": "The operator has not set them up"}},
)
async def legal_terms() -> LegalOut:
    """Public, whether or not signup is on (docs/accounts.md §1.8)."""
    return _legal_page(legal.LegalPage.TERMS)


@login_router.get(
    "/legal/privacy",
    response_model=LegalOut,
    tags=["legal"],
    summary="The operator's privacy notice",
    responses={404: {"description": "The operator has not set it up"}},
)
async def legal_privacy() -> LegalOut:
    """Public, whether or not signup is on (docs/accounts.md §1.8)."""
    return _legal_page(legal.LegalPage.PRIVACY)


def _signup_on() -> None:
    """Every signup route answers 404 while ``LIBRARY_SIGNUP_ENABLED`` is off.

    A route dependency, so it runs before the body is read: with the flag off a
    malformed body gets the same 404, and nothing shows the route exists.
    """
    if not get_settings().signup_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


class SignupConfigOut(BaseModel):
    """What the signup page needs to draw its form.

    The three terms fields are all ``null`` when the operator has set up no
    terms (``accounts.signup.terms_apply``): the form then asks for no
    acceptance (docs/accounts.md §1.8).
    """

    terms_version: str | None
    terms_url: str | None
    privacy_url: str | None
    password_min_length: int
    password_max_length: int


class SignupIn(BaseModel):
    """Body of ``POST /api/auth/signup``."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=1, max_length=MAX_EMAIL_LENGTH)
    password: str = Field(min_length=1, max_length=1024)
    display_name: str = Field(min_length=1, max_length=100)
    # Both may be left out when no terms apply (``accounts.signup.terms_apply``).
    accept_terms: bool = False
    terms_version: str | None = Field(default=None, min_length=1, max_length=32)
    altcha: str = Field(min_length=1, max_length=4096)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


@login_router.get(
    "/auth/signup/config",
    dependencies=[Depends(_signup_on)],
    response_model=SignupConfigOut,
    summary="Whether signup is open, and what its form needs",
    responses={404: {"description": "Signup is off"}},
)
async def signup_config() -> SignupConfigOut:
    """200 while signup is on, 404 while it is off: the web app shows a signup link
    only after a 200 (docs/accounts.md §1.7)."""
    settings = get_settings()
    terms = signup.terms_apply(settings)
    return SignupConfigOut(
        terms_version=settings.signup_terms_version if terms else None,
        terms_url=TERMS_URL if terms else None,
        privacy_url=PRIVACY_URL if terms else None,
        password_min_length=password_policy.MIN_LENGTH,
        password_max_length=password_policy.MAX_LENGTH,
    )


@login_router.get(
    "/auth/signup/challenge",
    dependencies=[Depends(_signup_on)],
    summary="A proof-of-work challenge for the signup form",
    responses={
        404: {"description": "Signup is off"},
        429: {"description": "Too many requests from this client; see Retry-After"},
    },
)
async def signup_challenge(request: Request) -> JSONResponse:
    """A signed ALTCHA challenge, in the shape the ALTCHA widget's ``challengeurl``
    expects. Never cached: each one can be spent once."""
    _limit(request, account_limits.AccountRoute.SIGNUP_CHALLENGE)
    return JSONResponse(signup.new_challenge(), headers={"Cache-Control": "no-store"})


@login_router.post(
    "/auth/signup",
    dependencies=[Depends(_signup_on)],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Create an account",
    responses={
        202: {"description": "Accepted, whether or not the address has an account"},
        400: {"description": "The proof of work is missing, wrong, expired or already used"},
        404: {"description": "Signup is off"},
        422: {
            "description": "Not an email address, terms not accepted (when they apply), "
            "or a weak password"
        },
        429: {"description": "A per-client, per-domain or daily limit; see Retry-After"},
    },
)
async def create_signup(
    request: Request, payload: SignupIn, background: BackgroundTasks
) -> Response:
    """Check a signup and answer 202; the account is made after the answer.

    The same 202 for an address that has an account and one that does not:
    the password is hashed for both, and finding the address happens after
    the answer (``accounts.signup.complete_signup``). A new address gets a
    verification mail, a known one a mail that says it has an account.
    """
    settings = get_settings()
    _limit(request, account_limits.AccountRoute.SIGNUP)
    try:
        proof = signup.verify_proof(payload.altcha, settings)
    except signup.ProofOfWorkError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from None
    email = _address(payload.email)
    display_name = " ".join(payload.display_name.split())
    if not display_name:
        raise _unprocessable("Enter a name.")
    # With no terms set up there is nothing to accept, and the account records
    # no version even if a stale page sends one (docs/accounts.md §1.8).
    terms_version: str | None = None
    if signup.terms_apply(settings):
        if not payload.accept_terms:
            raise _unprocessable("Accept the terms and the privacy notice to create an account.")
        if payload.terms_version != settings.signup_terms_version:
            raise _unprocessable("The terms have changed. Reload the page to read the new ones.")
        terms_version = payload.terms_version
    await _password_or_422(payload.password)
    client = client_key(request, settings.trusted_client_ip_header, settings.trusted_proxy_cidrs)
    async with no_household_session() as session:
        try:
            await signup.spend(session, proof)
        except signup.ProofOfWorkError as error:  # a replay
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(error)) from None
        try:
            await signup.count_attempt(session, client, email)
        except signup.SignupLimitError as error:
            await session.commit()  # the challenge stays spent
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=str(error),
                headers={"Retry-After": str(signup.LIMIT_RETRY_AFTER)},
            ) from None
        await session.commit()
    form = signup.SignupForm(
        email=email,
        password_hash=hash_password(payload.password),
        display_name=display_name,
        terms_version=terms_version,
    )
    background.add_task(signup.complete_signup, form)
    return Response(status_code=status.HTTP_202_ACCEPTED)
