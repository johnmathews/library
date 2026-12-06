"""The nightly demo reset (``library.demo.reset``, the ``demo_reset`` periodic task).

docs/admin.md §1.1.8 and docs/jobs-and-notifications.md §1.2.3. The
acceptance criteria this proves (plan W5):

- after a reset no demo account is left, nor anything it held (sessions,
  API tokens, OAuth grants, Ask threads, saved views), and the demo
  household holds exactly the seeded archive again, whatever a visitor
  changed; the mail-in token and senders are gone; the AI spend ledger is
  kept, so the daily cap still counts the day's spend;
- a second, non-demo household with a viewer is untouched (shown red
  against a reset that deletes every viewer);
- a running job of the demo household delays the reset, which then goes on;
  one that outlasts the wait stops the reset with a refusal the task turns
  into a failed job;
- the periodic task does nothing while ``LIBRARY_DEMO_ENABLED`` is off, and
  runs at 04:07 UTC under its own lock.

On the worker's process-wide engines pointed at the test database
(``worker_database``): app role for the seed, system role for the rest. The
model clients are booby-trapped throughout.
"""

import asyncio
import json
import logging
import secrets
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from procrastinate.testing import InMemoryConnector
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from library import jobs
from library.config import get_settings
from library.demo import content
from library.demo import reset as demo_reset_module
from library.demo.accounts import mint_demo_account
from library.demo.reset import DemoResetOutcome, DemoResetRefusedError, reset_demo
from library.demo.setup import SetupReport, setup_demo
from library.models import HouseholdRole
from library.tenancy import system_session
from tests.conftest import create_user
from tests.test_demo_seed import no_model_calls  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("no_model_calls", "worker_database"),
]

#: A fixed seeding day, so the seeded titles are the same before and after.
TODAY: date = date(2027, 3, 15)

#: The tables a demo account's rows sit in, each keyed by ``user_id``.
ACCOUNT_ROWS: tuple[str, ...] = (
    "sessions",
    "api_tokens",
    "oauth_grants",
    "ask_threads",
    "saved_views",
    "household_memberships",
)


async def _fetch(url: str, query: str, **params: object) -> list[tuple[Any, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return [tuple(row) for row in (await connection.execute(text(query), params)).all()]
    finally:
        await engine.dispose()


async def _exec(url: str, query: str, **params: object) -> list[tuple[Any, ...]]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(query), params)
            return [tuple(row) for row in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


@pytest.fixture
async def demo(created_households: None, job_connector: InMemoryConnector) -> SetupReport:
    """The demo household, set up as ``library demo setup`` does; deleted after the test.

    Asks for ``created_households`` itself (``uq_households_one_demo``).
    """
    return await setup_demo(today=TODAY)


async def _documents(url: str, household_id: int) -> set[tuple[Any, ...]]:
    """Each document's seed key, title and whether it is deleted."""
    rows = await _fetch(
        url,
        "SELECT extra -> 'demo' ->> 'key', title, deleted_at IS NOT NULL FROM documents "
        "WHERE household_id = :h",
        h=household_id,
    )
    return set(rows)


async def _visitor(url: str, household_id: int, tag: str) -> int:
    """A demo account, as "Try the demo" makes one, holding a row in every account table."""
    async with system_session() as session:
        user = await mint_demo_account(session, household_id, max_accounts=100)
    user_id = user.id
    await _exec(
        url,
        "INSERT INTO sessions (token_hash, user_id, expires_at, active_household_id) "
        "VALUES (:t, :u, now() + interval '1 day', :h)",
        t=secrets.token_hex(32),
        u=user_id,
        h=household_id,
    )
    await _exec(
        url,
        "INSERT INTO api_tokens (user_id, name, token_hash, household_id) VALUES (:u, :n, :t, :h)",
        u=user_id,
        n=f"token {tag}",
        t=secrets.token_hex(32),
        h=household_id,
    )
    client_id = f"client-{uuid.uuid4().hex[:8]}"
    await _exec(
        url,
        "INSERT INTO oauth_clients (client_id, client_info) VALUES (:c, '{}'::jsonb)",
        c=client_id,
    )
    await _exec(
        url,
        "INSERT INTO oauth_grants (user_id, client_id, household_id) VALUES (:u, :c, :h)",
        u=user_id,
        c=client_id,
        h=household_id,
    )
    await _exec(
        url,
        "INSERT INTO ask_threads (household_id, user_id, title) VALUES (:h, :u, :t)",
        h=household_id,
        u=user_id,
        t=f"question {tag}",
    )
    await _exec(
        url,
        "INSERT INTO saved_views (household_id, user_id, name) VALUES (:h, :u, :n)",
        h=household_id,
        u=user_id,
        n=f"view {tag}",
    )
    return user_id


async def _a_visitors_night(url: str, household_id: int) -> list[int]:
    """Two visitors, a document touched and one deleted, a spend row and a mail-in token."""
    visitors = [await _visitor(url, household_id, tag) for tag in ("a", "b")]
    [(touched,), (deleted,)] = await _fetch(
        url,
        "SELECT id FROM documents WHERE household_id = :h ORDER BY id LIMIT 2",
        h=household_id,
    )
    await _exec(url, "UPDATE documents SET title = 'Visitor was here' WHERE id = :d", d=touched)
    await _exec(url, "UPDATE documents SET deleted_at = now() WHERE id = :d", d=deleted)
    await _exec(
        url,
        "INSERT INTO llm_spend (household_id, user_id, surface, model, backend, status, cost_usd) "
        "VALUES (:h, :u, 'ask', 'claude-test', 'api', 'settled', 0.42)",
        h=household_id,
        u=visitors[0],
    )
    await _exec(
        url,
        "INSERT INTO household_email_tokens (household_id, token_hash, ciphertext, state) "
        "VALUES (:h, :t, 'sealed', 'active')",
        h=household_id,
        t=secrets.token_hex(32),
    )
    await _exec(
        url,
        "INSERT INTO household_email_senders (household_id, address) VALUES (:h, 'a@example.com')",
        h=household_id,
    )
    return visitors


async def test_a_reset_deletes_every_demo_account_and_restores_the_seeded_archive(
    demo: SetupReport, api_database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    household_id = demo.household_id
    seeded = await _documents(api_database_url, household_id)
    assert len(seeded) == len(content.DOCUMENTS) + len(content.NOTES)
    visitors = await _a_visitors_night(api_database_url, household_id)
    assert await _documents(api_database_url, household_id) != seeded

    with caplog.at_level(logging.INFO, logger="library.demo.reset"):
        report = await reset_demo(today=TODAY)

    assert report.outcome is DemoResetOutcome.RESET
    assert await _fetch(api_database_url, "SELECT count(*) FROM users WHERE is_demo") == [(0,)]
    for table in ACCOUNT_ROWS:
        rows = await _fetch(
            api_database_url,
            f"SELECT count(*) FROM {table} WHERE user_id = ANY(:u)",
            u=visitors,
        )
        assert rows == [(0,)], table
    # Exactly the seeded archive: the touched title and the deletion are undone.
    assert await _documents(api_database_url, household_id) == seeded
    assert await _fetch(
        api_database_url, "SELECT count(*) FROM charts WHERE household_id = :h", h=household_id
    ) == [(len(content.CHARTS),)]
    for table in ("household_email_tokens", "household_email_senders"):
        assert await _fetch(
            api_database_url,
            f"SELECT count(*) FROM {table} WHERE household_id = :h",
            h=household_id,
        ) == [(0,)], table
    # The ledger is kept, its user gone: the day's spend still counts against the cap.
    assert await _fetch(
        api_database_url,
        "SELECT user_id, cost_usd FROM llm_spend WHERE household_id = :h",
        h=household_id,
    ) == [(None, Decimal("0.420000"))]
    # The owner stays, the only member, with the only recipient of a member.
    assert await _fetch(
        api_database_url,
        "SELECT u.username, m.role FROM household_memberships m JOIN users u ON u.id = m.user_id "
        "WHERE m.household_id = :h",
        h=household_id,
    ) == [("demo-owner", HouseholdRole.OWNER.value)]
    assert await _fetch(
        api_database_url,
        "SELECT count(*) FROM recipients WHERE household_id = :h AND user_id IS NOT NULL",
        h=household_id,
    ) == [(1,)]
    assert (report.demo_accounts_deleted, report.demo_accounts_refused) == (2, 0)
    assert report.documents_deleted == len(seeded)
    assert report.mail_in_rows_deleted == 2
    assert report.seed is not None and report.seed.documents == len(content.DOCUMENTS)
    [line] = [r.getMessage() for r in caplog.records if r.getMessage().startswith("demo reset:")]
    assert line == (
        f"demo reset: household_id={household_id} demo_accounts_deleted=2 "
        f"demo_accounts_refused=0 waited_seconds=0 documents_deleted={len(seeded)} "
        f"mail_in_rows_deleted=2 seeded_documents={len(content.DOCUMENTS)} "
        f"seeded_notes={len(content.NOTES)} seeded_charts={len(content.CHARTS)} "
        f"jobs_queued={report.seed.jobs_queued}"
    )


async def test_a_reset_leaves_another_households_viewer_and_everything_of_it_alone(
    demo: SetupReport, api_database_url: str, second_household: int
) -> None:
    """Shown red against a reset that deletes every viewer, not every demo account."""
    viewer = await asyncio.to_thread(
        create_user, api_database_url, household_id=second_household, role=HouseholdRole.VIEWER
    )
    member = await asyncio.to_thread(create_user, api_database_url, household_id=second_household)
    await _exec(
        api_database_url,
        "INSERT INTO sessions (token_hash, user_id, expires_at, active_household_id) "
        "VALUES (:t, :u, now() + interval '1 day', :h)",
        t=secrets.token_hex(32),
        u=viewer.id,
        h=second_household,
    )
    await _exec(
        api_database_url,
        "INSERT INTO saved_views (household_id, user_id, name) VALUES (:h, :u, 'mine')",
        h=second_household,
        u=viewer.id,
    )
    await _exec(
        api_database_url,
        "INSERT INTO household_email_tokens (household_id, token_hash, ciphertext, state) "
        "VALUES (:h, :t, 'sealed', 'active')",
        h=second_household,
        t=secrets.token_hex(32),
    )
    await _a_visitors_night(api_database_url, demo.household_id)

    def snapshot_queries() -> dict[str, str]:
        return {
            "users": "SELECT id, username, is_active FROM users WHERE NOT is_demo ORDER BY id",
            "memberships": "SELECT household_id, user_id, role FROM household_memberships "
            "WHERE household_id <> :d ORDER BY 1, 2",
            "sessions": "SELECT user_id FROM sessions WHERE user_id = ANY(:u) ORDER BY 1",
            "views": "SELECT user_id, name FROM saved_views WHERE household_id <> :d ORDER BY 1",
            "tokens": "SELECT household_id FROM household_email_tokens WHERE household_id <> :d",
            "kinds": "SELECT household_id, count(*) FROM kinds WHERE household_id <> :d "
            "GROUP BY 1 ORDER BY 1",
            "recipients": "SELECT household_id, name FROM recipients WHERE household_id <> :d "
            "ORDER BY 1, 2",
        }

    async def snapshot() -> dict[str, list[tuple[Any, ...]]]:
        return {
            name: await _fetch(
                api_database_url, query, d=demo.household_id, u=[viewer.id, member.id]
            )
            for name, query in snapshot_queries().items()
        }

    before = await snapshot()
    assert before["sessions"] == [(viewer.id,)]

    report = await reset_demo(today=TODAY)

    assert report.outcome is DemoResetOutcome.RESET
    assert await snapshot() == before


async def _running_job(url: str, household_id: int) -> int:
    [(job_id,)] = await _exec(
        url,
        "INSERT INTO procrastinate_jobs (queue_name, task_name, args, status) "
        "VALUES ('default', 'library.jobs.generate_thumbnail', CAST(:args AS jsonb), 'doing') "
        "RETURNING id",
        args=json.dumps({"household_id": household_id, "document_id": 1}),
    )
    return int(job_id)


async def test_a_running_job_delays_the_reset_which_then_goes_on(
    demo: SetupReport, api_database_url: str
) -> None:
    household_id = demo.household_id
    seeded = await _documents(api_database_url, household_id)
    await _a_visitors_night(api_database_url, household_id)
    job_id = await _running_job(api_database_url, household_id)

    async def finish_later() -> None:
        await asyncio.sleep(0.6)
        await _exec(
            api_database_url,
            "UPDATE procrastinate_jobs SET status = 'succeeded' WHERE id = :j",
            j=job_id,
        )

    finisher = asyncio.create_task(finish_later())
    report = await reset_demo(today=TODAY, job_wait=timedelta(seconds=20), poll_seconds=0.1)
    await finisher

    assert report.outcome is DemoResetOutcome.RESET
    assert report.waited_seconds >= 0.5
    assert await _documents(api_database_url, household_id) == seeded


async def test_a_job_that_outlasts_the_wait_stops_the_reset_and_fails_the_task(
    demo: SetupReport, api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    household_id = demo.household_id
    await _a_visitors_night(api_database_url, household_id)
    touched = await _documents(api_database_url, household_id)
    await _running_job(api_database_url, household_id)

    report = await reset_demo(today=TODAY, job_wait=timedelta(seconds=0.3), poll_seconds=0.1)

    assert report.outcome is DemoResetOutcome.REFUSED
    assert report.refusal is not None and "is running" in report.refusal
    # The visitors are gone (the first step), the content is not reset.
    assert await _fetch(api_database_url, "SELECT count(*) FROM users WHERE is_demo") == [(0,)]
    assert await _documents(api_database_url, household_id) == touched

    monkeypatch.setenv("LIBRARY_DEMO_ENABLED", "true")
    monkeypatch.setattr(demo_reset_module, "JOB_WAIT", timedelta(seconds=0.2))
    monkeypatch.setattr(demo_reset_module, "JOB_POLL_SECONDS", 0.1)
    get_settings.cache_clear()
    with pytest.raises(DemoResetRefusedError, match="is running"):
        await jobs.demo_reset(timestamp=0)


async def test_a_visitor_who_arrives_during_the_wait_is_gone_after_a_refused_reset(
    demo: SetupReport, api_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reset deletes demo accounts again after the wait. When the reset is then
    refused, that second round must not be rolled back with it."""
    household_id = demo.household_id
    await _running_job(api_database_url, household_id)
    real_wait = demo_reset_module._wait_for_jobs

    async def wait_while_a_visitor_arrives(*args: Any, **kwargs: Any) -> float:
        await _a_visitors_night(api_database_url, household_id)
        return await real_wait(*args, **kwargs)

    monkeypatch.setattr(demo_reset_module, "_wait_for_jobs", wait_while_a_visitor_arrives)

    report = await reset_demo(today=TODAY, job_wait=timedelta(seconds=0.3), poll_seconds=0.1)

    assert report.outcome is DemoResetOutcome.REFUSED
    assert await _fetch(api_database_url, "SELECT count(*) FROM users WHERE is_demo") == [(0,)]
    assert report.demo_accounts_deleted == 2


async def test_with_no_demo_household_a_reset_does_nothing(
    created_households: None, api_database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    visitor = await asyncio.to_thread(create_user, api_database_url)
    await _exec(api_database_url, "UPDATE users SET is_demo = true WHERE id = :u", u=visitor.id)

    with caplog.at_level(logging.INFO, logger="library.demo.reset"):
        report = await reset_demo(today=TODAY)

    assert report.outcome is DemoResetOutcome.NO_DEMO
    assert report.household_id is None
    # Not even a stray demo account is touched without a demo household.
    assert await _fetch(api_database_url, "SELECT count(*) FROM users WHERE is_demo") == [(1,)]
    assert "demo reset: no demo household, nothing to do" in caplog.text


@pytest.fixture
def reset_spy(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []

    async def spy(*_: object, **__: object) -> Any:
        calls.append(1)
        return demo_reset_module.DemoResetReport(outcome=DemoResetOutcome.NO_DEMO)

    monkeypatch.setattr(demo_reset_module, "reset_demo", spy)
    return calls


async def test_the_periodic_task_does_nothing_while_the_demo_is_off(
    reset_spy: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LIBRARY_DEMO_ENABLED", raising=False)
    get_settings.cache_clear()
    assert get_settings().demo_enabled is False

    await jobs.demo_reset(timestamp=0)

    assert reset_spy == []

    monkeypatch.setenv("LIBRARY_DEMO_ENABLED", "true")
    get_settings.cache_clear()

    await jobs.demo_reset(timestamp=0)

    assert reset_spy == [1]


def test_the_periodic_task_runs_at_0407_utc_under_its_own_lock() -> None:
    periodic = jobs.job_app.periodic_registry.periodic_tasks[("library.jobs.demo_reset", "")]
    assert periodic.cron == "7 4 * * *"
    assert periodic.task is jobs.demo_reset
    assert periodic.task.lock == periodic.task.queueing_lock == "library.jobs.demo_reset"
    assert periodic.task.priority == jobs.PERIODIC_PRIORITY
    assert periodic.task.retry_strategy is None
