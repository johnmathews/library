"""Content-addressed file storage, one root per household.

Each household's files live under ``{data_dir}/households/<h>/``:

* originals at ``originals/<sha[0:2]>/<sha[2:4]>/<sha256>``, with no extension
  (mime type and original filename live in the database);
* derived artifacts (conversions, thumbnails, searchable PDFs, ...) under
  ``derived/<sha[0:2]>/<sha[2:4]>/<sha256>/``.

Every function takes a required keyword ``household_id``: the household of the
document the caller works on. The same bytes in two households are two files,
so removing one household's copy never touches another's
(docs/architecture.md §1.3.2).

**The legacy layout.** Before households had roots, files lived at
``{data_dir}/originals/...`` and ``{data_dir}/derived/...``, and all of them are
household 1's. Reads for household 1 fall back there, one file at a time, when
the new path has no file; :func:`remove` deletes both copies; writes always go
to the new path. :func:`adopt_legacy` moves the legacy files into household 1's
root, and back with ``reverse=True``.

Writes are atomic (temporary file in the target directory + ``os.replace``)
and idempotent: storing already-present content is a no-op.
"""

import contextlib
import errno
import hashlib
import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, NamedTuple

from library.config import get_settings

_SHA256_RE: re.Pattern[str] = re.compile(r"^[0-9a-f]{64}$")

#: The household whose files the legacy layout holds: the only one there was.
LEGACY_HOUSEHOLD_ID: int = 1

#: The directory under ``data_dir`` that holds one root per household.
HOUSEHOLDS_DIR: str = "households"

#: The two trees of a storage root, in the legacy layout and in each household's.
TREES: tuple[str, ...] = ("originals", "derived")

#: The directory under a household's root that holds its exports
#: (``library.households.export``).
EXPORTS_DIR: str = "exports"

#: How many bytes to hash at a time when comparing two files.
_HASH_CHUNK: int = 1024 * 1024


class StoreResult(NamedTuple):
    """Outcome of storing content: its digest, on-disk path, and whether it was new."""

    sha256: str
    path: Path
    created: bool


def _validate_sha256(sha256: str) -> str:
    if not _SHA256_RE.fullmatch(sha256):
        raise ValueError(f"not a sha256 hex digest: {sha256!r}")
    return sha256


def _validate_household(household_id: int) -> int:
    # bool is an int; a path built from True would be ".../households/True".
    if isinstance(household_id, bool) or not isinstance(household_id, int) or household_id < 1:
        raise ValueError(f"not a household id: {household_id!r}")
    return household_id


def _resolve_data_dir(data_dir: Path | None) -> Path:
    return data_dir if data_dir is not None else get_settings().data_dir


def _shards(digest: str) -> Path:
    return Path(digest[0:2], digest[2:4], digest)


def household_root(household_id: int, *, data_dir: Path | None = None) -> Path:
    """The storage root of one household (whether or not it exists)."""
    root = _resolve_data_dir(data_dir)
    return root / HOUSEHOLDS_DIR / str(_validate_household(household_id))


def exports_dir(household_id: int, *, data_dir: Path | None = None) -> Path:
    """Where a household's export files are kept (whether or not it exists)."""
    return household_root(household_id, data_dir=data_dir) / EXPORTS_DIR


class UnsafeRootError(RuntimeError):
    """A household's storage root is not a plain directory where it should be."""


def remove_household_root(household_id: int, *, data_dir: Path | None = None) -> int:
    """Delete one household's storage root and everything under it; how many files went.

    Only ``{data_dir}/households/<household_id>``: never the legacy layout,
    never another household's root. Refuses (:class:`UnsafeRootError`) a root
    that is a symbolic link or not a directory, or whose parent is not
    ``{data_dir}/households``, rather than follow it somewhere else. A root
    that does not exist is already removed: ``0``. Idempotent.
    """
    base = _resolve_data_dir(data_dir) / HOUSEHOLDS_DIR
    root = household_root(household_id, data_dir=data_dir)
    if root.is_symlink():
        raise UnsafeRootError(f"{root} is a symbolic link; Library does not follow it to delete")
    if not root.exists():
        return 0
    if not root.is_dir():
        raise UnsafeRootError(f"{root} is not a directory")
    if root.resolve().parent != base.resolve():
        raise UnsafeRootError(f"{root} is not directly under {base}")
    files = sum(1 for path in root.rglob("*") if path.is_file() or path.is_symlink())
    shutil.rmtree(root)
    return files


def original_path(sha256: str, *, household_id: int, data_dir: Path | None = None) -> Path:
    """Where an original is written: under the household's root (does not touch disk)."""
    digest = _validate_sha256(sha256)
    return household_root(household_id, data_dir=data_dir) / "originals" / _shards(digest)


def _legacy_original_path(digest: str, data_dir: Path | None) -> Path:
    return _resolve_data_dir(data_dir) / "originals" / _shards(digest)


def _legacy_derived_path(digest: str, data_dir: Path | None) -> Path:
    return _resolve_data_dir(data_dir) / "derived" / _shards(digest)


def _new_derived_path(digest: str, household_id: int, data_dir: Path | None) -> Path:
    return household_root(household_id, data_dir=data_dir) / "derived" / _shards(digest)


def path_for(sha256: str, *, household_id: int, data_dir: Path | None = None) -> Path:
    """Where to read an original: :func:`original_path`, whether or not it exists.

    For household 1, the legacy path instead when only that one has the file.
    """
    new = original_path(sha256, household_id=household_id, data_dir=data_dir)
    if household_id == LEGACY_HOUSEHOLD_ID and not new.is_file():
        legacy = _legacy_original_path(sha256, data_dir)
        if legacy.is_file():
            return legacy
    return new


def derived_path(sha256: str, *, household_id: int, data_dir: Path | None = None) -> Path:
    """The derived-artifacts directory to read from (whether or not it exists).

    Read paths (e.g. "does this document have a thumbnail?") use this to
    avoid creating empty directories as a side effect. For household 1, the
    legacy directory when only that one exists. To read one named artifact,
    :func:`derived_file` falls back file by file instead.
    """
    digest = _validate_sha256(sha256)
    new = _new_derived_path(digest, household_id, data_dir)
    if household_id == LEGACY_HOUSEHOLD_ID and not new.is_dir():
        legacy = _legacy_derived_path(digest, data_dir)
        if legacy.is_dir():
            return legacy
    return new


def derived_file(
    sha256: str, name: str, *, household_id: int, data_dir: Path | None = None
) -> Path:
    """One derived artifact to read, ``name`` in the document's derived directory.

    The new path, whether or not it exists; for household 1, the legacy one
    when only that has the file. File by file, so an artifact regenerated at
    the new path does not hide another still at the legacy one.
    """
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise ValueError(f"not an artifact name: {name!r}")
    digest = _validate_sha256(sha256)
    new = _new_derived_path(digest, household_id, data_dir) / name
    if household_id == LEGACY_HOUSEHOLD_ID and not new.is_file():
        legacy = _legacy_derived_path(digest, data_dir) / name
        if legacy.is_file():
            return legacy
    return new


def derived_dir(sha256: str, *, household_id: int, data_dir: Path | None = None) -> Path:
    """Create (if needed) and return the derived-artifacts directory to write to.

    Always the new path, under the household's root.
    """
    digest = _validate_sha256(sha256)
    directory = _new_derived_path(digest, household_id, data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def store(content: bytes, *, household_id: int, data_dir: Path | None = None) -> StoreResult:
    """Persist content under its sha256 in the household's root; idempotent there."""
    digest = hashlib.sha256(content).hexdigest()
    target = original_path(digest, household_id=household_id, data_dir=data_dir)
    if target.exists():
        return StoreResult(digest, target, created=False)

    target.parent.mkdir(parents=True, exist_ok=True)
    # Write to a temporary file in the same directory, then atomically rename:
    # a crash mid-write never leaves a truncated file under the final name.
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{digest}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(tmp_name, target)
    except BaseException:
        os.unlink(tmp_name)
        raise
    return StoreResult(digest, target, created=True)


def open_original(sha256: str, *, household_id: int, data_dir: Path | None = None) -> BinaryIO:
    """Open a stored original for reading; raises FileNotFoundError if absent."""
    return path_for(sha256, household_id=household_id, data_dir=data_dir).open("rb")


def remove(sha256: str, *, household_id: int, data_dir: Path | None = None) -> None:
    """Delete a document's stored original and every derived artifact.

    Only under the document's household's root, plus, for household 1, the
    legacy copies. Idempotent: absent files and directories are ignored, so a
    partially-purged or never-materialised document deletes cleanly. Safe to
    call per document because ``documents.sha256`` is unique within a
    household: exactly one row references these paths, and another household
    holding the same bytes has its own copy under its own root.
    """
    digest = _validate_sha256(sha256)
    original_path(digest, household_id=household_id, data_dir=data_dir).unlink(missing_ok=True)
    shutil.rmtree(_new_derived_path(digest, household_id, data_dir), ignore_errors=True)
    if household_id == LEGACY_HOUSEHOLD_ID:
        _legacy_original_path(digest, data_dir).unlink(missing_ok=True)
        shutil.rmtree(_legacy_derived_path(digest, data_dir), ignore_errors=True)


# --- Adopting the legacy layout ----------------------------------------------


class CrossDeviceError(RuntimeError):
    """The legacy trees and household 1's root are on different filesystems."""


@dataclass(frozen=True)
class Conflict:
    """A file at the destination with other bytes than the one to be moved there."""

    source: Path
    destination: Path


@dataclass(frozen=True)
class AdoptReport:
    """What one :func:`adopt_legacy` run did."""

    #: Files moved to the destination.
    moved: int
    #: Files the destination already held, byte for byte: the source was removed.
    already_there: int
    #: Files left in place because the destination holds other bytes.
    conflicts: tuple[Conflict, ...]
    #: Files still at the source after the run (the conflicts, unless one
    #: appeared meanwhile).
    remaining: int
    #: With ``reverse``: files of households other than 1, which stay where they are.
    other_households: int = 0


def _device(path: Path) -> int:
    """The device a path is on; a seam the tests replace to simulate two filesystems."""
    return path.stat().st_dev


def _hard_link(source: Path, destination: Path) -> None:
    """Give ``source`` a second name; fails if ``destination`` exists. A seam for tests."""
    os.link(source, destination)


def _release_source(source: Path) -> None:
    """Remove the old name once the destination has the file. A seam for tests."""
    source.unlink()


def _sources_and_destination(data_dir: Path, *, reverse: bool) -> tuple[list[Path], Path]:
    """The trees to move from, and the directory their paths are rebuilt under."""
    household_one = household_root(LEGACY_HOUSEHOLD_ID, data_dir=data_dir)
    if reverse:
        return [household_one / tree for tree in TREES], data_dir
    return [data_dir / tree for tree in TREES], household_one


def _nearest_existing(path: Path) -> Path:
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def _files_under(roots: list[Path]) -> Iterator[Path]:
    for root in roots:
        if not root.is_dir():
            continue
        for directory, subdirectories, files in os.walk(root):
            subdirectories.sort()
            for name in sorted(files):
                yield Path(directory) / name


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _prune_empty_directories(roots: list[Path]) -> None:
    """Remove the directories the move emptied, the roots included; keep any with files."""
    for root in roots:
        if not root.is_dir():
            continue
        # Bottom-up: a directory comes after everything under it.
        for directory, _, _ in os.walk(root, topdown=False):
            with contextlib.suppress(OSError):  # not empty: it still holds a file
                os.rmdir(directory)


def count_legacy(*, data_dir: Path | None = None, reverse: bool = False) -> int:
    """How many files :func:`adopt_legacy` still has to move.

    The legacy layout's files; with ``reverse``, those under household 1's root.
    """
    root = _resolve_data_dir(data_dir)
    sources, _ = _sources_and_destination(root, reverse=reverse)
    return sum(1 for _ in _files_under(sources))


def _check_same_device(data_dir: Path, sources: list[Path], destination: Path) -> None:
    existing = [source for source in sources if source.is_dir()]
    if not existing:
        return
    target = _nearest_existing(destination)
    target_device = _device(target)
    for source in existing:
        if _device(source) != target_device:
            raise CrossDeviceError(
                f"{source} and {target} are on different filesystems, so the files "
                "cannot be renamed into place. Mount the data directory as one "
                f"volume, with {data_dir / HOUSEHOLDS_DIR} inside it."
            )


def _move(source: Path, destination: Path) -> str:
    """Move one file without ever replacing one: ``moved``, ``already_there`` or ``conflict``.

    A hard link at the destination, then the old name removed: an interruption
    leaves the file under one name or both, never neither, and ``link`` fails
    rather than replace a file that is already there. Where hard links are not
    supported, a rename after checking the destination is free.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        _hard_link(source, destination)
    except FileExistsError:
        pass
    except OSError as error:
        if error.errno == errno.EXDEV:
            raise CrossDeviceError(
                f"{source} and {destination} are on different filesystems"
            ) from error
        if not destination.exists():
            os.rename(source, destination)
            return "moved"
    else:
        _release_source(source)
        return "moved"
    if os.path.samefile(source, destination) or _digest(source) == _digest(destination):
        _release_source(source)
        return "already_there"
    return "conflict"


def adopt_legacy(*, data_dir: Path | None = None, reverse: bool = False) -> AdoptReport:
    """Move the legacy layout's files into household 1's root; with ``reverse``, back.

    Each file keeps its path relative to its tree: ``originals/ab/cd/<sha>``
    becomes ``households/1/originals/ab/cd/<sha>``. Raises
    :class:`CrossDeviceError`, before moving anything, when the source and the
    destination are on different filesystems: a rename cannot cross them.

    Resumable: a file moves in one step that leaves it at the old path, the new
    one or both (see :func:`_move`), so a second run finishes an interrupted
    one. Never replaces a file at the destination: the same bytes there and the
    source is removed; other bytes and the pair is reported as a conflict and
    both stay. Empty directories left behind are removed.
    """
    root = _resolve_data_dir(data_dir)
    sources, destination = _sources_and_destination(root, reverse=reverse)
    _check_same_device(root, sources, destination)
    base = household_root(LEGACY_HOUSEHOLD_ID, data_dir=root) if reverse else root
    counts = {"moved": 0, "already_there": 0}
    conflicts: list[Conflict] = []
    for source in _files_under(sources):
        target = destination / source.relative_to(base)
        outcome = _move(source, target)
        if outcome == "conflict":
            conflicts.append(Conflict(source, target))
        else:
            counts[outcome] += 1
    _prune_empty_directories(sources)
    if reverse:
        _prune_empty_directories([base])
    other_households = 0
    if reverse:
        households = root / HOUSEHOLDS_DIR
        others = (
            [path for path in households.iterdir() if path != base] if households.is_dir() else []
        )
        other_households = sum(1 for _ in _files_under(others))
    return AdoptReport(
        moved=counts["moved"],
        already_there=counts["already_there"],
        conflicts=tuple(conflicts),
        remaining=count_legacy(data_dir=root, reverse=reverse),
        other_households=other_households,
    )
