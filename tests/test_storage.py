"""Unit tests for the content-addressed storage service, per household.

Each household's files live under ``{data_dir}/households/<h>/``. Household 1's
files from before that layout (``{data_dir}/originals``, ``{data_dir}/derived``)
are read as a fallback and moved by ``adopt_legacy``.
"""

import errno
import hashlib
from pathlib import Path

import pytest

from library import storage
from library.storage import (
    AdoptReport,
    CrossDeviceError,
    adopt_legacy,
    count_legacy,
    derived_dir,
    derived_file,
    derived_path,
    open_original,
    original_path,
    path_for,
    remove,
    store,
)

CONTENT = b"%PDF-1.4 fake invoice"
SHA = hashlib.sha256(CONTENT).hexdigest()


def _shards(sha: str) -> tuple[str, str, str]:
    return sha[0:2], sha[2:4], sha


def _new_original(root: Path, household_id: int, sha: str = SHA) -> Path:
    return root / "households" / str(household_id) / "originals" / Path(*_shards(sha))


def _new_derived(root: Path, household_id: int, sha: str = SHA) -> Path:
    return root / "households" / str(household_id) / "derived" / Path(*_shards(sha))


def _legacy_original(root: Path, sha: str = SHA) -> Path:
    return root / "originals" / Path(*_shards(sha))


def _legacy_derived(root: Path, sha: str = SHA) -> Path:
    return root / "derived" / Path(*_shards(sha))


def _write(path: Path, content: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _files(root: Path) -> dict[str, bytes]:
    """Every file under ``root``, by its path relative to ``root``."""
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


# --- The layout ---------------------------------------------------------------


def test_store_layout_and_result(tmp_path: Path) -> None:
    result = store(CONTENT, household_id=3, data_dir=tmp_path)
    assert result.sha256 == SHA
    assert result.created is True
    assert result.path == _new_original(tmp_path, 3)
    assert result.path.read_bytes() == CONTENT


def test_store_is_idempotent_within_a_household(tmp_path: Path) -> None:
    first = store(CONTENT, household_id=1, data_dir=tmp_path)
    second = store(CONTENT, household_id=1, data_dir=tmp_path)
    assert first.sha256 == second.sha256 == SHA
    assert first.path == second.path
    assert second.created is False
    assert _files(tmp_path) == {str(first.path.relative_to(tmp_path)): CONTENT}


def test_the_same_bytes_in_two_households_are_two_files(tmp_path: Path) -> None:
    first = store(CONTENT, household_id=1, data_dir=tmp_path)
    second = store(CONTENT, household_id=2, data_dir=tmp_path)
    assert second.created is True
    assert first.path != second.path
    assert first.path.read_bytes() == second.path.read_bytes() == CONTENT


def test_path_for_matches_store(tmp_path: Path) -> None:
    result = store(CONTENT, household_id=2, data_dir=tmp_path)
    assert path_for(SHA, household_id=2, data_dir=tmp_path) == result.path
    assert original_path(SHA, household_id=2, data_dir=tmp_path) == result.path


def test_path_for_rejects_bad_digest(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        path_for("not-a-digest", household_id=1, data_dir=tmp_path)
    with pytest.raises(ValueError):
        path_for("../" * 21 + "etc/passwd", household_id=1, data_dir=tmp_path)


@pytest.mark.parametrize("household_id", [0, -1, True])
def test_a_household_id_must_be_a_positive_integer(tmp_path: Path, household_id: int) -> None:
    with pytest.raises(ValueError):
        original_path(SHA, household_id=household_id, data_dir=tmp_path)


def test_open_original_round_trip(tmp_path: Path) -> None:
    store(CONTENT, household_id=2, data_dir=tmp_path)
    with open_original(SHA, household_id=2, data_dir=tmp_path) as handle:
        assert handle.read() == CONTENT


def test_open_original_missing(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        open_original("0" * 64, household_id=1, data_dir=tmp_path)


def test_open_original_never_reads_another_households_file(tmp_path: Path) -> None:
    store(CONTENT, household_id=2, data_dir=tmp_path)
    with pytest.raises(FileNotFoundError):
        open_original(SHA, household_id=3, data_dir=tmp_path)


def test_derived_dir_layout_and_creation(tmp_path: Path) -> None:
    directory = derived_dir(SHA, household_id=2, data_dir=tmp_path)
    assert directory == _new_derived(tmp_path, 2)
    assert directory.is_dir()
    # Calling again is fine and returns the same path.
    assert derived_dir(SHA, household_id=2, data_dir=tmp_path) == directory


def test_derived_path_and_file_do_not_create_anything(tmp_path: Path) -> None:
    assert derived_path(SHA, household_id=2, data_dir=tmp_path) == _new_derived(tmp_path, 2)
    assert derived_file(SHA, "thumb.webp", household_id=2, data_dir=tmp_path) == (
        _new_derived(tmp_path, 2) / "thumb.webp"
    )
    assert list(tmp_path.iterdir()) == []


def test_derived_file_rejects_a_name_that_leaves_the_directory(tmp_path: Path) -> None:
    for name in ("../thumb.webp", "a/b", "", ".."):
        with pytest.raises(ValueError):
            derived_file(SHA, name, household_id=1, data_dir=tmp_path)


# --- The legacy fallback for household 1 --------------------------------------


def test_household_1_reads_the_legacy_original_when_the_new_one_is_missing(
    tmp_path: Path,
) -> None:
    legacy = _write(_legacy_original(tmp_path), CONTENT)
    assert path_for(SHA, household_id=1, data_dir=tmp_path) == legacy
    with open_original(SHA, household_id=1, data_dir=tmp_path) as handle:
        assert handle.read() == CONTENT


def test_the_new_original_wins_over_the_legacy_one(tmp_path: Path) -> None:
    _write(_legacy_original(tmp_path), b"legacy")
    new = _write(_new_original(tmp_path, 1), b"new")
    assert path_for(SHA, household_id=1, data_dir=tmp_path) == new


def test_no_other_household_reads_the_legacy_files(tmp_path: Path) -> None:
    _write(_legacy_original(tmp_path), CONTENT)
    _write(_legacy_derived(tmp_path) / "thumb.webp", b"thumb")
    assert path_for(SHA, household_id=2, data_dir=tmp_path) == _new_original(tmp_path, 2)
    assert derived_file(SHA, "thumb.webp", household_id=2, data_dir=tmp_path) == (
        _new_derived(tmp_path, 2) / "thumb.webp"
    )
    assert derived_path(SHA, household_id=2, data_dir=tmp_path) == _new_derived(tmp_path, 2)
    with pytest.raises(FileNotFoundError):
        open_original(SHA, household_id=2, data_dir=tmp_path)


def test_derived_files_fall_back_one_file_at_a_time(tmp_path: Path) -> None:
    """A thumbnail regenerated at the new path does not hide the legacy searchable PDF."""
    legacy_pdf = _write(_legacy_derived(tmp_path) / "searchable.pdf", b"pdf")
    _write(_legacy_derived(tmp_path) / "thumb.webp", b"old thumb")
    new_thumb = _write(_new_derived(tmp_path, 1) / "thumb.webp", b"new thumb")
    assert derived_file(SHA, "searchable.pdf", household_id=1, data_dir=tmp_path) == legacy_pdf
    assert derived_file(SHA, "thumb.webp", household_id=1, data_dir=tmp_path) == new_thumb


def test_derived_path_falls_back_to_the_legacy_directory(tmp_path: Path) -> None:
    legacy = _legacy_derived(tmp_path)
    _write(legacy / "searchable.pdf", b"pdf")
    assert derived_path(SHA, household_id=1, data_dir=tmp_path) == legacy
    _write(_new_derived(tmp_path, 1) / "thumb.webp", b"thumb")
    assert derived_path(SHA, household_id=1, data_dir=tmp_path) == _new_derived(tmp_path, 1)


def test_writes_always_go_to_the_new_path(tmp_path: Path) -> None:
    _write(_legacy_original(tmp_path), CONTENT)
    _write(_legacy_derived(tmp_path) / "thumb.webp", b"thumb")
    result = store(CONTENT, household_id=1, data_dir=tmp_path)
    assert result.created is True
    assert result.path == _new_original(tmp_path, 1)
    assert derived_dir(SHA, household_id=1, data_dir=tmp_path) == _new_derived(tmp_path, 1)


def test_remove_deletes_the_new_and_the_legacy_copies_of_household_1(tmp_path: Path) -> None:
    _write(_legacy_original(tmp_path), CONTENT)
    _write(_legacy_derived(tmp_path) / "thumb.webp", b"thumb")
    store(CONTENT, household_id=1, data_dir=tmp_path)
    (derived_dir(SHA, household_id=1, data_dir=tmp_path) / "searchable.pdf").write_bytes(b"pdf")

    remove(SHA, household_id=1, data_dir=tmp_path)

    assert _files(tmp_path) == {}


def test_remove_in_one_household_keeps_another_households_files(tmp_path: Path) -> None:
    for household_id in (1, 2):
        store(CONTENT, household_id=household_id, data_dir=tmp_path)
        (derived_dir(SHA, household_id=household_id, data_dir=tmp_path) / "t").write_bytes(b"t")
    _write(_legacy_original(tmp_path), CONTENT)

    remove(SHA, household_id=2, data_dir=tmp_path)

    assert not _new_original(tmp_path, 2).exists()
    assert not _new_derived(tmp_path, 2).exists()
    assert _new_original(tmp_path, 1).read_bytes() == CONTENT
    assert (_new_derived(tmp_path, 1) / "t").read_bytes() == b"t"
    assert _legacy_original(tmp_path).read_bytes() == CONTENT


def test_remove_is_idempotent(tmp_path: Path) -> None:
    remove(SHA, household_id=1, data_dir=tmp_path)
    remove(SHA, household_id=2, data_dir=tmp_path)
    assert _files(tmp_path) == {}


# --- adopt_legacy -------------------------------------------------------------

OTHER = b"another legacy original"
OTHER_SHA = hashlib.sha256(OTHER).hexdigest()


def _legacy_store(root: Path) -> dict[str, bytes]:
    """Two legacy originals, one with two derived files: what the adoption moves."""
    _write(_legacy_original(root), CONTENT)
    _write(_legacy_derived(root) / "searchable.pdf", b"pdf")
    _write(_legacy_derived(root) / "thumb.webp", b"thumb")
    _write(_legacy_original(root, OTHER_SHA), OTHER)
    return _files(root)


def _adopted(before: dict[str, bytes]) -> dict[str, bytes]:
    """``before``, each file at its place under household 1's root."""
    return {str(Path("households/1") / name): content for name, content in before.items()}


def test_adopt_legacy_moves_every_file_into_household_1s_root(tmp_path: Path) -> None:
    before = _legacy_store(tmp_path)
    assert count_legacy(data_dir=tmp_path) == 4

    report = adopt_legacy(data_dir=tmp_path)

    assert report == AdoptReport(moved=4, already_there=0, conflicts=(), remaining=0)
    assert _files(tmp_path) == _adopted(before)
    assert count_legacy(data_dir=tmp_path) == 0
    # The emptied legacy trees are gone too.
    assert not (tmp_path / "originals").exists()
    assert not (tmp_path / "derived").exists()
    # And the files read from their new place.
    assert path_for(SHA, household_id=1, data_dir=tmp_path) == _new_original(tmp_path, 1)


def test_adopt_legacy_is_a_no_op_once_done_and_on_an_empty_store(tmp_path: Path) -> None:
    assert adopt_legacy(data_dir=tmp_path) == AdoptReport(0, 0, (), 0)
    before = _legacy_store(tmp_path)
    adopt_legacy(data_dir=tmp_path)
    assert adopt_legacy(data_dir=tmp_path) == AdoptReport(0, 0, (), 0)
    assert _files(tmp_path) == _adopted(before)


def test_adopt_legacy_renames_and_never_copies(tmp_path: Path) -> None:
    legacy = _write(_legacy_original(tmp_path), CONTENT)
    inode = legacy.stat().st_ino
    adopt_legacy(data_dir=tmp_path)
    assert _new_original(tmp_path, 1).stat().st_ino == inode


def test_adopt_legacy_resumes_after_an_interruption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Interrupted after linking its third file and before releasing the old name:
    every file is still at one path or both, and a second run completes."""
    before = _legacy_store(tmp_path)
    release = storage._release_source
    calls: list[Path] = []

    def interrupted(path: Path) -> None:
        calls.append(path)
        if len(calls) == 3:
            raise KeyboardInterrupt
        release(path)

    monkeypatch.setattr(storage, "_release_source", interrupted)
    with pytest.raises(KeyboardInterrupt):
        adopt_legacy(data_dir=tmp_path)
    monkeypatch.setattr(storage, "_release_source", release)

    midway = _files(tmp_path)
    for name, content in before.items():
        new_name = str(Path("households/1") / name)
        assert midway.get(name) == content or midway.get(new_name) == content, name
    assert count_legacy(data_dir=tmp_path) == 2

    report = adopt_legacy(data_dir=tmp_path)

    assert report == AdoptReport(moved=1, already_there=1, conflicts=(), remaining=0)
    assert _files(tmp_path) == _adopted(before)


def test_adopt_legacy_reports_a_conflict_and_never_overwrites(tmp_path: Path) -> None:
    _legacy_store(tmp_path)
    new_thumb = _write(_new_derived(tmp_path, 1) / "thumb.webp", b"regenerated thumb")

    report = adopt_legacy(data_dir=tmp_path)

    legacy_thumb = _legacy_derived(tmp_path) / "thumb.webp"
    assert report.moved == 3
    assert report.remaining == 1
    assert [(c.source, c.destination) for c in report.conflicts] == [(legacy_thumb, new_thumb)]
    assert new_thumb.read_bytes() == b"regenerated thumb"
    assert legacy_thumb.read_bytes() == b"thumb"
    assert count_legacy(data_dir=tmp_path) == 1


def test_adopt_legacy_removes_a_legacy_copy_the_destination_already_holds(
    tmp_path: Path,
) -> None:
    _write(_legacy_original(tmp_path), CONTENT)
    store(CONTENT, household_id=1, data_dir=tmp_path)

    report = adopt_legacy(data_dir=tmp_path)

    assert report == AdoptReport(moved=0, already_there=1, conflicts=(), remaining=0)
    assert _files(tmp_path) == {str(_new_original(tmp_path, 1).relative_to(tmp_path)): CONTENT}


def test_adopt_legacy_refuses_across_devices_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``households/`` mounted from another filesystem: simulated by reporting
    another device for any path under it. Both directions refuse before moving
    anything."""
    _legacy_store(tmp_path)
    store(b"already in household 1\n", household_id=1, data_dir=tmp_path)
    before = _files(tmp_path)
    real_device = storage._device

    def device(path: Path) -> int:
        return real_device(path) + (1 if "households" in path.parts else 0)

    monkeypatch.setattr(storage, "_device", device)
    with pytest.raises(CrossDeviceError, match="different filesystems"):
        adopt_legacy(data_dir=tmp_path)
    with pytest.raises(CrossDeviceError, match="different filesystems"):
        adopt_legacy(data_dir=tmp_path, reverse=True)
    assert _files(tmp_path) == before


def test_adopt_legacy_falls_back_to_a_checked_rename_without_hard_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _legacy_store(tmp_path)

    def no_links(source: Path, destination: Path) -> None:
        raise OSError(errno.EPERM, "hard links not supported")

    monkeypatch.setattr(storage, "_hard_link", no_links)
    assert adopt_legacy(data_dir=tmp_path).moved == 4
    assert _files(tmp_path) == _adopted(before)


def test_adopt_legacy_reversed_moves_household_1s_files_back(tmp_path: Path) -> None:
    before = _legacy_store(tmp_path)
    adopt_legacy(data_dir=tmp_path)
    store(b"written after the upgrade", household_id=1, data_dir=tmp_path)
    store(b"another household's", household_id=2, data_dir=tmp_path)
    assert count_legacy(data_dir=tmp_path, reverse=True) == 5

    report = adopt_legacy(data_dir=tmp_path, reverse=True)

    assert (report.moved, report.conflicts, report.remaining) == (5, (), 0)
    assert report.other_households == 1
    after = _files(tmp_path)
    assert {name: content for name, content in after.items() if name in before} == before
    late = hashlib.sha256(b"written after the upgrade").hexdigest()
    assert after[str(_legacy_original(tmp_path, late).relative_to(tmp_path))] == (
        b"written after the upgrade"
    )
    assert count_legacy(data_dir=tmp_path, reverse=True) == 0
    assert not (tmp_path / "households" / "1").exists()
    # Household 2's file stays where it is.
    other = hashlib.sha256(b"another household's").hexdigest()
    assert _new_original(tmp_path, 2, other).is_file()
