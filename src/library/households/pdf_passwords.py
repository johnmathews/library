"""Each household's own PDF passwords (migration 0059, docs/ingestion.md).

Ingest tries these on an encrypted PDF before it stores it
(``library.pdf_unlock.unlock_pdf``). They are the household's: an upload is
tried only with the passwords of the household it is filed into, so one
household's password never opens another's document.

They are stored encrypted (``library.secret_box``) and never read back out of
the API: a household admin replaces the whole list, and sees only how many
there are.

``LIBRARY_PDF_UNLOCK_PASSWORDS``, the instance-wide list from before, still
counts for one release, for the operator's household alone (household 1),
after its own. ``library household import-pdf-passwords --household 1`` moves
it into the table, after which the environment variable can go.
"""

from collections.abc import Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from library import secret_box
from library.config import Settings
from library.models import HouseholdPdfPassword
from library.tenancy import lock_in_household

#: The household the instance-wide list belonged to: the operator's (0046).
ENV_LIST_HOUSEHOLD_ID: int = 1

#: ``pg_advisory_xact_lock(PASSWORDS_LOCK_KEY, household)``: two admins saving
#: at once take turns, rather than collide on ``(household_id, position)``.
PASSWORDS_LOCK_KEY: int = 0x4C49_4250  # "LIBP"

#: At most this many passwords per household, each at most this long.
MAX_PASSWORDS: int = 50
MAX_LENGTH: int = 256


class StoredPasswordUnreadable(RuntimeError):
    """A stored password does not decrypt with this key, so the list is left alone."""

    def __init__(self, household_id: int) -> None:
        super().__init__(
            f"household {household_id} has a stored PDF password that LIBRARY_SECRET_KEY "
            "does not decrypt (it was stored under another key). Nothing was changed: set "
            "the key it was stored with, or have a household admin set the list again."
        )


async def stored_passwords(
    session: AsyncSession, household_id: int, settings: Settings
) -> list[str]:
    """The household's own passwords, decrypted, in the order to try them.

    One that cannot be decrypted (no key, or another key) is left out.
    """
    rows = await session.scalars(
        select(HouseholdPdfPassword.ciphertext)
        .where(HouseholdPdfPassword.household_id == household_id)
        .order_by(HouseholdPdfPassword.position)
    )
    passwords = [secret_box.decrypt(settings, ciphertext) for ciphertext in rows]
    return [password for password in passwords if password is not None]


async def passwords_for(session: AsyncSession, household_id: int, settings: Settings) -> list[str]:
    """Every password to try on ``household_id``'s upload, in order.

    Its own, then, for household 1 alone, the env list from before.

    Explicit about the household rather than left to row-level security: the
    mail poll and the operator's commands run on the system role, which sees
    every household's rows.
    """
    passwords = await stored_passwords(session, household_id, settings)
    # TODO(after the first release with per-household passwords): drop this
    # fallback and LIBRARY_PDF_UNLOCK_PASSWORDS once household 1 has imported it.
    if household_id == ENV_LIST_HOUSEHOLD_ID:
        passwords += [p for p in settings.pdf_unlock_passwords if p not in passwords]
    return passwords


async def count_passwords(session: AsyncSession, household_id: int) -> int:
    """How many passwords the household has stored."""
    count = await session.scalar(
        select(func.count())
        .select_from(HouseholdPdfPassword)
        .where(HouseholdPdfPassword.household_id == household_id)
    )
    return int(count or 0)


async def replace_passwords(
    session: AsyncSession, household_id: int, passwords: Sequence[str], settings: Settings
) -> int:
    """Make ``passwords`` the household's whole list, in this order; return how many.

    Every password is encrypted before anything is deleted, so a missing key
    (``secret_box.SecretKeyMissing``) leaves the old list as it was. A
    password given twice is stored once. Two replacements of one household's
    list run one after the other; the later one wins. The caller commits.
    """
    unique = list(dict.fromkeys(passwords))
    ciphertexts = [secret_box.encrypt(settings, password) for password in unique]
    await lock_in_household(session, PASSWORDS_LOCK_KEY, household_id=household_id)
    await session.execute(
        delete(HouseholdPdfPassword).where(HouseholdPdfPassword.household_id == household_id)
    )
    session.add_all(
        HouseholdPdfPassword(household_id=household_id, ciphertext=ciphertext, position=position)
        for position, ciphertext in enumerate(ciphertexts)
    )
    await session.flush()
    return len(ciphertexts)


async def import_env_passwords(
    session: AsyncSession, household_id: int, settings: Settings
) -> tuple[int, int]:
    """Add the env list to the household's own, after it; return (added, total).

    A password the household has already is not added again. The caller commits.
    """
    if settings.secret_key is None:
        raise secret_box.SecretKeyMissing()
    current = await stored_passwords(session, household_id, settings)
    if len(current) < await count_passwords(session, household_id):
        # Rewriting the list would drop the passwords this key cannot read.
        raise StoredPasswordUnreadable(household_id)
    added = [p for p in settings.pdf_unlock_passwords if p not in current]
    total = await replace_passwords(session, household_id, [*current, *added], settings)
    return len(added), total
