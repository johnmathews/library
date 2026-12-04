"""Exporting a household into one zip file, and deleting expired exports (docs/api.md §1.26.4).

An owner asks (``POST /api/household/export``, :func:`request_export`); the
job ``export_household`` runs :func:`run_export` on the app role in the
household, so row-level security and an explicit ``household_id`` predicate
both bound every read (D1). The zip holds every household table's rows as
JSON lines, the household's stored files, its members, and a manifest. Rows
that belong to one user (Ask threads and their turns, saved views) are only
the exporter's. Embeddings and full-text vectors (derived), invite token
hashes (secret) and the exports themselves are left out.

The file is written under the household's own root
(``storage.exports_dir``), as ``export-<id>.zip.part`` renamed when complete,
and served only to the owner who asked, until it expires
(:data:`EXPORT_TTL` after it finished). The daily job
:func:`purge_expired_exports` deletes expired exports, and files whose row is
gone.
"""

import asyncio
import base64
import enum
import json
import logging
import re
import uuid
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import Column, Select, Table, delete, select
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.ext.asyncio import AsyncSession

from library.households.service import list_members
from library.models import (
    TENANT_TABLES,
    AskThread,
    Base,
    ExportStatus,
    Household,
    HouseholdExport,
)
from library.storage import (
    HOUSEHOLDS_DIR,
    LEGACY_HOUSEHOLD_ID,
    TREES,
    _resolve_data_dir,
    exports_dir,
    household_root,
)
from library.tenancy import get_in_household, household_session, system_session

logger = logging.getLogger(__name__)

#: How long a finished export can be downloaded.
EXPORT_TTL: timedelta = timedelta(days=7)

#: The zip's layout version, in its manifest.
FORMAT: int = 1

#: Household tables not exported at all: the list of exports itself, and the
#: PDF passwords and mail-in tokens, which are secret (and useless without the
#: instance's key). The allowed senders are exported.
NOT_EXPORTED: frozenset[str] = frozenset(
    {"household_exports", "household_pdf_passwords", "household_email_tokens"}
)

#: Columns left out, by table: secrets.
SECRET_COLUMNS: dict[str, frozenset[str]] = {"household_invites": frozenset({"token_hash"})}

#: Tables whose rows are one user's own: only the exporter's are exported.
OWN_ROWS: frozenset[str] = frozenset({"ask_threads", "ask_turns", "saved_views"})

_EXPORT_FILE = re.compile(r"^export-(\d+)\.zip(?:\.part)?$")


class ExportInProgressError(Exception):
    """The user already has an export of this household pending or running."""


@dataclass(frozen=True)
class ExportedTable:
    """One table's rows as exported, and how many."""

    name: str
    lines: list[str]


def export_path(household_id: int, export_id: int, *, data_dir: Path | None = None) -> Path:
    """Where one export's zip file is (whether or not it exists)."""
    return exports_dir(household_id, data_dir=data_dir) / f"export-{export_id}.zip"


def download_name(household_id: int, export_id: int) -> str:
    """The file name a download is served under."""
    return f"library-household-{household_id}-export-{export_id}.zip"


async def request_export(
    session: AsyncSession, household_id: int, user_id: int, *, now: datetime | None = None
) -> HouseholdExport:
    """A new pending export of ``household_id`` for ``user_id``.

    Raises :class:`ExportInProgressError` while one of theirs is pending or
    running there. Flushes; does not commit. The caller queues the job after
    committing.
    """
    busy = (
        await session.execute(
            select(HouseholdExport.id).where(
                HouseholdExport.household_id == household_id,
                HouseholdExport.requested_by_user_id == user_id,
                HouseholdExport.status.in_([ExportStatus.PENDING, ExportStatus.RUNNING]),
            )
        )
    ).first()
    if busy is not None:
        raise ExportInProgressError(
            "An export of this household you asked for is still being made. Wait for it to "
            "finish, then download it or ask again."
        )
    moment = now or datetime.now(UTC)
    export = HouseholdExport(
        household_id=household_id,
        requested_by_user_id=user_id,
        status=ExportStatus.PENDING.value,
        expires_at=moment + EXPORT_TTL,
    )
    session.add(export)
    await session.flush()
    await session.refresh(export)
    return export


async def exports_of(
    session: AsyncSession, household_id: int, user_id: int, *, now: datetime | None = None
) -> list[HouseholdExport]:
    """``user_id``'s exports of ``household_id`` that have not expired, newest first."""
    moment = now or datetime.now(UTC)
    return list(
        (
            await session.execute(
                select(HouseholdExport)
                .where(
                    HouseholdExport.household_id == household_id,
                    HouseholdExport.requested_by_user_id == user_id,
                    HouseholdExport.expires_at > moment,
                )
                .order_by(HouseholdExport.id.desc())
            )
        )
        .scalars()
        .all()
    )


async def export_of(session: AsyncSession, export_id: int, user_id: int) -> HouseholdExport | None:
    """Export ``export_id`` in the session's household, if ``user_id`` asked for it; else ``None``.

    Another household's export and another owner's read the same as an id no
    export has.
    """
    found = await get_in_household(session, HouseholdExport, export_id)
    if found is None or found.requested_by_user_id != user_id:
        return None
    return found


# ------------------------------------------------------------------ the job


def _skipped(column: Column[Any]) -> bool:
    """A column the export leaves out: computed, a full-text vector, or an embedding."""
    return column.computed is not None or isinstance(column.type, TSVECTOR | Vector)


def _plain(value: Any) -> Any:
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, bytes | bytearray | memoryview):
        return base64.b64encode(bytes(value)).decode()
    raise TypeError(f"cannot export a value of type {type(value).__name__}")


def _statement(table: Table, household_id: int, user_id: int) -> Select[Any]:
    secret = SECRET_COLUMNS.get(table.name, frozenset())
    columns = [c for c in table.columns if not _skipped(c) and c.name not in secret]
    statement = select(*columns).where(table.c.household_id == household_id)
    if table.name in ("ask_threads", "saved_views"):
        statement = statement.where(table.c.user_id == user_id)
    elif table.name == "ask_turns":
        own_threads = select(AskThread.id).where(
            AskThread.household_id == household_id, AskThread.user_id == user_id
        )
        statement = statement.where(table.c.thread_id.in_(own_threads))
    primary = list(table.primary_key.columns)
    return statement.order_by(*primary) if primary else statement


def exported_tables() -> list[str]:
    """The household tables an export holds, parents first."""
    return [
        table.name
        for table in Base.metadata.sorted_tables
        if table.name in TENANT_TABLES and table.name not in NOT_EXPORTED
    ]


async def _read_tables(
    session: AsyncSession, household_id: int, user_id: int
) -> list[ExportedTable]:
    exported: list[ExportedTable] = []
    for name in exported_tables():
        table = Base.metadata.tables[name]
        result = await session.execute(_statement(table, household_id, user_id))
        lines = [
            json.dumps(dict(row), default=_plain, ensure_ascii=False, sort_keys=True)
            for row in result.mappings()
        ]
        exported.append(ExportedTable(name, lines))
    return exported


def _stored_files(household_id: int, data_dir: Path | None) -> Iterator[tuple[str, Path]]:
    """Each stored file of the household: its name in the zip, and where it is.

    The trees of the household's root; for household 1 also the legacy trees,
    where the root has no file of that path.
    """
    root = household_root(household_id, data_dir=data_dir)
    seen: set[str] = set()
    sources = [root]
    if household_id == LEGACY_HOUSEHOLD_ID:
        sources.append(_resolve_data_dir(data_dir))
    for source in sources:
        for tree in TREES:
            base = source / tree
            if not base.is_dir() or base.is_symlink():
                continue
            for path in sorted(base.rglob("*")):
                if not path.is_file() or path.is_symlink():
                    continue
                name = f"files/{path.relative_to(source).as_posix()}"
                if name not in seen:
                    seen.add(name)
                    yield name, path


def _json(content: Any) -> str:
    return json.dumps(content, default=_plain, indent=2, sort_keys=True, ensure_ascii=False)


def _write_files(
    target: Path,
    *,
    tables: list[ExportedTable],
    documents: dict[str, Any],
    manifest: dict[str, Any],
    household_id: int,
    data_dir: Path | None,
) -> None:
    """Write the zip to ``target``, the manifest last with the file count. Blocking."""
    files = 0
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in documents.items():
            archive.writestr(name, _json(content))
        for table in tables:
            archive.writestr(
                f"data/{table.name}.jsonl", "".join(f"{line}\n" for line in table.lines)
            )
        for name, path in _stored_files(household_id, data_dir):
            # Originals are mostly compressed already (PDF, JPEG): stored as they are.
            archive.write(path, name, compress_type=zipfile.ZIP_STORED)
            files += 1
        archive.writestr("manifest.json", _json({**manifest, "files": files}))


async def run_export(
    export_id: int, household_id: int, *, data_dir: Path | None = None
) -> HouseholdExport | None:
    """Make export ``export_id``'s zip file; the export, or ``None`` when there is none to make.

    An export already ready or failed, or one that is gone, is left alone. On
    an error the export is marked failed with the kind of error, the partial
    file is removed, and the error is raised.
    """
    async with household_session(household_id) as session:
        export = await get_in_household(session, HouseholdExport, export_id)
        if export is None or export.status in (ExportStatus.READY, ExportStatus.FAILED):
            return None
        export.status = ExportStatus.RUNNING.value
        await session.commit()
        user_id = export.requested_by_user_id
        target = export_path(household_id, export_id, data_dir=data_dir)
        partial = target.with_name(f"{target.name}.part")
        try:
            household = (
                await session.execute(select(Household).where(Household.id == household_id))
            ).scalar_one()
            members = await list_members(session, household_id)
            tables = await _read_tables(session, household_id, user_id)
            moment = datetime.now(UTC)
            documents = {
                "household.json": {
                    "id": household.id,
                    "name": household.name,
                    "created_at": household.created_at,
                },
                "members.json": [
                    {
                        "user_id": member.user_id,
                        "username": member.username,
                        "display_name": member.display_name,
                        "role": member.role.value,
                        "joined_at": member.joined_at,
                    }
                    for member in members
                ],
            }
            target.parent.mkdir(parents=True, exist_ok=True)
            manifest: dict[str, Any] = {
                "format": FORMAT,
                "household_id": household_id,
                "exported_at": moment,
                "exported_by_user_id": user_id,
                "tables": {table.name: len(table.lines) for table in tables},
                "left_out": [
                    "other members' Ask threads, Ask turns and saved views",
                    "embeddings and full-text search vectors",
                    "invite token hashes",
                    "the list of exports",
                ],
            }
            await asyncio.to_thread(
                _write_files,
                partial,
                tables=tables,
                documents=documents,
                manifest=manifest,
                household_id=household_id,
                data_dir=data_dir,
            )
            partial.replace(target)
        except Exception as error:
            partial.unlink(missing_ok=True)
            await session.rollback()
            failed = await get_in_household(session, HouseholdExport, export_id)
            if failed is not None:
                failed.status = ExportStatus.FAILED.value
                failed.error = type(error).__name__
                failed.finished_at = datetime.now(UTC)
                await session.commit()
            raise
        finished = datetime.now(UTC)
        export.status = ExportStatus.READY.value
        export.finished_at = finished
        export.expires_at = finished + EXPORT_TTL
        export.size_bytes = target.stat().st_size
        await session.commit()
        return export


# ----------------------------------------------------------- expired exports


def _export_files(data_dir: Path | None) -> Iterator[tuple[int, int, Path]]:
    """Every export file under every household's root: household, export id, path."""
    base = _resolve_data_dir(data_dir) / HOUSEHOLDS_DIR
    if not base.is_dir():
        return
    for root in sorted(base.iterdir()):
        if not root.name.isdigit() or root.is_symlink():
            continue
        directory = exports_dir(int(root.name), data_dir=data_dir)
        if not directory.is_dir() or directory.is_symlink():
            continue
        for path in sorted(directory.iterdir()):
            match = _EXPORT_FILE.match(path.name)
            if match and path.is_file():
                yield int(root.name), int(match.group(1)), path


async def purge_expired_exports(
    *, now: datetime | None = None, data_dir: Path | None = None
) -> tuple[int, int]:
    """Delete exports past ``expires_at``, rows and files, and files whose row is gone.

    Across every household, on a system session, so every predicate is
    explicit. Rows go first, then files: a file whose row is gone is
    deleted on the next run if not this one. Returns how many rows and files
    were deleted.
    """
    moment = now or datetime.now(UTC)
    async with system_session() as session:
        expired = (
            (
                await session.execute(
                    delete(HouseholdExport)
                    .where(HouseholdExport.expires_at <= moment)
                    .returning(HouseholdExport.id)
                )
            )
            .scalars()
            .all()
        )
        await session.commit()
        live = set((await session.execute(select(HouseholdExport.id))).scalars().all())
    removed = 0
    for _household_id, export_id, path in _export_files(data_dir):
        if export_id not in live:
            path.unlink(missing_ok=True)
            removed += 1
    return len(expired), removed
