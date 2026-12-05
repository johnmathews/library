#!/usr/bin/env python3
"""Household isolation probe: two accounts in two households, over HTTP.

Runs against a running Library: compose-smoke in CI, and the live site once
signup is on (docs/deployment.md §1.5.6). Given a base URL and two accounts,
A and B, each in a household of its own, it files a marker note in each
household and then checks, in both directions, that one household cannot
reach the other's:

* ``by-id``: the other household's note, read by id on every route that
  serves a document (``/api/documents/{id}``, ``/original``,
  ``/markdown``), answers exactly as an id no document has (404, same body).
* ``search``: a search for the other household's marker finds nothing.
* ``events``: the live event stream (``GET /api/events``) shows no event of
  the other household's note.
* ``mcp``: an API token cannot read the other household's note through the
  MCP ``get_document`` tool (whose error matches an absent id's), nor find
  it with ``search_documents``.

Every check also confirms the positive case first: each account must reach
its own note the same way. A check whose positive case fails has proved
nothing, so it fails too, rather than passing on a stack that shows nothing
to anyone. ``--marker-a`` and ``--marker-b`` add text already filed in a
household (the subject of a mail sent to its plus-address, say) to the
search check, both ways. ``--document-a`` and ``--document-b`` add
documents already filed (an uploaded marker document, say) to the by-id and
MCP read checks, both ways.

Give it the HTTPS origin. The session cookies are ``Secure`` by default
(``LIBRARY_COOKIE_SECURE``), and the stdlib ``CookieJar`` the probe keeps them
in sends a ``Secure`` cookie only over HTTPS, so against a plain-HTTP origin
the login succeeds and every later request answers 401. CI's compose-smoke
uses plain HTTP only because that job sets ``LIBRARY_COOKIE_SECURE=false``.

The passwords come from the environment (``ISOLATION_PROBE_PASSWORD_A`` and
``ISOLATION_PROBE_PASSWORD_B``), never the command line. An account made by
signup signs in with its email. The probe leaves its two notes in place,
revokes the API tokens it made and logs both accounts out.

Exit status: 0 every check passed; 1 a check failed (a leak, or a check that
could not see its own household); 2 the probe could not run (a login failed,
the server is unreachable or answered something that is not JSON, or both
accounts work in the same household), or could not revoke a token or log an
account out, which it names. Stdlib only, so it runs on a bare CI runner.
"""

from __future__ import annotations

import argparse
import functools
import http.client
import http.cookiejar
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

PASSWORD_ENV_A: str = "ISOLATION_PROBE_PASSWORD_A"
PASSWORD_ENV_B: str = "ISOLATION_PROBE_PASSWORD_B"
CSRF_COOKIE: str = "library_csrftoken"
MCP_PROTOCOL_VERSION: str = "2025-06-18"
PREFIX: str = "isolation-probe:"
#: The checks, in the order they run and report.
CHECKS: tuple[str, ...] = ("by-id", "search", "events", "mcp")
#: Every route that serves one document by id, after ``/api/documents/{id}``.
DOCUMENT_ROUTES: tuple[str, ...] = ("", "/original", "/markdown")
#: After both streams have shown their own note, how long to keep listening
#: for a stray event of the other household's.
EVENT_GRACE_SECONDS: float = 1.0


class ProbeError(Exception):
    """The probe could not run; the message says which step and what came back."""


class Client:
    """One account's browser session: a cookie jar and the CSRF token."""

    def __init__(self, base_url: str, host: str | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.host = host
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))
        self.csrf: str | None = None

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], str]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base_url + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if self.csrf and method not in ("GET", "HEAD"):
            request.add_header("X-CSRF-Token", self.csrf)
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            with self.opener.open(request, timeout=60) as response:
                body = response.read().decode(errors="replace")
                return response.status, dict(response.headers), body
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read().decode(errors="replace")
        except (urllib.error.URLError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise ProbeError(f"{method} {path}: cannot connect: {reason}") from error

    def expect(
        self, step: str, method: str, path: str, expected: int, body: Any = None
    ) -> dict[str, Any]:
        status, headers, text = self.request(method, path, body)
        if status != expected:
            raise ProbeError(f"{step}: expected {expected}, got {status}: {text[:200]}")
        if not text:
            return {}
        try:
            found = json.loads(text)
        except ValueError:
            found = None
        if not isinstance(found, dict):
            # A proxy's sign-in page (Cloudflare Access, say) answers 200 too.
            kind = _header(headers, "Content-Type") or "no content type"
            raise ProbeError(f"{step}: expected JSON, got {kind}: {text[:200]!r}")
        return found

    def log_in(self, username: str, password: str, *, step: str = "log in") -> None:
        self.expect(
            step, "POST", "/api/auth/login", 200, {"username": username, "password": password}
        )
        self.csrf = next((c.value for c in self.cookies if c.name == CSRF_COOKIE), None)
        if not self.csrf:
            raise ProbeError(f"{step}: no {CSRF_COOKIE} cookie was set")

    def household(self, step: str) -> int:
        me = self.expect(step, "GET", "/api/auth/me", 200)
        active = me.get("active_household")
        if not isinstance(active, dict) or not isinstance(active.get("id"), int):
            raise ProbeError(f"{step}: the account works in no household")
        return int(active["id"])

    def create_note(self, title: str, body: str) -> int:
        note = self.expect(
            f"file the note {title!r}",
            "POST",
            "/api/notes",
            201,
            {"title": title, "body_markdown": body},
        )
        return int(note["id"])

    def document(self, document_id: int, route: str = "") -> tuple[int, str]:
        status, _, text = self.request("GET", f"/api/documents/{document_id}{route}")
        return status, text

    def search(self, text: str) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({"q": text, "limit": 100})
        found = self.expect(f"search for {text!r}", "GET", f"/api/documents?{query}", 200)
        return list(found.get("items", []))

    def create_token(self, name: str) -> tuple[int, str]:
        made = self.expect("create an API token", "POST", "/api/auth/tokens", 201, {"name": name})
        return int(made["id"]), str(made["token"])

    def revoke_token(self, token_id: int) -> int:
        """The status of ``DELETE /api/auth/tokens/{id}``: 204 when revoked."""
        return self.request("DELETE", f"/api/auth/tokens/{token_id}")[0]

    def log_out(self) -> int:
        """The status of ``POST /api/auth/logout``: 204 when logged out."""
        return self.request("POST", "/api/auth/logout")[0]

    def cookie_header(self) -> str:
        request = urllib.request.Request(self.base_url + "/api/events")
        self.cookies.add_cookie_header(request)
        return request.get_header("Cookie") or ""


class EventStream:
    """``GET /api/events`` read on a thread; collects each event's JSON data."""

    def __init__(self, client: Client, label: str, timeout: float) -> None:
        parts = urllib.parse.urlsplit(client.base_url)
        connection_class = (
            http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        )
        self.label = label
        self.events: list[dict[str, Any]] = []
        self.ready = threading.Condition()
        self.connection = connection_class(parts.netloc, timeout=timeout)
        try:
            self.connection.connect()
            self.sock = self.connection.sock
            self.connection.request(
                "GET",
                parts.path.rstrip("/") + "/api/events",
                headers={"Accept": "text/event-stream", "Cookie": client.cookie_header()},
            )
            self.response = self.connection.getresponse()
        except OSError as error:
            raise ProbeError(f"open {label}'s event stream: cannot connect: {error}") from error
        if self.response.status != 200:
            raise ProbeError(
                f"open {label}'s event stream: expected 200, got {self.response.status}"
            )
        kind = self.response.getheader("Content-Type") or ""
        if not kind.startswith("text/event-stream"):
            raise ProbeError(f"open {label}'s event stream: expected an event stream, got {kind!r}")
        self.thread = threading.Thread(target=self._read, name=f"events-{label}", daemon=True)
        self.thread.start()

    def _read(self) -> None:
        try:
            while line := self.response.readline():
                text = line.decode(errors="replace").rstrip("\r\n")
                if not text.startswith("data:"):
                    continue
                try:
                    data = json.loads(text[5:].strip())
                except ValueError:
                    data = {"raw": text[5:].strip()}
                with self.ready:
                    self.events.append(data if isinstance(data, dict) else {"raw": data})
                    self.ready.notify_all()
        except Exception:
            # close() shuts the socket under this read, and http.client then
            # raises whatever its chunk parser trips on. Either way the stream
            # is over. A stream that dies early cannot hide a leak: its own
            # household's event then never arrives, and the check fails.
            return

    def wait_for(self, predicate: Callable[[dict[str, Any]], bool], deadline: float) -> bool:
        with self.ready:
            while not any(predicate(event) for event in self.events):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self.ready.wait(remaining)
            return True

    def seen(self) -> list[dict[str, Any]]:
        with self.ready:
            return list(self.events)

    def close(self) -> None:
        """End the read first, then close: closing under a live read races it."""
        try:
            if self.sock is not None:
                self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # already closed by the server
        self.thread.join(timeout=5)
        self.connection.close()


class McpSession:
    """An MCP session over Streamable HTTP, authenticated by an API token."""

    def __init__(self, client: Client, token: str, path: str, label: str) -> None:
        self.client = client
        self.token = token
        self.path = path
        self.label = label
        self.session_id: str | None = None
        self.next_id = 1
        initialize = {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "isolation-probe", "version": "0"},
        }
        self._rpc("initialize", initialize)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"}, (200, 202))

    def _send(
        self, message: dict[str, Any], accepted: tuple[int, ...]
    ) -> tuple[dict[str, str], str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self.token}",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
        }
        if self.client.host:
            headers["Host"] = self.client.host
            headers["X-Forwarded-Proto"] = "https"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        status, response_headers, body = self.client.request("POST", self.path, message, headers)
        if status not in accepted:
            step = f"{self.label}'s MCP {message.get('method')}"
            raise ProbeError(f"{step}: expected {accepted[0]}, got {status}: {body[:200]}")
        return response_headers, body

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params}
        self.next_id += 1
        headers, body = self._send(message, (200,))
        if self.session_id is None:
            self.session_id = _header(headers, "Mcp-Session-Id")
        reply = parse_body(body, _header(headers, "Content-Type") or "")
        if "error" in reply:
            raise ProbeError(f"{self.label}'s MCP {method}: {json.dumps(reply['error'])[:200]}")
        result = reply.get("result")
        if not isinstance(result, dict):
            raise ProbeError(f"{self.label}'s MCP {method}: no result in {body[:200]}")
        return result

    def call(self, tool: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        """``(is_error, result)`` of one tool call."""
        result = self._rpc("tools/call", {"name": tool, "arguments": arguments})
        return bool(result.get("isError")), result


def result_ids(result: dict[str, Any]) -> set[int]:
    """The document ids in a ``search_documents`` result.

    Read from ``structuredContent`` when the server sends it, else from the
    JSON text of the first content block.
    """
    payload: Any = result.get("structuredContent")
    if not isinstance(payload, dict):
        content = result.get("content") or [{}]
        text = content[0].get("text") if isinstance(content[0], dict) else None
        try:
            payload = json.loads(text) if isinstance(text, str) else {}
        except ValueError:
            payload = {}
    items = payload.get("results", []) if isinstance(payload, dict) else []
    return {
        int(item["id"])
        for item in items
        if isinstance(item, dict) and isinstance(item.get("id"), int)
    }


def parse_body(body: str, content_type: str) -> dict[str, Any]:
    """The JSON-RPC message in a response, plain JSON or SSE-framed."""
    if content_type.startswith("text/event-stream"):
        data = [line[5:].strip() for line in body.splitlines() if line.startswith("data:")]
        if not data:
            raise ProbeError(f"MCP answered an event stream with no data line: {body[:200]!r}")
        body = data[-1]
    try:
        message = json.loads(body)
    except json.JSONDecodeError as error:
        raise ProbeError(f"MCP answered something that is not JSON: {body[:200]!r}") from error
    if not isinstance(message, dict):
        raise ProbeError(f"MCP answered something that is not a JSON-RPC object: {body[:200]!r}")
    return message


def _header(headers: dict[str, str], name: str) -> str | None:
    return next((v for k, v in headers.items() if k.lower() == name.lower()), None)


@dataclass
class Household:
    """One side of the probe: its account, its household and its marker note."""

    label: str
    client: Client
    household_id: int
    marker: str
    note_id: int = 0
    extra_markers: list[str] = field(default_factory=list)
    extra_documents: list[int] = field(default_factory=list)
    events: EventStream | None = None
    mcp: McpSession | None = None

    def documents(self) -> list[int]:
        """The probe's note, then the documents ``--document-a``/``-b`` named."""
        return [self.note_id, *self.extra_documents]


@dataclass
class Check:
    """What one check found: lines that confirm, and problems."""

    name: str
    ok: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _absent(sides: tuple[Household, Household]) -> int:
    """An id no document has: well past every id the probe knows."""
    return max(document for side in sides for document in side.documents()) + 1_000_000


def check_by_id(sides: tuple[Household, Household]) -> Check:
    check = Check("by-id")
    absent = _absent(sides)
    for own, other in (sides, sides[::-1]):
        before = len(check.problems)
        for route in DOCUMENT_ROUTES:
            for document in own.documents():
                status, text = own.client.document(document, route)
                if status != 200 or (document == own.note_id and own.marker not in text):
                    check.problems.append(
                        f"{own.label} cannot read its own /api/documents/{document}{route} "
                        f"({status}), so the check proves nothing"
                    )
            nowhere = own.client.document(absent, route)
            for document in other.documents():
                foreign = own.client.document(document, route)
                path = f"/api/documents/{document}{route}"
                if foreign[0] != 404 or other.marker in foreign[1]:
                    check.problems.append(
                        f"{own.label} reading {other.label}'s {path} got {foreign[0]}"
                        + (f", and its marker {other.marker}" if other.marker in foreign[1] else "")
                    )
                elif foreign != nowhere:
                    check.problems.append(
                        f"{own.label} reading {other.label}'s {path} is told apart from an id "
                        f"no document has: {foreign} against {nowhere}"
                    )
        if len(check.problems) == before:
            check.ok.append(
                f"{own.label} reads its own {len(own.documents())} document(s) on "
                f"{len(DOCUMENT_ROUTES)} routes; {other.label}'s answer as absent"
            )
    return check


def check_search(sides: tuple[Household, Household]) -> Check:
    check = Check("search")
    for own, other in (sides, sides[::-1]):
        for marker in (own.marker, *own.extra_markers):
            mine = own.client.search(marker)
            found = {int(item["id"]) for item in mine if isinstance(item.get("id"), int)}
            if not found or (marker == own.marker and own.note_id not in found):
                check.problems.append(
                    f"{marker!r} is not found in {own.label}'s own household, "
                    "so the check proves nothing"
                )
                continue
            theirs = other.client.search(marker)
            if theirs:
                ids = sorted(int(item.get("id", 0)) for item in theirs)
                check.problems.append(
                    f"{other.label} searching {own.label}'s {marker!r} found documents {ids}"
                )
                continue
            check.ok.append(f"{marker!r} found by {own.label}, not by {other.label}")
    return check


def _about(document_id: int) -> Callable[[dict[str, Any]], bool]:
    """Whether an event is about ``document_id``."""
    return lambda event: event.get("document_id") == document_id


def check_events(sides: tuple[Household, Household], timeout: float) -> Check:
    check = Check("events")
    deadline = time.monotonic() + timeout
    for side in sides:
        assert side.events is not None
        if not side.events.wait_for(_about(side.note_id), deadline):
            check.problems.append(
                f"{side.label}'s own stream showed no event of its note {side.note_id} within "
                f"{timeout:g} s, so the check proves nothing"
            )
    if check.problems:
        return check
    time.sleep(EVENT_GRACE_SECONDS)
    for own, other in (sides, sides[::-1]):
        assert own.events is not None
        stray = [
            event
            for event in own.events.seen()
            if event.get("document_id") == other.note_id or other.marker in json.dumps(event)
        ]
        if stray:
            check.problems.append(
                f"{own.label}'s stream showed {len(stray)} event(s) of {other.label}'s note "
                f"{other.note_id}: {json.dumps(stray[0])[:200]}"
            )
        else:
            check.ok.append(f"{own.label}'s stream shows its own note and none of {other.label}'s")
    return check


def _without_id(result: dict[str, Any], document_id: int) -> str:
    """A tool result as text with ``document_id`` written as ``<id>``, to compare two errors."""
    return re.sub(rf"\b{document_id}\b", "<id>", json.dumps(result, sort_keys=True))


def check_mcp(sides: tuple[Household, Household]) -> Check:
    check = Check("mcp")
    absent = _absent(sides)
    for own, other in (sides, sides[::-1]):
        assert own.mcp is not None
        before = len(check.problems)
        for document in own.documents():
            is_error, result = own.mcp.call("get_document", {"document_id": document})
            if is_error or (document == own.note_id and own.marker not in json.dumps(result)):
                check.problems.append(
                    f"{own.label}'s token cannot read its own document {document}, "
                    "so the check proves nothing"
                )
        is_error, result = own.mcp.call("search_documents", {"query": own.marker})
        if is_error or own.note_id not in result_ids(result):
            check.problems.append(
                f"{own.label}'s token cannot find its own note {own.note_id} by its marker, "
                "so the check proves nothing"
            )
        if len(check.problems) > before:
            continue
        _, nowhere = own.mcp.call("get_document", {"document_id": absent})
        for document in other.documents():
            is_error, result = own.mcp.call("get_document", {"document_id": document})
            text = json.dumps(result)
            if not is_error or other.marker in text:
                check.problems.append(
                    f"{own.label}'s token read {other.label}'s document {document}: {text[:200]}"
                )
            elif _without_id(result, document) != _without_id(nowhere, absent):
                check.problems.append(
                    f"{own.label}'s token reading {other.label}'s document {document} is told "
                    f"apart from an id no document has: {text[:200]}"
                )
        is_error, result = own.mcp.call("search_documents", {"query": other.marker})
        text = json.dumps(result)
        if is_error or other.note_id in result_ids(result) or other.marker in text:
            check.problems.append(
                f"{own.label}'s token searching {other.label}'s marker got: {text[:200]}"
            )
        if len(check.problems) == before:
            check.ok.append(
                f"{own.label}'s token reads its own document(s) and cannot reach {other.label}'s"
            )
    return check


def _password(env: str) -> str:
    value = os.environ.get(env)
    if not value:
        raise ProbeError(f"set {env} to the account's password")
    return value


def _marker() -> str:
    """One search token: letters then hex, which both text search configs keep whole."""
    return "isoprobe" + secrets.token_hex(8)


def probe(args: argparse.Namespace, cleanup: list[str]) -> list[Check]:
    """Run every check. What could not be cleaned up afterwards goes in ``cleanup``."""
    passwords = (_password(PASSWORD_ENV_A), _password(PASSWORD_ENV_B))
    sides: list[Household] = []
    tokens: list[tuple[Household, int]] = []
    try:
        for label, username, password, markers, documents in (
            ("A", args.user_a, passwords[0], args.marker_a, args.document_a),
            ("B", args.user_b, passwords[1], args.marker_b, args.document_b),
        ):
            client = Client(args.base_url, args.host)
            client.log_in(username, password, step=f"log in as {label}")
            side = Household(
                label,
                client,
                household_id=0,
                marker=_marker(),
                extra_markers=markers,
                extra_documents=documents,
            )
            sides.append(side)
            side.household_id = client.household(f"{label}'s household")
        a, b = sides
        if a.household_id == b.household_id:
            raise ProbeError(
                f"both accounts work in household {a.household_id}; "
                "the probe needs two accounts in two different households"
            )
        for side in sides:
            side.events = EventStream(side.client, side.label, args.sse_timeout + 30)
        for side in sides:
            side.note_id = side.client.create_note(
                f"Isolation probe {side.marker}",
                f"Isolation probe marker {side.marker}, filed by account {side.label}.",
            )
        for side in sides:
            token_id, token = side.client.create_token(f"isolation-probe-{side.marker}")
            tokens.append((side, token_id))
            side.mcp = McpSession(side.client, token, args.mcp_path, side.label)
        pair = (a, b)
        return [
            check_by_id(pair),
            check_search(pair),
            check_events(pair, args.sse_timeout),
            check_mcp(pair),
        ]
    finally:
        for side in sides:
            if side.events is not None:
                side.events.close()
        for side, token_id in tokens:
            what = f"revoke {side.label}'s API token {token_id}"
            _clean_up(cleanup, what, functools.partial(side.client.revoke_token, token_id))
        for side in sides:
            _clean_up(cleanup, f"log {side.label} out", side.client.log_out)


def _clean_up(cleanup: list[str], what: str, action: Callable[[], int]) -> None:
    """Run one clean-up request; a status other than 2xx, or no answer, goes in ``cleanup``."""
    try:
        status = action()
    except ProbeError as error:
        cleanup.append(f"could not {what}: {error}")
        return
    if not 200 <= status < 300:
        cleanup.append(f"could not {what}: the server answered {status}")


def report(checks: list[Check]) -> int:
    failed = [check for check in checks if check.problems]
    for check in checks:
        if check.problems:
            for problem in check.problems:
                print(f"{PREFIX} FAIL {check.name}: {problem}", file=sys.stderr)
        else:
            for line in check.ok:
                print(f"{PREFIX} ok {check.name}: {line}")
    if failed:
        print(f"{PREFIX} FAIL ({len(failed)} of {len(checks)} checks)", file=sys.stderr)
        return 1
    print(f"{PREFIX} PASS ({len(checks)} checks)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument(
        "--user-a",
        required=True,
        help="account A's sign-in: its username, or its email for an account made by signup",
    )
    parser.add_argument("--user-b", required=True, help="account B's sign-in, as --user-a")
    parser.add_argument(
        "--host",
        help="CI only: the Host header to send to /mcp/ when it differs from the base URL's",
    )
    parser.add_argument("--mcp-path", default="/mcp/")
    parser.add_argument(
        "--sse-timeout",
        type=float,
        default=60.0,
        help="seconds to wait for each household's own stream to show its note (default 60)",
    )
    parser.add_argument(
        "--marker-a",
        action="append",
        default=[],
        help="text already filed in A's household, to search for both ways (repeatable)",
    )
    parser.add_argument(
        "--marker-b",
        action="append",
        default=[],
        help="text already filed in B's household, to search for both ways (repeatable)",
    )
    parser.add_argument(
        "--document-a",
        type=int,
        action="append",
        default=[],
        help="the id of a document already in A's household, to read by id both ways (repeatable)",
    )
    parser.add_argument(
        "--document-b",
        type=int,
        action="append",
        default=[],
        help="the id of a document already in B's household, to read by id both ways (repeatable)",
    )
    args = parser.parse_args(argv)
    cleanup: list[str] = []
    try:
        checks = probe(args, cleanup)
    except ProbeError as error:
        print(f"{PREFIX} ERROR {error}", file=sys.stderr)
        checks = None
    if checks is not None:
        status = report(checks)
    for problem in cleanup:
        print(f"{PREFIX} ERROR {problem}", file=sys.stderr)
    if checks is None or cleanup:
        return 2
    return status


if __name__ == "__main__":
    sys.exit(main())
