"""Exporting a household: the job's zip file, who may ask for and download it, and expiry.

docs/api.md §1.26.4 and docs/admin.md §1.1.5. The acceptance criteria this
proves: the export holds only the household's data, and of the rows that
belong to one user, only the exporter's; only an owner exports, and only the
owner who asked downloads; an export expires after seven days and the daily
job deletes it.
"""

import asyncio
import io
import json
import zipfile
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from procrastinate.testing import InMemoryConnector

from library import jobs
from library.households import export
from library.models import HouseholdRole
from library.storage import exports_dir, household_root
from tests.conftest import OpenClient, create_user, fetch_all
from tests.test_household_erasure import seed_twins
from tests.test_households_api import _household_with
from tests.test_tenancy_context import execute

pytestmark = [pytest.mark.integration]


def _zip(path: Path) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(path.read_bytes()))


def _jsonl(archive: zipfile.ZipFile, table: str) -> list[dict[str, Any]]:
    name = f"data/{table}.jsonl"
    if name not in archive.namelist():
        return []
    return [json.loads(line) for line in archive.read(name).decode().splitlines() if line]


@pytest.mark.usefixtures("worker_database")
async def test_an_export_holds_only_the_household_and_the_exporters_own_rows(
    api_database_url: str, tmp_path: Path, cleanup_households: list[int]
) -> None:
    twins = await seed_twins(api_database_url, tmp_path)
    a, b = twins.a.household_id, twins.b.household_id
    cleanup_households.extend([a, b])
    [(export_id,)] = await _insert_export(api_database_url, a, twins.owner_a.id, "pending")

    await jobs.export_household(export_id=export_id, household_id=a)

    [(status, size, finished, expires)] = await _export_row(api_database_url, export_id)
    assert status == "ready"
    path = export.export_path(a, export_id, data_dir=tmp_path)
    assert path.is_relative_to(household_root(a, data_dir=tmp_path))
    assert size == path.stat().st_size
    assert expires - finished == export.EXPORT_TTL
    archive = _zip(path)
    names = archive.namelist()
    everything = b"".join(archive.read(name) for name in names)
    # Nothing of B's, or of household 1's, or of another member's own rows.
    assert twins.b.marker.encode() not in everything
    assert b"quillondecoy" not in everything
    assert f"Member thread {twins.a.marker}".encode() not in everything
    assert twins.a.marker.encode() in everything
    for table in ("documents", "ask_threads", "saved_views", "household_invites"):
        rows = _jsonl(archive, table)
        assert rows and {row["household_id"] for row in rows} == {a}, table
    assert {row["id"] for row in _jsonl(archive, "ask_threads")} == {twins.a.thread_id}
    assert {row["thread_id"] for row in _jsonl(archive, "ask_turns")} == {twins.a.thread_id}
    assert {row["id"] for row in _jsonl(archive, "saved_views")} == {twins.a.view_id}
    assert {row["id"] for row in _jsonl(archive, "documents")} == set(twins.a.document_ids)
    # Derived, secret, or about exports themselves: left out.
    assert "data/household_exports.jsonl" not in names
    # The twins hold a PDF password: neither its row nor its ciphertext leaves.
    assert "data/household_pdf_passwords.jsonl" not in names
    assert b"fixture-ciphertext" not in everything
    # Nor its mail-in token; its allowed senders are its own, and go.
    assert "data/household_email_tokens.jsonl" not in names
    assert b"fixture-token-ciphertext" not in everything
    assert [row["address"] for row in _jsonl(archive, "household_email_senders")] == [
        f"sender-a-{twins.a.marker}@example.com"
    ]
    assert all("token_hash" not in row for row in _jsonl(archive, "household_invites"))
    assert all("embedding" not in row for row in _jsonl(archive, "document_chunks"))
    assert all("search_vector_nl" not in row for row in _jsonl(archive, "documents"))
    # The stored files, by their path under the household's root.
    letter = f"files/originals/{twins.a.letter_sha256[:2]}/{twins.a.letter_sha256[2:4]}/"
    letter += twins.a.letter_sha256
    original = household_root(a, data_dir=tmp_path) / letter.removeprefix("files/")
    assert archive.read(letter) == original.read_bytes()
    assert not any(name.startswith("files/exports/") for name in names)
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["household_id"] == a
    assert manifest["exported_by_user_id"] == twins.owner_a.id
    assert manifest["tables"]["documents"] == len(twins.a.document_ids)
    members = json.loads(archive.read("members.json"))
    assert {m["user_id"] for m in members} == {twins.owner_a.id, twins.member.id}
    assert json.loads(archive.read("household.json"))["id"] == a


async def _insert_export(
    url: str,
    household_id: int,
    user_id: int,
    status: str,
    *,
    expires_in: timedelta = timedelta(days=7),
) -> list[tuple[Any, ...]]:
    return await asyncio.to_thread(
        execute,
        url,
        "INSERT INTO household_exports (household_id, requested_by_user_id, status, expires_at) "
        "VALUES (:h, :u, :s, now() + CAST(:ttl AS interval)) RETURNING id",
        h=household_id,
        u=user_id,
        s=status,
        ttl=expires_in,
    )


async def _export_row(url: str, export_id: int) -> list[tuple[Any, ...]]:
    return await asyncio.to_thread(
        fetch_all,
        url,
        "SELECT status, size_bytes, finished_at, expires_at FROM household_exports WHERE id = :i",
        i=export_id,
    )


def test_only_an_owner_exports_and_only_the_one_who_asked_downloads(
    client_for: OpenClient, api_database_url: str, tmp_path: Path, cleanup_households: list[int]
) -> None:
    owner, other_owner, admin, member, viewer = (create_user(api_database_url) for _ in range(5))
    household_id = _household_with(
        api_database_url,
        {
            owner: HouseholdRole.OWNER,
            other_owner: HouseholdRole.OWNER,
            admin: HouseholdRole.ADMIN,
            member: HouseholdRole.MEMBER,
            viewer: HouseholdRole.VIEWER,
        },
    )
    cleanup_households.append(household_id)

    def client(user: Any) -> Any:
        opened = client_for(user)
        switched = opened.post("/api/auth/active-household", json={"household_id": household_id})
        assert switched.status_code == 200, switched.text
        return opened

    for user in (admin, member, viewer):
        refused = client(user).post("/api/household/export")
        assert refused.status_code == 403, refused.text
        assert "needs the owner role" in refused.json()["detail"]

    mine = client(owner)
    created = mine.post("/api/household/export")
    assert created.status_code == 202, created.text
    body = created.json()
    assert body["status"] == "pending" and body["finished_at"] is None
    export_id = body["id"]
    queued = fetch_all(
        api_database_url,
        "SELECT args FROM procrastinate_jobs WHERE task_name = 'library.jobs.export_household'",
    )
    assert queued == [({"export_id": export_id, "household_id": household_id},)]
    again = mine.post("/api/household/export")
    assert again.status_code == 409, again.text

    # Pending: not downloadable yet. Then ready, with its file.
    assert mine.get(f"/api/household/exports/{export_id}/download").status_code == 409
    path = export.export_path(household_id, export_id, data_dir=tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"PK zip bytes")
    execute(
        api_database_url,
        "UPDATE household_exports SET status = 'ready', finished_at = now(), size_bytes = 12 "
        "WHERE id = :i",
        i=export_id,
    )
    downloaded = mine.get(f"/api/household/exports/{export_id}/download")
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.content == b"PK zip bytes"
    assert downloaded.headers["content-type"] == "application/zip"
    assert (
        f"library-household-{household_id}-export-{export_id}.zip"
        in downloaded.headers["content-disposition"]
    )
    assert [e["id"] for e in mine.get("/api/household/exports").json()] == [export_id]
    assert mine.get(f"/api/household/exports/{export_id}").json()["status"] == "ready"

    # Another owner of the same household: as for an id no export has.
    theirs = client(other_owner)
    unknown = theirs.get("/api/household/exports/999999999")
    for path_ in (
        f"/api/household/exports/{export_id}",
        f"/api/household/exports/{export_id}/download",
    ):
        reply = theirs.get(path_)
        assert reply.status_code == 404, reply.text
        assert reply.json() == unknown.json()
    assert theirs.get("/api/household/exports").json() == []

    # Expired: gone, though the row is still there until the daily job.
    execute(
        api_database_url,
        "UPDATE household_exports SET expires_at = now() - interval '1 minute' WHERE id = :i",
        i=export_id,
    )
    assert mine.get(f"/api/household/exports/{export_id}/download").status_code == 410
    assert mine.get("/api/household/exports").json() == []


@pytest.mark.usefixtures("worker_database")
async def test_the_daily_job_deletes_expired_exports_and_orphaned_files(
    api_database_url: str, tmp_path: Path, cleanup_households: list[int]
) -> None:
    owner = await asyncio.to_thread(create_user, api_database_url)
    household_id = await asyncio.to_thread(
        _household_with, api_database_url, {owner: HouseholdRole.OWNER}
    )
    cleanup_households.append(household_id)
    [(expired,)] = await _insert_export(
        api_database_url, household_id, owner.id, "ready", expires_in=-timedelta(minutes=1)
    )
    [(fresh,)] = await _insert_export(api_database_url, household_id, owner.id, "ready")
    directory = exports_dir(household_id, data_dir=tmp_path)
    directory.mkdir(parents=True)
    for export_id in (expired, fresh, 987654321):
        (directory / f"export-{export_id}.zip").write_bytes(b"PK")

    await jobs.purge_expired_exports(timestamp=0)

    remaining = await asyncio.to_thread(
        fetch_all,
        api_database_url,
        "SELECT id FROM household_exports WHERE household_id = :h",
        h=household_id,
    )
    assert remaining == [(fresh,)]
    assert sorted(path.name for path in directory.iterdir()) == [f"export-{fresh}.zip"]


@pytest.mark.usefixtures("worker_database")
async def test_an_export_that_fails_says_so_without_its_data(
    api_database_url: str,
    tmp_path: Path,
    cleanup_households: list[int],
    monkeypatch: pytest.MonkeyPatch,
    job_connector: InMemoryConnector,
) -> None:
    twins = await seed_twins(api_database_url, tmp_path)
    cleanup_households.extend([twins.a.household_id, twins.b.household_id])
    [(export_id,)] = await _insert_export(
        api_database_url, twins.a.household_id, twins.owner_a.id, "pending"
    )

    def broken(*args: object, **kwargs: object) -> None:
        raise ValueError(f"cannot write {twins.a.marker}")

    monkeypatch.setattr(export, "_write_files", broken)

    with pytest.raises(ValueError):
        await jobs.export_household(export_id=export_id, household_id=twins.a.household_id)

    [(status, error)] = await _status_and_error(api_database_url, export_id)
    assert (status, error) == ("failed", "ValueError")
    assert not export.export_path(twins.a.household_id, export_id, data_dir=tmp_path).exists()
    assert not any(exports_dir(twins.a.household_id, data_dir=tmp_path).glob("*.part"))


async def _status_and_error(url: str, export_id: int) -> list[tuple[Any, ...]]:
    return await asyncio.to_thread(
        fetch_all, url, "SELECT status, error FROM household_exports WHERE id = :i", i=export_id
    )
