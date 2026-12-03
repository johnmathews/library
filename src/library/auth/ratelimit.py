"""In-process sliding-window rate limiting for login and the OAuth endpoints.

Login lockout follows OWASP's device-cookie pattern. A failed login from a
**known device** (a browser holding a valid ``library_device`` cookie issued
to that same username, see ``library.auth.service``) counts only in that
device's bucket; every other failure counts in the username's shared
**untrusted** bucket and in the client's bucket. So a stranger who keeps
failing against a username locks out unknown devices only, and the owner
still signs in from a browser they have used before.

Process-local state is sufficient because the Dockerfile runs ``uvicorn``
with a single worker (no ``--workers``) and compose runs one ``api``
container: every request that must share a counter reaches this one
process. If the app is ever scaled to several workers or replicas, each
holds its own counters and the effective limits multiply by that count.
The counters are lost on restart, which only ever loosens the limit.

State is only touched from the event loop (no awaits between a check and
its update), so no lock is needed. Memory is bounded: expired hits are
dropped on every touch, empty keys are removed, and a hard cap on distinct
keys evicts the least recently touched one (usernames are attacker-chosen,
so the key space is otherwise unbounded).
"""

import math
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Sequence
from ipaddress import IPv4Network, IPv6Network, ip_address
from typing import NamedTuple

from starlette.requests import HTTPConnection

#: Login failures in the window: per (case-folded) username from unknown
#: devices, per client, and per username on one known device.
LOGIN_USER_FAILURES: int = 5
LOGIN_CLIENT_FAILURES: int = 20
LOGIN_DEVICE_FAILURES: int = 5
LOGIN_WINDOW_SECONDS: float = 15 * 60

#: Limiter buckets for login failures.
_LOGIN_USER_BUCKET: str = "login-user"
_LOGIN_CLIENT_BUCKET: str = "login-client"
_LOGIN_DEVICE_BUCKET: str = "login-device"
#: Separates the username from the device id in a device-bucket key. A
#: username containing it would only ever share its own lockout.
_DEVICE_KEY_SEPARATOR: str = "\x1f"

#: Every request to the OAuth endpoints counts, per client. Token: a refresh
#: per connector per ~hour is typical, so 60 per 15 min leaves room for a
#: dozen clients behind one shared egress IP plus retries. Register: a client
#: registers once per connector setup, so 10 per hour is generous for a
#: household and stops registration-row spam.
TOKEN_REQUESTS: int = 60
TOKEN_WINDOW_SECONDS: float = 15 * 60
REGISTER_REQUESTS: int = 10
REGISTER_WINDOW_SECONDS: float = 60 * 60
#: Authorize: every call (GET or POST) parks a pending authorization-request
#: row, and a connector setup makes one or two, so 30 per 15 min is generous.
#: Revoke: a client revokes when it is disconnected; 30 per 15 min.
AUTHORIZE_REQUESTS: int = 30
AUTHORIZE_WINDOW_SECONDS: float = 15 * 60
REVOKE_REQUESTS: int = 30
REVOKE_WINDOW_SECONDS: float = 15 * 60

#: Hard cap on distinct keys per bucket.
MAX_KEYS: int = 10_000
#: Keys longer than this are truncated (no memory abuse via huge usernames).
_MAX_KEY_CHARS: int = 256


class SlidingWindowLimiter:
    """Named buckets of per-key hit timestamps with a sliding window."""

    def __init__(
        self, clock: Callable[[], float] = time.monotonic, max_keys: int = MAX_KEYS
    ) -> None:
        self._clock = clock
        self._max_keys = max_keys
        self._hits: dict[str, OrderedDict[str, deque[float]]] = {}

    def set_clock(self, clock: Callable[[], float]) -> None:
        self._clock = clock

    def reset(self) -> None:
        """Forget every counter and restore the real clock (test isolation)."""
        self._hits.clear()
        self._clock = time.monotonic

    def _live(self, bucket: str, key: str, window: float) -> deque[float] | None:
        keys = self._hits.get(bucket)
        if keys is None:
            return None
        hits = keys.get(key)
        if hits is None:
            return None
        cutoff = self._clock() - window
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if not hits:
            del keys[key]
            return None
        return hits

    def retry_after(self, bucket: str, key: str, limit: int, window: float) -> int:
        """Seconds until ``key`` may act again; 0 when it is under ``limit``."""
        hits = self._live(bucket, key[:_MAX_KEY_CHARS], window)
        if hits is None or len(hits) < limit:
            return 0
        # The (len - limit + 1)th oldest hit leaving the window frees a slot.
        frees_at = hits[len(hits) - limit] + window
        return max(1, math.ceil(frees_at - self._clock()))

    def clear(self, bucket: str, key: str) -> None:
        """Forget every hit for ``key`` in ``bucket`` (a lockout lifted early)."""
        keys = self._hits.get(bucket)
        if keys is not None:
            keys.pop(key[:_MAX_KEY_CHARS], None)

    def keys(self, bucket: str) -> list[str]:
        """The keys ``bucket`` holds hits for (some may have expired)."""
        return list(self._hits.get(bucket, ()))

    def now(self) -> float:
        """The limiter's clock reading."""
        return self._clock()

    def record(self, bucket: str, key: str, window: float, at: float | None = None) -> None:
        """Add a hit for ``key`` now (or at ``at``, a reading of ``now()``)."""
        keys = self._hits.setdefault(bucket, OrderedDict())
        key = key[:_MAX_KEY_CHARS]
        hits = self._live(bucket, key, window)
        if hits is None:
            hits = keys.setdefault(key, deque())
        hits.append(self._clock() if at is None else at)
        keys.move_to_end(key)
        while len(keys) > self._max_keys:
            keys.popitem(last=False)

    def forget(self, bucket: str, key: str, stamp: float) -> None:
        """Remove one hit recorded at ``stamp`` (an attempt that turned out fine)."""
        keys = self._hits.get(bucket)
        hits = keys.get(key[:_MAX_KEY_CHARS]) if keys is not None else None
        if hits is not None and stamp in hits:
            hits.remove(stamp)

    def hit(self, bucket: str, key: str, limit: int, window: float) -> int:
        """Count a request and return its ``retry_after`` (0 = allowed).

        A refused request is not recorded, so hammering a limited endpoint
        does not extend the lockout past the original window.
        """
        wait = self.retry_after(bucket, key, limit, window)
        if wait == 0:
            self.record(bucket, key, window)
        return wait


#: The process-wide limiter. Tests reset it between cases (tests/conftest.py).
limiter: SlidingWindowLimiter = SlidingWindowLimiter()


def _peer_is_trusted_proxy(peer: str, proxies: Sequence[IPv4Network | IPv6Network]) -> bool:
    try:
        address = ip_address(peer)
    except ValueError:  # not an address (TestClient's "testclient", a UNIX socket)
        return False
    return any(address in network for network in proxies)


def client_key(
    conn: HTTPConnection,
    trusted_header: str | None,
    trusted_proxies: Sequence[IPv4Network | IPv6Network] = (),
) -> str:
    """Identify the caller for throttling.

    The key is the socket peer, unless the peer is inside one of
    ``trusted_proxies`` (``LIBRARY_TRUSTED_PROXY_CIDRS``) and the request
    carries ``trusted_header`` (``LIBRARY_TRUSTED_CLIENT_IP_HEADER``): then it
    is that header's value, the address the proxy saw. Behind a reverse proxy
    the peer is the proxy for everyone, so without both settings all clients
    share one bucket. Checking the peer is what stops a caller that reaches
    the app directly (the published LAN port) from sending any header value
    it likes and getting a fresh bucket per request. With the header set and
    no networks, nobody is trusted and the header is ignored (the app warns
    at startup: ``library.app.warn_if_client_ip_header_without_proxies``).
    """
    peer = conn.client.host if conn.client else "unknown"
    if trusted_header and _peer_is_trusted_proxy(peer, trusted_proxies):
        value = conn.headers.get(trusted_header, "").strip()
        if value:
            return value[:_MAX_KEY_CHARS]
    return peer


def _user_key(username: str) -> str:
    return username.strip().casefold()


def _login_buckets(username: str, client: str, device: str | None) -> list[tuple[str, str, int]]:
    """``(bucket, key, limit)`` for each counter this login attempt goes to."""
    user_key = _user_key(username)
    if device is not None:
        device_key = f"{user_key}{_DEVICE_KEY_SEPARATOR}{device}"
        return [(_LOGIN_DEVICE_BUCKET, device_key, LOGIN_DEVICE_FAILURES)]
    return [
        (_LOGIN_USER_BUCKET, user_key, LOGIN_USER_FAILURES),
        (_LOGIN_CLIENT_BUCKET, client, LOGIN_CLIENT_FAILURES),
    ]


def begin_login_attempt(username: str, client: str, device: str | None) -> tuple[int, float]:
    """Check the login limits and, when under them, count this attempt now.

    ``device`` is the id of the caller's known device for this username
    (``library.auth.service.find_known_device``), or ``None`` for an unknown
    device. A known device is counted only in its own bucket; anything else
    in the username's shared untrusted bucket and in the client's bucket.

    Returns ``(retry_after, stamp)``: a non-zero ``retry_after`` refuses the
    attempt (nothing recorded); otherwise the attempt is already counted, and
    ``stamp`` identifies it for ``forget_login_attempt`` if it succeeds.
    Counting before the password is verified (an await) is what stops a burst
    of simultaneous requests from all reading the old count and getting more
    checks than the limit allows.
    """
    buckets = _login_buckets(username, client, device)
    wait = max(
        limiter.retry_after(bucket, key, limit, LOGIN_WINDOW_SECONDS)
        for bucket, key, limit in buckets
    )
    stamp = limiter.now()
    if wait == 0:
        for bucket, key, _limit in buckets:
            limiter.record(bucket, key, LOGIN_WINDOW_SECONDS, at=stamp)
    return wait, stamp


def forget_login_attempt(username: str, client: str, device: str | None, stamp: float) -> None:
    """Uncount an attempt from ``begin_login_attempt`` that succeeded."""
    for bucket, key, _limit in _login_buckets(username, client, device):
        limiter.forget(bucket, key, stamp)


def clear_login_lockouts(username: str) -> None:
    """Lift every login lockout on ``username``: its untrusted bucket and the
    bucket of each of its known devices.

    For flows that prove control of the account another way, such as a
    password reset. Per-client buckets stay: they belong to the caller's
    address, not to the account.
    """
    user_key = _user_key(username)
    limiter.clear(_LOGIN_USER_BUCKET, user_key)
    prefix = f"{user_key}{_DEVICE_KEY_SEPARATOR}"
    for key in limiter.keys(_LOGIN_DEVICE_BUCKET):
        if key.startswith(prefix):
            limiter.clear(_LOGIN_DEVICE_BUCKET, key)


class OAuthLimit(NamedTuple):
    """One guarded OAuth endpoint: requests per window, and the methods counted."""

    requests: int
    window_seconds: float
    methods: frozenset[str]


_POST_ONLY: frozenset[str] = frozenset({"POST"})

#: path -> limit for the guarded OAuth endpoints (``library.app.OAuthRateLimit``).
OAUTH_LIMITS: dict[str, OAuthLimit] = {
    "/mcp/token": OAuthLimit(TOKEN_REQUESTS, TOKEN_WINDOW_SECONDS, _POST_ONLY),
    "/mcp/register": OAuthLimit(REGISTER_REQUESTS, REGISTER_WINDOW_SECONDS, _POST_ONLY),
    "/mcp/authorize": OAuthLimit(
        AUTHORIZE_REQUESTS, AUTHORIZE_WINDOW_SECONDS, frozenset({"GET", "POST"})
    ),
    "/mcp/revoke": OAuthLimit(REVOKE_REQUESTS, REVOKE_WINDOW_SECONDS, _POST_ONLY),
}
