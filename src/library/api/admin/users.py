"""User management plus the system/architecture/coverage read-only views."""

import json
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

import library
from library.api.admin._base import _ADMIN_MUTATION_LOCK_KEY, router
from library.auth.deps import current_user, household_for_route
from library.auth.password_policy import password_problem
from library.auth.passwords import hash_password
from library.auth.service import revoke_all_credentials
from library.budget_backfill import budget_skipped_count
from library.config import Settings, get_settings
from library.db import get_session
from library.households.service import MAX_HOUSEHOLD_NAME, add_member, create_household
from library.models import Document, DocumentStatus, Household, HouseholdRole, User

# Settings fields safe to surface in the system view: operational knobs only,
# never secrets (API keys, passwords) or internal URLs (db, embedder, mail host).
_SAFE_CONFIG_FIELDS: tuple[str, ...] = (
    "environment",
    "max_upload_bytes",
    "session_ttl_days",
    "cookie_secure",
    "ocr_languages",
    "extraction_enabled",
    "extraction_model",
    "extraction_daily_budget_usd",
    "markdown_enabled",
    "markdown_model",
    "markdown_daily_budget_usd",
    "embedding_enabled",
    "embedding_model_name",
    "ask_model",
)

# Static deployment topology (the docker-compose services); descriptive context
# for the admin, kept in sync with docker-compose.yml + docs/architecture.md.
_DEPLOYMENT_SERVICES: list[dict[str, str]] = [
    {"name": "api", "role": "FastAPI web server + this admin surface"},
    {"name": "worker", "role": "Procrastinate job worker (OCR, extract, markdown, embed)"},
    {"name": "db", "role": "PostgreSQL 17 + pgvector (metadata, queue, embeddings)"},
    {"name": "embedder", "role": "text-embeddings-inference sidecar (bge-m3)"},
    {"name": "migrate", "role": "one-shot Alembic upgrade on deploy"},
]

# Markdown docs surfaced read-only in the Architecture view (from settings.docs_dir).
_ARCHITECTURE_DOCS: tuple[str, ...] = ("architecture.md", "ingestion.md")


class DbStats(BaseModel):
    """Aggregate counts over the library's content and job queue."""

    documents_total: int = Field(description="Non-deleted documents.")
    documents_deleted: int
    documents_by_status: dict[str, int] = Field(description="Non-deleted documents per status.")
    users_total: int
    users_active: int
    jobs_total: int
    jobs_active: int = Field(description="Jobs in 'todo' or 'doing'.")
    extraction_cost_usd_total: float = Field(description="Summed Claude extraction spend.")
    documents_budget_skipped: int = Field(
        description="Documents whose extraction/markdown was last skipped by the daily "
        "LLM budget — run `library backfill` (or enable budget_backfill) to fill them."
    )


class SystemInfo(BaseModel):
    """Version, build, deployment, redacted config, and live DB stats."""

    version: str
    git_sha: str | None
    deployment: list[dict[str, str]]
    config: dict[str, Any]
    stats: DbStats


class CoverageFile(BaseModel):
    """One file's line-coverage percentage (for the worst-offenders list)."""

    path: str
    pct: float


class CoverageSide(BaseModel):
    """One side (backend/frontend) of the coverage summary.

    The per-file fields are optional and default to empty so older baked
    summaries (totals-only) still validate.
    """

    pct: float | None
    threshold: float | None = None
    files_total: int | None = None
    files_below_gate: int | None = None
    worst_files: list[CoverageFile] = []


class CoverageTestType(BaseModel):
    """One CI test type (mirrors a job in .github/workflows/ci.yml).

    ``has_coverage`` is true for the two unit suites that report line coverage
    (backend/frontend, detailed in the matching ``CoverageSide``); false for
    e2e and compose-smoke, which are pass/fail gates with no line coverage.
    """

    key: str
    label: str
    runner: str
    has_coverage: bool
    description: str


class CoverageInfo(BaseModel):
    """Test coverage, read from the CI-baked summary (see docs/admin.md)."""

    available: bool
    backend: CoverageSide | None = None
    frontend: CoverageSide | None = None
    # Empty for older baked summaries that predate the test-type enumeration.
    test_types: list[CoverageTestType] = []
    generated_at: str | None = None
    git_sha: str | None = None


class ArchitectureDoc(BaseModel):
    """One rendered-on-the-client markdown doc."""

    name: str
    title: str
    markdown: str


class ArchitectureOut(BaseModel):
    """The architecture/ingestion docs available in this deployment."""

    docs: list[ArchitectureDoc]


class AdminUserOut(BaseModel):
    """A user as seen by an admin (no secrets)."""

    id: int
    username: str
    display_name: str
    is_admin: bool
    is_active: bool
    created_at: datetime


class AdminUserCreate(BaseModel):
    """Body of POST /api/admin/users.

    The household the user joins: a new one named ``new_household_name``,
    which they own; or the existing ``household_id``; or, with neither, the
    household the operator's request works in. Not both.
    """

    model_config = ConfigDict(extra="forbid")

    username: Annotated[str, StringConstraints(min_length=1, max_length=150)]
    password: Annotated[str, StringConstraints(min_length=1)]
    display_name: str = ""
    is_admin: bool = False
    new_household_name: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_HOUSEHOLD_NAME),
        ]
        | None
    ) = Field(default=None, description="Create a household of this name, owned by the user.")
    household_id: int | None = Field(
        default=None, ge=1, description="Join this existing household instead."
    )
    role: HouseholdRole | None = Field(
        default=None,
        description="Their role in an existing household. Default: owner when is_admin, "
        "else member. A new household's founder is always its owner.",
    )


class AdminUserCreatedOut(AdminUserOut):
    """The user just created, and the household they joined."""

    household_id: int
    household_role: HouseholdRole


class AdminUserUpdate(BaseModel):
    """Body of PATCH /api/admin/users/{id}; only provided fields change."""

    is_admin: bool | None = None
    is_active: bool | None = None


def _user_out(user: User) -> AdminUserOut:
    return AdminUserOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_admin=user.is_admin,
        is_active=user.is_active,
        created_at=user.created_at,
    )


def _safe_config(settings: Settings) -> dict[str, Any]:
    """The secret-free operational subset of settings for the system view."""
    return {field: getattr(settings, field) for field in _SAFE_CONFIG_FIELDS}


async def _db_stats(session: AsyncSession) -> DbStats:
    by_status_rows = (
        await session.execute(
            select(Document.status, func.count())
            .where(Document.deleted_at.is_(None))
            .group_by(Document.status)
        )
    ).all()
    by_status = {str(status_value): count for status_value, count in by_status_rows}
    documents_total = sum(by_status.values())
    documents_deleted = (
        await session.execute(
            select(func.count()).select_from(Document).where(Document.deleted_at.is_not(None))
        )
    ).scalar_one()

    users_total = (await session.execute(select(func.count()).select_from(User))).scalar_one()
    users_active = (
        await session.execute(select(func.count()).select_from(User).where(User.is_active))
    ).scalar_one()

    jobs_total = (
        await session.execute(text("SELECT count(*) FROM procrastinate_jobs"))
    ).scalar_one()
    jobs_active = (
        await session.execute(
            text("SELECT count(*) FROM procrastinate_jobs WHERE status IN ('todo', 'doing')")
        )
    ).scalar_one()

    extraction_cost = (
        await session.execute(
            text(
                "SELECT COALESCE(sum((extra -> 'extraction' ->> 'cost_usd')::float8), 0) "
                "FROM documents WHERE extra ? 'extraction'"
            )
        )
    ).scalar_one()

    # Stable ordering by the pipeline's natural progression for the UI.
    ordered = {
        member.value: by_status.get(member.value, 0)
        for member in DocumentStatus
        if member.value in by_status
    }
    documents_budget_skipped = await budget_skipped_count(session)

    return DbStats(
        documents_total=documents_total,
        documents_deleted=documents_deleted,
        documents_by_status=ordered,
        users_total=users_total,
        users_active=users_active,
        jobs_total=jobs_total,
        jobs_active=jobs_active,
        extraction_cost_usd_total=round(float(extraction_cost), 4),
        documents_budget_skipped=documents_budget_skipped,
    )


@router.get("/system", response_model=SystemInfo, summary="System & infra context")
async def system_info(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> SystemInfo:
    """App version + build, deployment topology, redacted config, and live stats."""
    settings = get_settings()
    return SystemInfo(
        version=library.__version__,
        git_sha=settings.git_sha,
        deployment=_DEPLOYMENT_SERVICES,
        config=_safe_config(settings),
        stats=await _db_stats(session),
    )


def _doc_title(markdown: str, fallback: str) -> str:
    """First level-1 heading, else the filename."""
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return fallback


@router.get("/architecture", response_model=ArchitectureOut, summary="Architecture docs")
async def architecture() -> ArchitectureOut:
    """The architecture/ingestion markdown docs baked into this deployment.

    Missing files are skipped (a slim image may omit docs/); the client renders
    the returned markdown.
    """
    docs_dir: Path = get_settings().docs_dir
    docs: list[ArchitectureDoc] = []
    for name in _ARCHITECTURE_DOCS:
        path = docs_dir / name
        try:
            markdown = path.read_text(encoding="utf-8")
        except OSError:
            continue  # missing/unreadable (e.g. a slim image) → skip, degrade gracefully
        docs.append(ArchitectureDoc(name=name, title=_doc_title(markdown, name), markdown=markdown))
    return ArchitectureOut(docs=docs)


@router.get("/coverage", response_model=CoverageInfo, summary="Test coverage")
async def coverage() -> CoverageInfo:
    """Backend + frontend coverage from the CI-baked summary; unavailable in dev."""
    path: Path = get_settings().coverage_summary_path
    if not path.is_file():
        return CoverageInfo(available=False)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return CoverageInfo(available=False)
    return CoverageInfo(
        available=True,
        backend=CoverageSide.model_validate(data["backend"]) if data.get("backend") else None,
        frontend=CoverageSide.model_validate(data["frontend"]) if data.get("frontend") else None,
        test_types=[CoverageTestType.model_validate(t) for t in data.get("test_types") or []],
        generated_at=data.get("generated_at"),
        git_sha=data.get("git_sha"),
    )


@router.get("/users", response_model=list[AdminUserOut], summary="List users")
async def list_users(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[AdminUserOut]:
    """Every user, oldest first — roles and active state, never secrets."""
    users = (await session.execute(select(User).order_by(User.id))).scalars().all()
    return [_user_out(user) for user in users]


@router.post(
    "/users",
    response_model=AdminUserCreatedOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a user",
    responses={
        409: {"description": "Username already exists"},
        422: {
            "description": "The password fails the password policy, or the household is "
            "missing, unknown or named twice; `detail` says why"
        },
    },
)
async def create_user(
    payload: AdminUserCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
    worked_in: Annotated[int | None, Depends(household_for_route)],
) -> AdminUserCreatedOut:
    """Create a user (optionally the operator) in a household, with their recipient there.

    Mirrors the `library user add` CLI, except that a password failing the
    policy (``library.auth.password_policy``) is refused here, while the CLI
    only warns. The user joins a new household (``new_household_name``, as
    its owner), an existing one (``household_id``), or the household this
    request works in. Their recipient, named by display name (falling back to
    the username), is made in that household, so documents there addressed
    to either name resolve to it (docs/admin.md §1.2.4).
    """
    if payload.new_household_name is not None and payload.household_id is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Give new_household_name or household_id, not both.",
        )
    if payload.new_household_name is not None and payload.role not in (None, HouseholdRole.OWNER):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Whoever founds a new household is its owner; leave role out.",
        )
    household_id = payload.household_id if payload.household_id is not None else worked_in
    if payload.new_household_name is None:
        if household_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Say which household the user joins: household_id for an existing "
                "one, or new_household_name for a new one.",
            )
        found = (
            await session.execute(select(Household.erasing_at).where(Household.id == household_id))
        ).one_or_none()
        if found is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"There is no household {household_id}.",
            )
        if found.erasing_at is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Household {household_id} is being erased, so no one can join it.",
            )
    existing = (
        await session.execute(select(User).where(User.username == payload.username))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"username already exists: {payload.username!r}",
        )
    problem = await password_problem(payload.password)
    if problem is not None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=problem)
    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name,
        is_admin=payload.is_admin,
    )
    session.add(user)
    await session.flush()  # assign user.id before the membership and recipient
    if payload.new_household_name is not None:
        household = await create_household(session, user.id, payload.new_household_name)
        joined, role = household.id, HouseholdRole.OWNER
    else:
        assert household_id is not None
        role = payload.role or (HouseholdRole.OWNER if payload.is_admin else HouseholdRole.MEMBER)
        await add_member(session, household_id, user, role)
        joined = household_id
    await session.commit()
    await session.refresh(user)
    return AdminUserCreatedOut(
        **_user_out(user).model_dump(), household_id=joined, household_role=role
    )


async def _active_admin_count(session: AsyncSession) -> int:
    return (
        await session.execute(
            select(func.count()).select_from(User).where(User.is_admin, User.is_active)
        )
    ).scalar_one()


@router.patch(
    "/users/{user_id}",
    response_model=AdminUserOut,
    summary="Update a user's role / active state",
    responses={
        404: {"description": "Unknown user"},
        409: {"description": "Would remove the last active admin"},
    },
)
async def update_user(
    user_id: int,
    payload: AdminUserUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AdminUserOut:
    """Promote/demote admin and activate/deactivate.

    Guards against locking everyone out: the change cannot drop the number of
    active admins to zero. Deactivating a user also revokes their sessions and
    tokens (mirrors the `library user disable` CLI).
    """
    # Serialise concurrent admin-role mutations so the last-admin count below is
    # race-safe (released automatically at commit/rollback).
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ADMIN_MUTATION_LOCK_KEY}
    )
    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user not found")

    provided = payload.model_dump(exclude_unset=True)
    was_active_admin = user.is_admin and user.is_active
    if "is_admin" in provided and provided["is_admin"] is not None:
        user.is_admin = provided["is_admin"]
    if "is_active" in provided and provided["is_active"] is not None:
        user.is_active = provided["is_active"]

    # If this user *was* the/an active admin and is losing that status, make
    # sure at least one active admin remains.
    now_active_admin = user.is_admin and user.is_active
    if was_active_admin and not now_active_admin and await _active_admin_count(session) == 0:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="cannot remove the last active admin",
        )

    await session.commit()
    if not user.is_active:
        await revoke_all_credentials(session, user.id)
    await session.refresh(user)
    return _user_out(user)


@router.delete(
    "/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    summary="Delete a user",
    responses={
        400: {"description": "Cannot delete your own account"},
        404: {"description": "Unknown user"},
        409: {"description": "Would remove the last active admin"},
    },
)
async def delete_user(
    user_id: int,
    current: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Permanently delete a user.

    Guards (checked under the same advisory lock as role changes so the count is
    race-safe): deleting the **last active admin** is refused (409), and deleting
    **your own account** is refused (400). The last-admin check runs first, so a
    sole admin trying to remove themselves gets the clearer 409.

    The deleted user's linked recipient survives — ``recipients.user_id`` is
    ``ON DELETE SET NULL``, so it is merely unlinked and documents addressed to
    that person stay addressed. Sessions and API tokens cascade away with the row.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ADMIN_MUTATION_LOCK_KEY}
    )
    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user not found")

    if user.is_admin and user.is_active and await _active_admin_count(session) <= 1:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="cannot delete the last active admin",
        )
    if user.id == current.id:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="cannot delete your own account",
        )

    await session.delete(user)
    await session.commit()
