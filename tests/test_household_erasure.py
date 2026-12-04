"""Erasing a household, resetting one, and what stops anything new landing in one being erased.

docs/admin.md §1.1.5, docs/api.md §1.26.5 and docs/architecture.md §1.3.3.
The acceptance criteria this proves:

- erasing A leaves B's rows and every file outside A's root byte for byte,
  and A's storage root is gone, with A holding a row in every household
  table beforehand;
- every base table with a ``household_id`` is one erasure deletes, one that
  ties a user or credential to a household, or one kept on purpose (the
  catalog guard);
- an erasure that stops halfway finishes when run again, and one that finds
  a running job of the household waits for it;
- from the moment a household is marked, no request, MCP call, job, invite
  or membership change works in it;
- only an owner erases, and only by typing the household's exact name;
  household 1 is refused while legacy files remain;
- reset empties the content and keeps the members.
"""

import asyncio
import hashlib
import json
import secrets
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from procrastinate.testing import InMemoryConnector
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

from library import jobs, tenancy
from library.auth.deps import NO_HOUSEHOLD_DETAIL
from library.cli import app as cli_app
from library.households import erase
from library.households.service import add_member
from library.models import (
    TENANT_TABLES,
    Base,
    DocumentChunk,
    Household,
    HouseholdEmailSender,
    HouseholdEmailToken,
    HouseholdExport,
    HouseholdInvite,
    HouseholdPdfPassword,
    HouseholdRole,
    HouseholdSetting,
    IngestionEvent,
    LineLabel,
    PaymentOverride,
    SpendLine,
    SpendLineOrigin,
    User,
)
from library.storage import exports_dir, household_root
from tests.conftest import AuthUser, OpenClient, create_user, fetch_all, seed_new_household
from tests.isolation.corpus import (
    ACTOR_PASSWORD,
    MONEY_AMOUNT,
    HouseholdCorpus,
    _actor,
    _household_corpus,
)
from tests.test_households_api import _household_with
from tests.test_tenancy_context import bearer, execute, make_token

pytestmark = [pytest.mark.integration]

runner = CliRunner()


def _off_loop[T](function: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """``function(...)``, in a thread of its own when an event loop runs here.

    The suite's ``fetch_all`` and ``execute`` call ``asyncio.run``, which an
    async test's own loop forbids.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return function(*args, **kwargs)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(function, *args, **kwargs).result()


def _fetch(url: str, query: str, **params: object) -> list[tuple[object, ...]]:
    return _off_loop(fetch_all, url, query, **params)


def _exec(url: str, query: str, **params: object) -> list[Any]:
    return _off_loop(execute, url, query, **params)


# ----------------------------------------------------------------- the twins


@dataclass(frozen=True)
class Twins:
    """Two households holding the same corpus, and a row in every household table each."""

    a: HouseholdCorpus
    b: HouseholdCorpus
    a_name: str
    b_name: str
    owner_a: AuthUser
    owner_b: AuthUser
    #: A member of both, whose token is bound to A.
    member: AuthUser
    member_token: str
    owner_a_token: str


async def _every_other_table(
    session: AsyncSession, corpus: HouseholdCorpus, owner_id: int, data_dir: Path
) -> None:
    """A row in each household table the isolation corpus leaves empty, and an export file."""
    household_id = corpus.household_id
    with tenancy.household_context(household_id):
        session.add_all(
            [
                DocumentChunk(
                    household_id=household_id,
                    document_id=corpus.letter_document_id,
                    chunk_index=0,
                    text=f"Twin chunk {corpus.marker}",
                    embedding=[0.0] * 1024,
                ),
                IngestionEvent(
                    household_id=household_id,
                    document_id=corpus.letter_document_id,
                    event="received",
                    detail={},
                ),
                PaymentOverride(
                    household_id=household_id,
                    kind="SPLIT",
                    doc_a=min(corpus.due_document_id, corpus.made_document_id),
                    doc_b=max(corpus.due_document_id, corpus.made_document_id),
                ),
                HouseholdSetting(household_id=household_id),
                HouseholdPdfPassword(
                    household_id=household_id, ciphertext="fixture-ciphertext", position=0
                ),
                HouseholdEmailToken(
                    household_id=household_id,
                    token_hash=secrets.token_hex(32),
                    ciphertext="fixture-token-ciphertext",
                ),
                HouseholdEmailSender(
                    household_id=household_id,
                    address=f"sender-{corpus.letter}-{corpus.marker}@example.com",
                ),
                HouseholdInvite(
                    household_id=household_id,
                    email=f"invitee-{corpus.letter}@example.com",
                    role="member",
                    token_hash=hashlib.sha256(secrets.token_bytes(16)).hexdigest(),
                    expires_at=datetime.now(UTC) + timedelta(days=7),
                ),
            ]
        )
        line = SpendLine(
            household_id=household_id,
            document_id=corpus.due_document_id,
            amount=MONEY_AMOUNT,
            origin=SpendLineOrigin.MANUAL,
        )
        session.add(line)
        await session.flush()
        session.add(
            LineLabel(
                household_id=household_id,
                line_id=line.id,
                facet_id=corpus.facet_id,
                facet_value_id=corpus.facet_value_id,
            )
        )
        export = HouseholdExport(
            household_id=household_id,
            requested_by_user_id=owner_id,
            status="ready",
            expires_at=datetime.now(UTC) + timedelta(days=7),
        )
        session.add(export)
        await session.flush()
    directory = exports_dir(household_id, data_dir=data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"export-{export.id}.zip").write_bytes(f"PK twin export {corpus.marker}".encode())


async def seed_twins(owner_url: str, data_dir: Path) -> Twins:
    """Households A and B as the isolation corpus has them, plus every other table."""
    engine = create_async_engine(owner_url, poolclass=NullPool)
    suffix = uuid.uuid4().hex[:8]
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            household_a = Household(name=f"Erase A {suffix}")
            household_b = Household(name=f"Erase B {suffix}")
            session.add_all([household_a, household_b])
            await session.flush()
            a_id, b_id = household_a.id, household_b.id
            from library.households.seed import seed_household

            for household_id in (a_id, b_id):
                await seed_household(session, household_id)
            actor_a = await _actor(session, "a", {a_id: HouseholdRole.OWNER}, None)
            actor_b = await _actor(session, "b", {b_id: HouseholdRole.OWNER}, None)
            actor_m = await _actor(
                session, "m", {a_id: HouseholdRole.MEMBER, b_id: HouseholdRole.MEMBER}, a_id
            )
            corpus_a = await _household_corpus(session, "a", a_id, actor_a, actor_m, data_dir)
            corpus_b = await _household_corpus(session, "b", b_id, actor_b, actor_m, data_dir)
            await _every_other_table(session, corpus_a, actor_a.user_id, data_dir)
            await _every_other_table(session, corpus_b, actor_b.user_id, data_dir)
            await session.commit()
    finally:
        await engine.dispose()

    def user(actor: Any, household_id: int) -> AuthUser:
        return AuthUser(actor.user_id, actor.username, ACTOR_PASSWORD, household_id)

    return Twins(
        a=corpus_a,
        b=corpus_b,
        a_name=household_a.name,
        b_name=household_b.name,
        owner_a=user(actor_a, a_id),
        owner_b=user(actor_b, b_id),
        member=user(actor_m, a_id),
        member_token=actor_m.token,
        owner_a_token=actor_a.token,
    )


def _rows(url: str, table: str, household_id: int) -> list[str]:
    """Every row of ``table`` in the household, as sorted JSON text, read as the owner."""
    return sorted(
        str(row[0])
        for row in _fetch(
            url,
            # The table name comes from TENANT_TABLES, never from input.
            f"SELECT CAST(to_jsonb(t) AS text) FROM {table} t WHERE household_id = :h",
            h=household_id,
        )
    )


def _counts(url: str, household_id: int) -> dict[str, int]:
    return {table: len(_rows(url, table, household_id)) for table in sorted(TENANT_TABLES)}


def _files(root: Path, *, skip: Path | None = None) -> dict[str, bytes]:
    """Every file under ``root`` by relative path, with its bytes; none under ``skip``."""
    found: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or (skip is not None and path.is_relative_to(skip)):
            continue
        found[str(path.relative_to(root))] = path.read_bytes()
    return found


def _legacy_file(data_dir: Path) -> Path:
    """A file in the legacy layout: household 1's, from before households had roots."""
    digest = hashlib.sha256(b"legacy original").hexdigest()
    path = data_dir / "originals" / digest[:2] / digest[2:4] / digest
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"legacy original")
    return path


def _mark(url: str, household_id: int, *, ago: timedelta = timedelta(0)) -> None:
    _exec(
        url,
        "UPDATE households SET erasing_at = now() - CAST(:ago AS interval) WHERE id = :h",
        ago=ago,
        h=household_id,
    )


# --------------------------------------------------------------- the erasure


@pytest.mark.usefixtures("worker_database")
async def test_erasing_a_leaves_b_and_every_file_outside_a_untouched(
    api_database_url: str, tmp_path: Path, cleanup_households: list[int]
) -> None:
    twins = await seed_twins(api_database_url, tmp_path)
    a, b = twins.a.household_id, twins.b.household_id
    cleanup_households.extend([a, b])
    legacy = _legacy_file(tmp_path)

    # A holds a row in every household table, so a table erasure missed shows.
    empty = sorted(table for table, count in _counts(api_database_url, a).items() if count == 0)
    assert empty == [], f"the twins leave these household tables empty in A: {empty}"
    others = {h: {t: _rows(api_database_url, t, h) for t in TENANT_TABLES} for h in (b, 1)}
    a_root = household_root(a, data_dir=tmp_path)
    assert (a_root / "originals").is_dir() and (a_root / "exports").is_dir()
    files_outside_a = _files(tmp_path, skip=a_root)
    assert legacy.relative_to(tmp_path).as_posix() in files_outside_a
    assert any(path.startswith(f"households/{b}/originals/") for path in files_outside_a)

    _mark(api_database_url, a)
    report = await erase.run_erasure(a)

    assert report.outcome is erase.ErasureOutcome.ERASED
    assert report.members == 2
    assert report.rows["documents"] == len(twins.a.document_ids)
    assert _counts(api_database_url, a) == dict.fromkeys(sorted(TENANT_TABLES), 0)
    assert _fetch(api_database_url, "SELECT id FROM households WHERE id = :h", h=a) == []
    assert (
        _fetch(
            api_database_url,
            "SELECT count(*) FROM household_memberships WHERE household_id = :h",
            h=a,
        )[0][0]
        == 0
    )
    assert not a_root.exists()
    # Everything else, byte for byte: B's rows, household 1's, and every file.
    for household_id, before in others.items():
        after = {t: _rows(api_database_url, t, household_id) for t in TENANT_TABLES}
        changed = sorted(t for t in TENANT_TABLES if after[t] != before[t])
        assert changed == [], f"household {household_id}'s rows changed in {changed}"
    assert _files(tmp_path) == files_outside_a
    # The accounts stay: M is still in B; A's owner keeps their account, with
    # their API token revoked, and M's token bound to A is gone.
    assert _fetch(
        api_database_url,
        "SELECT household_id FROM household_memberships WHERE user_id = :u",
        u=twins.member.id,
    ) == [(b,)]
    tokens = _fetch(
        api_database_url,
        "SELECT user_id, household_id, revoked_at IS NOT NULL FROM api_tokens "
        "WHERE user_id IN (:a, :m) ORDER BY user_id",
        a=twins.owner_a.id,
        m=twins.member.id,
    )
    assert tokens == [(twins.owner_a.id, None, True)]
    assert _fetch(api_database_url, "SELECT id FROM users WHERE id = :u", u=twins.owner_a.id)


async def test_erasing_writes_one_content_free_log_line(
    api_database_url: str,
    tmp_path: Path,
    cleanup_households: list[int],
    worker_database: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    twins = await seed_twins(api_database_url, tmp_path)
    cleanup_households.extend([twins.a.household_id, twins.b.household_id])
    _mark(api_database_url, twins.a.household_id)

    with caplog.at_level("INFO", logger="library.households.erase"):
        await erase.run_erasure(twins.a.household_id)

    lines = [r.getMessage() for r in caplog.records if r.name == "library.households.erase"]
    erased = [line for line in lines if line.startswith("household erased:")]
    assert len(erased) == 1, lines
    assert f"household_id={twins.a.household_id}" in erased[0]
    for secret in (twins.a_name, twins.a.marker, twins.owner_a.username, "Twin"):
        assert secret not in erased[0]


def test_every_household_table_is_erased_or_kept_on_purpose(api_database_url: str) -> None:
    """The catalog guard: a new table with a ``household_id`` must be placed in one of the sets."""
    rows = _fetch(
        api_database_url,
        "SELECT c.table_name FROM information_schema.columns c "
        "JOIN information_schema.tables t "
        "  ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
        "WHERE c.table_schema = 'public' AND c.column_name = 'household_id' "
        "  AND t.table_type = 'BASE TABLE'",
    )
    catalog = {str(row[0]) for row in rows}

    assert erase.uncovered_household_tables(catalog) == set()
    # The guard goes red for a table no set names.
    assert erase.uncovered_household_tables(catalog | {"llm_spend_new"}) == {"llm_spend_new"}
    # Every household table erasure deletes, children first, is a tenant table.
    assert set(erase.erasure_tables()) == TENANT_TABLES - erase.SURVIVES_ERASURE
    order = [table.name for table in Base.metadata.sorted_tables]
    tables = erase.erasure_tables()
    assert tables == sorted(tables, key=order.index, reverse=True)
    assert {"household_memberships", "api_tokens", "oauth_grants"} == erase.ACCOUNT_TABLES


@pytest.mark.usefixtures("worker_database")
async def test_an_erasure_that_stops_halfway_finishes_when_run_again(
    api_database_url: str,
    tmp_path: Path,
    cleanup_households: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    twins = await seed_twins(api_database_url, tmp_path)
    a, b = twins.a.household_id, twins.b.household_id
    cleanup_households.extend([a, b])
    b_before = _counts(api_database_url, b)
    real = erase._delete_rows
    failed: list[str] = []

    async def dies_at_documents(session: AsyncSession, table: str, household_id: int) -> int:
        if table == "documents" and not failed:
            failed.append(table)
            raise ConnectionError("the worker died")
        return await real(session, table, household_id)

    monkeypatch.setattr(erase, "_delete_rows", dies_at_documents)
    _mark(api_database_url, a)

    with pytest.raises(ConnectionError):
        await erase.run_erasure(a)

    halfway = _counts(api_database_url, a)
    assert halfway["document_comments"] == 0  # deleted before documents, and committed
    assert halfway["documents"] > 0
    assert _fetch(api_database_url, "SELECT id FROM households WHERE id = :h", h=a) == [(a,)]

    report = await erase.run_erasure(a)

    assert report.outcome is erase.ErasureOutcome.ERASED
    assert _counts(api_database_url, a) == dict.fromkeys(sorted(TENANT_TABLES), 0)
    assert not household_root(a, data_dir=tmp_path).exists()
    assert _counts(api_database_url, b) == b_before
    # Run once more, the household gone: nothing to do, and nothing else touched.
    again = await erase.run_erasure(a)
    assert again.outcome is erase.ErasureOutcome.ALREADY_ERASED
    assert _counts(api_database_url, b) == b_before


def _job(url: str, task: str, status: str, **args: object) -> int:
    [(job_id,)] = _exec(
        url,
        "INSERT INTO procrastinate_jobs (queue_name, task_name, args, status) "
        "VALUES ('default', :task, CAST(:args AS jsonb), "
        "CAST(:status AS procrastinate_job_status)) RETURNING id",
        task=task,
        args=json.dumps(args),
        status=status,
    )
    return int(job_id)


def _job_ids(url: str) -> set[int]:
    return {int(row[0]) for row in _fetch(url, "SELECT id FROM procrastinate_jobs")}


@pytest.mark.usefixtures("worker_database")
async def test_queued_jobs_go_and_a_running_one_is_waited_for(
    api_database_url: str,
    tmp_path: Path,
    cleanup_households: list[int],
    job_connector: InMemoryConnector,
) -> None:
    twins = await seed_twins(api_database_url, tmp_path)
    a, b = twins.a.household_id, twins.b.household_id
    cleanup_households.extend([a, b])
    process = "library.jobs.process_document"
    queued_a = _job(api_database_url, process, "todo", household_id=a, document_id=1)
    # A job from before jobs named their household: tied to A through its document.
    legacy_a = _job(api_database_url, process, "todo", document_id=twins.a.letter_document_id)
    queued_b = _job(api_database_url, process, "todo", household_id=b, document_id=2)
    running_a = _job(api_database_url, process, "doing", household_id=a, document_id=3)
    documents_before = _counts(api_database_url, a)["documents"]
    _mark(api_database_url, a)

    await jobs.erase_household(household_id=a)

    remaining = _job_ids(api_database_url)
    assert queued_a not in remaining and legacy_a not in remaining
    assert {queued_b, running_a} <= remaining
    assert _counts(api_database_url, a)["documents"] == documents_before  # waiting
    requeued = [
        job
        for job in job_connector.jobs.values()
        if job["task_name"] == "library.jobs.erase_household"
    ]
    assert [job["args"] for job in requeued] == [{"household_id": a}]
    assert requeued[0]["scheduled_at"] is not None

    # Past the grace period the erasure goes on without the running job.
    _mark(api_database_url, a, ago=erase.RUNNING_JOB_GRACE + timedelta(minutes=1))
    report = await erase.run_erasure(a)

    assert report.outcome is erase.ErasureOutcome.ERASED
    assert {queued_b, running_a} <= _job_ids(api_database_url)
    assert _counts(api_database_url, a)["documents"] == 0


@pytest.mark.usefixtures("worker_database")
async def test_an_unmarked_household_is_not_erased(
    api_database_url: str, tmp_path: Path, cleanup_households: list[int]
) -> None:
    twins = await seed_twins(api_database_url, tmp_path)
    cleanup_households.extend([twins.a.household_id, twins.b.household_id])
    before = _counts(api_database_url, twins.a.household_id)

    with pytest.raises(erase.ErasureRefused, match="not marked for erasure"):
        await erase.run_erasure(twins.a.household_id)

    assert _counts(api_database_url, twins.a.household_id) == before


@pytest.mark.usefixtures("worker_database")
async def test_the_hourly_sweep_queues_an_erasure_that_has_no_job(
    api_database_url: str, cleanup_households: list[int], job_connector: InMemoryConnector
) -> None:
    owner = _off_loop(create_user, api_database_url)
    stale, fresh, queued = (
        _off_loop(_household_with, api_database_url, {owner: HouseholdRole.OWNER}) for _ in range(3)
    )
    cleanup_households.extend([stale, fresh, queued])
    _mark(api_database_url, stale, ago=timedelta(minutes=11))
    _mark(api_database_url, fresh, ago=timedelta(minutes=1))
    _mark(api_database_url, queued, ago=timedelta(minutes=11))
    _job(api_database_url, "library.jobs.erase_household", "todo", household_id=queued)

    await jobs.resume_household_erasures(timestamp=0)

    deferred = [
        job["args"]
        for job in job_connector.jobs.values()
        if job["task_name"] == "library.jobs.erase_household"
    ]
    assert deferred == [{"household_id": stale}]


# ------------------------------------------------ nothing lands while erasing


def test_only_an_owner_erases_and_only_by_its_exact_name(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    owner, admin, member, viewer = (create_user(api_database_url) for _ in range(4))
    household_id = _household_with(
        api_database_url,
        {
            owner: HouseholdRole.OWNER,
            admin: HouseholdRole.ADMIN,
            member: HouseholdRole.MEMBER,
            viewer: HouseholdRole.VIEWER,
        },
    )
    cleanup_households.append(household_id)
    [(name,)] = _fetch(
        api_database_url, "SELECT name FROM households WHERE id = :h", h=household_id
    )

    def erasing_at() -> object:
        return _fetch(
            api_database_url, "SELECT erasing_at FROM households WHERE id = :h", h=household_id
        )[0][0]

    for user in (admin, member, viewer):
        client = client_for(user)
        client.post("/api/auth/active-household", json={"household_id": household_id})
        refused = client.request("DELETE", "/api/household", json={"name": name})
        assert refused.status_code == 403, (user, refused.text)
        assert "needs the owner role" in refused.json()["detail"]
    assert erasing_at() is None

    client = client_for(owner)
    assert (
        client.post("/api/auth/active-household", json={"household_id": household_id}).status_code
        == 200
    )
    for wrong in (f"{name} ", str(name).upper(), "Isolation B"):
        response = client.request("DELETE", "/api/household", json={"name": wrong})
        assert response.status_code == 422, response.text
        assert "does not match" in response.json()["detail"]
    assert client.request("DELETE", "/api/household", json={}).status_code == 422
    assert erasing_at() is None

    erased = client.request("DELETE", "/api/household", json={"name": name})

    assert erased.status_code == 202, erased.text
    assert erased.json()["id"] == household_id
    assert erasing_at() is not None
    jobs_queued = _fetch(
        api_database_url,
        "SELECT args FROM procrastinate_jobs WHERE task_name = 'library.jobs.erase_household'",
    )
    assert jobs_queued == [({"household_id": household_id},)]
    # The household is gone for its owner at once: the session falls back to
    # the owner's only other household.
    assert client.get("/api/household").json()["id"] == 1


def test_household_1_with_legacy_files_is_refused(
    client_for: OpenClient, api_database_url: str, tmp_path: Path
) -> None:
    owner = create_user(api_database_url, role=HouseholdRole.OWNER, household_id=1)
    [(name,)] = _fetch(api_database_url, "SELECT name FROM households WHERE id = 1")
    client = client_for(owner)
    # After startup, which refuses while the legacy layout holds a file: one
    # that reappears later is still never erased with household 1's root.
    legacy = _legacy_file(tmp_path)
    try:
        response = client.request("DELETE", "/api/household", json={"name": name})

        assert response.status_code == 409, response.text
        assert "adopt-legacy" in response.json()["detail"]
        assert _fetch(api_database_url, "SELECT erasing_at FROM households WHERE id = 1") == [
            (None,)
        ]
        assert legacy.is_file()
    finally:
        # Household 1 must survive every test, whatever this one did.
        _exec(api_database_url, "UPDATE households SET erasing_at = NULL WHERE id = 1")


def test_a_household_being_erased_takes_nothing_new(
    client_for: OpenClient, api_database_url: str, cleanup_households: list[int]
) -> None:
    """Requests, switching, tokens, invites and new members are all refused from the mark on."""
    owner = create_user(api_database_url)
    member = create_user(api_database_url)  # also a member of household 1
    household_id = _household_with(
        api_database_url, {owner: HouseholdRole.OWNER, member: HouseholdRole.MEMBER}
    )
    cleanup_households.append(household_id)
    _exec(
        api_database_url,
        "DELETE FROM household_memberships WHERE user_id = :u AND household_id = 1",
        u=owner.id,
    )
    member_token = make_token(api_database_url, member, household_id)
    invited = create_user(api_database_url)
    owner_client = client_for(owner)
    invite = owner_client.post("/api/household/invites", json={"email": "invitee@example.com"})
    assert invite.status_code == 201, invite.text
    [(name,)] = _fetch(
        api_database_url, "SELECT name FROM households WHERE id = :h", h=household_id
    )

    assert owner_client.request("DELETE", "/api/household", json={"name": name}).status_code == 202

    # The owner's only household is gone: every household route, uploads and Ask included.
    for method, path in (("POST", "/api/notes"), ("POST", "/api/ask"), ("GET", "/api/documents")):
        refused = owner_client.request(method, path, json={})
        assert refused.status_code == 403, (path, refused.text)
        assert refused.json()["detail"] == NO_HOUSEHOLD_DETAIL
    member_client = client_for(member)
    listed = {h["id"] for h in member_client.get("/api/households").json()}
    assert household_id not in listed and 1 in listed
    switch = member_client.post("/api/auth/active-household", json={"household_id": household_id})
    assert switch.status_code == 403
    by_token = member_client.get("/api/documents", headers=bearer(member_token))
    assert by_token.status_code == 403
    # An invite to it cannot be accepted, and no one can be added to it.
    accept = client_for(invited).post("/api/invites/accept", json={"token": invite.json()["token"]})
    assert accept.status_code == 410, accept.text
    assert "being erased" in accept.json()["detail"]

    async def add() -> None:
        engine = create_async_engine(api_database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine) as session:
                user = await session.get(User, invited.id)
                assert user is not None
                await add_member(session, household_id, user, HouseholdRole.MEMBER)
        finally:
            await engine.dispose()

    with pytest.raises(tenancy.HouseholdErasingError):
        asyncio.run(add())
    assert (
        _fetch(
            api_database_url,
            "SELECT user_id FROM household_memberships WHERE household_id = :h AND user_id = :u",
            h=household_id,
            u=invited.id,
        )
        == []
    )


@pytest.mark.usefixtures("worker_database")
async def test_a_job_refuses_to_start_in_a_household_being_erased(
    api_database_url: str, tmp_path: Path, cleanup_households: list[int]
) -> None:
    twins = await seed_twins(api_database_url, tmp_path)
    cleanup_households.extend([twins.a.household_id, twins.b.household_id])
    _mark(api_database_url, twins.a.household_id)

    with pytest.raises(tenancy.HouseholdErasingError):
        await jobs.generate_thumbnail(
            document_id=twins.a.letter_document_id, household_id=twins.a.household_id
        )


# ------------------------------------------------------------------- reset


@pytest.fixture
def cli_env(
    app_database_url: str,
    system_database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Path]:
    """The CLI on the API test database as a deployment has it, data directory in ``tmp_path``."""
    from library.config import get_settings

    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def test_reset_empties_the_content_and_keeps_the_members(
    api_database_url: str, cli_env: Path, cleanup_households: list[int]
) -> None:
    twins = asyncio.run(seed_twins(api_database_url, cli_env))
    a, b = twins.a.household_id, twins.b.household_id
    cleanup_households.extend([a, b])
    b_rows = {t: _rows(api_database_url, t, b) for t in TENANT_TABLES}
    b_root = household_root(b, data_dir=cli_env)
    b_files = _files(b_root)
    members = _fetch(
        api_database_url,
        "SELECT user_id, role FROM household_memberships WHERE household_id = :h ORDER BY user_id",
        h=a,
    )

    refused = runner.invoke(
        cli_app, ["household", "reset", "--household", str(a), "--confirm", twins.b_name]
    )
    assert refused.exit_code == 1
    assert "does not match" in refused.output
    assert _counts(api_database_url, a)["documents"] > 0

    result = runner.invoke(
        cli_app, ["household", "reset", "--household", str(a), "--confirm", twins.a_name]
    )

    assert result.exit_code == 0, result.output
    after = _counts(api_database_url, a)
    # What a new household is seeded with, to compare the reseed against.
    [(fresh,)] = _exec(
        api_database_url, "INSERT INTO households (name) VALUES ('Fresh') RETURNING id"
    )
    cleanup_households.append(int(fresh))
    asyncio.run(seed_new_household(api_database_url, int(fresh)))
    seeded = {t: n for t, n in _counts(api_database_url, int(fresh)).items() if n}
    kept = {
        "household_invites",
        "household_settings",
        "household_pdf_passwords",
        "household_email_tokens",
        "household_email_senders",
        "recipients",
        *seeded,
    }
    emptied = {t: n for t, n in after.items() if t not in kept and n}
    assert emptied == {}, f"reset left content in {emptied}"
    assert after["household_invites"] == 1 and after["household_settings"] == 1
    assert after["household_pdf_passwords"] == 1
    assert after["household_email_tokens"] == after["household_email_senders"] == 1
    assert {t: after[t] for t in seeded} == seeded
    assert seeded["kinds"] == 15
    recipients = _fetch(
        api_database_url,
        "SELECT user_id FROM recipients WHERE household_id = :h ORDER BY user_id",
        h=a,
    )
    assert recipients == [(user_id,) for user_id, _ in members]
    assert (
        _fetch(
            api_database_url,
            "SELECT user_id, role FROM household_memberships WHERE household_id = :h "
            "ORDER BY user_id",
            h=a,
        )
        == members
    )
    assert _fetch(api_database_url, "SELECT erasing_at FROM households WHERE id = :h", h=a) == [
        (None,)
    ]
    a_root = household_root(a, data_dir=cli_env)
    assert _files(a_root) == {}
    assert {t: _rows(api_database_url, t, b) for t in TENANT_TABLES} == b_rows
    assert _files(b_root) == b_files
    assert f"reset household {a}" in result.output
