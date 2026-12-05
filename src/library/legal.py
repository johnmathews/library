"""The operator's terms of use and privacy notice (docs/accounts.md §1.8).

The operator writes both as Markdown files and points ``LIBRARY_TERMS_PATH``
and ``LIBRARY_PRIVACY_PATH`` at them. ``GET /api/legal/terms`` and
``GET /api/legal/privacy`` serve them to anyone, whether or not signup is on.
Both carry one version, ``LIBRARY_SIGNUP_TERMS_VERSION``: a signup accepts the
two together, and records that version.

A file is read on every request, so editing it needs no restart; a page whose
file or version is not set, or cannot be read, does not exist (404).

Both pages are optional: the owner decided on 2026-12-05 that signup may open
without them (ADR 0001). With none of the three settings set, signup asks for
no acceptance. With any one set, signup cannot be turned on until both pages
load (``accounts.signup.legal_refusals``), so a half-finished setup refuses
rather than opening signup without the terms it meant to have.
"""

import logging
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from library.config import Settings

logger = logging.getLogger(__name__)

#: The largest legal page served, in bytes: a notice, not a book.
MAX_BYTES: int = 256 * 1024


class LegalPage(StrEnum):
    """The two pages, by the name in their URL."""

    TERMS = "terms"
    PRIVACY = "privacy"


@dataclass(frozen=True)
class LegalText:
    """A page as served: its version and its Markdown."""

    version: str
    markdown: str


def path_of(page: LegalPage, settings: Settings) -> Path | None:
    """Where ``page``'s file is, or ``None`` when it is not set."""
    return settings.terms_path if page is LegalPage.TERMS else settings.privacy_path


def load(page: LegalPage, settings: Settings) -> LegalText | None:
    """``page``'s text, or ``None`` when its file or the version is not set or unreadable."""
    path = path_of(page, settings)
    version = settings.signup_terms_version
    if path is None or not version:
        return None
    try:
        if path.stat().st_size > MAX_BYTES:
            logger.error("legal: the %s page is larger than %s bytes", page, MAX_BYTES)
            return None
        markdown = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        logger.error("legal: the %s page cannot be read (%s)", page, type(error).__name__)
        return None
    if not markdown.strip():
        logger.error("legal: the %s page is empty", page)
        return None
    return LegalText(version=version, markdown=markdown)
