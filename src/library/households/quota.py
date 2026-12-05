"""Each household's storage quota: how much it may keep, and how much it does.

A household may hold at most so many bytes of originals and so many documents
(W30, docs/admin.md §1.1.7). The instance's defaults are the settings
``LIBRARY_HOUSEHOLD_STORAGE_QUOTA_BYTES`` and
``LIBRARY_HOUSEHOLD_DOCUMENT_QUOTA``; the operator overrides either for one
household (``households.storage_quota_bytes`` and ``document_quota``), and
``0``, in a setting or an override, means no limit.

What counts: every document row of the household, the ones in the trash
included, because their files stay on disk until they are purged. The size of
a document is its stored original (``documents.size_bytes``), not its derived
files. Notes count as documents. A household's exports do not count, so a
household at its limit can still export its data to leave.

``ingest_file`` and the notes check :func:`refusal` before they store a new
file (a duplicate stores nothing and is never refused), and the email poll
before it reads a message's attachments. Two uploads at once may both pass and
go over the limit by one file each; the next is refused.
"""

from dataclasses import dataclass

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from library.config import Settings
from library.models import Document, Household


@dataclass(frozen=True, slots=True)
class StorageQuota:
    """A household's limits. ``0`` is no limit; ``*_is_default``: from the settings."""

    max_bytes: int
    max_documents: int
    bytes_is_default: bool
    documents_is_default: bool


@dataclass(frozen=True, slots=True)
class StorageUse:
    """What a household holds: bytes of originals and documents, the trash included."""

    bytes: int
    documents: int


def readable_size(size: int) -> str:
    """Bytes as people read them: ``830 bytes``, ``4.2 MB``, ``1.5 GB`` (powers of 1000)."""
    if size < 1000:
        return f"{size} bytes"
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    raise AssertionError("unreachable")


def _refusal_text(use: StorageUse, quota: StorageQuota, documents_full: bool) -> str:
    if documents_full:
        full = f"{use.documents} of {quota.max_documents} documents"
    else:
        full = f"{readable_size(use.bytes)} of {readable_size(quota.max_bytes)} used"
    return (
        f"This household's storage is full ({full}). Documents in the trash count until "
        "they are deleted from it: delete some for good, or ask the operator to raise the limit."
    )


def quota_from(
    settings: Settings, own_bytes: int | None, own_documents: int | None
) -> StorageQuota:
    """The household's quota from its own overrides, each ``None`` for the default."""
    return StorageQuota(
        max_bytes=settings.household_storage_quota_bytes if own_bytes is None else own_bytes,
        max_documents=(
            settings.household_document_quota if own_documents is None else own_documents
        ),
        bytes_is_default=own_bytes is None,
        documents_is_default=own_documents is None,
    )


async def household_quota(
    session: AsyncSession, household_id: int, settings: Settings
) -> StorageQuota:
    """The household's quota: its overrides, else the instance's defaults."""
    row = (
        await session.execute(
            select(Household.storage_quota_bytes, Household.document_quota).where(
                Household.id == household_id
            )
        )
    ).one_or_none()
    own_bytes, own_documents = (None, None) if row is None else (row[0], row[1])
    return quota_from(settings, own_bytes, own_documents)


async def storage_use(session: AsyncSession, household_id: int) -> StorageUse:
    """The household's bytes and documents, the trash included.

    A document stored before ``size_bytes`` existed and not yet backfilled
    (``library storage backfill-sizes``) counts as 0 bytes.
    """
    used_bytes, documents = (
        await session.execute(
            select(func.coalesce(func.sum(Document.size_bytes), 0), func.count(Document.id)).where(
                Document.household_id == household_id
            )
        )
    ).one()
    return StorageUse(bytes=int(used_bytes), documents=int(documents))


async def refusal(
    session: AsyncSession,
    household_id: int,
    settings: Settings,
    *,
    incoming_bytes: int,
    incoming_documents: int = 1,
) -> str | None:
    """Why adding this much would take the household past its quota, or ``None``.

    Bytes first: a household full on both counts is told about its bytes.
    """
    quota = await household_quota(session, household_id, settings)
    if not quota.max_bytes and not quota.max_documents:
        return None
    use = await storage_use(session, household_id)
    if quota.max_bytes and use.bytes + incoming_bytes > quota.max_bytes:
        return _refusal_text(use, quota, documents_full=False)
    if quota.max_documents and use.documents + incoming_documents > quota.max_documents:
        return _refusal_text(use, quota, documents_full=True)
    return None


#: Every household's totals, through the function migration 0083 adds: the
#: app role sees only its own household's documents.
_STORAGE_BY_HOUSEHOLD = text(
    "SELECT household_id, used_bytes, documents FROM public.document_storage_by_household()"
)


async def storage_by_household(session: AsyncSession) -> dict[int, StorageUse]:
    """Each household's bytes and documents, for the operator, on any role.

    Reads ``document_storage_by_household()`` (migration 0083), which returns
    totals only. A household that holds nothing is absent.
    """
    return {
        int(household_id): StorageUse(bytes=int(size), documents=int(count))
        for household_id, size, count in (await session.execute(_STORAGE_BY_HOUSEHOLD)).all()
    }


async def operator_storage_use(session: AsyncSession, household_id: int) -> StorageUse:
    """One household's use, for the operator, who usually works in another household."""
    return (await storage_by_household(session)).get(household_id, StorageUse(bytes=0, documents=0))


async def instance_storage(
    session: AsyncSession, settings: Settings
) -> list[tuple[int, str, StorageUse, StorageQuota]]:
    """Every household's storage and limits, by id, for the operator, on any role."""
    used = await storage_by_household(session)
    households = (
        await session.execute(
            select(
                Household.id,
                Household.name,
                Household.storage_quota_bytes,
                Household.document_quota,
            ).order_by(Household.id)
        )
    ).all()
    return [
        (
            int(household_id),
            name,
            used.get(int(household_id), StorageUse(bytes=0, documents=0)),
            quota_from(settings, own_bytes, own_documents),
        )
        for household_id, name, own_bytes, own_documents in households
    ]
