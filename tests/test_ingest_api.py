"""Integration tests for POST /api/documents and GET /api/jobs."""

import hashlib
import io
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pikepdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from library.docx import DOCX_MIME
from tests.conftest import create_user, fetch_all, login
from tests.docx_fixtures import make_docx
from tests.ocr_fixtures import encrypt_pdf, make_text_pdf
from tests.test_images import make_heic

pytestmark = pytest.mark.integration

PDF_CONTENT: bytes = (
    b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n"
    b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
)
PDF_SHA: str = hashlib.sha256(PDF_CONTENT).hexdigest()


def upload(
    client: TestClient,
    content: bytes,
    filename: str = "invoice.pdf",
    content_type: str = "application/pdf",
) -> tuple[int, dict[str, object]]:
    response = client.post("/api/documents", files={"file": (filename, content, content_type)})
    return response.status_code, response.json()


def test_upload_pdf_full_flow(
    api_client: TestClient, api_database_url: str, tmp_path: Path
) -> None:
    status_code, body = upload(api_client, PDF_CONTENT)
    assert status_code == 201
    assert body["sha256"] == PDF_SHA
    assert body["status"] == "received"
    assert body["duplicate"] is False
    document_id = body["id"]

    # File exists content-addressed under the overridden data_dir.
    stored = tmp_path / "households" / "1" / "originals" / PDF_SHA[0:2] / PDF_SHA[2:4] / PDF_SHA
    assert stored.read_bytes() == PDF_CONTENT

    # Document row with status=received and the original filename.
    rows = fetch_all(
        api_database_url,
        "SELECT status, original_filename, mime_type FROM documents WHERE id = :id",
        id=document_id,
    )
    assert rows == [("received", "invoice.pdf", "application/pdf")]

    # A "received" ingestion event was written.
    events = fetch_all(
        api_database_url,
        "SELECT event FROM ingestion_events WHERE document_id = :id",
        id=document_id,
    )
    assert ("received",) in events

    # A real procrastinate job row exists for this document.
    jobs = fetch_all(
        api_database_url,
        "SELECT task_name FROM procrastinate_jobs WHERE (args->>'document_id')::bigint = :id",
        id=document_id,
    )
    assert jobs == [("library.jobs.process_document",)]


def test_duplicate_upload_returns_existing(
    api_client: TestClient, api_database_url: str, tmp_path: Path
) -> None:
    content = b"%PDF-1.4 duplicate-test " + b"x" * 32
    sha = hashlib.sha256(content).hexdigest()

    first_status, first_body = upload(api_client, content, filename="a.pdf")
    assert first_status == 201

    second_status, second_body = upload(api_client, content, filename="b.pdf")
    assert second_status == 200
    assert second_body["duplicate"] is True
    assert second_body["id"] == first_body["id"]
    assert second_body["sha256"] == sha

    # Only one document row and one file.
    count = fetch_all(
        api_database_url,
        "SELECT count(*) FROM documents WHERE sha256 = :sha",
        sha=sha,
    )
    assert count == [(1,)]
    files = [
        p
        for p in (tmp_path / "households" / "1" / "originals").rglob("*")
        if p.is_file() and p.name == sha
    ]
    assert len(files) == 1

    # A duplicate_upload event was logged against the existing document.
    events = fetch_all(
        api_database_url,
        "SELECT event FROM ingestion_events WHERE document_id = :id",
        id=first_body["id"],
    )
    assert ("duplicate_upload",) in events


def test_heic_upload_stores_original_and_derived_jpeg(
    api_client: TestClient, tmp_path: Path
) -> None:
    heic = make_heic(size=(8, 4))
    sha = hashlib.sha256(heic).hexdigest()

    status_code, body = upload(api_client, heic, filename="photo.heic", content_type="image/heic")
    assert status_code == 201
    assert body["sha256"] == sha

    # Original HEIC bytes are what got content-addressed.
    stored = tmp_path / "households" / "1" / "originals" / sha[0:2] / sha[2:4] / sha
    assert stored.read_bytes() == heic

    # The JPEG conversion is a derived artifact.
    converted = (
        tmp_path / "households" / "1" / "derived" / sha[0:2] / sha[2:4] / sha / "converted.jpg"
    )
    image = Image.open(io.BytesIO(converted.read_bytes()))
    assert image.format == "JPEG"
    assert image.size == (8, 4)


def test_docx_upload_stores_original_and_derived_markdown(
    api_client: TestClient, api_database_url: str, tmp_path: Path
) -> None:
    docx = make_docx(
        heading="Enrolment Form",
        paragraph="Please fill in your details.",
        marker=uuid.uuid4().hex,
    )
    sha = hashlib.sha256(docx).hexdigest()

    status_code, body = upload(api_client, docx, filename="form.docx", content_type=DOCX_MIME)
    assert status_code == 201
    assert body["sha256"] == sha  # content-addressed over the .docx original

    # The .docx original is the stored source of truth.
    stored = tmp_path / "households" / "1" / "originals" / sha[0:2] / sha[2:4] / sha
    assert stored.read_bytes() == docx

    # The Markdown conversion is a derived artifact.
    converted = (
        tmp_path / "households" / "1" / "derived" / sha[0:2] / sha[2:4] / sha / "converted.md"
    )
    markdown = converted.read_text(encoding="utf-8")
    assert "# Enrolment Form" in markdown
    assert "Please fill in your details." in markdown

    # The document keeps the docx MIME (threaded through the pipeline downstream).
    rows = fetch_all(
        api_database_url,
        "SELECT original_filename, mime_type FROM documents WHERE id = :id",
        id=body["id"],
    )
    assert rows == [("form.docx", DOCX_MIME)]


def test_docx_conversion_failure_still_creates_document(
    api_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A .docx that sniffs valid but fails to convert must not 500 or orphan the
    # stored original: the document is created (worker will surface `failed`),
    # and no derived converted.md is written.
    def _boom(_content: bytes) -> str:
        raise ValueError("corrupt docx")

    monkeypatch.setattr("library.ingest.docx_to_markdown", _boom)
    docx = make_docx(marker=uuid.uuid4().hex)
    sha = hashlib.sha256(docx).hexdigest()

    status_code, body = upload(api_client, docx, filename="bad.docx", content_type=DOCX_MIME)
    assert status_code == 201
    assert body["sha256"] == sha

    # Original stored; no derived markdown artifact.
    assert (
        tmp_path / "households" / "1" / "originals" / sha[0:2] / sha[2:4] / sha
    ).read_bytes() == docx
    assert not (
        tmp_path / "households" / "1" / "derived" / sha[0:2] / sha[2:4] / sha / "converted.md"
    ).exists()


def test_unsupported_mime_rejected(api_client: TestClient) -> None:
    # A ZIP archive: sniffable, but not in the allowed set.
    zip_bytes = b"PK\x03\x04" + b"\x00" * 32
    status_code, body = upload(
        api_client, zip_bytes, filename="archive.zip", content_type="application/zip"
    )
    assert status_code == 415
    assert "detail" in body


def test_undetectable_content_rejected(api_client: TestClient) -> None:
    # Random bytes that neither sniff nor decode as UTF-8, with a lying client type.
    status_code, _ = upload(
        api_client, b"\xff\xfe\xfd\xfc" * 8, filename="blob.bin", content_type=""
    )
    assert status_code == 415


def test_txt_upload_accepted(api_client: TestClient) -> None:
    status_code, body = upload(
        api_client, b"notitie: rekeningen mei", filename="note.txt", content_type=""
    )
    assert status_code == 201
    assert body["status"] == "received"


def test_upload_markdown_detected_as_markdown(
    api_client: TestClient, api_database_url: str
) -> None:
    content = b"# Notitie\n\n- rekeningen mei\n- belasting"
    status_code, body = upload(api_client, content, filename="note.md", content_type="")
    assert status_code == 201
    assert body["status"] == "received"

    rows = fetch_all(
        api_database_url,
        "SELECT mime_type FROM documents WHERE id = :id",
        id=body["id"],
    )
    assert rows == [("text/markdown",)]


def test_upload_too_large_rejected(api_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from library.config import get_settings

    monkeypatch.setenv("LIBRARY_MAX_UPLOAD_BYTES", "16")
    get_settings.cache_clear()
    status_code, _ = upload(api_client, b"%PDF-1.4 " + b"y" * 64)
    assert status_code == 413


def test_jobs_endpoint_lists_jobs(api_client: TestClient) -> None:
    content = b"%PDF-1.4 jobs-endpoint-test " + b"z" * 32
    status_code, body = upload(api_client, content, filename="jobs.pdf")
    assert status_code == 201

    response = api_client.get("/api/jobs")
    assert response.status_code == 200
    jobs = response.json()
    assert isinstance(jobs, list)
    matching = [job for job in jobs if job["document_id"] == body["id"]]
    assert len(matching) == 1
    job = matching[0]
    assert job["task_name"] == "library.jobs.process_document"
    assert job["status"] in {"todo", "doing", "succeeded", "failed"}
    assert job["attempts"] == 0
    assert set(job) == {
        "id",
        "status",
        "task_name",
        "attempts",
        "scheduled_at",
        "started_at",
        "finished_at",
        "document_id",
        "active",
        "document_title",
        "document_status",
        "error",
        "cost_usd",
        "tokens",
    }
    # A freshly uploaded document is queued (todo) and still at "received".
    assert job["active"] is True
    assert job["document_status"] == "received"

    limited = api_client.get("/api/jobs", params={"limit": 1}).json()
    assert len(limited) == 1


def test_jobs_endpoint_enriched_with_document_state(
    api_client: TestClient, api_database_url: str
) -> None:
    status_code, body = upload(api_client, b"%PDF-1.4 enriched " + b"z" * 32, filename="x.pdf")
    assert status_code == 201
    document_id = body["id"]

    # Give the document title + extraction provenance + a terminal failure, the
    # way the pipeline would, so the enriched columns have something to surface.
    _enrich_document(api_database_url, document_id)

    jobs = api_client.get("/api/jobs").json()
    job = next(job for job in jobs if job["document_id"] == document_id)
    assert job["document_title"] == "Energierekening"
    assert job["document_status"] == "failed"
    assert job["error"] == "ocr exploded"
    assert job["cost_usd"] == pytest.approx(0.0123)
    assert job["tokens"] == 1500


def test_jobs_endpoint_collapses_to_one_row_per_document(
    api_client: TestClient, api_database_url: str
) -> None:
    status_code, body = upload(api_client, b"%PDF-1.4 dedup " + b"z" * 32, filename="dedup.pdf")
    assert status_code == 201
    document_id = body["id"]

    # The upload enqueued process_document; the rest of the pipeline / the
    # backfill commands enqueue more jobs for the SAME document.
    _insert_job(api_database_url, "library.jobs.markdown_document", document_id=document_id)
    latest = _insert_job(api_database_url, "library.jobs.embed_document", document_id=document_id)

    jobs = api_client.get("/api/jobs", params={"limit": 500}).json()
    rows = [job for job in jobs if job["document_id"] == document_id]
    assert len(rows) == 1  # collapsed: one row per document, not per job
    assert rows[0]["id"] == latest  # and it's the document's most recent job


def test_jobs_endpoint_hides_system_tasks_by_default(
    admin_client: TestClient, api_database_url: str
) -> None:
    # System tasks belong to no household: the operator alone sees them.
    api_client = admin_client
    # A routine (succeeded) email-poll heartbeat carries no document_id...
    ok_poll = _insert_job(api_database_url, "library.jobs.poll_email_inbox", "succeeded")
    # ...but a failed system job must still surface so a broken poller is visible.
    bad_poll = _insert_job(api_database_url, "library.jobs.poll_email_inbox", "failed")

    default = api_client.get("/api/jobs", params={"limit": 500}).json()
    default_ids = {job["id"] for job in default}
    assert ok_poll not in default_ids  # heartbeat hidden by default
    assert bad_poll in default_ids  # failure still shown

    full = api_client.get("/api/jobs", params={"limit": 500, "include_system": "true"}).json()
    full_ids = {job["id"] for job in full}
    assert ok_poll in full_ids  # opt back in
    assert bad_poll in full_ids

    poll = next(job for job in full if job["id"] == ok_poll)
    assert poll["document_id"] is None
    assert poll["task_name"] == "library.jobs.poll_email_inbox"


def test_jobs_endpoint_surfaces_started_and_finished_timestamps(
    admin_client: TestClient, api_database_url: str
) -> None:
    api_client = admin_client  # a system task: the operator's to see
    # A document-less system task with a recorded run window: started at, then
    # succeeded a minute later. The endpoint should surface both timestamps so
    # the UI can show a "when" and compute a duration.
    job_id = _insert_job(api_database_url, "library.jobs.poll_email_inbox", "succeeded")
    started = datetime(2026, 6, 23, 10, 0, 0, tzinfo=UTC)
    finished = datetime(2026, 6, 23, 10, 1, 0, tzinfo=UTC)
    _insert_event(api_database_url, job_id, "started", started)
    _insert_event(api_database_url, job_id, "succeeded", finished)

    full = api_client.get("/api/jobs", params={"limit": 500, "include_system": "true"}).json()
    job = next(job for job in full if job["id"] == job_id)
    assert job["started_at"] is not None
    assert job["finished_at"] is not None
    # finished strictly after started → a positive, computable duration.
    assert job["finished_at"] > job["started_at"]


def test_jobs_endpoint_document_filter_returns_full_history(
    api_client: TestClient, api_database_url: str
) -> None:
    # Upload enqueues process_document; add two more jobs for the SAME document.
    status_code, body = upload(api_client, b"%PDF-1.4 history " + b"z" * 32, filename="hist.pdf")
    assert status_code == 201
    document_id = body["id"]
    _insert_job(api_database_url, "library.jobs.markdown_document", document_id=document_id)
    _insert_job(api_database_url, "library.jobs.embed_document", document_id=document_id)

    rows = api_client.get("/api/jobs", params={"document_id": document_id, "limit": 500}).json()
    # History mode is uncollapsed: every job for the document, not just the latest.
    assert all(row["document_id"] == document_id for row in rows)
    assert sorted(row["task_name"] for row in rows) == [
        "library.jobs.embed_document",
        "library.jobs.markdown_document",
        "library.jobs.process_document",
    ]
    # Newest first.
    ids = [row["id"] for row in rows]
    assert ids == sorted(ids, reverse=True)


def test_jobs_endpoint_task_name_filter_surfaces_system_tasks(
    admin_client: TestClient, api_database_url: str
) -> None:
    api_client = admin_client  # a system task: the operator's to see
    # A succeeded poll heartbeat is hidden by default; filtering to its task must
    # surface it even without include_system.
    ok_poll = _insert_job(api_database_url, "library.jobs.poll_email_inbox", "succeeded")

    filtered = api_client.get(
        "/api/jobs",
        params={"limit": 500, "task_name": "library.jobs.poll_email_inbox"},
    ).json()
    ids = {row["id"] for row in filtered}
    assert ok_poll in ids
    assert all(row["task_name"] == "library.jobs.poll_email_inbox" for row in filtered)


def test_jobs_endpoint_task_name_filter_matches_documents_by_task(
    api_client: TestClient, api_database_url: str
) -> None:
    # Upload enqueues process_document; add a LATER embed job so the document's
    # most-recent job is embed, not process_document.
    status_code, body = upload(api_client, b"%PDF-1.4 bytask " + b"z" * 32, filename="bytask.pdf")
    assert status_code == 201
    document_id = body["id"]
    _insert_job(api_database_url, "library.jobs.embed_document", document_id=document_id)

    # Filtering by process_document must still surface the document via its
    # process_document job — the task filter runs before the per-document collapse,
    # so a document isn't dropped just because its latest job is a different task.
    rows = api_client.get(
        "/api/jobs", params={"limit": 500, "task_name": "library.jobs.process_document"}
    ).json()
    matching = [row for row in rows if row["document_id"] == document_id]
    assert len(matching) == 1
    assert matching[0]["task_name"] == "library.jobs.process_document"


def test_jobs_task_names_endpoint_lists_distinct_tasks(
    admin_client: TestClient, api_database_url: str
) -> None:
    api_client = admin_client  # the operator: the poll's name is listed too
    _insert_job(api_database_url, "library.jobs.poll_email_inbox", "succeeded")
    upload(api_client, b"%PDF-1.4 names " + b"z" * 32, filename="names.pdf")  # process_document

    names = api_client.get("/api/jobs/task-names").json()
    assert "library.jobs.poll_email_inbox" in names
    assert "library.jobs.process_document" in names
    assert names == sorted(names)  # ordered
    assert len(names) == len(set(names))  # distinct


def _insert_event(database_url: str, job_id: int, event_type: str, at: datetime) -> None:
    """Record one Procrastinate lifecycle event (started/succeeded/...) for a job."""
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    async def run() -> None:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "INSERT INTO procrastinate_events (job_id, type, at) "
                        "VALUES (:job_id, CAST(:type AS procrastinate_job_event_type), :at)"
                    ),
                    {"job_id": job_id, "type": event_type, "at": at},
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def _insert_job(
    database_url: str,
    task_name: str,
    status: str = "succeeded",
    document_id: int | None = None,
) -> int:
    """Insert a Procrastinate job and return its id.

    With ``document_id`` it's a document task; without, a document-less
    system/periodic task (the email poll carries only a timestamp).
    """
    import asyncio
    import json

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    args = {"document_id": document_id} if document_id is not None else {"timestamp": 0}

    async def run() -> int:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                result = await connection.execute(
                    text(
                        "INSERT INTO procrastinate_jobs (queue_name, task_name, args, status) "
                        "VALUES ('default', :task, CAST(:args AS jsonb), "
                        "CAST(:status AS procrastinate_job_status)) RETURNING id"
                    ),
                    {"task": task_name, "status": status, "args": json.dumps(args)},
                )
                return int(result.scalar_one())
        finally:
            await engine.dispose()

    return asyncio.run(run())


def _enrich_document(database_url: str, document_id: int) -> None:
    """Set a title + extraction provenance + a failed event on one document."""
    import asyncio

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    async def run() -> None:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "UPDATE documents SET title = :title, status = 'failed', "
                        "extra = jsonb_build_object('extraction', jsonb_build_object("
                        "'cost_usd', 0.0123, 'input_tokens', 1000, 'output_tokens', 500)) "
                        "WHERE id = :id"
                    ),
                    {"title": "Energierekening", "id": document_id},
                )
                await connection.execute(
                    text(
                        "INSERT INTO ingestion_events (household_id, document_id, event, detail) "
                        "VALUES (1, :id, 'failed', jsonb_build_object("
                        "'error', 'ocr exploded', 'status', 'ocr'))"
                    ),
                    {"id": document_id},
                )
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_duplicate_upload_notifies_owner(
    api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ingest-time duplicate push reaches the owner end-to-end.

    Exercises the real session lifecycle (HTTP request → ingest_file → commit →
    dispatch from the already-loaded `existing.uploader`), guarding the
    expire_on_commit=False invariant the duplicate-notification path relies on.
    """
    from library import notifications
    from library.notifications import PushoverResult, PushoverValidation

    sends: list[dict[str, object]] = []

    async def _ok_validate(**kwargs: object) -> PushoverValidation:
        return PushoverValidation(valid=True, devices=("iphone",))

    async def _capture_send(**kwargs: object) -> PushoverResult:
        sends.append(kwargs)
        return PushoverResult(ok=True, request_id="r")

    monkeypatch.setattr(notifications, "validate_pushover", _ok_validate)
    monkeypatch.setattr(notifications, "send_pushover", _capture_send)

    # The authenticated user opts into duplicate notifications.
    resp = api_client.put(
        "/api/settings/notifications",
        json={
            "enabled": True,
            "pushover_app_token": "app",
            "pushover_user_key": "usr",
            "events": ["duplicate"],
        },
    )
    assert resp.status_code == 200, resp.text

    content = b"%PDF-1.4 dup-notify " + b"q" * 32
    first_status, _ = upload(api_client, content, filename="dn1.pdf")
    assert first_status == 201
    assert sends == []  # first upload is not a duplicate

    second_status, second_body = upload(api_client, content, filename="dn2.pdf")
    assert second_status == 200
    assert second_body["duplicate"] is True
    # The owner (uploader) got exactly one duplicate push — proving the
    # post-commit uploader access works on the real async session.
    assert len(sends) == 1
    assert sends[0]["title"] == "Duplicate document"


def _pdf_unlocked_flag(database_url: str, document_id: int) -> bool:
    rows = fetch_all(
        database_url,
        "SELECT (detail->>'pdf_unlocked')::bool FROM ingestion_events "
        "WHERE document_id = :id AND event = 'received'",
        id=document_id,
    )
    return rows == [(True,)]


def test_encrypted_pdf_is_unlocked_and_stored_decrypted(
    api_client: TestClient,
    api_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A PDF locked with a CONFIGURED password is decrypted at ingest; the stored
    # source-of-truth reopens without a password and the received event records
    # that an unlock happened.
    #
    # The password is set explicitly rather than relying on the default: the
    # default is now empty (it used to ship a real personal password in this
    # public repo), so a test that leans on it would be testing nothing.
    from library.config import get_settings

    monkeypatch.setenv("LIBRARY_PDF_UNLOCK_PASSWORDS", "fixture-pw-1234")
    get_settings.cache_clear()
    plain = make_text_pdf(tmp_path / "plain.pdf", lines=["Geheime factuur"]).read_bytes()
    encrypted = encrypt_pdf(plain, user_password="fixture-pw-1234")

    status_code, body = upload(api_client, encrypted, filename="locked.pdf")
    assert status_code == 201
    document_id = body["id"]

    # The stored bytes are the decrypted PDF: sha256 is of the decrypted content
    # (not the uploaded ciphertext) and the file reopens without a password.
    sha = body["sha256"]
    assert sha != hashlib.sha256(encrypted).hexdigest()
    stored = (tmp_path / "households" / "1" / "originals" / sha[0:2] / sha[2:4] / sha).read_bytes()
    with pikepdf.open(io.BytesIO(stored)):
        pass  # opens with no password → truly unlocked
    assert _pdf_unlocked_flag(api_database_url, document_id) is True


def test_unencrypted_pdf_records_not_unlocked(
    api_client: TestClient, api_database_url: str, tmp_path: Path
) -> None:
    plain = make_text_pdf(tmp_path / "plain2.pdf", lines=["Gewone factuur"]).read_bytes()
    status_code, body = upload(api_client, plain, filename="plain.pdf")
    assert status_code == 201
    assert _pdf_unlocked_flag(api_database_url, body["id"]) is False


def test_encrypted_pdf_with_unknown_password_is_stored_as_is(
    api_client: TestClient, tmp_path: Path
) -> None:
    # No configured password matches: ingest must not crash. The original
    # (still-encrypted) bytes are stored and the document is created; the OCR
    # worker later fails it with a clear reason (covered in test_ocr_router).
    plain = make_text_pdf(tmp_path / "plain3.pdf", lines=["Onbekend wachtwoord"]).read_bytes()
    encrypted = encrypt_pdf(plain, user_password="totally-unknown")

    status_code, body = upload(api_client, encrypted, filename="stuck.pdf")
    assert status_code == 201

    sha = body["sha256"]
    assert sha == hashlib.sha256(encrypted).hexdigest()  # stored unchanged
    stored = (tmp_path / "households" / "1" / "originals" / sha[0:2] / sha[2:4] / sha).read_bytes()
    with pytest.raises(pikepdf.PasswordError):
        pikepdf.open(io.BytesIO(stored))


def test_the_same_bytes_in_two_households_are_two_documents(
    api_client: TestClient,
    api_database_url: str,
    second_household: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B uploading bytes A holds gets a new document and a file of its own.

    Nothing reaches A: no ``duplicate_upload`` event on A's document and no
    duplicate notification. Within B, the same bytes again are a duplicate of
    B's document, never of A's.
    """
    from library import ingest

    notified: list[tuple[int, object]] = []

    async def record(session: Any, document: Any, event: object, **kwargs: object) -> None:
        notified.append((document.id, event))

    monkeypatch.setattr(ingest, "dispatch_loaded_document_notification", record)
    content = b"%PDF-1.4 two households " + uuid.uuid4().hex.encode()
    sha = hashlib.sha256(content).hexdigest()

    a_status, a_body = upload(api_client, content, filename="a.pdf")
    # Signing in as a member of B switches the client to B's household.
    login(api_client, create_user(api_database_url, household_id=second_household))
    b_status, b_body = upload(api_client, content, filename="b.pdf")
    again_status, again_body = upload(api_client, content, filename="b-again.pdf")

    assert (a_status, b_status) == (201, 201)
    assert b_body["duplicate"] is False and b_body["id"] != a_body["id"]
    assert fetch_all(
        api_database_url,
        "SELECT id, household_id FROM documents WHERE sha256 = :sha ORDER BY id",
        sha=sha,
    ) == [(a_body["id"], 1), (b_body["id"], second_household)]
    assert fetch_all(
        api_database_url,
        "SELECT event FROM ingestion_events WHERE document_id = :id ORDER BY id",
        id=a_body["id"],
    ) == [("received",)]
    # B's second upload is B's own duplicate: B's document, B's event, B's push.
    assert (again_status, again_body["id"], again_body["duplicate"]) == (200, b_body["id"], True)
    assert [document_id for document_id, _ in notified] == [b_body["id"]]
    for household_id in (1, second_household):
        stored = tmp_path / "households" / str(household_id) / "originals"
        assert (stored / sha[0:2] / sha[2:4] / sha).read_bytes() == content
