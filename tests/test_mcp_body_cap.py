"""The ``/mcp`` request body cap (W29, docs/mcp.md §1.4).

``ingest_document`` carries a file as base64 inside a JSON-RPC body, so the
cap is ``ceil(max_upload_bytes * 4/3)`` plus 1 MiB. A declared
``Content-Length`` over it is refused before anything is read; a body without
one is counted as it arrives. Over the cap the answer is ``413``; at the cap
the request goes through.
"""

import json
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from fastapi import FastAPI
from procrastinate.testing import InMemoryConnector
from starlette.types import Message, Receive, Scope, Send

from library.app import McpBodyCap, mcp_body_cap
from library.config import get_settings
from library.jobs import job_app
from tests.conftest import AuthUser
from tests.test_mcp import INITIALIZE_BODY, MCP_HEADERS, _asgi_client, _insert_token

#: A small upload limit keeps the bodies near the cap about 1 MiB.
_MAX_UPLOAD_BYTES: int = 3000


@pytest.fixture
def small_uploads(monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    """The upload limit lowered; yields the MCP body cap it makes."""
    monkeypatch.setenv("LIBRARY_MAX_UPLOAD_BYTES", str(_MAX_UPLOAD_BYTES))
    get_settings.cache_clear()
    yield mcp_body_cap(_MAX_UPLOAD_BYTES)
    get_settings.cache_clear()


def test_the_cap_is_the_base64_of_the_largest_upload_plus_a_mebibyte() -> None:
    assert mcp_body_cap(3000) == 4000 + 1024 * 1024
    assert mcp_body_cap(100 * 1024 * 1024) == 139_810_134 + 1024 * 1024
    assert mcp_body_cap(1) == 2 + 1024 * 1024  # rounded up, never down


# ------------------------------------------------------- the wrapper on its own


class _ReadingApp:
    """Reads the whole body, as the MCP app does, and answers 200 with its size."""

    def __init__(self) -> None:
        self.called = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.called = True
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                raise RuntimeError("client went away")  # as Starlette's ClientDisconnect
            size += len(message.get("body", b""))
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": str(size).encode()})


async def _call(
    cap_app: McpBodyCap, chunks: list[bytes], *, declared: int | None
) -> tuple[int, bytes]:
    headers = [] if declared is None else [(b"content-length", str(declared).encode())]
    scope: Scope = {"type": "http", "method": "POST", "path": "/", "headers": headers}
    pending: list[Message] = [
        {"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1}
        for index, chunk in enumerate(chunks)
    ]
    sent: list[Message] = []

    async def receive() -> Message:
        return pending.pop(0) if pending else {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    await cap_app(scope, receive, send)
    status = next(message["status"] for message in sent if message["type"] == "http.response.start")
    body = b"".join(
        message.get("body", b"") for message in sent if message["type"] == "http.response.body"
    )
    return status, body


def _chunks(total: int, size: int = 65_536) -> list[bytes]:
    return [b"x" * min(size, total - start) for start in range(0, total, size)]


async def test_a_body_at_the_cap_goes_through(small_uploads: int) -> None:
    """Both ways: declared and counted. One byte less than refused, so an
    off-by-one in either check shows up here."""
    for declared in (small_uploads, None):
        app = _ReadingApp()
        status, body = await _call(McpBodyCap(app), _chunks(small_uploads), declared=declared)
        assert (status, body) == (200, str(small_uploads).encode()), declared


async def test_a_declared_length_over_the_cap_is_refused_unread(small_uploads: int) -> None:
    app = _ReadingApp()
    status, body = await _call(McpBodyCap(app), [b""], declared=small_uploads + 1)
    assert status == 413
    assert f"({small_uploads} bytes)".encode() in body
    assert not app.called


async def test_a_chunked_body_over_the_cap_is_counted_and_refused(small_uploads: int) -> None:
    """No length: the count passes the cap in the last chunk; the app's own
    answer (here a crash on the disconnect) is replaced by the 413."""
    app = _ReadingApp()
    status, _ = await _call(McpBodyCap(app), _chunks(small_uploads + 1), declared=None)
    assert status == 413
    assert app.called


async def test_a_lying_declared_length_is_still_counted(small_uploads: int) -> None:
    """A Content-Length under the cap with more bytes behind it is counted all the same."""
    status, _ = await _call(
        McpBodyCap(_ReadingApp()), _chunks(small_uploads + 10), declared=small_uploads
    )
    assert status == 413


# ------------------------------------------------------- through the real app


async def _running(api_app: FastAPI) -> AsyncIterator[FastAPI]:
    with job_app.replace_connector(InMemoryConnector()):
        async with api_app.router.lifespan_context(api_app):
            yield api_app


def _initialize_padded_to(size: int) -> bytes:
    """The initialize request, padded with JSON whitespace to exactly ``size`` bytes."""
    body = json.dumps(INITIALIZE_BODY).encode()
    return body + b" " * (size - len(body))


async def _stream(body: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(body), 65_536):
        yield body[start : start + 65_536]


async def test_mcp_refuses_a_declared_body_over_the_cap_before_authentication(
    api_app: FastAPI, small_uploads: int
) -> None:
    async for app in _running(api_app):
        async with _asgi_client(app, token=None) as client:
            response = await client.post(
                "/mcp/", content=_initialize_padded_to(small_uploads + 1), headers=MCP_HEADERS
            )
    assert response.status_code == 413
    assert response.json()["detail"].startswith("The request body is larger")


@pytest.mark.parametrize("chunked", [False, True], ids=["declared", "chunked"])
async def test_mcp_takes_a_body_at_the_cap_and_refuses_one_byte_more(
    api_app: FastAPI,
    api_database_url: str,
    auth_user: AuthUser,
    small_uploads: int,
    chunked: bool,
) -> None:
    """Signed in, so the MCP app reads the body: at the cap it answers the
    initialize request; one byte more is a 413, with a declared length and without."""
    raw, _ = await _insert_token(api_database_url, auth_user.id, "body-cap")
    statuses = []
    async for app in _running(api_app):
        async with _asgi_client(app, raw) as client:
            for size in (small_uploads, small_uploads + 1):
                body = _initialize_padded_to(size)
                content: bytes | AsyncIterator[bytes] = _stream(body) if chunked else body
                request = client.build_request(
                    "POST", "/mcp/", content=content, headers=MCP_HEADERS
                )
                if chunked:
                    assert "content-length" not in request.headers
                response: httpx.Response = await client.send(request)
                statuses.append(response.status_code)
    assert statuses == [200, 413]
