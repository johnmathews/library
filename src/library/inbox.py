"""Inbox watcher: ingest files dropped into a watched directory.

Anything placed in ``LIBRARY_INBOX_DIR`` (a Syncthing-synced folder in
the primary iOS-Notes-scan flow) is ingested through the same
``ingest_file`` service as an upload (``source=inbox``, no uploader).
Files may arrive incrementally (partial copies, Syncthing temp files +
renames), so each candidate must be size/mtime-stable before ingest.
Successes are archived under ``<processed_dir>/YYYY/MM/`` (or deleted),
rejections move to ``<failed_dir>/`` — both configurable
(``LIBRARY_PROCESSED_DIR``/``LIBRARY_FAILED_DIR``) and defaulting to
siblings of the inbox dir, so the watched folder holds only pending
items. See docs/ingestion.md, "Inbox folder".

The watcher runs as an asyncio task inside the worker process (see
``library.worker``); per-file errors are caught and logged so a bad file
can never take the Procrastinate worker down with it. A failure of the
watch itself (the folder's NFS mount going stale when the NAS reboots) is
logged and retried with a growing pause, and every retry starts with a
sweep, so files dropped while the watch was down are not left behind.

Every file is ingested in one household, ``LIBRARY_INBOX_HOUSEHOLD_ID``
(default 1): the session that writes it is bound to that household and the
jobs it queues carry it. A household that does not exist stops the watcher
before it touches any file (:class:`InboxHouseholdError`).
"""

import asyncio
import errno
import logging
import os
import shutil
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from watchfiles import Change, awatch

from library.config import Settings
from library.docx import DOCX_MIME
from library.households.quota import readable_size
from library.ingest import (
    DeletedDuplicateError,
    IngestError,
    IngestResult,
    OwnerNotMemberError,
    UnsupportedMimeTypeError,
    ingest_file,
    resolve_owner_id,
)
from library.models import DocumentSource, Household
from library.notifications import dispatch_inbox_refused_notification
from library.tenancy import household_context

logger = logging.getLogger(__name__)

#: Filename extension → the MIME type it is expected to sniff as.
#:
#: This is a *pre-filter*, not the type decision: the authoritative call is
#: ``detect_mime`` on the file's content in ``ingest_file``. Its only job is to
#: skip files that cannot possibly be ingestible without reading them.
#:
#: Written as a map rather than a bare set of extensions so the relationship to
#: ``ALLOWED_MIME_TYPES`` is expressible and therefore testable —
#: ``set(EXTENSION_TO_MIME.values()) == ALLOWED_MIME_TYPES`` is asserted in
#: ``tests/test_inbox.py``. That equality is what makes this non-recurring:
#: ``.docx`` support landed in ``cfc981f`` (2026-07-07) and every other surface
#: was threaded through, but this filter was missed, so a ``.docx`` dropped in
#: the inbox folder was silently ignored for weeks. A new type now cannot be
#: added on one side alone.
EXTENSION_TO_MIME: dict[str, str] = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".docx": DOCX_MIME,
}

#: Extensions worth ingesting, derived from the map above — never hand-listed.
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(EXTENSION_TO_MIME)

#: Legacy in-inbox-dir archive locations; used only by the one-time
#: startup migration to the configured (sibling by default) dirs.
LEGACY_PROCESSED_DIR_NAME: str = "consumed"
LEGACY_FAILED_DIR_NAME: str = "failed"
# What the folder itself was called: the compose default was /data/consume.
LEGACY_INBOX_DIR_NAME: str = "consume"

#: Give up waiting for a still-growing file after this long; it is *not*
#: force-ingested (a partial copy would be stored under its own hash as a
#: junk document) — the next write event or startup sweep retries it.
DEFAULT_STABILITY_TIMEOUT_S: float = 300.0

#: Pause before the first retry after the watch fails, in seconds. Each
#: further failure in a row doubles it, up to ``WATCH_RETRY_MAX_S``.
WATCH_RETRY_INITIAL_S: float = 5.0

#: The longest pause between retries, in seconds. A watch that ran at least
#: this long before failing starts a fresh run of retries at the initial pause.
WATCH_RETRY_MAX_S: float = 60.0

_RELEVANT_CHANGES: frozenset[Change] = frozenset({Change.added, Change.modified})


def _refusal_reason(error: IngestError) -> str:
    """Why a file was refused, in plain words, for the push about it."""
    if isinstance(error, UnsupportedMimeTypeError):
        return "Library can't read this kind of file."
    if isinstance(error, DeletedDuplicateError):
        return (
            "The same document was deleted earlier. "
            "Restore it from Recently deleted if you want it back."
        )
    # The rest say what happened themselves (the storage quota's message).
    return f"{str(error).rstrip('.')}."


class InboxHouseholdError(RuntimeError):
    """The household the inbox folder files into does not exist."""


class InboxWatcher:
    """Watch one directory tree and ingest every stable candidate file."""

    def __init__(
        self,
        root: Path,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        processed_dir: Path,
        failed_dir: Path,
        stability_s: float = 3.0,
        poll_interval_s: float = 2.0,
        stability_timeout_s: float = DEFAULT_STABILITY_TIMEOUT_S,
        force_polling: bool = False,
        on_success: Literal["archive", "delete"] = "archive",
        max_bytes: int = 100 * 1024 * 1024,
        default_owner_username: str | None = None,
        household_id: int = 1,
        public_base_url: str | None = None,
        retry_initial_s: float = WATCH_RETRY_INITIAL_S,
        retry_max_s: float = WATCH_RETRY_MAX_S,
    ) -> None:
        self._root = root
        self._retry_initial_s = retry_initial_s
        self._retry_max_s = retry_max_s
        self._household_id = household_id
        self._public_base_url = public_base_url
        self._session_factory = session_factory
        self._processed_dir = processed_dir
        self._failed_dir = failed_dir
        self._stability_s = stability_s
        self._poll_interval_s = poll_interval_s
        self._stability_timeout_s = stability_timeout_s
        self._force_polling = force_polling
        self._on_success: Literal["archive", "delete"] = on_success
        self._max_bytes = max_bytes
        self._default_owner_username = default_owner_username
        self._in_flight: set[Path] = set()
        self._tasks: set[asyncio.Task[None]] = set()

    @classmethod
    def from_settings(
        cls, settings: Settings, session_factory: async_sessionmaker[AsyncSession]
    ) -> Self:
        """Build a watcher from application settings (inbox_dir must be set)."""
        if settings.inbox_dir is None:
            raise ValueError("LIBRARY_INBOX_DIR is not configured")
        if settings.processed_dir is None or settings.failed_dir is None:
            # Unreachable with a set inbox_dir (the settings validator
            # fills sibling defaults), but guard against direct construction.
            raise ValueError("LIBRARY_PROCESSED_DIR / LIBRARY_FAILED_DIR are not configured")
        return cls(
            settings.inbox_dir,
            session_factory,
            processed_dir=settings.processed_dir,
            failed_dir=settings.failed_dir,
            stability_s=settings.inbox_stability_s,
            poll_interval_s=settings.inbox_poll_interval_s,
            force_polling=settings.inbox_force_polling,
            on_success=settings.inbox_on_success,
            max_bytes=settings.max_upload_bytes,
            default_owner_username=settings.import_default_owner,
            household_id=settings.inbox_household_id,
            public_base_url=settings.public_base_url,
        )

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        """Sweep pre-existing files, then watch until ``stop_event`` is set.

        Raises :class:`InboxHouseholdError`, before touching any file, when
        the household it files into does not exist.

        Any other failure of the sweep or the watch is logged and retried
        after a pause, which doubles with each failure in a row up to
        ``retry_max_s``. Retrying matters on a network mount: a NAS reboot
        leaves the inbox folder's NFS handle stale (``ESTALE``), the
        mount recovers by itself, and a watcher that gave up instead would
        leave every later scan in the folder until someone restarted the
        worker. The first failure of a run logs its traceback; the rest log
        one line each.
        """
        await self._require_household()
        await asyncio.to_thread(self._warn_about_old_folder)
        delay = self._retry_initial_s
        failures = 0
        while True:
            started = time.monotonic()
            try:
                await self._sweep_and_watch(stop_event)
                break
            except Exception as error:
                if time.monotonic() - started >= self._retry_max_s:
                    failures, delay = 0, self._retry_initial_s
                failures += 1
                if failures == 1:
                    logger.error(
                        "inbox: watching %s failed; retrying in %gs",
                        self._root,
                        delay,
                        exc_info=error,
                    )
                else:
                    logger.warning(
                        "inbox: watching %s failed again (%d in a row: %s); retrying in %gs",
                        self._root,
                        failures,
                        error,
                        delay,
                    )
            if await self._stopped_during(stop_event, delay):
                break
            delay = min(delay * 2, self._retry_max_s)
        if self._tasks:
            # process_path never raises, so a plain gather drains cleanly.
            await asyncio.gather(*self._tasks)
        logger.info("inbox: watcher for %s stopped", self._root)

    @staticmethod
    async def _stopped_during(stop_event: asyncio.Event | None, seconds: float) -> bool:
        """Wait ``seconds``; True as soon as ``stop_event`` is set."""
        if stop_event is None:
            await asyncio.sleep(seconds)
            return False
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=seconds)
        except TimeoutError:
            return False
        return True

    async def _sweep_and_watch(self, stop_event: asyncio.Event | None) -> None:
        """Prepare the folders, sweep, then watch until ``stop_event`` is set."""
        self._root.mkdir(parents=True, exist_ok=True)
        # Create the archive targets up front so an unwritable location
        # fails here, logged and retried, instead of once per ingested file.
        self._processed_dir.mkdir(parents=True, exist_ok=True)
        self._failed_dir.mkdir(parents=True, exist_ok=True)
        self._migrate_legacy_dirs()
        logger.info(
            "inbox: watching %s (force_polling=%s, stability=%.1fs)",
            self._root,
            self._force_polling,
            self._stability_s,
        )
        await self.sweep()
        async for changes in awatch(
            self._root,
            stop_event=stop_event,
            force_polling=self._force_polling,
            poll_delay_ms=int(self._poll_interval_s * 1000),
        ):
            for change, raw_path in changes:
                path = Path(raw_path)
                if change in _RELEVANT_CHANGES and self._is_candidate(path):
                    self._schedule(path)

    async def _require_household(self) -> None:
        async with self._session_factory() as session:
            exists = await session.get(Household, self._household_id) is not None
        if not exists:
            raise InboxHouseholdError(
                "the inbox folder is not watched: LIBRARY_INBOX_HOUSEHOLD_ID is "
                f"{self._household_id}, and there is no household {self._household_id}. "
                "Set it to the id of an existing household and restart the worker."
            )

    async def _household_refusal(self) -> str | None:
        """Why the household cannot take a file now, or ``None`` when it can.

        Checked for every file: a household can start being erased, or be
        gone, while the watcher runs.
        """
        async with self._session_factory() as session:
            household = await session.get(Household, self._household_id)
        if household is None:
            return "gone"
        if household.erasing_at is not None:
            return "being erased"
        return None

    def _migrate_legacy_dirs(self) -> None:
        """One-time startup migration of legacy in-inbox archive trees.

        Earlier releases archived under ``<inbox_dir>/consumed/`` and
        parked rejects in ``<inbox_dir>/failed/``. Merge any such
        leftovers into the configured dirs (preserving the ``YYYY/MM``
        structure, suffixing file collisions) and remove the emptied
        legacy trees. No-op when a legacy dir is absent or *is* the
        configured target (override pointing inside the inbox dir).
        Non-regular entries (symlinks, sockets) are left in place with a
        warning rather than crashing the watcher — the legacy dir then
        survives with only those entries and is retried next startup.
        """
        for legacy, target in (
            (self._root / LEGACY_PROCESSED_DIR_NAME, self._processed_dir),
            (self._root / LEGACY_FAILED_DIR_NAME, self._failed_dir),
        ):
            if legacy == target or not legacy.is_dir():
                continue
            moved = 0
            for path in sorted(legacy.rglob("*")):
                if path.is_symlink() or not path.is_file():
                    if not path.is_dir():
                        logger.warning("inbox: leaving non-regular entry %s in %s", path, legacy)
                    continue
                self._move_into(path, target / path.parent.relative_to(legacy))
                moved += 1
            for directory in sorted([*legacy.rglob("*"), legacy], reverse=True):
                try:
                    directory.rmdir()  # children first: the tree is file-free now
                except OSError:
                    logger.warning("inbox: could not remove legacy dir entry %s", directory)
            logger.info("inbox: migrated %d file(s) from legacy %s to %s", moved, legacy, target)

    async def sweep(self) -> None:
        """Process every candidate file already present (drop-while-down case)."""
        for path in sorted(self._root.rglob("*")):
            if self._is_candidate(path):
                logger.info("inbox: sweeping pre-existing file %s", path)
                await self.process_path(path)

    async def process_path(self, path: Path) -> None:
        """Ingest one file: single-flight per path, never raises.

        Events for a path already in flight are dropped — the stability
        wait inside the in-flight run observes any further writes, and a
        skipped file is retried on its next event or the next sweep.
        """
        if path in self._in_flight:
            return
        self._in_flight.add(path)
        try:
            await self._process_one(path)
        except Exception:
            # Transient failure (database down, I/O): leave the file in
            # place; a later event or the next sweep retries it.
            logger.exception("inbox: error processing %s; leaving file for retry", path)
        finally:
            self._in_flight.discard(path)

    def _schedule(self, path: Path) -> None:
        if path in self._in_flight:
            return
        task = asyncio.create_task(self.process_path(path))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _is_candidate(self, path: Path) -> bool:
        """Is this a file we should try to ingest?"""
        try:
            relative = path.relative_to(self._root)
        except ValueError:
            return False
        # Never reprocess archived/parked files — matters when a configured
        # dir points back inside the inbox dir (would loop otherwise).
        if path.is_relative_to(self._processed_dir) or path.is_relative_to(self._failed_dir):
            return False
        # Dotfile components cover Syncthing's `.syncthing.<name>.tmp`
        # temps (and `.stfolder` etc.); `~syncthing~` is its legacy
        # temp prefix on filesystems that reject leading dots.
        if any(part.startswith((".", "~syncthing~")) for part in relative.parts):
            return False
        name = path.name.lower()
        if name.endswith(".part"):
            return False
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return False
        return path.is_file()

    def _warn_about_old_folder(self) -> None:
        """Say so when files wait in the folder's old default place.

        A deployment that mounted its scans over the old compose default,
        ``/data/consume``, set no variable that could be read under its old
        name, so without this its scans would pile up unread and unmentioned.
        """
        old = self._root.with_name(LEGACY_INBOX_DIR_NAME)
        try:
            waiting = old != self._root and old.is_dir() and any(old.iterdir())
        except OSError:
            return
        if waiting:
            logger.warning(
                "inbox: %s has files in it but is not watched: the inbox folder is now %s. "
                "Move the files or the mount there, or set LIBRARY_INBOX_DIR to the old folder",
                old,
                self._root,
            )

    async def _process_one(self, path: Path) -> None:
        if not await self._wait_until_stable(path):
            logger.info("inbox: %s still changing or gone; will retry later", path)
            return
        try:
            content = await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError:
            return  # renamed away under us (e.g. Syncthing temp promotion)
        refusal = await self._household_refusal()
        if refusal is not None:
            # Retrying cannot help: park it with the reason. Checked before
            # anything that pushes, so nobody hears about a household on its
            # way out.
            target = self._move_into(path, self._failed_dir)
            logger.warning(
                "inbox: %s not filed: household %s is %s; moved to %s",
                path,
                self._household_id,
                refusal,
                target,
            )
            return
        if len(content) > self._max_bytes:
            target = self._move_into(path, self._failed_dir)
            logger.warning(
                "inbox: %s is %d bytes (limit %d); moved to %s",
                path,
                len(content),
                self._max_bytes,
                target,
            )
            await self._tell_refused(
                path.name,
                f"It is {readable_size(len(content))}, "
                f"and the limit is {readable_size(self._max_bytes)}.",
            )
            return
        try:
            with household_context(self._household_id):
                async with self._session_factory(
                    info={"household_id": self._household_id}
                ) as session:
                    result = await self._ingest(session, path.name, content)
        except IngestError as exc:
            # Content-level rejection (unsupported MIME, soft-deleted
            # duplicate): retrying cannot help, so park it in failed/.
            # No ingestion event exists — these paths never create a
            # document row and events require one (see docs/ingestion.md).
            target = self._move_into(path, self._failed_dir)
            logger.warning("inbox: %s rejected (%s); moved to %s", path, exc, target)
            await self._tell_refused(path.name, _refusal_reason(exc))
            return
        self._finish(path)
        logger.info(
            "inbox: ingested %s as document %s (duplicate=%s)",
            path,
            result.document.id,
            result.duplicate,
        )

    async def _tell_refused(self, filename: str, reason: str) -> None:
        """Push that a file went to the failed folder. Never raises."""
        with household_context(self._household_id):
            await dispatch_inbox_refused_notification(
                self._session_factory,
                household_id=self._household_id,
                filename=filename,
                reason=reason,
                library_url_base=self._public_base_url,
            )

    async def _ingest(self, session: AsyncSession, filename: str, content: bytes) -> IngestResult:
        try:
            owner_id = await resolve_owner_id(session, self._default_owner_username)
        except OwnerNotMemberError as error:
            # Filed with no uploader rather than under someone of another household.
            logger.warning("inbox: %s", error)
            owner_id = None
        return await ingest_file(
            session,
            content=content,
            filename=filename,
            source=DocumentSource.INBOX,
            uploader_id=owner_id,
        )

    async def _wait_until_stable(self, path: Path) -> bool:
        """True once size+mtime are unchanged for ``stability_s`` seconds.

        False when the file disappears or is still changing after
        ``stability_timeout_s`` — the caller skips it (never ingest a
        growing file: a truncated copy would be stored under its own
        content hash) and a later event or sweep retries.
        """
        deadline = time.monotonic() + self._stability_timeout_s
        previous = self._snapshot(path)
        if previous is None:
            return False
        while True:
            await asyncio.sleep(self._stability_s)
            current = self._snapshot(path)
            if current is None:
                return False
            if current == previous:
                return True
            if time.monotonic() >= deadline:
                return False
            previous = current

    @staticmethod
    def _snapshot(path: Path) -> tuple[int, float] | None:
        try:
            stat = path.stat()
        except OSError:
            return None
        return (stat.st_size, stat.st_mtime)

    def _finish(self, path: Path) -> None:
        """Apply the on-success policy: archive to <processed_dir>/YYYY/MM or delete."""
        if self._on_success == "delete":
            path.unlink(missing_ok=True)
            return
        now = datetime.now(tz=UTC)
        target_dir = self._processed_dir / f"{now.year:04d}" / f"{now.month:02d}"
        self._move_into(path, target_dir)

    @staticmethod
    def _move_into(path: Path, target_dir: Path) -> Path:
        """Move a file into a directory, suffixing the name on collision."""
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / path.name
        counter = 1
        while target.exists():
            target = target_dir / f"{path.stem}-{counter}{path.suffix}"
            counter += 1
        try:
            os.replace(path, target)  # same filesystem: atomic rename
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            # Archive dir on another filesystem: copy to a temp name in the
            # target dir, then atomically rename (the storage.py pattern) —
            # a crash mid-copy never leaves a partial file under the final
            # name, and the source survives for a clean retry.
            fd, tmp_name = tempfile.mkstemp(dir=target_dir, prefix=f".{path.name}.")
            os.close(fd)
            try:
                shutil.copy2(path, tmp_name)
                os.replace(tmp_name, target)
            except BaseException:
                os.unlink(tmp_name)
                raise
            path.unlink()
        return target
