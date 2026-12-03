"""Which new passwords Library accepts (docs/api.md §1.9).

OWASP's floor for an account without multi-factor authentication: 15 to 64
characters, no composition rules, and a check against known-bad passwords.

1. **Length.** 15 to 64 characters, counted as characters, not bytes.
2. **Common passwords.** Refused when it is on the bundled list of 10,000
   common passwords (``data/common-passwords.txt``, provenance in
   ``data/README.md``), or two of them joined, compared without case. With a
   15-character floor few list entries are long enough on their own; the
   joined check is what catches ``passwordpassword`` and ``qwertyuiop123456``.
3. **Breached passwords.** The Have I Been Pwned range API, by k-anonymity:
   only the first five hex characters of the password's SHA-1 travel, with
   ``Add-Padding`` so the response size says nothing either. It gives up after
   2 seconds and **fails open** with a log line: an unreachable third party
   must not stop an operator creating an account. ``password_breach_check``
   turns it off (tests, the e2e stack, hosts without internet).

The admin API refuses a password with a problem; the CLI warns and saves it.
Signup, reset and password change are meant to call ``password_problem`` too.

``python -m library.auth.password_policy --check`` verifies the bundled list
against its pinned SHA-256: the compose-smoke CI job runs it inside the built
image, because a data file committed to the repository ships nothing unless
the image actually carries it.
"""

import argparse
import hashlib
import logging
import sys
from collections.abc import Callable
from functools import cache
from pathlib import Path

import httpx

from library.config import get_settings

logger = logging.getLogger(__name__)

MIN_LENGTH: int = 15
MAX_LENGTH: int = 64

COMMON_PASSWORDS_PATH: Path = Path(__file__).parent / "data" / "common-passwords.txt"
#: SHA-256 of the bundled list; ``verify_bundled_list`` and data/README.md agree.
COMMON_PASSWORDS_SHA256: str = "68782d6a4a19a4768d5f15dd66bd534e7a33055cc755411e33f16d18c50fdcce"

HIBP_RANGE_URL: str = "https://api.pwnedpasswords.com/range/"
HIBP_TIMEOUT_SECONDS: float = 2.0
_USER_AGENT: str = "library-password-policy"


def _read_list(path: Path) -> frozenset[str]:
    return frozenset(
        line.strip().casefold()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )


@cache
def _common_passwords() -> frozenset[str]:
    """The bundled list, case-folded; read once per process on first use."""
    return _read_list(COMMON_PASSWORDS_PATH)


def _is_common(password: str) -> bool:
    """On the list, or two list entries joined (``password`` + ``123456``)."""
    common = _common_passwords()
    folded = password.casefold()
    if folded in common:
        return True
    return any(folded[:cut] in common and folded[cut:] in common for cut in range(1, len(folded)))


def offline_problem(password: str) -> str | None:
    """Why the password fails the length or common-list rule, or ``None``."""
    length = len(password)
    if length < MIN_LENGTH:
        return (
            f"The password is too short: it has {length} characters and the minimum is "
            f"{MIN_LENGTH}. Choose a longer one; three or four unrelated words are long "
            "enough and easy to remember."
        )
    if length > MAX_LENGTH:
        return (
            f"The password is too long: it has {length} characters and the maximum is "
            f"{MAX_LENGTH}. Choose a shorter one."
        )
    if _is_common(password):
        return (
            "The password is too easy to guess: it is one of the most common passwords, "
            "or two of them joined together. Choose a different one."
        )
    return None


def _real_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=HIBP_TIMEOUT_SECONDS, headers={"User-Agent": _USER_AGENT})


#: Builds the HTTP client for the range API. Tests replace it (tests/conftest.py
#: installs one that fails on any request, so the suite never calls HIBP).
_new_client: Callable[[], httpx.AsyncClient] = _real_client


async def breach_count(password: str) -> int | None:
    """How many times HIBP has seen the password in breaches (0 if never), or
    ``None`` when the service could not answer. Logs why it could not."""
    # The range API is keyed on SHA-1; this is a lookup, not password storage.
    digest = hashlib.sha1(password.encode(), usedforsecurity=False).hexdigest().upper()
    prefix, suffix = digest[:5], digest[5:]
    try:
        async with _new_client() as client:
            response = await client.get(
                f"{HIBP_RANGE_URL}{prefix}", headers={"Add-Padding": "true"}
            )
        response.raise_for_status()
    except httpx.HTTPError as error:
        logger.warning(
            "password breach check skipped: Have I Been Pwned did not answer (%s: %s); "
            "the password was checked for length and the common list only",
            type(error).__name__,
            error,
        )
        return None
    for line in response.text.splitlines():
        candidate, _, count = line.strip().partition(":")
        if candidate == suffix:
            # Padding entries carry a count of 0, so they never read as a breach.
            return int(count) if count.isdigit() else 0
    return 0


async def password_problem(password: str) -> str | None:
    """Why the password may not be used, in words for the person choosing it,
    or ``None`` when it passes every check that could run."""
    problem = offline_problem(password)
    if problem is not None or not get_settings().password_breach_check:
        return problem
    count = await breach_count(password)
    if count:
        return (
            f"The password is not safe to use: it has appeared {count:,} times in known "
            "data breaches, so attackers try it early. Choose a different one."
        )
    return None


def verify_bundled_list(path: Path = COMMON_PASSWORDS_PATH) -> int:
    """Check the list at ``path`` is the pinned one; returns its entry count.

    Raises ``RuntimeError`` naming the file when it is missing or differs.
    """
    if not path.is_file():
        raise RuntimeError(f"common-password list missing: {path} is not a file")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != COMMON_PASSWORDS_SHA256:
        raise RuntimeError(
            f"common-password list at {path} has SHA-256 {digest}, expected "
            f"{COMMON_PASSWORDS_SHA256}; restore the file or update the pinned hash"
        )
    return len(_read_list(path))


def main(argv: list[str] | None = None) -> int:
    """``--check``: verify the bundled list; exit 1 with the reason if it is wrong."""
    parser = argparse.ArgumentParser(prog="python -m library.auth.password_policy")
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--path", type=Path, default=COMMON_PASSWORDS_PATH)
    args = parser.parse_args(argv)
    try:
        count = verify_bundled_list(args.path)
    except RuntimeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"common-password list ok: {count} passwords, SHA-256 {COMMON_PASSWORDS_SHA256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
