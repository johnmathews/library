"""The operator's commands for mail-in: a household's address, and the env allowlist moved (W27).

``library household email-token`` prints a household's address, makes a new one
(``--rotate``) or keeps one in use before households (``--adopt``). ``library
household import-email-senders`` adds ``LIBRARY_EMAIL_ALLOWED_SENDERS`` to one
household's own list.
"""

import re
import uuid
from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet

from library.cli import app
from library.config import get_settings
from library.email_routing import TOKEN_LENGTH, token_hash
from tests.test_cli import cli_data_dir, cli_database_url, runner  # noqa: F401  (fixtures)
from tests.test_tenancy_context import execute

pytestmark = pytest.mark.integration

ADDRESS = re.compile(rf"household 1: dropbox\+([a-z2-7]{{{TOKEN_LENGTH}}})@example\.com")


def _clear(database_url: str) -> None:
    for table in ("household_email_tokens", "household_email_senders"):
        execute(database_url, f"DELETE FROM {table} WHERE household_id = 1")


@pytest.fixture
def mail_in(
    cli_database_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[str]:
    """Household 1 with no address and no senders; the dropbox and the key set."""
    monkeypatch.setenv("LIBRARY_EMAIL_ADDRESS", "dropbox@example.com")
    monkeypatch.setenv("LIBRARY_SECRET_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    _clear(cli_database_url)
    yield cli_database_url
    _clear(cli_database_url)
    get_settings.cache_clear()


def _states(database_url: str) -> list[tuple[str, str]]:
    rows = execute(
        database_url,
        "SELECT token_hash, state FROM household_email_tokens WHERE household_id = 1 ORDER BY id",
    )
    return [(str(h), str(s)) for h, s in rows]


def test_it_prints_the_address_and_makes_one_only_once(mail_in: str) -> None:
    first = runner.invoke(app, ["household", "email-token", "--household", "1"])
    again = runner.invoke(app, ["household", "email-token", "--household", "1"])

    assert first.exit_code == 0, first.output
    match = ADDRESS.search(first.output)
    assert match is not None, first.output
    assert again.output == first.output
    assert _states(mail_in) == [(token_hash(match.group(1)), "active")]


def test_rotating_prints_the_new_address_and_when_the_old_one_stops(mail_in: str) -> None:
    old = runner.invoke(app, ["household", "email-token", "--household", "1"]).output

    rotated = runner.invoke(app, ["household", "email-token", "--household", "1", "--rotate"])

    assert rotated.exit_code == 0, rotated.output
    assert ADDRESS.search(rotated.output)
    assert rotated.output.splitlines()[0] != old.strip()
    assert "its previous address works until " in rotated.output
    assert [state for _, state in _states(mail_in)] == ["grace", "active"]


def test_adopting_keeps_the_address_in_use_before_households(mail_in: str) -> None:
    runner.invoke(app, ["household", "email-token", "--household", "1"])

    adopted = runner.invoke(
        app, ["household", "email-token", "--household", "1", "--adopt", "Fixture.Tag-1"]
    )
    readopted = runner.invoke(
        app, ["household", "email-token", "--household", "1", "--adopt", "fixture.tag-1"]
    )

    assert adopted.exit_code == 0, adopted.output
    assert "household 1: dropbox+fixture.tag-1@example.com" in adopted.output
    assert readopted.exit_code == 0, readopted.output
    states = _states(mail_in)
    assert (token_hash("fixture.tag-1"), "active") in states
    assert [state for _, state in states].count("active") == 1


def test_a_tag_another_household_holds_is_not_adopted(mail_in: str) -> None:
    [(other,)] = execute(
        mail_in,
        "INSERT INTO households (name) VALUES (:n) RETURNING id",
        n=f"Other {uuid.uuid4().hex[:8]}",
    )
    try:
        taken = runner.invoke(
            app, ["household", "email-token", "--household", str(other), "--adopt", "shared-tag"]
        )
        refused = runner.invoke(
            app, ["household", "email-token", "--household", "1", "--adopt", "shared-tag"]
        )
    finally:
        execute(mail_in, "DELETE FROM household_email_tokens WHERE household_id = :h", h=other)
        execute(mail_in, "DELETE FROM households WHERE id = :h", h=other)

    assert taken.exit_code == 0, taken.output
    assert refused.exit_code == 1
    assert f"that tag is household {other}'s address" in refused.output
    assert _states(mail_in) == []


@pytest.mark.parametrize("tag", ["", "has space", "-leading", "x" * 65, "a+b"])
def test_a_tag_no_address_can_have_is_refused(mail_in: str, tag: str) -> None:
    result = runner.invoke(app, ["household", "email-token", "--household", "1", "--adopt", tag])

    assert result.exit_code == 1
    assert "a tag to adopt is 1 to 64" in result.output
    assert _states(mail_in) == []


def test_it_needs_the_dropbox_and_the_key(
    cli_database_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LIBRARY_EMAIL_ADDRESS", raising=False)
    get_settings.cache_clear()
    no_dropbox = runner.invoke(app, ["household", "email-token", "--household", "1"])
    monkeypatch.setenv("LIBRARY_EMAIL_ADDRESS", "dropbox@example.com")
    monkeypatch.setenv("LIBRARY_SECRET_KEY", "")
    get_settings.cache_clear()
    no_key = runner.invoke(app, ["household", "email-token", "--household", "1"])
    get_settings.cache_clear()

    assert (no_dropbox.exit_code, no_key.exit_code) == (1, 1)
    assert "LIBRARY_EMAIL_ADDRESS is not set" in no_dropbox.output
    assert "LIBRARY_SECRET_KEY is not set" in no_key.output


def test_the_env_allowlist_moves_into_one_household(
    mail_in: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBRARY_EMAIL_ALLOWED_SENDERS", "Legacy@Example.org,kept@example.org")
    get_settings.cache_clear()
    execute(
        mail_in,
        "INSERT INTO household_email_senders (household_id, address) "
        "VALUES (1, 'kept@example.org')",
    )

    moved = runner.invoke(app, ["household", "import-email-senders", "--household", "1"])
    again = runner.invoke(app, ["household", "import-email-senders", "--household", "1"])

    assert moved.exit_code == 0, moved.output
    assert "added 1 of 2 sender(s) to household 1; it has 2" in moved.output
    assert "added 0 of 2" in again.output
    rows = execute(
        mail_in,
        "SELECT address FROM household_email_senders WHERE household_id = 1 ORDER BY address",
    )
    assert [str(row[0]) for row in rows] == ["kept@example.org", "legacy@example.org"]
