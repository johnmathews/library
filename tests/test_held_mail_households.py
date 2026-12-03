"""The email poll names the household in its held-mail and skip-trace reads and writes.

The poll runs on system sessions, which row-level security does not bind and
which carry no household, so nothing but its own predicates files a hold in
the right household. These tests call the poll's persisters as it does, on a
system session, with no household set and ``tenancy.STRICT`` on: a write that
fell back to the current household would raise instead of landing anywhere.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from library import email_ingest
from library.email_ingest import (
    HoldRecord,
    SkipTraceRecord,
    _persist_held_email,
    _persist_skip_trace,
)
from library.models import EmailSelectionTrace, HeldEmail, HeldEmailStatus
from library.tenancy import current_household, household_context, system_sessionmaker

pytestmark = pytest.mark.integration


def _hold(message_id: str) -> HoldRecord:
    return HoldRecord(
        message_id=message_id,
        sender="newsletter@example.org",
        subject="Weekly digest",
        received_at=datetime(2026, 12, 1, tzinfo=UTC),
        verdict="llm_hold",
        reason="newsletter",
        trace={"items": []},
        imap_uid="41",
    )


async def _holds(session: AsyncSession, message_id: str) -> list[tuple[int, HeldEmailStatus]]:
    rows = await session.execute(
        select(HeldEmail.household_id, HeldEmail.status)
        .where(HeldEmail.message_id == message_id)
        .order_by(HeldEmail.household_id)
    )
    return [(household, status) for household, status in rows.all()]


async def test_a_hold_lands_in_the_named_household_on_a_system_session(
    session: AsyncSession,
    worker_database: None,
    second_household: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message_id = f"<{uuid.uuid4().hex}@example.org>"
    # Household 1 already holds the message: that must not suppress the hold
    # in the second household, nor be touched by it.
    session.add(
        HeldEmail(
            household_id=1,
            message_id=message_id,
            sender="newsletter@example.org",
            verdict="llm_hold",
            imap_folder="Held",
        )
    )
    await session.commit()
    pushed: list[dict[str, object]] = []

    async def record_push(*args: object, **kwargs: object) -> bool:
        pushed.append(kwargs)
        return False

    monkeypatch.setattr(email_ingest, "dispatch_email_held_notification", record_push)

    with household_context(None):
        assert current_household.get() is None
        await _persist_held_email(
            system_sessionmaker(),
            _hold(message_id),
            household_id=second_household,
            imap_folder="Held",
        )
        # A retry in the same household finds its own open hold: no second row.
        await _persist_held_email(
            system_sessionmaker(),
            _hold(message_id),
            household_id=second_household,
            imap_folder="Held",
        )

    assert await _holds(session, message_id) == [
        (1, HeldEmailStatus.HELD),
        (second_household, HeldEmailStatus.HELD),
    ]
    assert [push["household_id"] for push in pushed] == [second_household]


async def test_a_skip_trace_lands_in_the_named_household_on_a_system_session(
    session: AsyncSession, worker_database: None, second_household: int
) -> None:
    message_id = f"<{uuid.uuid4().hex}@example.org>"
    record = SkipTraceRecord(
        message_id=message_id, subject="Scan", from_address="a@example.org", decisions=[]
    )

    with household_context(None):
        await _persist_skip_trace(system_sessionmaker(), record, household_id=second_household)

    households = (
        await session.execute(
            select(EmailSelectionTrace.household_id).where(
                EmailSelectionTrace.message_id == message_id
            )
        )
    ).scalars()
    assert list(households) == [second_household]
