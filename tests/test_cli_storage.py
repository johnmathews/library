"""``library storage adopt-legacy``: move household 1's files out of the legacy layout.

The command only moves files. Every test points both database URLs at a host
that does not resolve, so a command that opened a connection would fail.
"""

import hashlib
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from library import storage
from library.cli import app
from library.config import get_settings

runner = CliRunner()

CONTENT = b"%PDF-1.4 a legacy original"
SHA = hashlib.sha256(CONTENT).hexdigest()
LEGACY = Path("originals") / SHA[0:2] / SHA[2:4] / SHA
ADOPTED = Path("households/1") / LEGACY


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A store with one legacy original and one legacy derived file; no database."""
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    unreachable = "postgresql+asyncpg://nobody:nothing@db.invalid:1/none"
    monkeypatch.setenv("LIBRARY_DATABASE_URL", unreachable)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", unreachable)
    get_settings.cache_clear()
    (tmp_path / LEGACY).parent.mkdir(parents=True)
    (tmp_path / LEGACY).write_bytes(CONTENT)
    thumb = tmp_path / "derived" / SHA[0:2] / SHA[2:4] / SHA / "thumb.webp"
    thumb.parent.mkdir(parents=True)
    thumb.write_bytes(b"thumb")
    yield tmp_path
    get_settings.cache_clear()


def test_check_fails_while_legacy_files_remain_and_passes_after_the_move(
    data_dir: Path,
) -> None:
    before = runner.invoke(app, ["storage", "adopt-legacy", "--check"])
    assert before.exit_code == 1, before.output
    assert "2 legacy file(s) remain" in before.output
    assert (data_dir / LEGACY).is_file()  # --check moves nothing

    moved = runner.invoke(app, ["storage", "adopt-legacy"])
    assert moved.exit_code == 0, moved.output
    assert "moved 2" in moved.output
    assert (data_dir / ADOPTED).read_bytes() == CONTENT
    assert not (data_dir / LEGACY).exists()

    after = runner.invoke(app, ["storage", "adopt-legacy", "--check"])
    assert after.exit_code == 0, after.output
    assert "no legacy files remain" in after.output


def test_a_second_run_does_nothing(data_dir: Path) -> None:
    assert runner.invoke(app, ["storage", "adopt-legacy"]).exit_code == 0
    again = runner.invoke(app, ["storage", "adopt-legacy"])
    assert again.exit_code == 0, again.output
    assert "moved 0" in again.output


def test_refuses_when_households_is_on_another_filesystem(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (data_dir / "households" / "1").mkdir(parents=True)
    real_device = storage._device
    monkeypatch.setattr(
        storage,
        "_device",
        lambda path: real_device(path) + (1 if "households" in path.parts else 0),
    )

    result = runner.invoke(app, ["storage", "adopt-legacy"])

    assert result.exit_code == 1, result.output
    assert "different filesystems" in result.output
    assert "nothing was moved" in result.output
    assert (data_dir / LEGACY).read_bytes() == CONTENT
    assert not (data_dir / ADOPTED).exists()


def test_a_conflict_is_reported_and_fails_the_run(data_dir: Path) -> None:
    (data_dir / ADOPTED).parent.mkdir(parents=True)
    (data_dir / ADOPTED).write_bytes(b"something else")

    result = runner.invoke(app, ["storage", "adopt-legacy"])

    assert result.exit_code == 1, result.output
    assert "conflict" in result.output
    assert str(data_dir / LEGACY) in result.output
    assert (data_dir / ADOPTED).read_bytes() == b"something else"
    assert (data_dir / LEGACY).read_bytes() == CONTENT
    check = runner.invoke(app, ["storage", "adopt-legacy", "--check"])
    assert check.exit_code == 1
    assert "1 legacy file(s) remain" in check.output


def test_reverse_moves_the_files_back(data_dir: Path) -> None:
    assert runner.invoke(app, ["storage", "adopt-legacy"]).exit_code == 0
    check = runner.invoke(app, ["storage", "adopt-legacy", "--reverse", "--check"])
    assert check.exit_code == 1
    assert "2 file(s) of household 1 remain" in check.output

    back = runner.invoke(app, ["storage", "adopt-legacy", "--reverse"])

    assert back.exit_code == 0, back.output
    assert (data_dir / LEGACY).read_bytes() == CONTENT
    assert not (data_dir / ADOPTED).exists()
    done = runner.invoke(app, ["storage", "adopt-legacy", "--reverse", "--check"])
    assert done.exit_code == 0, done.output
