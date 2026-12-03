"""The password policy (library.auth.password_policy): length, common list, HIBP.

No test here reaches the network. The suite runs with
``LIBRARY_PASSWORD_BREACH_CHECK=false`` and with ``_new_client`` swapped for a
client that fails the test on any request (tests/conftest.py); the tests that
exercise the breach check install their own ``httpx.MockTransport``.
"""

import hashlib
import logging
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from library.auth import password_policy
from library.auth.password_policy import (
    COMMON_PASSWORDS_PATH,
    COMMON_PASSWORDS_SHA256,
    HIBP_TIMEOUT_SECONDS,
    MAX_LENGTH,
    MIN_LENGTH,
    offline_problem,
    password_problem,
    verify_bundled_list,
)
from library.config import get_settings

STRONG = "plum tractor quietly orbits"


def _sha1(password: str) -> str:
    return hashlib.sha1(password.encode()).hexdigest().upper()  # HIBP keys on SHA-1


def _hibp(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]
) -> list[httpx.Request]:
    """Turn the breach check on and answer HIBP with ``handler``; returns the requests."""
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    monkeypatch.setenv("LIBRARY_PASSWORD_BREACH_CHECK", "true")
    get_settings.cache_clear()
    monkeypatch.setattr(
        password_policy,
        "_new_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(record), timeout=HIBP_TIMEOUT_SECONDS
        ),
    )
    return seen


# --------------------------------------------------------------------- length


def test_minimum_and_maximum_are_owasp_without_mfa() -> None:
    assert (MIN_LENGTH, MAX_LENGTH) == (15, 64)


def test_too_short_says_how_long_it_is_and_what_the_minimum_is() -> None:
    problem = offline_problem("short-pass-14c")
    assert problem is not None
    assert "14 characters" in problem and "minimum is 15" in problem


def test_too_long_says_how_long_it_is_and_what_the_maximum_is() -> None:
    problem = offline_problem("word " * 13)  # 65 characters
    assert problem is not None
    assert "65 characters" in problem and "maximum is 64" in problem


def test_length_counts_characters_not_bytes() -> None:
    # 15 characters, 30 bytes in UTF-8: long enough.
    assert offline_problem("ééééééé ééééééé") is None


def test_no_composition_rules() -> None:
    assert offline_problem("all lowercase words here") is None
    assert offline_problem("UPPERCASE ONLY WORDS HERE") is None


# ---------------------------------------------------------------- common list


def test_common_password_refused_whatever_its_case() -> None:
    problem = offline_problem("FILMS+pic+galeries")  # on the list, 18 characters
    assert problem is not None
    assert "common" in problem


def test_two_common_passwords_joined_are_refused() -> None:
    for joined in ("passwordpassword", "qwertyuiop123456", "SunshineButterfly"):
        problem = offline_problem(joined)
        assert problem is not None, joined
        assert "joined" in problem


def test_a_passphrase_of_common_words_with_spaces_is_allowed() -> None:
    # Each word is on the list; the spaces make it four words, not two joined.
    assert offline_problem("correct horse battery staple") is None


def test_bundled_list_matches_its_pinned_checksum() -> None:
    digest = hashlib.sha256(COMMON_PASSWORDS_PATH.read_bytes()).hexdigest()
    assert digest == COMMON_PASSWORDS_SHA256
    assert verify_bundled_list() == 10_001


def test_check_fails_on_a_tampered_list(tmp_path: Path) -> None:
    """The compose-smoke gate goes red when the shipped file is not the pinned one."""
    tampered = tmp_path / "common-passwords.txt"
    tampered.write_bytes(COMMON_PASSWORDS_PATH.read_bytes() + b"extra\n")
    with pytest.raises(RuntimeError, match="SHA-256"):
        verify_bundled_list(tampered)
    assert password_policy.main(["--check", "--path", str(tampered)]) == 1


def test_check_fails_on_a_missing_list(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="missing"):
        verify_bundled_list(tmp_path / "absent.txt")
    assert password_policy.main(["--check", "--path", str(tmp_path / "absent.txt")]) == 1


def test_check_passes_on_the_shipped_list(capsys: pytest.CaptureFixture[str]) -> None:
    assert password_policy.main(["--check"]) == 0
    assert "10001 passwords" in capsys.readouterr().out


# ------------------------------------------------------------------------ HIBP


def test_the_suite_runs_with_the_breach_check_off() -> None:
    """Pin of the test environment (conftest): no test calls HIBP by accident."""
    assert get_settings().password_breach_check is False


def test_the_breach_check_defaults_on_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIBRARY_PASSWORD_BREACH_CHECK", raising=False)
    from library.config import Settings

    assert Settings().password_breach_check is True


async def test_breach_check_off_sends_nothing() -> None:
    # conftest's _new_client fails the test on any request.
    assert await password_problem(STRONG) is None


async def test_breached_password_refused_with_its_count(monkeypatch: pytest.MonkeyPatch) -> None:
    digest = _sha1(STRONG)
    body = f"0000000000000000000000000000000000A:0\r\n{digest[5:]}:4321\r\n"
    seen = _hibp(monkeypatch, lambda request: httpx.Response(200, text=body))
    problem = await password_problem(STRONG)
    assert problem is not None
    assert "4,321" in problem and "breach" in problem
    [request] = seen
    # k-anonymity: only the five-character prefix travels, never the password
    # or the rest of its hash; padding is asked for.
    assert request.url.path == f"/range/{digest[:5]}"
    assert digest[5:] not in str(request.url)
    assert STRONG not in str(request.url)
    assert request.headers["Add-Padding"] == "true"


async def test_padding_entries_are_not_breaches(monkeypatch: pytest.MonkeyPatch) -> None:
    digest = _sha1(STRONG)
    # HIBP pads with fake suffixes whose count is 0; one may even collide.
    body = f"{digest[5:]}:0\r\nFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF:12\r\n"
    _hibp(monkeypatch, lambda request: httpx.Response(200, text=body))
    assert await password_problem(STRONG) is None


async def test_unreachable_service_fails_open_with_a_log_line(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    _hibp(monkeypatch, down)
    with caplog.at_level(logging.WARNING, logger="library.auth.password_policy"):
        assert await password_problem(STRONG) is None
    [record] = [r for r in caplog.records if "password breach check skipped" in r.message]
    assert "ConnectTimeout" in record.message
    assert STRONG not in record.message


async def test_error_status_fails_open_with_a_log_line(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _hibp(monkeypatch, lambda request: httpx.Response(503, text="busy"))
    with caplog.at_level(logging.WARNING, logger="library.auth.password_policy"):
        assert await password_problem(STRONG) is None
    assert any("503" in r.message for r in caplog.records)


async def test_offline_problems_are_reported_without_asking_hibp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _hibp(monkeypatch, lambda request: httpx.Response(200, text=""))
    assert await password_problem("too-short") is not None
    assert seen == []


def test_the_real_client_times_out_after_two_seconds() -> None:
    client = password_policy._real_client()
    assert client.timeout == httpx.Timeout(HIBP_TIMEOUT_SECONDS)
    assert HIBP_TIMEOUT_SECONDS == 2.0
