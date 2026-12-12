"""The kinds extraction offers the model: the household's own rows.

Every household has its own ``kinds`` rows. It starts with the built-in set
(``schema.KIND_SLUGS``), can add kinds of its own, and can delete any of them.
Extraction used to offer the model the built-in set whatever the household
had, so a kind a household added was never assigned (#307) and a kind it had
deleted was still offered, then dropped when no row matched.

This module turns the household's rows into the two things one extraction call
needs: the output model whose ``kind_slug`` accepts exactly those slugs
(:func:`metadata_model_for`), and the :class:`OfferedKind` list the prompt is
rendered from (``extractor.system_prompt_for``). A household that has exactly
the built-in kinds and no hints gets ``ExtractedMetadata`` itself and the
unchanged prompt.
"""

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, create_model
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from library.extraction.schema import KIND_SLUGS, ExtractedMetadata
from library.models import Kind

#: The longest hint a kind may carry. The API enforces it on write and the
#: prompt cuts to it again on read, so a row written another way cannot grow
#: the prompt.
MAX_HINT_CHARS: int = 300
#: The longest kind name rendered into the prompt. ``kinds.name`` holds up to
#: 255 characters; a name that long is not a name the model needs in full.
MAX_NAME_CHARS: int = 80

#: The most kinds of its own a household is offered. Each one adds a line to
#: every extraction prompt and a value to the output schema, and nothing limits
#: how many a household adds. Past the cap the oldest are offered, so the
#: prompt does not change each time another kind is added.
MAX_OWN_KINDS: int = 50

logger = logging.getLogger(__name__)

_BUILTIN_ORDER: dict[str, int] = {slug: index for index, slug in enumerate(KIND_SLUGS)}
_WHITESPACE_OR_CONTROL = re.compile(r"[\s\x00-\x1f\x7f]+")


@dataclass(frozen=True, slots=True)
class OfferedKind:
    """One kind the model may choose, as the household has it."""

    slug: str
    name: str
    hint: str | None = None

    @property
    def builtin(self) -> bool:
        return self.slug in _BUILTIN_ORDER


def prompt_safe(text: str | None, limit: int) -> str:
    """A household's free text as one bounded line for the prompt.

    Runs of whitespace and control characters become one space, so the text
    cannot start a new line and pose as another rule, and the result is cut to
    ``limit`` characters.
    """
    flat = _WHITESPACE_OR_CONTROL.sub(" ", text or "").strip()
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def builtin_kinds() -> tuple[OfferedKind, ...]:
    """The built-in kinds with no hints: what a new household starts with."""
    return tuple(OfferedKind(slug=slug, name=slug) for slug in KIND_SLUGS)


def order_offered(kinds: Iterable[OfferedKind]) -> tuple[OfferedKind, ...]:
    """Built-in kinds first, in ``KIND_SLUGS`` order, then the household's own
    by slug. One order for the prompt and the schema, whatever order the rows
    came in, so the same kinds always produce the same request."""
    return tuple(
        sorted(
            kinds,
            key=lambda kind: (
                0 if kind.builtin else 1,
                _BUILTIN_ORDER.get(kind.slug, 0),
                kind.slug,
            ),
        )
    )


def is_default_offer(kinds: Iterable[OfferedKind]) -> bool:
    """True when the kinds are exactly the built-in set and none has a hint."""
    offered = tuple(kinds)
    return tuple(kind.slug for kind in offered) == KIND_SLUGS and not any(
        prompt_safe(kind.hint, MAX_HINT_CHARS) for kind in offered
    )


async def load_offered_kinds(session: AsyncSession, household_id: int) -> tuple[OfferedKind, ...]:
    """The household's kinds, ordered for the prompt. Names ``household_id``
    explicitly, as every kind query does.

    Every built-in kind the household has is offered, and the first
    :data:`MAX_OWN_KINDS` of its own in the order they were added.
    """
    rows = (
        await session.execute(
            select(Kind.slug, Kind.name, Kind.hint)
            .where(Kind.household_id == household_id)
            .order_by(Kind.id)
        )
    ).all()
    offered: list[OfferedKind] = []
    own = 0
    for row in rows:
        kind = OfferedKind(slug=row.slug, name=row.name, hint=row.hint)
        if not kind.builtin:
            own += 1
            if own > MAX_OWN_KINDS:
                continue
        offered.append(kind)
    if own > MAX_OWN_KINDS:
        logger.warning(
            "household %s: extraction is not offered %d of its own kinds (the cap is %d)",
            household_id,
            own - MAX_OWN_KINDS,
            MAX_OWN_KINDS,
        )
    return order_offered(offered)


@lru_cache(maxsize=128)
def _model_for_slugs(slugs: tuple[str, ...]) -> type[ExtractedMetadata]:
    if slugs == KIND_SLUGS:
        return ExtractedMetadata
    base = ExtractedMetadata.model_fields["kind_slug"].description or ""
    if not slugs:
        annotation: Any = type(None)
        description = "Always null: this household has no document kinds."
    else:
        annotation = Literal.__getitem__(slugs)
        description = (
            f"{base} Only these slugs are valid for this household: {', '.join(slugs)}. "
            "The system prompt says what each of the household's own kinds means."
        )
    return create_model(
        "ExtractedMetadata",
        __base__=ExtractedMetadata,
        kind_slug=(annotation, Field(description=description)),
    )


def metadata_model_for(kinds: Iterable[OfferedKind]) -> type[ExtractedMetadata]:
    """The output model whose ``kind_slug`` accepts exactly the offered slugs.

    A subclass of :class:`ExtractedMetadata`, so every validator still runs
    and every caller that takes an ``ExtractedMetadata`` takes its instances.
    Cached by the slugs alone: the API compiles a new output schema once and
    keeps it for a day, so a renamed kind or an edited hint must not produce a
    new one.
    """
    return _model_for_slugs(tuple(kind.slug for kind in order_offered(kinds)))
