"""Pushes go only to a current member of the household, read against Postgres.

``tests/test_notifications.py`` covers each dispatcher's opt-in logic over a
fake session; this module runs the membership queries for real. Each test has
its positive control: the same owner, while a member, is told.

The document pushes run as the worker does, on app sessions in the
document's household; the email pushes as the poll does, on system sessions
that carry no household, so the membership check cannot lean on row-level
security.
"""

import hashlib
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from library import notifications
from library.db import get_sessionmaker
from library.models import Document, DocumentSource, HouseholdMembership, HouseholdRole, User
from library.notifications import (
    PushoverResult,
    dispatch_attachments_dropped_notification,
    dispatch_document_completion,
    dispatch_document_notification,
    dispatch_email_held_notification,
    dispatch_loaded_document_notification,
)
from library.schemas import NotificationEvent
from library.tenancy import household_context, system_sessionmaker

pytestmark = pytest.mark.integration

_EVERY_EVENT = ["document_success", "processing_error", "duplicate", "email_held"]


@pytest.fixture
def sends(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    sent: list[dict[str, object]] = []

    async def capture(**kwargs: object) -> PushoverResult:
        sent.append(kwargs)
        return PushoverResult(ok=True, request_id="r")

    monkeypatch.setattr(notifications, "send_pushover", capture)
    return sent


@pytest.fixture
async def owner(session: AsyncSession) -> AsyncIterator[int]:
    """A user of household 1, opted into every push, written as the database owner."""
    user = User(
        username=f"owner-{uuid.uuid4().hex[:10]}",
        password_hash="x",
        preferences={
            "notifications": {
                "enabled": True,
                "pushover_app_token": "app",
                "pushover_user_key": "usr",
                "events": _EVERY_EVENT,
            }
        },
    )
    session.add(user)
    await session.flush()
    session.add(HouseholdMembership(household_id=1, user_id=user.id, role=HouseholdRole.MEMBER))
    await session.commit()
    yield user.id


async def _document(session: AsyncSession, uploader_id: int) -> Document:
    marker = uuid.uuid4().hex
    document = Document(
        household_id=1,
        sha256=hashlib.sha256(marker.encode()).hexdigest(),
        mime_type="application/pdf",
        source=DocumentSource.UPLOAD,
        original_filename=f"{marker}.pdf",
        title=f"Letter {marker}",
        uploader_id=uploader_id,
    )
    session.add(document)
    await session.commit()
    return document


async def _leave(session: AsyncSession, user_id: int) -> None:
    await session.execute(
        delete(HouseholdMembership).where(
            HouseholdMembership.user_id == user_id, HouseholdMembership.household_id == 1
        )
    )
    await session.commit()


async def test_document_pushes_stop_when_the_owner_leaves(
    session: AsyncSession,
    worker_database: None,
    owner: int,
    sends: list[dict[str, object]],
) -> None:
    document = await _document(session, owner)

    async def push_both() -> tuple[bool, bool]:
        with household_context(1):
            done = await dispatch_document_completion(
                get_sessionmaker(), document.id, household_id=1, needs_review=False
            )
            failed = await dispatch_document_notification(
                get_sessionmaker(),
                document.id,
                NotificationEvent.PROCESSING_ERROR,
                household_id=1,
            )
        return done, failed

    assert await push_both() == (True, True)  # the control: a member is told
    await _leave(session, owner)
    sends.clear()

    assert await push_both() == (False, False)
    assert sends == []


async def test_a_document_push_names_its_household(
    session: AsyncSession,
    worker_database: None,
    owner: int,
    second_household: int,
    sends: list[dict[str, object]],
) -> None:
    """A dispatcher handed another household than the document's tells no one."""
    document = await _document(session, owner)
    with household_context(1):
        sent = await dispatch_document_completion(
            get_sessionmaker(), document.id, household_id=second_household, needs_review=False
        )
    assert sent is False
    assert sends == []


async def test_the_duplicate_push_stops_when_the_owner_leaves(
    session: AsyncSession, owner: int, sends: list[dict[str, object]]
) -> None:
    document = await _document(session, owner)
    await session.refresh(document, ["uploader"])

    assert await dispatch_loaded_document_notification(
        session, document, NotificationEvent.DUPLICATE
    )
    await _leave(session, owner)
    sends.clear()

    assert not await dispatch_loaded_document_notification(
        session, document, NotificationEvent.DUPLICATE
    )
    assert sends == []


async def test_email_pushes_go_to_a_member_of_the_emails_household_only(
    worker_database: None,
    owner: int,
    second_household: int,
    sends: list[dict[str, object]],
) -> None:
    """On system sessions, as the poll sends them: a member of 1 only hears of 1's mail."""

    async def push_both(household_id: int) -> tuple[bool, bool]:
        with household_context(None):
            held = await dispatch_email_held_notification(
                system_sessionmaker(),
                owner,
                household_id=household_id,
                subject="Held",
                reason="newsletter",
            )
            dropped = await dispatch_attachments_dropped_notification(
                system_sessionmaker(),
                owner,
                household_id=household_id,
                subject="Dropped",
                filenames=["a.docx"],
            )
        return held, dropped

    assert await push_both(1) == (True, True)  # the control
    sends.clear()

    assert await push_both(second_household) == (False, False)
    assert sends == []
