"""Job-queue visibility endpoint (reads Procrastinate's tables directly).

Authentication is enforced at include level in app.py; see docs/api.md §1.9.

**Households.** Procrastinate's tables have no household column and no
row-level security, so nothing but this module's own predicate keeps one
household's jobs from another. Every job that works on a household's data
names it in its arguments (``args->>'household_id'``), and a household sees
those. A document job queued before jobs carried a household is its
document's household's. A system task (the email poll, the sweeps, the purge)
names no household and no document, so it belongs to no household: only the
operator sees it. Another household's document reads exactly like an unknown
one, an empty list.

**No index on the household argument.** The default view reads every job to
collapse them per document (``DISTINCT ON``), and the legacy branch depends on
the documents join, so an expression index on ``args->>'household_id'`` could
shorten neither; measured on 172,000 jobs it made the plan slower, and it
would be a migration on a table Procrastinate owns. See
docs/jobs-and-notifications.md §1.2.4.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import TextClause

from library.auth.deps import current_user
from library.db import get_session
from library.jobs import erase_household, export_household
from library.models import User
from library.schemas import JobInfo
from library.tenancy import household_of

router: APIRouter = APIRouter(tags=["jobs"])

# The enriched per-job projection. One document spawns several jobs
# (process_document, generate_thumbnail, and the per-document backfill tasks),
# so the default view collapses to one row per document — its most recent job —
# via DISTINCT ON. Document-less system/periodic jobs (the email poll) have no
# document to group by; key them by `-j.id` so each stays its own row.
#
# `{distinct}`, `{inner_where}` and `{inner_order}` are filled by `_build_query`
# below — they only ever hold fixed SQL fragments (never request values), so the
# composed statement stays injection-safe; every value travels as a bind param.
#
# The documents join names the household, so a job never shows another
# household's title, status, error or cost, whatever its arguments say.
_INNER_SELECT = """
    SELECT {distinct}
           j.id,
           j.status,
           j.task_name,
           j.attempts,
           j.scheduled_at,
           (SELECT max(at) FROM procrastinate_events ev
            WHERE ev.job_id = j.id AND ev.type = 'started') AS started_at,
           (SELECT max(at) FROM procrastinate_events ev
            WHERE ev.job_id = j.id
              AND ev.type IN ('succeeded', 'failed', 'aborted')) AS finished_at,
           CAST(j.args ->> 'document_id' AS bigint) AS document_id,
           j.status IN ('todo', 'doing') AS active,
           d.title AS document_title,
           d.status AS document_status,
           err.detail ->> 'error' AS error,
           (d.extra -> 'extraction' ->> 'cost_usd')::float8 AS cost_usd,
           CASE
               WHEN d.extra ? 'extraction' THEN
                   COALESCE((d.extra -> 'extraction' ->> 'input_tokens')::int, 0)
                   + COALESCE((d.extra -> 'extraction' ->> 'output_tokens')::int, 0)
               ELSE NULL
           END AS tokens
    FROM procrastinate_jobs j
    LEFT JOIN documents d
           ON d.id = CAST(j.args ->> 'document_id' AS bigint)
          AND d.household_id = :household_id
    LEFT JOIN LATERAL (
        SELECT detail
        FROM ingestion_events e
        WHERE e.household_id = :household_id AND e.document_id = d.id AND e.event = 'failed'
        ORDER BY e.id DESC
        LIMIT 1
    ) err ON true
    {inner_where}
    {inner_order}
"""

# Which jobs a household sees: those naming it, and the document jobs queued
# before jobs named a household whose document is its own (`d` is joined in
# the household only). Text against text, so a malformed argument compares
# unequal instead of failing the cast.
_IN_HOUSEHOLD = (
    "(j.args ->> 'household_id' = CAST(:household_id AS text)"
    " OR (j.args ->> 'household_id' IS NULL AND d.id IS NOT NULL))"
)

# A system task: no household and no document. The operator's alone.
_SYSTEM_TASK = "(j.args ->> 'household_id' IS NULL AND j.args ->> 'document_id' IS NULL)"


def _visible(*, operator: bool) -> str:
    """The jobs a caller may see: the household's, and the system tasks for the operator."""
    return f"({_IN_HOUSEHOLD} OR {_SYSTEM_TASK})" if operator else _IN_HOUSEHOLD


# Collapse-to-one-row-per-document fragments (the default, history-less view).
_COLLAPSE_KEY = "COALESCE(CAST(j.args ->> 'document_id' AS bigint), -j.id)"
_DISTINCT = f"DISTINCT ON ({_COLLAPSE_KEY})"
_COLLAPSE_ORDER = f"ORDER BY {_COLLAPSE_KEY}, j.id DESC"

# The document-less jobs a person starts and waits for: a household's export
# and its erasure. Their successes stay in the default view (D4).
_SHOWN_WHEN_FINISHED: tuple[str, ...] = (export_household.name, erase_household.name)

# System/periodic tasks (e.g. the scheduled email poll) carry no document_id and
# fire constantly, so their routine successes bury actual document work. Hide
# them by default; keep any that failed or are still running, so a broken poller
# stays visible, and the jobs above. Fixed names, never request values.
_HIDE_SYSTEM = (
    "document_id IS NOT NULL OR status <> 'succeeded' OR task_name IN ("
    + ", ".join(f"'{name}'" for name in _SHOWN_WHEN_FINISHED)
    + ")"
)


def _build_query(
    *, document_id: int | None, task_name: str | None, include_system: bool, operator: bool = False
) -> TextClause:
    """Compose the jobs query for the given filters, in the household ``:household_id``.

    Every shape keeps to the jobs the caller may see (``_visible``): the
    household's, plus the system tasks when ``operator``.

    Three independent toggles drive the SQL shape:

    * ``document_id`` set → **history mode**: scan only that document's jobs and
      skip the per-document collapse, so the full job history comes back (newest
      first). The hide-system clause is irrelevant here — every row is that one
      document — so it is not applied.
    * ``document_id`` unset → the default collapsed view (one row per document).
    * ``task_name`` set → restrict to that task. The filter is applied **inside**
      the CTE, *before* the per-document collapse — applying it after would drop a
      document whose latest job is a different task (e.g. filtering by
      ``process_document`` would miss a document whose newest job is
      ``embed_document``). A task filter also implies system rows are wanted, so
      it suppresses the hide-system default.
    * ``include_system`` only matters for the collapsed view with no task filter.
    """
    # Inner-scan predicates run before the collapse, so each keeps the right job
    # per document. Both are bind params — never interpolated values.
    inner_conditions: list[str] = [_visible(operator=operator)]
    if document_id is not None:
        inner_conditions.append("CAST(j.args ->> 'document_id' AS bigint) = :document_id")
    if task_name is not None:
        inner_conditions.append("j.task_name = :task_name")
    inner_where = f"WHERE {' AND '.join(inner_conditions)}"

    if document_id is not None:
        inner = _INNER_SELECT.format(distinct="", inner_where=inner_where, inner_order="")
    else:
        inner = _INNER_SELECT.format(
            distinct=_DISTINCT, inner_where=inner_where, inner_order=_COLLAPSE_ORDER
        )

    # Hide succeeded system tasks only in the plain collapsed view — never in
    # history mode, and never alongside a task filter (which would drop the very
    # rows being filtered for).
    outer_where = (
        f"WHERE {_HIDE_SYSTEM}"
        if document_id is None and task_name is None and not include_system
        else ""
    )
    return text(
        f"WITH per_document AS ({inner})\n"
        f"SELECT * FROM per_document {outer_where} ORDER BY id DESC LIMIT :limit"
    )


@router.get("/jobs", response_model=list[JobInfo])
async def list_jobs(
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(current_user)],
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    include_system: Annotated[bool, Query()] = False,
    document_id: Annotated[int | None, Query()] = None,
    task_name: Annotated[str | None, Query()] = None,
) -> list[JobInfo]:
    """The most recent jobs, newest first — one row per document (its latest job).

    The household's jobs only. Document-less system/periodic jobs (the email
    poll) belong to no household and are listed for the operator alone; even
    then they are hidden unless they failed or are still running; pass
    ``include_system=true`` to list them all. A household's export and erasure
    have no document either, but show when finished: someone waits for them.

    ``document_id`` switches to history mode: every job for that one document,
    newest first (not collapsed), so a document's full processing history can be
    traced. ``task_name`` restricts the result to a single (fully-qualified) task
    and implies system rows are shown.
    """
    query = _build_query(
        document_id=document_id,
        task_name=task_name,
        include_system=include_system,
        operator=_is_operator(user),
    )
    params: dict[str, object] = {"limit": limit, "household_id": household_of(session)}
    if document_id is not None:
        params["document_id"] = document_id
    if task_name is not None:
        params["task_name"] = task_name
    result = await session.execute(query, params)
    return [JobInfo.model_validate(row, from_attributes=True) for row in result.all()]


def _is_operator(user: User) -> bool:
    """Whether ``user`` runs the instance, and so sees the system tasks (``User.is_operator``)."""
    return user.is_operator


def _task_names_query(*, operator: bool) -> TextClause:
    """The distinct task names among the jobs the caller may see (``_visible``)."""
    return text(
        "SELECT DISTINCT j.task_name FROM procrastinate_jobs j\n"
        "LEFT JOIN documents d\n"
        "       ON d.id = CAST(j.args ->> 'document_id' AS bigint)\n"
        "      AND d.household_id = :household_id\n"
        f"WHERE {_visible(operator=operator)}\n"
        "ORDER BY j.task_name"
    )


@router.get("/jobs/task-names", response_model=list[str])
async def list_job_task_names(
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(current_user)],
) -> list[str]:
    """The distinct task names of the jobs the list can show, for the task-type filter."""
    result = await session.execute(
        _task_names_query(operator=_is_operator(user)),
        {"household_id": household_of(session)},
    )
    return [row[0] for row in result.all()]
