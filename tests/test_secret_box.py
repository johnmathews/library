"""Encrypting a household's secrets with ``LIBRARY_SECRET_KEY`` (library.secret_box)."""

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from library import secret_box
from library.config import Settings


def _settings(**overrides: object) -> Settings:
    return Settings(
        _env_file=None, database_url="postgresql+asyncpg://u:p@localhost/db", **overrides
    )


def test_a_secret_round_trips_and_is_not_stored_as_written() -> None:
    settings = _settings(secret_key=Fernet.generate_key().decode())
    ciphertext = secret_box.encrypt(settings, "fixture-password")
    assert "fixture-password" not in ciphertext
    assert secret_box.decrypt(settings, ciphertext) == "fixture-password"


def test_another_key_reads_nothing(caplog: pytest.LogCaptureFixture) -> None:
    secret = "fixture-secret-7d1c"
    ciphertext = secret_box.encrypt(_settings(secret_key=Fernet.generate_key().decode()), secret)
    other = _settings(secret_key=Fernet.generate_key().decode())
    assert secret_box.decrypt(other, ciphertext) is None
    assert "not made with this LIBRARY_SECRET_KEY" in caplog.text
    assert secret not in caplog.text and ciphertext not in caplog.text


def test_without_a_key_nothing_is_encrypted_or_read() -> None:
    ciphertext = secret_box.encrypt(_settings(secret_key=Fernet.generate_key().decode()), "pw")
    keyless = _settings()
    with pytest.raises(secret_box.SecretKeyMissing, match="LIBRARY_SECRET_KEY is not set"):
        secret_box.encrypt(keyless, "pw")
    assert secret_box.decrypt(keyless, ciphertext) is None


@pytest.mark.parametrize("value", ["", "  "])
def test_an_empty_key_is_no_key(value: str) -> None:
    assert _settings(secret_key=value).secret_key is None


def test_a_key_that_is_not_a_fernet_key_stops_the_start() -> None:
    with pytest.raises(ValidationError, match="library secret-key"):
        _settings(secret_key="not-a-key")


def test_a_mistyped_key_is_not_written_into_the_start_up_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A key one character off the real one must not reach the boot log."""
    real = secret_box.new_key()
    mistyped = real[:10] + ("A" if real[10] != "A" else "B") + real[11:-1] + "!"
    monkeypatch.setenv("LIBRARY_SECRET_KEY", mistyped)
    monkeypatch.setenv("LIBRARY_DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

    with pytest.raises(ValidationError) as raised:
        Settings(_env_file=None)

    rendered = f"{raised.value}\n{raised.value!r}"
    assert "library secret-key" in rendered
    assert mistyped not in rendered
    assert real[:10] not in rendered


def test_a_new_key_is_a_working_key() -> None:
    settings = _settings(secret_key=secret_box.new_key())
    assert secret_box.decrypt(settings, secret_box.encrypt(settings, "pw")) == "pw"
