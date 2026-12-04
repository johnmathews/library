"""The jobs list and its task names show the household's jobs, and system tasks to the operator.

Procrastinate's tables have no row-level security, so ``api/jobs.py``'s own
predicate is all that keeps households apart here, in both isolation passes.
Jobs are written as the owner, with the arguments the app gives them: a
document and a household, or, for a system task, neither.

Each test has its positive control: the household's own job, or the
operator's view of a system task, is there.
"""

import asyncio
import json
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.test_documents_api import seed_document

#: A task name only household 2's jobs carry.
HOSTILE_TASK = "library.jobs.second_household_only"
POLL = "library.jobs.poll_email_inbox"


def _job(
    database_url: str,
    task_name: str,
    *,
    document_id: int | None = None,
    household_id: int | None = None,
    status: str = "succeeded",
) -> int:
    """A job row as the app queues one.

    Leave both out for a system task, or the household alone for a job queued
    before jobs named one.
    """
    args: dict[str, object] = {"timestamp": 0} if document_id is None else {}
    if document_id is not None:
        args["document_id"] = document_id
    if household_id is not None:
        args["household_id"] = household_id

    async def insert() -> int:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                result = await connection.execute(
                    text(
                        "INSERT INTO procrastinate_jobs (queue_name, task_name, args, status) "
                        "VALUES ('default', :task, CAST(:args AS jsonb), "
                        "CAST(:status AS procrastinate_job_status)) RETURNING id"
                    ),
                    {"task": task_name, "args": json.dumps(args), "status": status},
                )
                return int(result.scalar_one())
        finally:
            await engine.dispose()

    return asyncio.run(insert())


def _ids(client: TestClient, **params: object) -> set[int]:
    response = client.get("/api/jobs", params={"limit": 500, **params})
    assert response.status_code == 200, response.text
    return {row["id"] for row in response.json()}


def _document(database_url: str, household_id: int) -> int:
    return seed_document(
        database_url,
        f"jobs-{uuid.uuid4().hex[:10]}",
        household_id=household_id,
        title=f"Secret of household {household_id}",
    )


def test_the_list_shows_the_households_jobs_and_no_one_elses(
    api_client: TestClient, api_database_url: str, second_household: int
) -> None:
    own = _job(
        api_database_url,
        "library.jobs.extract_document",
        document_id=_document(api_database_url, 1),
        household_id=1,
    )
    foreign_document = _document(api_database_url, second_household)
    foreign = _job(
        api_database_url,
        "library.jobs.extract_document",
        document_id=foreign_document,
        household_id=second_household,
    )
    # A job naming household 1 on household 2's document is refused by the job
    # itself; should one exist, the list must still not show the document.
    crossed = _job(
        api_database_url,
        "library.jobs.embed_document",
        document_id=_document(api_database_url, second_household),
        household_id=1,
    )

    response = api_client.get("/api/jobs", params={"limit": 500, "include_system": "true"})
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()}
    assert own in rows  # the control
    assert foreign not in rows
    assert rows[crossed]["document_title"] is None
    assert (
        "household 2" not in response.text and f"household {second_household}" not in response.text
    )


def test_another_households_document_history_reads_like_an_unknown_one(
    api_client: TestClient, api_database_url: str, second_household: int
) -> None:
    own_document = _document(api_database_url, 1)
    _job(
        api_database_url, "library.jobs.extract_document", document_id=own_document, household_id=1
    )
    foreign_document = _document(api_database_url, second_household)
    _job(
        api_database_url,
        "library.jobs.extract_document",
        document_id=foreign_document,
        household_id=second_household,
    )
    unknown = foreign_document + 1_000_000

    def history(document_id: int) -> tuple[int, str]:
        response = api_client.get("/api/jobs", params={"document_id": document_id})
        return response.status_code, response.text

    assert len(api_client.get("/api/jobs", params={"document_id": own_document}).json()) == 1
    assert history(foreign_document) == history(unknown) == (200, "[]")


def test_system_tasks_are_the_operators_alone(
    api_client: TestClient, admin_client: TestClient, api_database_url: str
) -> None:
    """A task with no household and no document belongs to no household."""
    ok_poll = _job(api_database_url, POLL)
    bad_poll = _job(api_database_url, POLL, status="failed")

    for params in ({}, {"include_system": "true"}, {"task_name": POLL}):
        assert not {ok_poll, bad_poll} & _ids(api_client, **params), params
    assert POLL not in api_client.get("/api/jobs/task-names").json()

    # The control: the operator sees them, as the jobs view always showed them.
    assert bad_poll in _ids(admin_client)
    assert {ok_poll, bad_poll} <= _ids(admin_client, include_system="true")
    assert POLL in admin_client.get("/api/jobs/task-names").json()


def test_finished_exports_and_erasures_show_and_periodic_successes_stay_hidden(
    api_client: TestClient,
    admin_client: TestClient,
    api_database_url: str,
    second_household: int,
) -> None:
    """A finished export or erasure names a household and no document, as a
    periodic task names neither: the default view shows the first and still
    hides the second's routine successes (D4)."""
    export = _job(api_database_url, "library.jobs.export_household", household_id=1)
    erase = _job(api_database_url, "library.jobs.erase_household", household_id=1)
    foreign_export = _job(
        api_database_url, "library.jobs.export_household", household_id=second_household
    )
    held = _job(api_database_url, "library.jobs.ingest_held_email", household_id=1)
    poll = _job(api_database_url, POLL)

    ids = _ids(api_client)
    assert {export, erase} <= ids
    assert foreign_export not in ids
    # Only the two a person starts and waits for: other document-less
    # successes, and the operator's periodic ones, stay out of the default view.
    assert held not in ids
    assert poll not in _ids(admin_client)
    assert {held, poll} <= _ids(admin_client, include_system="true")


def test_a_job_from_before_jobs_named_a_household_counts_as_its_documents(
    api_client: TestClient, api_database_url: str, second_household: int
) -> None:
    """Procrastinate keeps every job, so the old ones stay readable in their household."""
    own = _job(
        api_database_url,
        "library.jobs.process_document",
        document_id=_document(api_database_url, 1),
    )
    foreign = _job(
        api_database_url,
        "library.jobs.process_document",
        document_id=_document(api_database_url, second_household),
    )

    ids = _ids(api_client, include_system="true")
    assert own in ids
    assert foreign not in ids


def test_the_task_names_are_the_households(
    api_client: TestClient, api_database_url: str, second_household: int
) -> None:
    _job(
        api_database_url,
        "library.jobs.extract_document",
        document_id=_document(api_database_url, 1),
        household_id=1,
    )
    _job(
        api_database_url,
        HOSTILE_TASK,
        document_id=_document(api_database_url, second_household),
        household_id=second_household,
    )

    names = api_client.get("/api/jobs/task-names").json()
    assert "library.jobs.extract_document" in names  # the control
    assert HOSTILE_TASK not in names
