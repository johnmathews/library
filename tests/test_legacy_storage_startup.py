"""The api and the worker refuse to start while the legacy file layout holds a file.

Nothing reads ``{data_dir}/originals`` or ``{data_dir}/derived`` any more
(migration 0082's release), so a file left there would be a household 1
document that answers 404. ``library storage adopt-legacy`` moves them
(docs/deployment.md §1.7.4).
"""

import contextlib
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate import PsycopgConnector

from library import worker
from library.config import get_settings
from library.jobs import job_app, procrastinate_conninfo
from library.storage import LegacyStorageError

#: Where a legacy original sits, under a data directory.
LEGACY_FILE: str = "originals/ab/cd/" + "ab" * 32


def _legacy_file(data_dir: Path) -> Path:
    path = data_dir / LEGACY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"a file from before households had storage roots")
    return path


@contextlib.contextmanager
def _started(app: FastAPI, database_url: str) -> Iterator[TestClient]:
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(database_url))
    with job_app.replace_connector(connector), TestClient(app) as client:
        yield client


def test_the_api_refuses_to_start_with_a_legacy_file_and_starts_once_it_is_moved(
    api_app: FastAPI,
    api_database_url: str,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    legacy = _legacy_file(tmp_path)
    with (
        pytest.raises(LegacyStorageError, match="library storage adopt-legacy"),
        _started(api_app, api_database_url),
    ):
        pass
    assert [r.levelname for r in caplog.records if str(legacy) in r.getMessage()] == ["CRITICAL"]

    legacy.unlink()
    with _started(api_app, api_database_url) as client:
        assert client.get("/healthz").status_code == 200


def test_the_worker_exits_with_a_legacy_file_before_taking_a_job(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("LIBRARY_CONSUME_DIR", raising=False)
    get_settings.cache_clear()
    legacy = _legacy_file(tmp_path)

    async def roles_are_fine(settings: object) -> None:
        return None

    started: list[object] = []
    monkeypatch.setattr(worker, "check_database_roles", roles_are_fine)
    monkeypatch.setattr(job_app, "open", lambda: contextlib.nullcontext())
    monkeypatch.setattr(job_app, "run_worker", lambda **kwargs: started.append(kwargs))

    with (
        caplog.at_level(logging.CRITICAL, logger="library.storage"),
        pytest.raises(SystemExit) as raised,
    ):
        worker.main()
    assert raised.value.code == 1
    assert started == []
    assert any(str(legacy) in record.getMessage() for record in caplog.records)
    get_settings.cache_clear()
