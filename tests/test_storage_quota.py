"""Each household's storage quota (W30, docs/admin.md §1.1.7).

A new file that would take the household past its bytes or its documents is
refused with ``403 household_storage_full``, and nothing the household holds
changes. Each test works in a bare household of its own, so a quota it sets
touches no other test.
"""

import base64
import uuid
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from procrastinate.testing import InMemoryConnector
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from library import storage
from library.cli import app
from library.config import Settings, get_settings
from library.email_ingest import HoldRecord, IngestCandidate, poll_mailbox, poll_mailbox_async
from library.households import quota
from library.jobs import job_app
from library.models import HouseholdRole
from tests.conftest import OpenClient, _fetch_all, create_user, fetch_all
from tests.test_cli import runner
from tests.test_email_ingest import (
    HELD_FOLDER,
    FakeMailBox,
    _recording_ingest,
    mail_message,
    make_pdf,
    make_raw_mail,
)
from tests.test_entry_point_households import (  # noqa: F401  (fixtures)
    mail_data_dir,
    system_factory,
)
from tests.test_mcp import MCP_URL, _asgi_client, _insert_token, error_text
from tests.test_tenancy_context import _execute, execute


@pytest.fixture
def settings() -> Settings:
    """Poller settings with the feature on (the mailbox is always faked)."""
    return Settings(email_host="imap.example.test")


def _household(
    url: str, cleanup: list[int], *, max_bytes: int | None = None, max_documents: int | None = None
) -> int:
    [(household_id,)] = execute(
        url,
        "INSERT INTO households (name, storage_quota_bytes, document_quota) "
        "VALUES (:n, :b, :d) RETURNING id",
        n=f"Quota {uuid.uuid4().hex[:8]}",
        b=max_bytes,
        d=max_documents,
    )
    cleanup.append(int(household_id))
    return int(household_id)


def _member(client_for: OpenClient, url: str, household_id: int) -> TestClient:
    return client_for(create_user(url, household_id=household_id, role=HouseholdRole.OWNER))


def _upload(client: TestClient, body: bytes, name: str = "a.txt") -> object:
    return client.post("/api/documents", files={"file": (name, body, "text/plain")})


def _text(size: int, marker: str) -> bytes:
    """``size`` bytes of plain text that no other test files, so nothing dedups."""
    head = f"{marker} {uuid.uuid4().hex} ".encode()
    return (head + b"x" * size)[:size]


# --------------------------------------------------------------- the limits


@pytest.mark.parametrize(
    ("size", "text"),
    [
        (0, "0 bytes"),
        (999, "999 bytes"),
        (1000, "1.0 KB"),
        (4_200_000, "4.2 MB"),
        (5 * 10**9, "5.0 GB"),
    ],
)
def test_sizes_read_as_people_read_them(size: int, text: str) -> None:
    assert quota.readable_size(size) == text


def test_a_setting_or_an_override_of_zero_is_no_limit() -> None:
    settings = Settings(household_storage_quota_bytes=100, household_document_quota=5)
    assert quota.quota_from(settings, None, None) == quota.StorageQuota(100, 5, True, True)
    assert quota.quota_from(settings, 0, 7) == quota.StorageQuota(0, 7, False, False)
    unlimited = quota.quota_from(Settings(household_storage_quota_bytes=0), None, 0)
    assert (unlimited.max_bytes, unlimited.max_documents) == (0, 0)


# --------------------------------------------------------------- uploads


def test_an_upload_past_the_bytes_is_refused_and_nothing_held_changes(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households, max_bytes=300)
    client = _member(client_for, api_database_url, household)
    first_body = _text(200, "first")

    first = _upload(client, first_body)
    assert first.status_code == 201, first.text  # type: ignore[attr-defined]
    first_id = first.json()["id"]  # type: ignore[attr-defined]
    assert fetch_all(
        api_database_url, "SELECT size_bytes FROM documents WHERE id = :d", d=first_id
    ) == [(200,)]

    # 200 + 100 is the limit exactly: allowed. One byte more is not.
    at_limit = _upload(client, _text(100, "second"), "b.txt")
    assert at_limit.status_code == 201, at_limit.text  # type: ignore[attr-defined]
    refused = _upload(client, _text(1, "third"), "c.txt")
    assert refused.status_code == 403  # type: ignore[attr-defined]
    body = refused.json()  # type: ignore[attr-defined]
    assert body["code"] == "household_storage_full"
    assert body["detail"].startswith(
        "This household's storage is full (300 bytes of 300 bytes used)"
    )

    # Nothing it holds changed, and the same content again is a duplicate, not a refusal.
    assert client.get(f"/api/documents/{first_id}").status_code == 200
    again = _upload(client, first_body, "a-again.txt")
    assert (again.status_code, again.json()["duplicate"]) == (200, True)  # type: ignore[attr-defined]
    assert fetch_all(
        api_database_url, "SELECT count(*) FROM documents WHERE household_id = :h", h=household
    ) == [(2,)]


def test_an_upload_past_the_documents_is_refused(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households, max_documents=1)
    client = _member(client_for, api_database_url, household)

    assert _upload(client, _text(50, "only")).status_code == 201  # type: ignore[attr-defined]
    refused = _upload(client, _text(50, "more"), "b.txt")
    assert refused.status_code == 403  # type: ignore[attr-defined]
    assert "(1 of 1 documents)" in refused.json()["detail"]  # type: ignore[attr-defined]


def test_the_trash_counts_until_it_is_purged(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households, max_documents=1)
    client = _member(client_for, api_database_url, household)
    document_id = _upload(client, _text(50, "trashed")).json()["id"]  # type: ignore[attr-defined]

    assert client.delete(f"/api/documents/{document_id}").status_code == 204
    assert _upload(client, _text(50, "after delete"), "b.txt").status_code == 403  # type: ignore[attr-defined]
    assert client.delete(f"/api/documents/{document_id}/permanent").status_code == 204
    assert _upload(client, _text(50, "after purge"), "c.txt").status_code == 201  # type: ignore[attr-defined]


def test_a_household_with_no_limits_is_never_refused(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households, max_bytes=0, max_documents=0)
    client = _member(client_for, api_database_url, household)
    for index in range(3):
        assert _upload(client, _text(500, f"free {index}"), f"{index}.txt").status_code == 201  # type: ignore[attr-defined]


# --------------------------------------------------------------- notes


def test_notes_count_and_a_growing_edit_is_refused(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households, max_bytes=100)
    client = _member(client_for, api_database_url, household)

    note = client.post("/api/notes", json={"title": "Call", "body_markdown": "a" * 60})
    assert note.status_code == 201, note.text
    note_id = note.json()["id"]
    assert fetch_all(
        api_database_url, "SELECT size_bytes FROM documents WHERE id = :d", d=note_id
    ) == [(60,)]

    refused = client.post("/api/notes", json={"title": "More", "body_markdown": "b" * 41})
    assert refused.status_code == 403
    assert refused.json()["code"] == "household_storage_full"

    grown = client.patch(f"/api/notes/{note_id}", json={"body_markdown": "a" * 101})
    assert grown.status_code == 403
    shrunk = client.patch(f"/api/notes/{note_id}", json={"body_markdown": "a" * 10})
    assert shrunk.status_code == 200, shrunk.text
    assert fetch_all(
        api_database_url, "SELECT size_bytes FROM documents WHERE id = :d", d=note_id
    ) == [(10,)]


# --------------------------------------------------------------- email


def test_a_message_past_the_quota_is_held_unread(settings: Settings) -> None:
    """The poll asks before it files: a refusal holds the whole message as
    ``quota_exceeded``, and no attachment reaches ingest."""
    tag = uuid.uuid4().hex[:8]
    pdf = make_pdf(tag)
    raw = make_raw_mail(
        subject=f"over quota {tag}", attachments=[(f"bill-{tag}.pdf", pdf, "application", "pdf")]
    )
    mailbox = FakeMailBox([mail_message(raw, uid="401")])
    calls: list[IngestCandidate] = []
    holds: list[HoldRecord] = []
    asked: list[tuple[int, int]] = []

    def full(incoming_bytes: int, incoming_documents: int) -> str | None:
        asked.append((incoming_bytes, incoming_documents))
        return "This household's storage is full (1 of 1 documents)."

    summary = poll_mailbox(
        settings,
        _recording_ingest(calls),
        mailbox_factory=lambda: mailbox,
        persist_hold=holds.append,
        storage=full,
    )

    assert asked == [(len(pdf), 1)]
    assert calls == []
    assert [(hold.verdict, hold.reason) for hold in holds] == [
        ("quota_exceeded", "This household's storage is full (1 of 1 documents).")
    ]
    assert mailbox.moved == [("401", HELD_FOLDER)]
    assert summary.messages_held == 1


def test_a_message_with_room_is_filed_as_before(settings: Settings) -> None:
    tag = uuid.uuid4().hex[:8]
    raw = make_raw_mail(
        subject=f"room {tag}",
        attachments=[(f"bill-{tag}.pdf", make_pdf(tag), "application", "pdf")],
    )
    calls: list[IngestCandidate] = []

    summary = poll_mailbox(
        settings,
        _recording_ingest(calls),
        mailbox_factory=lambda: FakeMailBox([mail_message(raw, uid="402")]),
        storage=lambda incoming_bytes, incoming_documents: None,
    )

    assert len(calls) == 1
    assert summary.messages_held == 0


# --------------------------------------------------------------- the routes


def test_a_member_sees_the_households_storage(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households, max_documents=10)
    client = _member(client_for, api_database_url, household)
    _upload(client, _text(120, "seen"))

    assert client.get("/api/household/storage").json() == {
        "household_id": household,
        "name": None,
        "used_bytes": 120,
        "documents": 1,
        "max_bytes": Settings().household_storage_quota_bytes,
        "max_documents": 10,
        "bytes_is_default": True,
        "documents_is_default": False,
    }


def test_the_operator_lists_sets_and_clears_a_households_quota(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households)
    operator = client_for(create_user(api_database_url, is_admin=True))
    path = f"/api/admin/households/{household}/storage-quota"

    raised = operator.patch(path, json={"storage_quota_bytes": 0, "document_quota": 50})
    assert raised.status_code == 200, raised.text
    assert (raised.json()["max_bytes"], raised.json()["max_documents"]) == (0, 50)
    listed = operator.get("/api/admin/storage").json()
    by_id = {entry["household_id"]: entry for entry in listed["households"]}
    assert (by_id[household]["max_documents"], by_id[household]["documents_is_default"]) == (
        50,
        False,
    )
    assert (by_id[1]["max_bytes"], by_id[1]["max_documents"]) == (0, 0)

    cleared = operator.patch(path, json={"storage_quota_bytes": None, "document_quota": None})
    assert cleared.json()["bytes_is_default"] and cleared.json()["documents_is_default"]
    assert (
        operator.patch(path, json={"storage_quota_bytes": -1, "document_quota": None}).status_code
        == 422
    )
    assert operator.patch(path, json={"quota": 3}).status_code == 422
    assert (
        operator.patch(
            "/api/admin/households/987654321/storage-quota",
            json={"storage_quota_bytes": 1, "document_quota": 1},
        ).status_code
        == 404
    )


def test_a_household_owner_may_not_set_its_quota(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    household = _household(api_database_url, cleanup_households)
    owner = _member(client_for, api_database_url, household)
    response = owner.patch(
        f"/api/admin/households/{household}/storage-quota",
        json={"storage_quota_bytes": 0, "document_quota": 0},
    )
    assert response.status_code == 403
    assert owner.get("/api/admin/storage").status_code == 403


# --------------------------------------------------------------- the note body cap


def test_a_note_body_over_the_upload_limit_is_refused(
    client_for: OpenClient,
    api_database_url: str,
    cleanup_households: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On create, edit and over MCP; a body at the limit is a note. Bytes, not characters."""
    monkeypatch.setenv("LIBRARY_MAX_UPLOAD_BYTES", "40")
    get_settings.cache_clear()
    household = _household(api_database_url, cleanup_households, max_bytes=0)
    client = _member(client_for, api_database_url, household)

    at_limit = client.post("/api/notes", json={"title": "Fits", "body_markdown": "é" * 20})
    assert at_limit.status_code == 201, at_limit.text
    over = client.post("/api/notes", json={"title": "Over", "body_markdown": "é" * 20 + "x"})
    assert over.status_code == 413
    assert over.json()["detail"] == (
        "The note is 41 bytes, over the 40 byte limit for a file. Split it into smaller notes."
    )
    grown = client.patch(f"/api/notes/{at_limit.json()['id']}", json={"body_markdown": "x" * 41})
    assert grown.status_code == 413


# --------------------------------------------------------------- MCP


@pytest.fixture
def mcp_in(
    api_app: FastAPI, api_database_url: str, cleanup_households: list[int]
) -> AbstractAsyncContextManager[ClientSession]:
    """An MCP session as an owner of a household that holds at most one document."""
    household = _household(api_database_url, cleanup_households, max_documents=1)
    user = create_user(api_database_url, household_id=household, role=HouseholdRole.OWNER)

    @asynccontextmanager
    async def run() -> AsyncIterator[ClientSession]:
        raw, _ = await _insert_token(api_database_url, user.id, "storage-quota")
        with job_app.replace_connector(InMemoryConnector()):
            async with (
                api_app.router.lifespan_context(api_app),
                _asgi_client(api_app, raw) as http_client,
                streamable_http_client(MCP_URL, http_client=http_client) as (read, write, _),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                yield session

    return run()


async def test_mcp_writes_past_the_quota_fail_with_the_reason(
    mcp_in: AbstractAsyncContextManager[ClientSession],
) -> None:
    async with mcp_in as session:
        first = await session.call_tool(
            "create_note", {"title": "Call", "body_markdown": "Agreed a date."}
        )
        assert not first.isError, error_text(first)
        upload = await session.call_tool(
            "ingest_document",
            {
                "filename": "a.txt",
                "content_base64": base64.b64encode(_text(40, "mcp")).decode(),
            },
        )
        note = await session.call_tool("create_note", {"title": "More", "body_markdown": "Text."})
    for result in (upload, note):
        assert result.isError
        assert "This household's storage is full (1 of 1 documents)" in error_text(result)


# --------------------------------------------------------------- the backfill


def test_the_backfill_records_each_unsized_documents_size(
    client_for: OpenClient,
    api_database_url: str,
    cleanup_households: list[int],
) -> None:
    """The command runs on the system role the app fixture points it at."""
    household = _household(api_database_url, cleanup_households, max_bytes=0)
    client = _member(client_for, api_database_url, household)
    sized = _upload(client, _text(77, "backfill")).json()["id"]  # type: ignore[attr-defined]
    gone = _upload(client, _text(33, "no file"), "b.txt").json()["id"]  # type: ignore[attr-defined]
    execute(
        api_database_url,
        "UPDATE documents SET size_bytes = NULL WHERE id IN (:a, :b)",
        a=sized,
        b=gone,
    )
    [(sha, owner)] = fetch_all(
        api_database_url, "SELECT sha256, household_id FROM documents WHERE id = :d", d=gone
    )
    storage.path_for(sha, household_id=owner).unlink()

    first = runner.invoke(app, ["storage", "backfill-sizes"])
    assert first.exit_code == 0, first.output
    assert f"have no file and stay unsized: {gone}" in first.output
    assert fetch_all(
        api_database_url,
        "SELECT id, size_bytes FROM documents WHERE id IN (:a, :b) ORDER BY id",
        a=sized,
        b=gone,
    ) == sorted([(sized, 77), (gone, None)])

    again = runner.invoke(app, ["storage", "backfill-sizes"])
    assert "recorded the size of 0 document(s)" in again.output


async def test_the_poll_holds_a_message_its_household_has_no_room_for(
    api_database_url: str,
    system_factory: async_sessionmaker[AsyncSession],  # noqa: F811
    mail_data_dir: Path,  # noqa: F811
    second_household: int,
    job_connector: InMemoryConnector,
) -> None:
    """Through the real poll: the household's own quota is read, on its own session."""
    await _execute(
        api_database_url,
        "UPDATE households SET storage_quota_bytes = 1 WHERE id = :h RETURNING id",
        h=second_household,
    )
    tag = uuid.uuid4().hex[:8]
    name = f"bill-{tag}.pdf"
    raw = make_raw_mail(
        from_addr="jane@example.org",
        subject=f"full {tag}",
        attachments=[(name, make_pdf(tag), "application", "pdf")],
    )
    settings = Settings(
        email_host="imap.example.test",
        email_allowed_senders=["jane@example.org"],
        email_household_id=second_household,
    )

    summary = await poll_mailbox_async(
        settings,
        system_factory,
        mailbox_factory=lambda: FakeMailBox([mail_message(raw, uid="403")]),
    )

    assert (summary.messages_held, summary.attachments_ingested) == (1, 0)
    [(verdict, reason, household)] = await _fetch_all(
        api_database_url, "SELECT verdict, reason, household_id FROM held_emails"
    )
    assert (verdict, household) == ("quota_exceeded", second_household)
    assert str(reason).startswith("This household's storage is full (0 bytes of 1 bytes used)")
    assert await _fetch_all(
        api_database_url,
        "SELECT count(*) FROM documents WHERE original_filename = :n",
        n=name,
    ) == [(0,)]
