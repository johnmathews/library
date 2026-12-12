"""Taxonomy REST endpoints: kinds, senders, recipients, and tags with document counts.

Backed by the shared ``library.taxonomy`` service (also used by the MCP
list tools). Authentication is enforced at include level in app.py
(session cookie or bearer token); see docs/api.md §1.9.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from library import taxonomy
from library.db import get_session
from library.extraction.kinds import MAX_HINT_CHARS
from library.models import Sender
from library.schemas import Colour, KindDetailOut
from library.tenancy import get_in_household

router: APIRouter = APIRouter(tags=["taxonomy"])


class KindWithCount(BaseModel):
    """One row of GET /api/kinds."""

    slug: str
    name: str
    document_count: int = Field(description="Non-deleted documents of this kind.")
    hint: str | None = Field(
        default=None,
        description=(
            "What the household says belongs under this kind. Extraction reads it "
            "when it picks a kind for a document. Null when the kind has none."
        ),
    )


class KindCreate(BaseModel):
    """Body of POST /api/kinds. An unknown field is refused, so a misspelt
    ``hint`` cannot be dropped while the call reports success."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=255)] = Field(
        description="Human display name for the new kind (e.g. 'Quote')."
    )
    hint: Annotated[str, StringConstraints(max_length=MAX_HINT_CHARS)] | None = Field(
        default=None,
        description=(
            "Optional: what belongs under this kind and what does not. Extraction "
            "reads it when it picks a kind for a document. Stored as one line."
        ),
    )


class KindNearDuplicate(BaseModel):
    """409 body when a new kind name is too similar to an existing one."""

    detail: str
    existing_slug: str
    existing_name: str


class SenderWithCount(BaseModel):
    """One row of GET /api/senders."""

    id: int
    name: str
    document_count: int = Field(description="Non-deleted documents from this sender.")
    #: A stored colour for this sender as a chart split value; null means the
    #: client derives a stable palette slot from `id` (spec §2.5).
    colour: str | None = None


class RecipientWithCount(BaseModel):
    """One row of GET /api/recipients."""

    id: int
    name: str
    document_count: int = Field(description="Non-deleted documents addressed to this recipient.")


class TagWithCount(BaseModel):
    """One row of GET /api/tags."""

    slug: str
    name: str
    document_count: int = Field(description="Non-deleted documents carrying this tag.")


@router.get("/kinds", response_model=list[KindWithCount], summary="List document kinds")
async def list_kinds(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[KindWithCount]:
    """The household's kinds, ordered by slug, with document counts and hints:
    the seeded set less any it deleted, plus any it added."""
    return [
        KindWithCount.model_validate(kind, from_attributes=True)
        for kind in await taxonomy.list_kinds(session)
    ]


@router.post(
    "/kinds",
    response_model=KindDetailOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a document kind",
    responses={
        409: {
            "model": KindNearDuplicate,
            "description": "Name is too similar to an existing kind",
        },
    },
)
async def create_kind(
    payload: KindCreate,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> KindDetailOut | JSONResponse:
    """Create a kind from a display name, deduping and standardising casing.

    An exact (case/whitespace-insensitive) match returns the existing kind with
    ``200`` rather than creating a duplicate; a brand-new kind is created with
    ``201``; a near-duplicate name is refused with a flat ``409`` carrying the
    existing kind so the client can point the user at it.
    """
    result = await taxonomy.create_kind(session, payload.name, payload.hint)
    if result.status == "empty_name":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="kind name must not be empty",
        )
    if result.status == "near_duplicate":
        assert result.existing is not None
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": (
                    f"a similar kind named {result.existing.name!r} already exists; "
                    "select it instead of creating a near-duplicate"
                ),
                "existing_slug": result.existing.slug,
                "existing_name": result.existing.name,
            },
        )
    assert result.kind is not None
    if result.status == "exists":
        response.status_code = status.HTTP_200_OK
    return KindDetailOut(slug=result.kind.slug, name=result.kind.name, hint=result.kind.hint)


@router.get("/senders", response_model=list[SenderWithCount], summary="List senders")
async def list_senders(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[SenderWithCount]:
    """All known senders, ordered by name, with document counts."""
    return [
        SenderWithCount.model_validate(sender, from_attributes=True)
        for sender in await taxonomy.list_senders(session)
    ]


class SenderPatch(BaseModel):
    """Edit a sender's display attributes. `colour` only, for now: a sender's
    name is derived from ingested documents and renaming one is a taxonomy
    operation with its own merge semantics (see the admin recipients route)."""

    colour: Colour | None = None


@router.patch("/senders/{sender_id}", response_model=SenderWithCount, summary="Edit a sender")
async def patch_sender(
    sender_id: int,
    body: SenderPatch,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> SenderWithCount:
    """Set or clear a sender's stored chart colour (spec §2.5).

    An absent `colour` leaves it alone; an explicit `null` clears it, returning
    the sender to a palette slot derived from its id.
    """
    sender = await get_in_household(session, Sender, sender_id)
    if sender is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"no sender with id {sender_id}"
        )
    if "colour" in body.model_fields_set:
        sender.colour = body.colour
    await session.commit()
    return SenderWithCount(
        id=sender.id,
        name=sender.name,
        document_count=await taxonomy.sender_document_count(session, sender_id),
        colour=sender.colour,
    )


@router.get("/recipients", response_model=list[RecipientWithCount], summary="List recipients")
async def list_recipients(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[RecipientWithCount]:
    """All known recipients, ordered by name, with document counts."""
    return [
        RecipientWithCount.model_validate(recipient, from_attributes=True)
        for recipient in await taxonomy.list_recipients(session)
    ]


@router.get("/tags", response_model=list[TagWithCount], summary="List tags")
async def list_tags(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[TagWithCount]:
    """All tags, ordered by name, with document counts."""
    return [
        TagWithCount.model_validate(tag, from_attributes=True)
        for tag in await taxonomy.list_tags(session)
    ]
