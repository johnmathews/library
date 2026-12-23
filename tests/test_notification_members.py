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
    dispatch_inbox_refused_notification,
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
    yield await _member(session, key="usr")


async def _member(
    session: AsyncSession, *, key: str, household_id: int = 1, events: list[str] | None = None
) -> int:
    """A member of ``household_id`` whose pushes go to the Pushover user ``key``."""
    user = User(
        username=f"member-{uuid.uuid4().hex[:10]}",
        password_hash="x",
        preferences={
            "notifications": {
                "enabled": True,
                "pushover_app_token": "app",
                "pushover_user_key": key,
                "events": _EVERY_EVENT if events is None else events,
            }
        },
    )
    session.add(user)
    await session.flush()
    session.add(
        HouseholdMembership(household_id=household_id, user_id=user.id, role=HouseholdRole.MEMBER)
    )
    await session.commit()
    return user.id


def _told(sends: list[dict[str, object]]) -> list[object]:
    """Whose devices were pushed to, once per push."""
    return sorted(str(send["user_key"]) for send in sends)


async def _document(session: AsyncSession, uploader_id: int | None) -> Document:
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


async def test_a_document_nobody_added_is_pushed_to_every_member(
    session: AsyncSession,
    worker_database: None,
    second_household: int,
    sends: list[dict[str, object]],
) -> None:
    """A scan from the inbox folder has no uploader: each member of its household
    who opted in gets one push, and nobody else does."""
    await _member(session, key="ann")
    await _member(session, key="ben")
    await _member(session, key="not-opted-in", events=["email_held"])
    await _member(session, key="other-household", household_id=second_household)
    document = await _document(session, None)

    with household_context(1):
        assert await dispatch_document_completion(
            get_sessionmaker(), document.id, household_id=1, needs_review=False
        )
    assert _told(sends) == ["ann", "ben"]

    sends.clear()
    with household_context(1):
        assert await dispatch_document_notification(
            get_sessionmaker(), document.id, NotificationEvent.PROCESSING_ERROR, household_id=1
        )
    assert _told(sends) == ["ann", "ben"]

    sends.clear()
    await session.refresh(document, ["uploader"])
    assert await dispatch_loaded_document_notification(
        session, document, NotificationEvent.DUPLICATE
    )
    assert _told(sends) == ["ann", "ben"]


async def test_a_document_someone_added_is_pushed_to_them_alone(
    session: AsyncSession,
    worker_database: None,
    owner: int,
    sends: list[dict[str, object]],
) -> None:
    """Another member hears nothing of it, not even once its uploader has left."""
    await _member(session, key="ann")
    document = await _document(session, owner)

    async def push() -> bool:
        with household_context(1):
            return await dispatch_document_completion(
                get_sessionmaker(), document.id, household_id=1, needs_review=False
            )

    assert await push()
    assert _told(sends) == ["usr"]
    await _leave(session, owner)
    sends.clear()
    assert not await push()
    assert sends == []


async def test_each_member_gets_the_completion_push_they_chose(
    session: AsyncSession, worker_database: None, sends: list[dict[str, object]]
) -> None:
    await _member(session, key="reviewer", events=["needs_review", "document_success"])
    await _member(session, key="success-only", events=["document_success"])
    document = await _document(session, None)

    with household_context(1):
        await dispatch_document_completion(
            get_sessionmaker(), document.id, household_id=1, needs_review=True
        )

    titles = {str(send["user_key"]): str(send["title"]) for send in sends}
    assert titles["reviewer"].startswith("Needs review: ")
    assert titles["success-only"] == document.title


@pytest.mark.parametrize("failure", ["raises", "refused"])
async def test_one_members_failed_push_does_not_cost_the_next_theirs(
    session: AsyncSession,
    worker_database: None,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    await _member(session, key="ann")
    await _member(session, key="ben")
    document = await _document(session, None)
    reached: list[object] = []

    async def first_fails(**kwargs: object) -> PushoverResult:
        if kwargs["user_key"] == "ann":
            if failure == "raises":
                raise RuntimeError("boom")
            return PushoverResult(ok=False, errors=("user key is invalid",), invalid_user=True)
        reached.append(kwargs["user_key"])
        return PushoverResult(ok=True, request_id="r")

    monkeypatch.setattr(notifications, "send_pushover", first_fails)
    with household_context(1):
        assert await dispatch_document_completion(
            get_sessionmaker(), document.id, household_id=1, needs_review=False
        )
        assert await dispatch_inbox_refused_notification(
            get_sessionmaker(), household_id=1, filename="a.pdf", reason="It is too big."
        )
    assert reached == ["ben", "ben"]


async def test_a_refused_inbox_file_is_pushed_to_the_members_who_want_errors(
    session: AsyncSession,
    worker_database: None,
    second_household: int,
    sends: list[dict[str, object]],
) -> None:
    await _member(session, key="ann")
    await _member(session, key="success-only", events=["document_success"])
    await _member(session, key="other-household", household_id=second_household)

    with household_context(1):
        assert await dispatch_inbox_refused_notification(
            get_sessionmaker(),
            household_id=1,
            filename="scan.pdf",
            reason="Library can't read this kind of file.",
            library_url_base="https://library.example.com/",
        )

    assert _told(sends) == ["ann"]
    assert sends[0]["title"] == "Inbox file not added"
    assert sends[0]["message"] == (
        "scan.pdf was not added. Library can't read this kind of file. "
        "The file is in the failed folder."
    )
    assert sends[0]["url"] == "https://library.example.com/documents"
    assert sends[0]["priority"] == 1
