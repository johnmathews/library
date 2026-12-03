"""B writing a value A already holds gets a row of its own, and A's is untouched.

The ``COLLISION`` recipes: B writes a value only A holds, and must be answered
exactly as for a value no household holds, with A's row unchanged
(``recipes.probe_collision``). Each name, slug and key still unique across
the whole instance until the contract migration (``corpus.TWIN_PENDING``)
fails that, and stays ledgered: ``test_still_leaks`` shows how it leaks.

- the file hash (``dedup.sha256``): B uploads A's exact bytes;
- creating a kind, project, matter, facet, chart, sender or recipient under
  A's slug, key or name (``recipes_taxonomy.py``, ``recipes_money.py``).

Renames and the names a document edit files collide the same way; those
probes are part of the ``CROSS_ACCESS`` recipes of the routes concerned.

``documents.paperless_id`` has no route and so no surface id: the importer
alone writes it. ``test_paperless_id`` probes it here, outside the ledger.

Judged against the active pass's ledger (``verdicts.py``).
"""

from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from library.models import Document
from library.tenancy import household_session
from tests.isolation.corpus import TWIN_PENDING
from tests.isolation.passes import active_pass
from tests.isolation.recipes import ProbeContext, RecipeKind, World, throwaway
from tests.isolation.recipes_documents import throwaway_document
from tests.isolation.verdicts import assert_isolated, assert_still_leaks, isolated, still_leaking

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

_LEDGER = active_pass().ledger
_KIND = RecipeKind.COLLISION


@pytest.mark.parametrize("surface", still_leaking(_KIND, _LEDGER))
def test_still_leaks(surface: str, probe: ProbeContext) -> None:
    assert_still_leaks(surface, _KIND, probe, _LEDGER)


@pytest.mark.parametrize("surface", isolated(_KIND, _LEDGER))
def test_isolated(surface: str, probe: ProbeContext) -> None:
    assert_isolated(surface, _KIND, probe, _LEDGER)


def _import_as(world: World, household_id: int, document_id: int, paperless_id: int) -> str:
    """What the importer does for one document, in ``household_id`` on the app's role.

    It asks whether the paperless id was imported already, and if not, writes
    it onto the new document (``importer/runner.py``). The outcome, as text.
    """

    async def run() -> str:
        async with household_session(household_id) as session:
            existing = (
                await session.execute(
                    select(Document.id).where(Document.paperless_id == paperless_id)
                )
            ).scalar_one_or_none()
            if existing is not None:
                return f"already imported as document {existing}"
            document = await session.get(Document, document_id)
            assert document is not None
            document.paperless_id = paperless_id
            try:
                await session.commit()
            except IntegrityError as error:
                await session.rollback()
                return f"refused: {str(error.orig).splitlines()[0]}"
            return "imported"

    return world.run_async(run)


def test_paperless_id(probe: ProbeContext) -> None:
    """B importing a paperless id A already holds: imported, as for one no one holds.

    While ``documents.paperless_id`` is unique across the instance it is not:
    the importer in B finds no such row (row-level security hides A's) and
    then the write is refused, or, without row-level security, it finds A's
    document. Either way B learns that another household imported that id.
    The test pins the leak while the field is twin pending, and asserts the
    isolated answer once the contract migration takes it off the list.
    """
    world = probe.world
    corpus = world.corpus
    held, fresh = 900_000_001, 900_000_002
    outcome: dict[str, Any] = {}
    with throwaway(world) as scratch:
        theirs = scratch.one(throwaway_document(corpus.a.household_id, "paperless a"))
        world.owner_execute(
            "UPDATE documents SET paperless_id = %(p)s WHERE id = %(id)s",
            {"p": held, "id": theirs},
        )
        for name, value in (("fresh", fresh), ("held by A", held)):
            own = scratch.one(throwaway_document(corpus.b.household_id, f"paperless {name}"))
            outcome[name] = _import_as(world, corpus.b.household_id, own, value)
        a_after = world.owner_rows(
            "SELECT household_id, paperless_id FROM documents WHERE id = %(id)s", {"id": theirs}
        )
    assert outcome["fresh"] == "imported", f"the control failed: {outcome}"
    assert a_after == [(corpus.a.household_id, held)], f"A's document changed: {a_after}"
    leaks = outcome["held by A"] != "imported"
    if "document.paperless_id" in TWIN_PENDING:
        assert leaks, (
            f"no longer leaks: {outcome}. Take document.paperless_id off corpus.TWIN_PENDING."
        )
    else:
        assert not leaks, f"B importing A's paperless id: {outcome}"
