"""No ``session.get`` on a household table in the modules that load through the helper.

``session.get(Model, id)`` loads a row by primary key with no household
predicate, so in the ``bypass`` isolation pass (docs/testing.md §1.5) it hands
one household another's row. The modules in :data:`GUARDED` load household
rows through ``tenancy.get_in_household`` instead (docs/architecture.md
§1.5.2). This test reads their source and fails on any ``.get(...)`` or
``.get_one(...)`` whose first argument is a model in ``TENANT_TABLES``.

The list is explicit, not all of ``src/``. Each change that gave modules
app filters of their own added them here. The documents, notes and comments
modules were first; the money modules (payments, charts,
spend lines, currencies and the money total) followed, then the taxonomy and
vocabulary (kinds, senders, recipients, tags, projects, matters and facets,
their routes, the admin taxonomy routes, the extraction and import paths
that file a document under them, and household seeding), then the Ask
archive context, which names a user's own recipients in the household, and
then search, the Ask engine and routes and saved views, then the MCP
tools, and then held mail, the email poll and the email-triage settings, the
jobs list, the event stream and pushes, then the household routes,
memberships and invites, and then household export and erasure.
``money/backfill.py`` is not guarded: the amount backfill is an operator
command that works across every household on the system role.
``jobs.py`` is not guarded yet: its pipeline tasks load their document by
key, inside the household the job runs in, with row-level security beneath.
"""

import ast
from pathlib import Path

import pytest

from library import models
from library.models import TENANT_TABLES

ROOT: Path = Path(__file__).resolve().parents[1]

#: The modules that must load household rows through ``get_in_household``.
#: Extend it as more routers and services get app-level household filters.
GUARDED: tuple[str, ...] = (
    "src/library/api/documents.py",
    "src/library/api/notes.py",
    "src/library/api/comments.py",
    "src/library/documents_service.py",
    "src/library/notes_service.py",
    "src/library/comments_service.py",
    "src/library/document_reads.py",
    "src/library/tenancy.py",
    "src/library/api/payments.py",
    "src/library/api/spending.py",
    "src/library/api/admin/fx.py",
    "src/library/money/payments.py",
    "src/library/charts/query.py",
    "src/library/charts/footer.py",
    "src/library/spend_lines.py",
    "src/library/currencies.py",
    "src/library/fx_admin.py",
    "src/library/structured_query.py",
    "src/library/taxonomy.py",
    "src/library/projects.py",
    "src/library/matters.py",
    "src/library/filter_vocabulary.py",
    "src/library/matter_classifier.py",
    "src/library/api/taxonomy.py",
    "src/library/api/projects.py",
    "src/library/api/matters.py",
    "src/library/api/facets.py",
    "src/library/api/admin/_base.py",
    "src/library/api/admin/taxonomy.py",
    "src/library/facets/apply.py",
    "src/library/facets/backfill.py",
    "src/library/facets/recipients.py",
    "src/library/facets/seed.py",
    "src/library/facets/vocabulary.py",
    "src/library/extraction/apply.py",
    "src/library/importer/runner.py",
    "src/library/households/seed.py",
    "src/library/ask/context.py",
    "src/library/ask/engine.py",
    "src/library/search.py",
    "src/library/api/ask.py",
    "src/library/api/saved_views.py",
    "src/library/mcp_server.py",
    "src/library/api/held_emails.py",
    "src/library/email_ingest.py",
    "src/library/api/settings.py",
    "src/library/api/jobs.py",
    "src/library/api/events.py",
    "src/library/events_broker.py",
    "src/library/notifications.py",
    "src/library/api/households.py",
    "src/library/households/service.py",
    "src/library/households/invites.py",
    "src/library/households/erase.py",
    "src/library/households/export.py",
)

#: The session methods that load by primary key without a household predicate.
_BY_KEY: frozenset[str] = frozenset({"get", "get_one"})


def _tenant_model_names() -> frozenset[str]:
    """Every name in ``library.models`` bound to a mapped class on a household table."""
    names = set()
    for name in dir(models):
        value = getattr(models, name)
        table = getattr(value, "__tablename__", None)
        if isinstance(value, type) and table in TENANT_TABLES:
            names.add(name)
    return frozenset(names)


TENANT_MODELS: frozenset[str] = _tenant_model_names()


def unfiltered_loads(source: str) -> list[str]:
    """Each ``<x>.get(<TenantModel>, ...)`` in ``source``, as ``"line: Model"``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _BY_KEY
            and node.args
        ):
            continue
        first = node.args[0]
        name = (
            first.id
            if isinstance(first, ast.Name)
            else first.attr
            if isinstance(first, ast.Attribute)
            else None
        )
        if name in TENANT_MODELS:
            found.append(f"{node.lineno}: {node.func.attr}({name}, ...)")
    return found


def test_the_tenant_models_are_known() -> None:
    """Without this, an import change could empty the set and pass every file."""
    assert {"Document", "DocumentComment", "NoteVersion", "DocumentPage"} <= TENANT_MODELS
    assert "User" not in TENANT_MODELS


@pytest.mark.parametrize(
    "source",
    [
        "async def f(session):\n    return await session.get(Document, 1)\n",
        "async def f(db):\n    return await db.get(models.DocumentComment, 1, with_for_update=1)\n",
        "async def f(session):\n    return await session.get_one(NoteVersion, 1)\n",
    ],
)
def test_the_check_finds_a_load_by_key(source: str) -> None:
    assert unfiltered_loads(source)


def test_the_check_ignores_other_gets() -> None:
    source = (
        "async def f(session, extra):\n"
        "    await session.get(User, 1)\n"
        "    extra.get('validation')\n"
        "    return await get_in_household(session, Document, 1)\n"
    )
    assert unfiltered_loads(source) == []


@pytest.mark.parametrize("path", GUARDED)
def test_no_session_get_on_a_household_table(path: str) -> None:
    file = ROOT / path
    assert file.is_file(), f"{path} is guarded but does not exist: update GUARDED"
    found = unfiltered_loads(file.read_text())
    assert not found, (
        f"{path} loads a household row by primary key with no household filter "
        f"({'; '.join(found)}). Use tenancy.get_in_household instead "
        "(docs/architecture.md §1.5.2)."
    )
