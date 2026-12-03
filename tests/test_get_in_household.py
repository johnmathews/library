"""``tenancy.get_in_household``: a row by id, only from the household being worked in.

These tests run on the owner's connection, which row-level security does not
filter, so whatever keeps another household's row out here is the helper's
own predicate: the app-level filter the ``bypass`` isolation pass judges
(docs/testing.md §1.5).
"""

import hashlib
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, raiseload

from library import tenancy
from library.models import (
    Document,
    DocumentComment,
    DocumentSource,
    DocumentStatus,
    Tag,
    User,
)
from library.tenancy import NoHouseholdError, get_in_household


def _document(household_id: int, label: str) -> Document:
    token = uuid.uuid4().hex
    return Document(
        household_id=household_id,
        sha256=hashlib.sha256(f"{label}-{token}".encode()).hexdigest(),
        mime_type="text/plain",
        source=DocumentSource.UPLOAD,
        status=DocumentStatus.INDEXED,
        title=f"{label} {token}",
    )


async def _seed(session: AsyncSession, *rows: Any) -> list[int]:
    session.add_all(rows)
    await session.commit()
    ids = [int(row.id) for row in rows]
    session.expunge_all()
    return ids


@pytest.fixture
def statements() -> Iterator[list[str]]:
    """Every SQL statement sent while the test runs, flattened to one line."""
    seen: list[str] = []

    def listener(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        seen.append(" ".join(statement.split()))

    event.listen(Engine, "before_cursor_execute", listener)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", listener)


async def test_returns_the_row_in_the_current_household(session: AsyncSession) -> None:
    (own,) = await _seed(session, _document(1, "own"))

    document = await get_in_household(session, Document, own)

    assert document is not None
    assert document.id == own
    assert document.household_id == 1


async def test_another_households_row_reads_like_an_unknown_id(
    session: AsyncSession, second_household: int
) -> None:
    own, foreign = await _seed(session, _document(1, "own"), _document(second_household, "b"))

    assert await get_in_household(session, Document, foreign) is None
    assert await get_in_household(session, Document, 2**62) is None
    # The control: the same call on the household's own row finds it.
    assert await get_in_household(session, Document, own) is not None


async def test_a_foreign_row_already_in_the_session_is_not_returned(
    session: AsyncSession, second_household: int
) -> None:
    """``session.get`` answers from the identity map without a query; the helper never does."""
    (foreign,) = await _seed(session, _document(second_household, "b"))
    assert await session.get(Document, foreign) is not None

    assert await get_in_household(session, Document, foreign) is None


async def test_the_sessions_own_household_comes_first(
    session: AsyncSession, second_household: int
) -> None:
    """A session bound to a household (``apply_household``) filters by it, as the listener does."""
    own, foreign = await _seed(session, _document(1, "own"), _document(second_household, "b"))
    session.info["household_id"] = second_household

    assert await get_in_household(session, Document, foreign) is not None
    assert await get_in_household(session, Document, own) is None


async def test_other_tenant_models(session: AsyncSession, second_household: int) -> None:
    (document_id,) = await _seed(session, _document(1, "commented"))
    comment_id, tag_id = await _seed(
        session,
        DocumentComment(household_id=1, document_id=document_id, body="A comment"),
        Tag(household_id=second_household, slug=f"t-{uuid.uuid4().hex[:8]}", name="T"),
    )

    comment = await get_in_household(session, DocumentComment, comment_id)
    assert comment is not None and comment.body == "A comment"
    assert await get_in_household(session, Tag, tag_id) is None


@pytest.mark.no_test_household
async def test_no_household_raises_instead_of_loading(session: AsyncSession) -> None:
    with tenancy.household_context(1):
        (own,) = await _seed(session, _document(1, "own"))

    with pytest.raises(NoHouseholdError):
        await get_in_household(session, Document, own)


async def test_a_model_without_household_id_is_refused(session: AsyncSession) -> None:
    with pytest.raises(TypeError, match="household_id"):
        await get_in_household(session, User, 1)


class _Scratch(DeclarativeBase):
    """A metadata of its own, never created: the refusal comes before any query."""


class _CompositeKey(_Scratch):
    __tablename__ = "composite_key_probe"

    household_id: Mapped[int] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)


async def test_a_composite_primary_key_is_refused(session: AsyncSession) -> None:
    with pytest.raises(TypeError, match="primary key"):
        await get_in_household(session, _CompositeKey, 1)


async def test_loader_options_are_applied(session: AsyncSession) -> None:
    (own,) = await _seed(session, _document(1, "own"))

    document = await get_in_household(session, Document, own, options=[raiseload(Document.events)])

    assert document is not None
    with pytest.raises(InvalidRequestError):
        _ = document.events


async def test_with_for_update_locks_the_row(session: AsyncSession, statements: list[str]) -> None:
    (own,) = await _seed(session, _document(1, "own"))
    statements.clear()

    assert await get_in_household(session, Document, own, with_for_update=True) is not None

    (load,) = [s for s in statements if s.startswith("SELECT documents.")]
    assert "documents.household_id = " in load
    assert load.endswith("FOR UPDATE")


async def test_costs_the_same_statements_as_session_get(
    session: AsyncSession, statements: list[str]
) -> None:
    """One more predicate on the primary-key load, and no extra statement.

    A document loads its ``selectin`` relationships in statements of their own,
    the same number either way.
    """
    (own,) = await _seed(session, _document(1, "own"))
    # Both loads run in one open transaction, so neither pays for its set_config.
    await session.connection()

    statements.clear()
    assert await session.get(Document, own) is not None
    by_get = list(statements)
    session.expunge_all()

    statements.clear()
    assert await get_in_household(session, Document, own) is not None
    by_helper = list(statements)

    assert len(by_helper) == len(by_get), (by_get, by_helper)
    assert "documents.household_id = " in by_helper[0]
