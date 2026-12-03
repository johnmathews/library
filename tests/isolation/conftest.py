"""Fixtures of the isolation harness: its own database, corpus and app (docs/testing.md).

Everything here is package-scoped: the database ``library_isolation`` is
created, migrated and seeded once for the whole package, and the per-test
truncation of the shared API database never touches it (that truncation runs
only for tests that request ``api_database_url``, which nothing here does).
Nothing in the package writes to the corpus; a probe that has to write cleans
up its own rows.

``LIBRARY_ISOLATION_PASS`` picks the role the app connects as and the ledger
it is judged against (``passes.py``).

``LIBRARY_ISOLATION_REUSE`` lets a pytest run in a subprocess reuse a database
its parent already seeded, instead of starting a container of its own
(``test_proves_red.py``): JSON with ``owner_url``, ``data_dir`` and ``corpus``.
"""

import asyncio
import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector

from library import tenancy
from library.config import get_settings
from library.jobs import job_app
from tests.conftest import SYSTEM_ROLE, build_test_app, create_database, migrate_to_head, role_url
from tests.isolation.corpus import (
    ISOLATION_BASE_URL,
    TwinCorpus,
    corpus_from_json,
    drop_household_defaults,
    seed_twin_corpus,
)
from tests.isolation.passes import IsolationPass, active_pass
from tests.isolation.recipes import ProbeContext, World

#: The isolation database's name, beside ``library_api`` in the test container.
ISOLATION_DATABASE: str = "library_isolation"

#: Set by a parent run for a pytest subprocess to reuse its seeded database.
REUSE_ENV: str = "LIBRARY_ISOLATION_REUSE"


def _reused() -> dict[str, object] | None:
    raw = os.environ.get(REUSE_ENV)
    return None if raw is None else json.loads(raw)


@pytest.fixture(scope="package")
def isolation_pass() -> IsolationPass:
    return active_pass()


@pytest.fixture(scope="package")
def isolation_data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    reused = _reused()
    if reused is not None:
        return Path(str(reused["data_dir"]))
    return tmp_path_factory.mktemp("isolation-data")


@pytest.fixture(scope="package")
def isolation_owner_url(request: pytest.FixtureRequest) -> str:
    """The owner's URL for ``library_isolation``: migrated, with no ``household_id`` default."""
    reused = _reused()
    if reused is not None:
        return str(reused["owner_url"])
    admin_url: str = request.getfixturevalue("admin_database_url")
    url = create_database(admin_url, ISOLATION_DATABASE)
    migrate_to_head(url)
    asyncio.run(drop_household_defaults(url))
    return url


@pytest.fixture(scope="package")
def twin_corpus(isolation_owner_url: str, isolation_data_dir: Path) -> TwinCorpus:
    """Households A and B, actors A, B and M, and the twin corpus; seeded once.

    Seeded with ``tenancy.STRICT`` on, so every row names its household.
    """
    reused = _reused()
    if reused is not None:
        return corpus_from_json(reused["corpus"])
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tenancy, "STRICT", True)
        return asyncio.run(seed_twin_corpus(isolation_owner_url, isolation_data_dir))


@pytest.fixture(scope="package")
def isolation_app_url(isolation_owner_url: str, isolation_pass: IsolationPass) -> str:
    """The isolation database as the pass's role: ``library_app``, or ``library_system``."""
    return role_url(isolation_owner_url, isolation_pass.role)


@pytest.fixture(scope="package")
def isolation_world(
    twin_corpus: TwinCorpus,
    isolation_pass: IsolationPass,
    isolation_owner_url: str,
    isolation_app_url: str,
    isolation_data_dir: Path,
) -> Iterator[World]:
    """The isolation app, its lifespan running, and the corpus it serves.

    The app connects as the pass's role. Built without the SPA, so the live
    route set does not depend on whether the frontend was built.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("LIBRARY_DATABASE_URL", isolation_app_url)
        patch.setenv("LIBRARY_SYSTEM_DATABASE_URL", role_url(isolation_owner_url, SYSTEM_ROLE))
        patch.setenv("LIBRARY_DATA_DIR", str(isolation_data_dir))
        patch.setenv("LIBRARY_COOKIE_SECURE", "false")
        patch.setenv("LIBRARY_FRONTEND_DIST", str(isolation_data_dir / "no-frontend"))
        # OAuth on, as in a deployment, so M's OAuth access token works at /mcp.
        patch.setenv("LIBRARY_PUBLIC_BASE_URL", ISOLATION_BASE_URL)
        if isolation_pass.bypassrls:
            # The bypass pass runs the app as library_system on purpose, which
            # the startup role check refuses (docs/deployment.md §1.1.3).
            patch.setenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", "true")
        else:
            patch.delenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", raising=False)
        get_settings.cache_clear()
        app = build_test_app(isolation_app_url)
        world = World(
            corpus=twin_corpus,
            isolation_pass=isolation_pass,
            owner_url=isolation_owner_url,
            app_url=isolation_app_url,
        )
        with job_app.replace_connector(InMemoryConnector()), TestClient(app) as client:
            world.client = client
            world.app = app
            yield world
    get_settings.cache_clear()


@pytest.fixture
def probe(isolation_world: World, monkeypatch: pytest.MonkeyPatch) -> ProbeContext:
    """What a recipe runs with: the world and this test's monkeypatch."""
    return ProbeContext(world=isolation_world, monkeypatch=monkeypatch)
