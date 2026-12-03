"""Reads and writes over the facet vocabulary. No LLM, no network.

The vocabulary belongs to a household: every read and write here names the
household the session works in (:func:`~library.tenancy.household_of`), and
every row it creates carries it. Facet keys are unique within a household
only, so two households may each have a ``category`` facet, each its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from library.models import DocumentLabel, Facet, FacetValue, FacetValueAlias
from library.tenancy import get_in_household, household_of


class UnknownFacetError(ValueError):
    """Raised when a facet key is not in the vocabulary."""


class UnknownValueError(ValueError):
    """Raised when a value key is not in the named facet.

    This is the closed-set guarantee's enforcement point: callers cannot create
    a value by naming one, only by going through ``create_value``.
    """


@dataclass(frozen=True, slots=True)
class VocabularyValue:
    id: int
    key: str
    label: str
    parent_id: int | None
    aliases: tuple[str, ...]
    #: A stored override; None means "derive a palette slot from `key`".
    colour: str | None = None


@dataclass(frozen=True, slots=True)
class VocabularyFacet:
    id: int
    key: str
    label: str
    ordinal: int
    values: tuple[VocabularyValue, ...]

    def value(self, key: str) -> VocabularyValue | None:
        return next((v for v in self.values if v.key == key), None)


async def load_vocabulary(session: AsyncSession) -> tuple[VocabularyFacet, ...]:
    """The household's whole vocabulary, ordered by facet then value ordinal then key.

    Loaded whole rather than per-facet: it is a few dozen rows, it is needed in
    full by both the labelling prompt and the API, and one query beats N.
    """
    household = household_of(session)
    facet_rows = (
        await session.execute(
            select(Facet).where(Facet.household_id == household).order_by(Facet.ordinal, Facet.key)
        )
    ).scalars()
    value_rows = (
        await session.execute(
            select(FacetValue)
            .where(FacetValue.household_id == household)
            .order_by(FacetValue.ordinal, FacetValue.key)
        )
    ).scalars()
    alias_rows = (
        await session.execute(
            select(FacetValueAlias).where(FacetValueAlias.household_id == household)
        )
    ).scalars()

    aliases: dict[int, list[str]] = {}
    for row in alias_rows:
        aliases.setdefault(row.facet_value_id, []).append(row.alias)

    by_facet: dict[int, list[VocabularyValue]] = {}
    for value in value_rows:
        by_facet.setdefault(value.facet_id, []).append(
            VocabularyValue(
                id=value.id,
                key=value.key,
                label=value.label,
                parent_id=value.parent_id,
                aliases=tuple(sorted(aliases.get(value.id, ()))),
                colour=value.colour,
            )
        )
    return tuple(
        VocabularyFacet(
            id=facet.id,
            key=facet.key,
            label=facet.label,
            ordinal=facet.ordinal,
            values=tuple(by_facet.get(facet.id, ())),
        )
        for facet in facet_rows
    )


async def _resolve(
    session: AsyncSession, facet_key: str, value_key: str | None
) -> tuple[int, int | None]:
    """``(facet_id, value_id)`` in the household; ``value_id`` is None when ``value_key`` is.

    Another household's facet or value of the same key is unknown here.
    """
    household = household_of(session)
    facet_id = (
        await session.execute(
            select(Facet.id).where(Facet.household_id == household, Facet.key == facet_key)
        )
    ).scalar_one_or_none()
    if facet_id is None:
        raise UnknownFacetError(facet_key)
    if value_key is None:
        return facet_id, None
    value_id = (
        await session.execute(
            select(FacetValue.id).where(
                FacetValue.household_id == household,
                FacetValue.facet_id == facet_id,
                FacetValue.key == value_key,
            )
        )
    ).scalar_one_or_none()
    if value_id is None:
        raise UnknownValueError(f"{facet_key}={value_key}")
    return facet_id, value_id


async def document_labels(session: AsyncSession, document_id: int) -> dict[str, str]:
    """``{facet_key: value_key}`` for one document. Absent facets are absent keys."""
    rows = await session.execute(
        select(Facet.key, FacetValue.key)
        .join(DocumentLabel, DocumentLabel.facet_id == Facet.id)
        .join(FacetValue, FacetValue.id == DocumentLabel.facet_value_id)
        .where(
            DocumentLabel.household_id == household_of(session),
            DocumentLabel.document_id == document_id,
        )
    )
    return dict(rows.tuples().all())


async def set_document_label(
    session: AsyncSession, document_id: int, facet_key: str, value_key: str | None
) -> None:
    """Set (or, with ``value_key=None``, clear) one document's value for one facet.

    An upsert rather than delete-then-insert: the composite primary key means a
    second value for the same facet is a conflict, not a second row, so the
    at-most-one rule is upheld by the database whichever path callers take.
    """
    household = household_of(session)
    facet_id, value_id = await _resolve(session, facet_key, value_key)
    if value_id is None:
        await session.execute(
            delete(DocumentLabel).where(
                DocumentLabel.household_id == household,
                DocumentLabel.document_id == document_id,
                DocumentLabel.facet_id == facet_id,
            )
        )
        return
    statement = (
        pg_insert(DocumentLabel)
        .values(
            household_id=household,
            document_id=document_id,
            facet_id=facet_id,
            facet_value_id=value_id,
        )
        .on_conflict_do_update(
            index_elements=["document_id", "facet_id"], set_={"facet_value_id": value_id}
        )
    )
    await session.execute(statement)


class ValueInUseError(ValueError):
    """Raised when deleting a facet value that documents still carry."""


class MergeIntoSelfError(ValueError):
    """Raised when a merge names the same value on both sides.

    Not a no-op: without the guard the copy-then-delete below re-points the
    value's aliases onto its own id, deletes them, and then deletes the row —
    silently destroying the value and every alias it had (or, if any document
    carries it, failing the FK check as an unhandled IntegrityError).
    """


async def create_facet(session: AsyncSession, key: str, label: str, ordinal: int = 0) -> int:
    facet = Facet(household_id=household_of(session), key=key, label=label, ordinal=ordinal)
    session.add(facet)
    await session.flush()
    return facet.id


async def create_value(session: AsyncSession, facet_key: str, key: str, label: str) -> int:
    facet_id, _ = await _resolve(session, facet_key, None)
    ordinal = (
        await session.execute(
            select(func.coalesce(func.max(FacetValue.ordinal), -1) + 1).where(
                FacetValue.household_id == household_of(session),
                FacetValue.facet_id == facet_id,
            )
        )
    ).scalar_one()
    value = FacetValue(
        household_id=household_of(session),
        facet_id=facet_id,
        key=key,
        label=label,
        ordinal=ordinal,
    )
    session.add(value)
    await session.flush()
    return value.id


async def rename_value(session: AsyncSession, facet_key: str, key: str, label: str) -> None:
    """Change a value's display label. Free: labels reference the id, not the text."""
    _, value_id = await _resolve(session, facet_key, key)
    await session.execute(
        update(FacetValue)
        .where(FacetValue.household_id == household_of(session), FacetValue.id == value_id)
        .values(label=label)
    )


async def set_value_colour(
    session: AsyncSession, facet_key: str, value_key: str, colour: str | None
) -> None:
    """Set or clear a value's stored colour. `None` clears it, returning the
    value to the derived palette slot (spec §2.5)."""
    _facet_id, value_id = await _resolve(session, facet_key, value_key)
    await session.execute(
        update(FacetValue)
        .where(FacetValue.household_id == household_of(session), FacetValue.id == value_id)
        .values(colour=colour)
    )


async def get_value(session: AsyncSession, facet_key: str, value_key: str) -> VocabularyValue:
    """One value, with its aliases and colour. Raises like `rename_value` does."""
    _facet_id, value_id = await _resolve(session, facet_key, value_key)
    assert value_id is not None  # _resolve raises for an unknown value_key
    row = await get_in_household(session, FacetValue, value_id)
    assert row is not None  # _resolve just found it in this transaction
    aliases = (
        (
            await session.execute(
                select(FacetValueAlias.alias).where(
                    FacetValueAlias.household_id == row.household_id,
                    FacetValueAlias.facet_value_id == value_id,
                )
            )
        )
        .scalars()
        .all()
    )
    return VocabularyValue(
        id=row.id,
        key=row.key,
        label=row.label,
        parent_id=row.parent_id,
        aliases=tuple(aliases),
        colour=row.colour,
    )


async def add_alias(session: AsyncSession, facet_key: str, key: str, alias: str) -> None:
    _, value_id = await _resolve(session, facet_key, key)
    await session.execute(
        pg_insert(FacetValueAlias)
        .values(household_id=household_of(session), facet_value_id=value_id, alias=alias)
        .on_conflict_do_nothing()
    )


async def merge_values(session: AsyncSession, facet_key: str, from_key: str, into_key: str) -> int:
    """Fold ``from_key`` into ``into_key``. Returns the number of labels moved.

    No primary-key conflict is possible: the key is ``(document_id, facet_id)``
    and this changes only ``facet_value_id``, which is not part of it.
    ``from_key`` survives as an alias of the target so a future labelling pass
    still recognises the old surface form.

    Raises ``MergeIntoSelfError`` when both sides name the same value: it is a
    caller mistake, and the copy-then-delete below would otherwise delete the
    value and its aliases outright.
    """
    household = household_of(session)
    facet_id, from_id = await _resolve(session, facet_key, from_key)
    _, into_id = await _resolve(session, facet_key, into_key)
    if from_id == into_id:
        raise MergeIntoSelfError(f"{facet_key}={from_key} cannot be merged into itself")

    # `AsyncSession.execute` is typed as returning `Result`, which has no
    # `rowcount`; this is a plain UPDATE, so the runtime object is a
    # `CursorResult`. Narrowed rather than ignored so the attribute stays checked.
    moved = cast(
        CursorResult[Any],
        await session.execute(
            update(DocumentLabel)
            .where(
                DocumentLabel.household_id == household,
                DocumentLabel.facet_id == facet_id,
                DocumentLabel.facet_value_id == from_id,
            )
            .values(facet_value_id=into_id)
        ),
    ).rowcount

    await session.execute(
        pg_insert(FacetValueAlias)
        .values(household_id=household, facet_value_id=into_id, alias=from_key)
        .on_conflict_do_nothing()
    )
    # Re-point the old value's aliases onto the target. Copy-then-delete rather
    # than UPDATE: facet_value_aliases' primary key is (facet_value_id, alias),
    # and the two values may already share an alias — which is likeliest for
    # exactly the pairs a user wants to merge. ON CONFLICT DO NOTHING keeps the
    # target's existing row in that case.
    await session.execute(
        pg_insert(FacetValueAlias)
        .from_select(
            ["household_id", "facet_value_id", "alias"],
            select(literal(household), literal(into_id), FacetValueAlias.alias).where(
                FacetValueAlias.household_id == household,
                FacetValueAlias.facet_value_id == from_id,
            ),
        )
        .on_conflict_do_nothing()
    )
    await session.execute(
        delete(FacetValueAlias).where(
            FacetValueAlias.household_id == household, FacetValueAlias.facet_value_id == from_id
        )
    )
    await session.execute(
        delete(FacetValue).where(FacetValue.household_id == household, FacetValue.id == from_id)
    )
    return int(moved)


async def count_labels(session: AsyncSession, facet_key: str, value_key: str) -> int:
    """How many documents carry this value. The 'diff' a dry-run merge reports."""
    facet_id, value_id = await _resolve(session, facet_key, value_key)
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(DocumentLabel)
                .where(
                    DocumentLabel.household_id == household_of(session),
                    DocumentLabel.facet_id == facet_id,
                    DocumentLabel.facet_value_id == value_id,
                )
            )
        ).scalar_one()
    )


async def label_counts(session: AsyncSession) -> list[tuple[str, str, int]]:
    """`(facet_key, value_key, documents)` for every value a document carries.

    The grouped form of `count_labels`, over exactly the same rows and with
    exactly the same absence of filtering — a soft-deleted or amountless
    document still carries its label and still blocks a delete. Values no
    document carries are absent, which is what makes them deletable.
    """
    rows = await session.execute(
        select(Facet.key, FacetValue.key, func.count())
        .select_from(DocumentLabel)
        .join(Facet, Facet.id == DocumentLabel.facet_id)
        .join(FacetValue, FacetValue.id == DocumentLabel.facet_value_id)
        .where(DocumentLabel.household_id == household_of(session))
        .group_by(Facet.key, FacetValue.key)
        .order_by(func.count().desc(), Facet.key, FacetValue.key)
    )
    return [(facet_key, value_key, int(count)) for facet_key, value_key, count in rows]


async def delete_value(session: AsyncSession, facet_key: str, key: str) -> None:
    """Remove an unused value. Refuses while any document still carries it."""
    _facet_id, value_id = await _resolve(session, facet_key, key)
    in_use = await count_labels(session, facet_key, key)
    if in_use:
        raise ValueInUseError(f"{facet_key}={key} is on {in_use} documents")
    household = household_of(session)
    await session.execute(
        delete(FacetValueAlias).where(
            FacetValueAlias.household_id == household, FacetValueAlias.facet_value_id == value_id
        )
    )
    await session.execute(
        delete(FacetValue).where(FacetValue.household_id == household, FacetValue.id == value_id)
    )
