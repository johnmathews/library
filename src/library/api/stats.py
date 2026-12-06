"""Statistics over the household's documents.

Thin by design: the series is ``structured_query.count_over_time``, the same
aggregate Ask and MCP answer from. This module parses the query string, calls
``query_documents`` and serialises; it builds no SQL.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from library.db import get_session
from library.schemas import DocumentsOverTimeOut, DocumentsOverTimeQuery
from library.search import DocumentFilters
from library.structured_query import query_documents

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get(
    "/documents-over-time",
    response_model=DocumentsOverTimeOut,
    # A row without a split carries no `by_source` key at all.
    response_model_exclude_unset=True,
    summary="How many documents were added (or dated) in each period",
)
async def documents_over_time(
    params: Annotated[DocumentsOverTimeQuery, Query()],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> DocumentsOverTimeOut:
    """A zero-filled count per month, week or day, with coverage and timeline.

    Read-only, in the caller's household; any member may call it, a viewer
    included. The date window bounds the counted field (``date_field``).
    """
    result = await query_documents(
        db,
        filters=DocumentFilters(
            kind_slug=params.kind,
            source=params.source,
            date_from=params.date_from,
            date_to=params.date_to,
        ),
        aggregate="count_over_time",
        group_by=params.split,
        interval=params.interval,
        date_field=params.date_field,
    )
    return DocumentsOverTimeOut.model_validate(result)
