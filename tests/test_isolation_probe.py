"""The household isolation probe (``scripts/isolation_probe.py``) against a real server.

The probe is a black box over HTTP: two accounts in two households, each
makes a marker note, and each must fail to reach the other's by id, by
search, over the live event stream and through an MCP token. Here it runs
against the app served by uvicorn on a loopback port, on the test database,
exactly as it runs against compose-smoke and the live site.

A probe that passes on a clean stack proves nothing on its own. So each
check is also run against a **leaky** server: the app connects as the
``BYPASSRLS`` role (so row-level security is out of the way, as in the
isolation suite's bypass pass) and one household filter is removed. The
probe must then fail, and name the check that caught it. The same server
with no filter removed must pass, which shows the failure comes from the
removed filter and not from the role.

No worker runs here, so creating a note does not move it through the
pipeline. ``_FakeWorker`` stands in for the one thing the probe needs from
it: the ``status_changed`` NOTIFY, with the note's title, that the worker
sends when it picks a document up.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import re
import socket
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastmcp.exceptions import ToolError
from procrastinate import PsycopgConnector
from sqlalchemy import false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import class_mapper
from sqlalchemy.sql.base import ExecutableOption
from starlette.responses import Response

from library import db, events_broker, mcp_server, notes_service, search
from library.api import documents as documents_api
from library.config import get_settings
from library.jobs import EVENTS_CHANNEL, job_app, procrastinate_conninfo
from library.models import Document
from library.storage import path_for
from library.tenancy import household_of
from scripts.isolation_probe import PASSWORD_ENV_A, PASSWORD_ENV_B, Client, main
from tests.conftest import AuthUser, build_test_app, create_user

pytestmark = pytest.mark.integration

#: How long the probe waits for a household's own event stream to show its note.
SSE_TIMEOUT: str = "10"

#: Changes the served app before it starts; see the ``leak_*`` and ``blind_*`` functions.
Leak = Callable[[pytest.MonkeyPatch, FastAPI], None]


# --------------------------------------------------------------- the server


class _FakeWorker:
    """Stands in for the worker's first NOTIFY when a note is queued.

    Replaces ``notes_service.defer_for_document``: instead of queueing the
    pipeline it sends the ``status_changed`` event the worker sends as it
    starts, naming the note's household and title, on the owner's connection.
    """

    def __init__(self, owner_url: str) -> None:
        self.dsn = procrastinate_conninfo(owner_url)

    async def __call__(self, task: object, *, document_id: int, household_id: int) -> None:
        connection = await asyncpg.connect(self.dsn)
        try:
            title = await connection.fetchval(
                "SELECT title FROM documents WHERE id = $1", document_id
            )
            payload = {
                "document_id": document_id,
                "household_id": household_id,
                "event": "status_changed",
                "status": "ocr",
                "title": title,
            }
            await connection.execute(
                "SELECT pg_notify($1, $2)", EVENTS_CHANNEL, json.dumps(payload)
            )
        finally:
            await connection.close()


@contextmanager
def _serve(
    app_url: str,
    system_url: str,
    owner_url: str,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    bypass: bool = False,
    worker: bool = True,
    leak: Leak | None = None,
) -> Iterator[str]:
    """Serve a fresh app on a loopback port and yield its base URL.

    ``bypass`` connects the app as the ``BYPASSRLS`` role, which the startup
    role check would refuse, so the check is skipped as the isolation suite's
    bypass pass skips it. ``worker`` false leaves notes unqueued and silent.
    """
    database_url = system_url if bypass else app_url
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(data_dir))
    monkeypatch.setenv("LIBRARY_DATABASE_URL", database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_url)
    monkeypatch.setenv("LIBRARY_COOKIE_SECURE", "false")
    monkeypatch.delenv("LIBRARY_PUBLIC_BASE_URL", raising=False)
    if bypass:
        monkeypatch.setenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", "true")
    get_settings.cache_clear()

    async def quiet(task: object, *, document_id: int, household_id: int) -> None:
        return None

    monkeypatch.setattr(
        notes_service, "defer_for_document", _FakeWorker(owner_url) if worker else quiet
    )
    application = build_test_app(database_url)
    if leak is not None:
        leak(monkeypatch, application)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            application, log_level="warning", lifespan="on", ws="none", timeout_graceful_shutdown=2
        )
    )
    failure: list[BaseException] = []

    def run() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            # Engines a previous test built belong to a loop that has gone.
            loop.run_until_complete(db.dispose_engine())
            loop.run_until_complete(server.serve(sockets=[listener]))
        except BaseException as error:  # reported by the test, not lost in the thread
            failure.append(error)
        finally:
            # An event stream's watcher task can outlive the server's shutdown.
            leftover = asyncio.all_tasks(loop)
            for task in leftover:
                task.cancel()
            if leftover:
                loop.run_until_complete(asyncio.gather(*leftover, return_exceptions=True))
            loop.run_until_complete(db.dispose_engine())
            loop.close()

    connector = PsycopgConnector(conninfo=procrastinate_conninfo(database_url))
    thread = threading.Thread(target=run, name="isolation-probe-server", daemon=True)
    with job_app.replace_connector(connector):
        thread.start()
        for _ in range(400):
            if server.started or failure or not thread.is_alive():
                break
            threading.Event().wait(0.05)
        try:
            assert server.started, f"the server did not start: {failure!r}"
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            listener.close()
            get_settings.cache_clear()
            assert not thread.is_alive(), "the server did not stop"


# ---------------------------------------------------------------- the leaks


async def _unfiltered_get[T](
    session: AsyncSession,
    model: type[T],
    ident: int,
    *,
    options: Sequence[ExecutableOption] = (),
    with_for_update: bool = False,
) -> T | None:
    """``tenancy.get_in_household`` with its household filter removed."""
    statement = select(model).where(class_mapper(model).primary_key[0] == ident).options(*options)
    if with_for_update:
        statement = statement.with_for_update()
    return (await session.execute(statement)).scalar_one_or_none()


def leak_document_by_id(patch: pytest.MonkeyPatch, _app: FastAPI) -> None:
    """``GET /api/documents/{id}`` loads a document of any household."""
    patch.setattr(documents_api, "get_in_household", _unfiltered_get)


def leak_search(patch: pytest.MonkeyPatch, _app: FastAPI) -> None:
    """Search with its household filters removed.

    Search filters in three places, and any one of them stops the leak, so all
    three go: the list route's household condition and the query builder's
    become ``household_id = household_id``, and the full-text match runs as a
    plain ``@@`` instead of ``documents_matching``, which keeps to the
    session's household.
    """
    patch.setattr(documents_api, "require_household", lambda: Document.household_id)
    patch.setattr(search, "require_household", lambda: Document.household_id)

    def match_everywhere(tsq_nl: Any, tsq_en: Any) -> Any:
        return or_(
            Document.search_vector_nl.op("@@")(tsq_nl), Document.search_vector_en.op("@@")(tsq_en)
        )

    patch.setattr(search, "full_text_match", match_everywhere)


def _route(app: FastAPI, path: str, method: str) -> APIRoute:
    found = [
        route
        for route in app.router.routes
        if isinstance(route, APIRoute) and route.path == path and method in route.methods
    ]
    assert len(found) == 1, f"{method} {path}: {len(found)} routes"
    return found[0]


def leak_original_only(patch: pytest.MonkeyPatch, app: FastAPI) -> None:
    """``GET /api/documents/{id}/original`` alone serves a document of any household.

    The detail and markdown routes keep their filter, so only a probe that
    reads ``/original`` sees the leak.
    """

    async def download_any_original(
        document_id: int,
        session: AsyncSession,
        disposition: str = "attachment",
        include_deleted: bool = False,
    ) -> Response:
        document = await _unfiltered_get(session, Document, document_id)
        if document is None:
            raise HTTPException(status_code=404, detail="document not found")
        path = path_for(document.sha256, household_id=document.household_id)
        return Response(path.read_bytes(), media_type=document.mime_type)

    route = _route(app, "/api/documents/{document_id}/original", "GET")
    patch.setattr(route.dependant, "call", download_any_original)


async def _get_telling_apart[T](
    session: AsyncSession,
    model: type[T],
    ident: int,
    *,
    options: Sequence[ExecutableOption] = (),
    with_for_update: bool = False,
) -> T | None:
    """The real filter's answer, but another household's row raises a different 404."""
    row = await _unfiltered_get(session, model, ident, options=options)
    if row is not None and row.household_id != household_of(session):  # type: ignore[attr-defined]
        raise HTTPException(status_code=404, detail="document is in another household")
    return row


async def _mcp_get_telling_apart[T](
    session: AsyncSession,
    model: type[T],
    ident: int,
    *,
    options: Sequence[ExecutableOption] = (),
    with_for_update: bool = False,
) -> T | None:
    row = await _unfiltered_get(session, model, ident, options=options)
    if row is not None and row.household_id != household_of(session):  # type: ignore[attr-defined]
        raise ToolError(f"document {ident} is in another household")
    return row


def leak_existence(patch: pytest.MonkeyPatch, _app: FastAPI) -> None:
    """No content leaks, but a foreign id answers differently from an absent one.

    That tells a member which ids exist in other households, on the routes
    and through MCP alike.
    """
    patch.setattr(documents_api, "get_in_household", _get_telling_apart)
    patch.setattr(mcp_server, "get_in_household", _mcp_get_telling_apart)


def refuse_revoke(patch: pytest.MonkeyPatch, app: FastAPI) -> None:
    """``DELETE /api/auth/tokens/{id}`` fails, so the probe's tokens stay live."""

    async def unavailable(*args: Any, **kwargs: Any) -> None:
        raise HTTPException(status_code=503, detail="unavailable")

    patch.setattr(
        _route(app, "/api/auth/tokens/{token_id}", "DELETE").dependant, "call", unavailable
    )


def leak_events(patch: pytest.MonkeyPatch, _app: FastAPI) -> None:
    """The events broker hands every NOTIFY to every stream, whatever its household."""

    def fan_out_to_all(
        self: events_broker.EventsBroker, _conn: object, _pid: int, _channel: str, payload: str
    ) -> None:
        for queue in list(self._subscribers):
            events_broker._put_dropping_oldest(queue, payload)

    patch.setattr(events_broker.EventsBroker, "_on_notify", fan_out_to_all)


def leak_mcp(patch: pytest.MonkeyPatch, _app: FastAPI) -> None:
    """The MCP ``get_document`` tool loads a document of any household."""
    patch.setattr(mcp_server, "get_in_household", _unfiltered_get)


def blind_document_by_id(patch: pytest.MonkeyPatch, _app: FastAPI) -> None:
    """``GET /api/documents/{id}`` finds no document at all, not even the household's own."""

    async def nothing(*args: Any, **kwargs: Any) -> None:
        return None

    patch.setattr(documents_api, "get_in_household", nothing)


def blind_search(patch: pytest.MonkeyPatch, _app: FastAPI) -> None:
    """Full-text search finds nothing, not even the household's own (web and MCP alike)."""
    patch.setattr(search, "full_text_match", lambda tsq_nl, tsq_en: false())


def search_finds_the_oldest(patch: pytest.MonkeyPatch, _app: FastAPI) -> None:
    """Full-text search ignores the query and finds the household's oldest document.

    Row-level security keeps it to the household, so nothing leaks; but it
    finds something other than the note searched for.
    """
    oldest = select(func.min(Document.id)).scalar_subquery()
    patch.setattr(search, "full_text_match", lambda tsq_nl, tsq_en: Document.id == oldest)


def blind_mcp(patch: pytest.MonkeyPatch, _app: FastAPI) -> None:
    """The MCP ``get_document`` tool finds no document at all."""

    async def nothing(*args: Any, **kwargs: Any) -> None:
        return None

    patch.setattr(mcp_server, "get_in_household", nothing)


# ------------------------------------------------------------------ helpers


@pytest.fixture
def accounts(
    api_database_url: str, second_household: int, monkeypatch: pytest.MonkeyPatch
) -> tuple[AuthUser, AuthUser]:
    """A member of household 1 and a member of a second household, passwords in the env."""
    first = create_user(api_database_url)
    second = create_user(api_database_url, household_id=second_household)
    monkeypatch.setenv(PASSWORD_ENV_A, first.password)
    monkeypatch.setenv(PASSWORD_ENV_B, second.password)
    return first, second


@pytest.fixture
def serve(
    app_database_url: str,
    system_database_url: str,
    api_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., Any]:
    def start(**options: Any) -> Any:
        return _serve(
            app_database_url,
            system_database_url,
            api_database_url,
            tmp_path,
            monkeypatch,
            **options,
        )

    return start


def _probe(base_url: str, a: AuthUser, b: AuthUser, *extra: str) -> int:
    return main(
        [
            "--base-url",
            base_url,
            "--user-a",
            a.username,
            "--user-b",
            b.username,
            "--sse-timeout",
            SSE_TIMEOUT,
            *extra,
        ]
    )


def _failed_checks(out: str) -> set[str]:
    """The checks the probe reported as failed: ``isolation-probe: FAIL <check>: ...``.

    Not the closing ``isolation-probe: FAIL (n of 4 checks)``.
    """
    prefix = "isolation-probe: FAIL "
    return {
        line[len(prefix) :].split(":", 1)[0]
        for line in out.splitlines()
        if line.startswith(prefix) and not line.startswith(prefix + "(")
    }


def _passed_checks(out: str) -> set[str]:
    prefix = "isolation-probe: ok "
    return {
        line[len(prefix) :].split(":", 1)[0].strip()
        for line in out.splitlines()
        if line.startswith(prefix)
    }


CHECKS: set[str] = {"by-id", "search", "events", "mcp"}


# -------------------------------------------------------------------- tests


def test_the_probe_passes_against_two_separate_households(
    serve: Callable[..., Any],
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The real stack, as the app role under row-level security."""
    with serve() as base_url:
        status = _probe(base_url, *accounts)
    out = capsys.readouterr()
    assert status == 0, out.out + out.err
    assert _passed_checks(out.out) == CHECKS
    assert "isolation-probe: PASS" in out.out
    assert "isolation-probe: ERROR" not in out.err  # tokens revoked, both logged out


def test_the_probe_passes_on_the_app_filters_alone(
    serve: Callable[..., Any],
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """As the ``BYPASSRLS`` role and with nothing removed: the leaks below are the filters."""
    with serve(bypass=True) as base_url:
        status = _probe(base_url, *accounts)
    out = capsys.readouterr()
    assert status == 0, out.out + out.err
    assert _passed_checks(out.out) == CHECKS


@pytest.mark.parametrize(
    ("leak", "caught_by"),
    [
        pytest.param(leak_document_by_id, {"by-id"}, id="document-by-id"),
        pytest.param(leak_original_only, {"by-id"}, id="original-only"),
        pytest.param(leak_existence, {"by-id", "mcp"}, id="existence"),
        # The MCP search_documents tool builds its query with the same code.
        pytest.param(leak_search, {"search", "mcp"}, id="search"),
        pytest.param(leak_events, {"events"}, id="events"),
        pytest.param(leak_mcp, {"mcp"}, id="mcp"),
    ],
)
def test_the_probe_fails_on_a_leak_and_names_the_check(
    serve: Callable[..., Any],
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
    leak: Leak,
    caught_by: set[str],
) -> None:
    with serve(bypass=True, leak=leak) as base_url:
        status = _probe(base_url, *accounts)
    out = capsys.readouterr()
    assert status == 1, out.out + out.err
    assert _failed_checks(out.err) == caught_by, out.err
    assert _passed_checks(out.out) == CHECKS - caught_by
    assert f"isolation-probe: FAIL ({len(caught_by)} of 4 checks)" in out.err


@pytest.mark.parametrize(
    ("blind", "failing"),
    [
        pytest.param(blind_document_by_id, {"by-id"}, id="document-by-id"),
        pytest.param(blind_search, {"search", "mcp"}, id="search"),
        pytest.param(blind_mcp, {"mcp"}, id="mcp"),
    ],
)
def test_a_check_that_cannot_see_its_own_household_fails_rather_than_passes(
    serve: Callable[..., Any],
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
    blind: Leak,
    failing: set[str],
) -> None:
    """A surface that shows nobody anything leaks nothing, and proves nothing either."""
    with serve(leak=blind) as base_url:
        status = _probe(base_url, *accounts)
    out = capsys.readouterr()
    assert status == 1, out.out + out.err
    assert _failed_checks(out.err) == failing, out.err
    assert "so the check proves nothing" in out.err


def test_an_event_stream_that_shows_nothing_fails_rather_than_passes(
    serve: Callable[..., Any],
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No worker, so no events at all: the events check has proved nothing and says so."""
    with serve(worker=False) as base_url:
        status = _probe(base_url, *accounts)
    out = capsys.readouterr()
    assert status == 1
    assert _failed_checks(out.err) == {"events"}
    assert "own stream showed no event" in out.err


def test_two_accounts_in_one_household_cannot_be_probed(
    serve: Callable[..., Any],
    api_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every check would pass for the wrong reason, so the probe refuses to run."""
    first, second = create_user(api_database_url), create_user(api_database_url)
    monkeypatch.setenv(PASSWORD_ENV_A, first.password)
    monkeypatch.setenv(PASSWORD_ENV_B, second.password)
    with serve() as base_url:
        status = _probe(base_url, first, second)
    err = capsys.readouterr().err
    assert status == 2
    assert err.startswith("isolation-probe: ERROR both accounts work in household 1")
    assert err.count("\n") == 1


def test_a_marker_already_in_a_household_is_checked_both_ways(
    serve: Callable[..., Any],
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--marker-a`` names text already filed in A (a plus-address mail's subject, say).

    A must find it and B must not.
    """
    first, second = accounts
    with serve() as base_url:
        filer = Client(base_url)
        filer.log_in(first.username, first.password)
        filer.create_note("Mail-in marker", "subject mailinmarkerq7 delivered here")
        status = _probe(base_url, first, second, "--marker-a", "mailinmarkerq7")
        found = capsys.readouterr()
        assert status == 0, found.out + found.err
        assert "isolation-probe: ok search: 'mailinmarkerq7'" in found.out

        status = _probe(base_url, first, second, "--marker-b", "mailinmarkerq7")
    out = capsys.readouterr()
    assert status == 1
    assert _failed_checks(out.err) == {"search"}
    assert "'mailinmarkerq7'" in out.err


def test_a_wrong_password_stops_the_probe_with_one_line(
    serve: Callable[..., Any],
    accounts: tuple[AuthUser, AuthUser],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(PASSWORD_ENV_B, "not the password")
    with serve() as base_url:
        status = _probe(base_url, *accounts)
    err = capsys.readouterr().err
    assert status == 2
    assert err.startswith("isolation-probe: ERROR log in as B: expected 200, got 401")
    assert err.count("\n") == 1


def test_a_missing_password_is_named(
    accounts: tuple[AuthUser, AuthUser],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv(PASSWORD_ENV_A)
    status = _probe("http://127.0.0.1:9", *accounts)
    err = capsys.readouterr().err
    assert status == 2
    assert PASSWORD_ENV_A in err


def test_an_unreachable_server_stops_the_probe_with_one_line(
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
) -> None:
    with socket.socket() as spare:
        spare.bind(("127.0.0.1", 0))
        port = spare.getsockname()[1]
    status = _probe(f"http://127.0.0.1:{port}", *accounts)
    err = capsys.readouterr().err
    assert status == 2
    assert err.startswith("isolation-probe: ERROR POST /api/auth/login: cannot connect")
    assert err.count("\n") == 1


def test_a_named_document_is_read_by_id_both_ways(
    serve: Callable[..., Any],
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--document-a`` adds a document already in A (an upload, say) to the reads by id.

    Named on the wrong side, it is one B cannot read and A can: both fail.
    """
    first, second = accounts
    with serve() as base_url:
        filer = Client(base_url)
        filer.log_in(first.username, first.password)
        document = filer.create_note("Uploaded marker", "an upload stands in here")
        status = _probe(base_url, first, second, "--document-a", str(document))
        found = capsys.readouterr()
        assert status == 0, found.out + found.err
        assert "A reads its own 2 document(s) on 3 routes" in found.out

        status = _probe(base_url, first, second, "--document-b", str(document))
    out = capsys.readouterr()
    assert status == 1
    assert _failed_checks(out.err) == {"by-id", "mcp"}, out.err
    assert f"B cannot read its own /api/documents/{document}/original" in out.err
    assert f"A reading B's /api/documents/{document}/original got 200" in out.err


def test_a_token_that_cannot_be_revoked_is_named_and_stops_the_probe(
    serve: Callable[..., Any],
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A token left live on a real server is a credential; exit 2 and say which."""
    with serve(leak=refuse_revoke) as base_url:
        status = _probe(base_url, *accounts)
    out = capsys.readouterr()
    assert status == 2
    assert "isolation-probe: PASS (4 checks)" in out.out
    revokes = re.findall(
        r"^isolation-probe: ERROR could not revoke ([AB])'s API token \d+: "
        r"the server answered 503$",
        out.err,
        re.MULTILINE,
    )
    assert revokes == ["A", "B"], out.err


class _SignInPage(http.server.BaseHTTPRequestHandler):
    """Answers every request 200 with HTML, as a proxy's sign-in page does."""

    def _page(self) -> None:
        body = b"<html><body>Sign in to continue</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _page

    def log_message(self, format: str, *args: Any) -> None:
        return None


def test_a_sign_in_page_instead_of_the_api_stops_the_probe(
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Behind an access proxy that wants a sign-in, the probe could not run: exit 2."""
    page = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SignInPage)
    thread = threading.Thread(target=page.serve_forever, daemon=True)
    thread.start()
    try:
        status = _probe(f"http://127.0.0.1:{page.server_address[1]}", *accounts)
    finally:
        page.shutdown()
        page.server_close()
    err = capsys.readouterr().err
    assert status == 2
    assert err.startswith("isolation-probe: ERROR log in as A: expected JSON, got text/html")
    assert err.count("\n") == 1


def test_a_search_that_finds_some_other_document_proves_nothing(
    serve: Callable[..., Any],
    accounts: tuple[AuthUser, AuthUser],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The search control needs the note searched for, not just any hit."""
    with serve(leak=search_finds_the_oldest) as base_url:
        for account in accounts:
            filer = Client(base_url)
            filer.log_in(account.username, account.password)
            filer.create_note("Filed earlier", "an older document of the household")
        status = _probe(base_url, *accounts)
    out = capsys.readouterr()
    assert status == 1, out.out + out.err
    assert _failed_checks(out.err) == {"search", "mcp"}, out.err
    assert "is not found in A's own household, so the check proves nothing" in out.err
    assert "A's token cannot find its own note" in out.err
