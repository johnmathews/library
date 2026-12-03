"""Encrypting the few secrets Library keeps for a household.

One key, ``LIBRARY_SECRET_KEY``: a Fernet key (32 random bytes, URL-safe
base64), made with ``library secret-key``. Fernet is AES-128 in CBC mode with
an HMAC-SHA256 tag, so a ciphertext that was altered, or made with another key,
does not decrypt at all rather than decrypting to something else.

The key lives in the environment and the ciphertexts in the database, so a
copy of the database alone (a dump, a backup) does not give the secrets away.
Without the key nothing can be encrypted or read: the callers say so and go on
without the secrets rather than fail the work they are part of.
"""

import logging

from cryptography.fernet import Fernet, InvalidToken

from library.config import Settings

logger = logging.getLogger(__name__)


class SecretKeyMissing(RuntimeError):
    """``LIBRARY_SECRET_KEY`` is not set, so no secret can be stored."""

    def __init__(self) -> None:
        super().__init__(
            "Library cannot store this secret: LIBRARY_SECRET_KEY is not set. The "
            "operator makes one with `library secret-key` and sets it in the server's "
            "environment."
        )


def _fernet(settings: Settings) -> Fernet | None:
    if settings.secret_key is None:
        return None
    return Fernet(settings.secret_key.get_secret_value().encode())


def encrypt(settings: Settings, plaintext: str) -> str:
    """``plaintext`` encrypted with the instance's key; raises :class:`SecretKeyMissing`."""
    fernet = _fernet(settings)
    if fernet is None:
        raise SecretKeyMissing()
    return fernet.encrypt(plaintext.encode()).decode()


def decrypt(settings: Settings, ciphertext: str) -> str | None:
    """The plaintext, or ``None`` when there is no key or this key did not make it.

    ``None`` is logged, never raised: a password that cannot be read is one
    fewer to try, not a failed upload.
    """
    fernet = _fernet(settings)
    if fernet is None:
        logger.warning("a stored secret was not read: LIBRARY_SECRET_KEY is not set")
        return None
    try:
        return fernet.decrypt(ciphertext.encode()).decode()
    except InvalidToken:
        logger.warning("a stored secret was not read: it was not made with this LIBRARY_SECRET_KEY")
        return None


def new_key() -> str:
    """A fresh key, for ``library secret-key``."""
    return Fernet.generate_key().decode()
