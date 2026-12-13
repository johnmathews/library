"""Tests for the `library` account-management CLI (typer)."""

import asyncio
import datetime
import hashlib
import io
import json
import re
import uuid
from collections.abc import Iterator
from pathlib import Path

import pikepdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate import PsycopgConnector
from procrastinate.testing import InMemoryConnector
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool
from typer.testing import CliRunner

import library.cli as cli_module
from library.ask.recall_eval import RecallVerdict, score_recall
from library.ask.recall_scenarios import CORPUS
from library.auth.deps import HOUSEHOLD_HEADER
from library.auth.passwords import verify_password
from library.cli import app
from library.config import get_settings
from library.extraction.extractor import PROMPT_VERSION
from library.extraction.judge import FieldVerdict, JudgeResult
from library.jobs import job_app, procrastinate_conninfo
from library.models import (
    Document,
    DocumentChunk,
    DocumentPage,
    DocumentSource,
    DocumentStatus,
    IngestionEvent,
    Kind,
    Recipient,
    ReviewStatus,
)
from library.storage import path_for, store
from tests.conftest import AuthUser, create_user, fetch_all, login
from tests.ocr_fixtures import encrypt_pdf, make_text_pdf
from tests.test_auth import execute_sql
from tests.test_tenancy_context import execute

pytestmark = pytest.mark.integration

runner = CliRunner()


def _seed_document(
    database_url: str,
    marker: str,
    *,
    ocr_text: str | None,
    with_chunk: bool,
    with_page: bool = False,
    summary: str | None = None,
) -> int:
    """Insert a document (optionally with one chunk and/or one page) and return its id."""

    async def _insert() -> int:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                document = Document(
                    sha256=uuid.uuid4().hex * 2,
                    mime_type="application/pdf",
                    source=DocumentSource.UPLOAD,
                    ocr_text=ocr_text,
                    status=DocumentStatus.INDEXED,
                    summary=summary,
                )
                session.add(document)
                await session.commit()
                if with_chunk:
                    session.add(
                        DocumentChunk(
                            document_id=document.id,
                            chunk_index=1,
                            text="existing",
                            embedding=[0.0] * 1024,
                        )
                    )
                    await session.commit()
                if with_page:
                    session.add(
                        DocumentPage(
                            document_id=document.id,
                            page_number=1,
                            markdown="# Page 1",
                            char_count=8,
                        )
                    )
                    await session.commit()
                return document.id
        finally:
            await engine.dispose()

    return asyncio.run(_insert())


@pytest.fixture
def cli_database_url(api_database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Point settings at the API test database for CLI commands."""
    monkeypatch.setenv("LIBRARY_DATABASE_URL", api_database_url)
    get_settings.cache_clear()
    yield api_database_url
    get_settings.cache_clear()


def test_redact_database_url_blanks_a_present_password() -> None:
    redacted = cli_module._redact_database_url(
        "postgresql+asyncpg://library:secret@db:5432/library"
    )
    assert "secret" not in redacted
    assert redacted == "postgresql+asyncpg://library:***@db:5432/library"


def test_redact_database_url_tolerates_no_password() -> None:
    redacted = cli_module._redact_database_url("postgresql+asyncpg://library@db:5432/library")
    assert redacted == "postgresql+asyncpg://library@db:5432/library"


def test_redact_database_url_does_not_leak_a_password_containing_an_unencoded_at() -> None:
    """The regex this replaced anchored on the first unencoded '@', so a
    password containing one leaked its own tail: 'lib:p@ss@db/library'
    redacted to '...lib:***@ss@db/library'. `_redact_database_url` uses
    `urlsplit`'s `rpartition("@")` (the LAST '@' in the netloc, per RFC 3986)
    instead, so the whole password is blanked regardless of what characters
    it contains. (`sqlalchemy.engine.make_url` was tried first and rejected:
    its own URL parser has the identical "first @" bug, verified by executing
    it against this exact string — see the function's docstring.)"""
    redacted = cli_module._redact_database_url("postgresql+asyncpg://lib:p@ss@db/library")
    assert "p@ss" not in redacted
    assert "ss@db" not in redacted
    assert redacted == "postgresql+asyncpg://lib:***@db/library"


def unique_username() -> str:
    return f"cli-{uuid.uuid4().hex[:12]}"


def password_hash_of(database_url: str, username: str) -> str:
    [(value,)] = fetch_all(
        database_url, "SELECT password_hash FROM users WHERE username = :u", u=username
    )
    return value


def test_user_add_with_prompt(cli_database_url: str) -> None:
    username = unique_username()
    result = runner.invoke(
        app,
        ["user", "add", username, "--display-name", "Test Person", "--household", "1"],
        input="hunter2hunter2\nhunter2hunter2\n",
    )
    assert result.exit_code == 0, result.output
    [(display_name, is_active)] = fetch_all(
        cli_database_url,
        "SELECT display_name, is_active FROM users WHERE username = :u",
        u=username,
    )
    assert display_name == "Test Person"
    assert is_active is True
    stored = password_hash_of(cli_database_url, username)
    assert stored.startswith("$argon2id$")
    assert verify_password("hunter2hunter2", stored)
    # 14 characters: the policy warns, and the operator's choice stands.
    assert "warning: The password is too short" in result.output


def test_user_add_strong_password_saves_without_warning(cli_database_url: str) -> None:
    username = unique_username()
    result = runner.invoke(
        app,
        ["user", "add", username, "--password-stdin", "--household", "1"],
        input="plum tractor quietly orbits\n",
    )
    assert result.exit_code == 0, result.output
    assert "warning" not in result.output
    assert verify_password(
        "plum tractor quietly orbits", password_hash_of(cli_database_url, username)
    )


def test_user_add_common_password_warns_with_the_reason(cli_database_url: str) -> None:
    username = unique_username()
    result = runner.invoke(
        app,
        ["user", "add", username, "--password-stdin", "--household", "1"],
        input="passwordpassword\n",
    )
    assert result.exit_code == 0, result.output
    assert "warning: The password is too easy to guess" in result.output
    assert "Saved anyway" in result.output
    assert verify_password("passwordpassword", password_hash_of(cli_database_url, username))


def test_user_add_password_stdin(cli_database_url: str) -> None:
    username = unique_username()
    result = runner.invoke(
        app,
        ["user", "add", username, "--password-stdin", "--household", "1"],
        input="from-stdin-pw\n",
    )
    assert result.exit_code == 0, result.output
    assert verify_password("from-stdin-pw", password_hash_of(cli_database_url, username))


@pytest.mark.parametrize(("flags", "role"), [([], "member"), (["--admin"], "owner")])
def test_user_add_joins_the_household_named(
    cli_database_url: str, flags: list[str], role: str
) -> None:
    """``--household 1``: a member, or with ``--admin`` its owner."""
    username = unique_username()
    result = runner.invoke(
        app,
        ["user", "add", username, *flags, "--password-stdin", "--household", "1"],
        input="from-stdin-pw\n",
    )
    assert result.exit_code == 0, result.output
    rows = fetch_all(
        cli_database_url,
        "SELECT m.household_id, m.role FROM household_memberships m "
        "JOIN users u ON u.id = m.user_id WHERE u.username = :u",
        u=username,
    )
    assert rows == [(1, role)]


def test_user_add_without_a_household_option_is_refused(cli_database_url: str) -> None:
    """Household 1 is no longer where a user lands for want of another (W37)."""
    username = unique_username()
    result = runner.invoke(
        app, ["user", "add", username, "--password-stdin"], input="from-stdin-pw\n"
    )
    assert result.exit_code == 1
    assert "--new-household NAME, --household-of USER or --household ID" in result.output
    assert fetch_all(cli_database_url, "SELECT 1 FROM users WHERE username = :u", u=username) == []


def _memberships(database_url: str, username: str) -> list[tuple[object, ...]]:
    return fetch_all(
        database_url,
        "SELECT m.household_id, m.role FROM household_memberships m "
        "JOIN users u ON u.id = m.user_id WHERE u.username = :u ORDER BY m.household_id",
        u=username,
    )


@pytest.mark.usefixtures("created_households")
def test_user_add_new_household_and_its_user_sees_nothing_of_household_1(
    cli_database_url: str, api_app: FastAPI, app_database_url: str, seeded_document_id: int
) -> None:
    """Acceptance: a second household made from the CLI, whose owner signs in
    and finds none of household 1's documents, vocabulary or members."""
    username = unique_username()
    result = runner.invoke(
        app,
        [
            "user",
            "add",
            username,
            "--new-household",
            "Example second household",
            "--password-stdin",
        ],
        input="from-stdin-pw\n",
    )
    assert result.exit_code == 0, result.output
    [(household_id, role)] = _memberships(cli_database_url, username)
    assert household_id != 1
    assert role == "owner"
    assert f"the new household {household_id} (Example second household)" in result.output
    [(kinds,)] = fetch_all(
        cli_database_url, "SELECT count(*) FROM kinds WHERE household_id = :h", h=household_id
    )
    assert kinds == 16

    user = AuthUser(id=0, username=username, password="from-stdin-pw", household_id=household_id)
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(app_database_url))
    with job_app.replace_connector(connector), TestClient(api_app) as client:
        login(client, user)
        documents = client.get("/api/documents")
        one = client.get(f"/api/documents/{seeded_document_id}")
        members = client.get("/api/household/members")
        recipients = client.get("/api/recipients")
    assert documents.status_code == 200
    assert documents.headers[HOUSEHOLD_HEADER] == str(household_id)
    assert documents.json()["total"] == 0
    assert one.status_code == 404
    assert [m["username"] for m in members.json()] == [username]
    assert [r["name"] for r in recipients.json()] == [username]


@pytest.mark.usefixtures("created_households")
def test_user_add_household_of_joins_that_users_household(cli_database_url: str) -> None:
    founder = unique_username()
    assert (
        runner.invoke(
            app,
            ["user", "add", founder, "--new-household", "Example", "--password-stdin"],
            input="pw-pw-pw\n",
        ).exit_code
        == 0
    )
    [(household_id, _)] = _memberships(cli_database_url, founder)
    joiner = unique_username()
    result = runner.invoke(
        app,
        ["user", "add", joiner, "--household-of", founder, "--password-stdin"],
        input="pw-pw-pw\n",
    )
    assert result.exit_code == 0, result.output
    assert _memberships(cli_database_url, joiner) == [(household_id, "member")]
    recipients = fetch_all(
        cli_database_url,
        "SELECT r.household_id FROM recipients r JOIN users u ON u.id = r.user_id "
        "WHERE u.username = :u",
        u=joiner,
    )
    assert recipients == [(household_id,)]


@pytest.mark.parametrize(
    ("flags", "message"),
    [
        (["--new-household", "X", "--household", "1"], "not several"),
        (["--household-of", "someone", "--household", "1"], "not several"),
        (["--new-household", "X", "--role", "member"], "owns it"),
        (["--new-household", "  "], "needs a name"),
        (["--household", "1", "--role", "boss"], "--role must be"),
        (["--household", "999999999"], "no household 999999999"),
        (["--household-of", "nobody-at-all"], "nobody-at-all"),
    ],
)
def test_user_add_refuses_an_unclear_household(
    cli_database_url: str, flags: list[str], message: str
) -> None:
    username = unique_username()
    result = runner.invoke(
        app, ["user", "add", username, *flags, "--password-stdin"], input="pw-pw-pw\n"
    )
    assert result.exit_code == 1, result.output
    assert message in result.output
    assert fetch_all(cli_database_url, "SELECT 1 FROM users WHERE username = :u", u=username) == []


def test_user_add_household_of_a_user_in_two_households_fails(cli_database_url: str) -> None:
    both = create_user(cli_database_url)
    other = _bare_household(cli_database_url)
    try:
        execute_sql(
            cli_database_url,
            "INSERT INTO household_memberships (household_id, user_id, role) "
            f"VALUES ({other}, {both.id}, 'member')",
        )
        result = runner.invoke(
            app,
            ["user", "add", unique_username(), "--household-of", both.username, "--password-stdin"],
            input="pw-pw-pw\n",
        )
        assert result.exit_code == 1
        assert "several households" in result.output
    finally:
        execute_sql(
            cli_database_url, f"DELETE FROM household_memberships WHERE household_id = {other}"
        )
        execute_sql(cli_database_url, f"DELETE FROM households WHERE id = {other}")


def _bare_household(database_url: str) -> int:
    [(household_id,)] = execute(
        database_url,
        "INSERT INTO households (name) VALUES (:n) RETURNING id",
        n=f"Bare {uuid.uuid4().hex[:8]}",
    )
    return int(household_id)


@pytest.mark.usefixtures("created_households")
def test_household_add_member(cli_database_url: str) -> None:
    founder = unique_username()
    runner.invoke(
        app,
        ["user", "add", founder, "--new-household", "Example", "--password-stdin"],
        input="pw-pw-pw\n",
    )
    [(household_id, _)] = _memberships(cli_database_url, founder)
    user = create_user(cli_database_url)

    added = runner.invoke(
        app,
        ["household", "add-member", user.username, "--household-of", founder, "--role", "admin"],
    )
    assert added.exit_code == 0, added.output
    assert f"added {user.username} to household {household_id} as admin" in added.output
    assert _memberships(cli_database_url, user.username) == [(1, "member"), (household_id, "admin")]
    recipients = fetch_all(
        cli_database_url,
        "SELECT household_id FROM recipients WHERE user_id = :u AND household_id = :h",
        u=user.id,
        h=household_id,
    )
    assert recipients == [(household_id,)]

    again = runner.invoke(
        app, ["household", "add-member", user.username, "--household", str(household_id)]
    )
    assert again.exit_code == 1
    assert "already a member" in again.output

    listed = runner.invoke(app, ["household", "list"])
    assert listed.exit_code == 0, listed.output
    assert f"{household_id}\tExample\t2 members\towners: {founder}" in listed.output


@pytest.mark.parametrize("flags", [[], ["--household", "1", "--household-of", "someone"]])
def test_household_add_member_needs_exactly_one_household(
    cli_database_url: str, flags: list[str]
) -> None:
    user = create_user(cli_database_url)
    result = runner.invoke(app, ["household", "add-member", user.username, *flags])
    assert result.exit_code == 1
    assert "exactly one of --household and --household-of" in result.output


def test_operator_commands_refuse_a_system_url_without_bypassrls(
    cli_database_url: str, app_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a role row-level security filters, an operator command would see no
    household and silently do nothing: it stops and says why instead."""
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", app_database_url)
    get_settings.cache_clear()
    refused = runner.invoke(app, ["household", "list"])
    assert refused.exit_code == 1
    assert "BYPASSRLS" in refused.output
    assert "LIBRARY_SYSTEM_DATABASE_URL" in refused.output

    monkeypatch.setenv("LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK", "true")
    get_settings.cache_clear()
    warned = runner.invoke(app, ["household", "list"])
    assert warned.exit_code == 0, warned.output
    assert "warning: LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK is set" in warned.output


def test_an_operator_command_with_no_system_url_says_to_run_it_in_the_worker(
    cli_database_url: str, app_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The api container has no system URL (docs/adr/0002), so there the
    system URL falls back to the app role's. An operator command run there
    stops before it touches anything and names the container that can run it."""
    monkeypatch.setenv("LIBRARY_DATABASE_URL", app_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", "")
    get_settings.cache_clear()
    user = create_user(cli_database_url)

    refused = runner.invoke(app, ["user", "disable", user.username])

    assert refused.exit_code == 1
    assert "only the worker container is given" in refused.output
    assert "docker compose exec worker library" in refused.output
    assert "LIBRARY_SYSTEM_DATABASE_URL is unset" in refused.output
    assert fetch_all(cli_database_url, "SELECT is_active FROM users WHERE id = :u", u=user.id) == [
        (True,)
    ]


def test_user_add_duplicate_username_fails(cli_database_url: str) -> None:
    existing = create_user(cli_database_url)
    result = runner.invoke(
        app,
        ["user", "add", existing.username, "--password-stdin", "--household", "1"],
        input="whatever\n",
    )
    assert result.exit_code != 0
    assert "exists" in result.output


def test_user_passwd_changes_hash(cli_database_url: str) -> None:
    user = create_user(cli_database_url)
    before = password_hash_of(cli_database_url, user.username)
    result = runner.invoke(
        app, ["user", "passwd", user.username], input="new-password-1\nnew-password-1\n"
    )
    assert result.exit_code == 0, result.output
    after = password_hash_of(cli_database_url, user.username)
    assert after != before
    assert verify_password("new-password-1", after)
    assert "warning: The password is too short" in result.output
    assert "password updated for" in result.output


def test_user_passwd_unknown_user_fails(cli_database_url: str) -> None:
    result = runner.invoke(app, ["user", "passwd", "no-such-user-xyz"], input="pw\npw\n")
    assert result.exit_code != 0


def test_user_disable_revokes_everything(cli_database_url: str) -> None:
    user = create_user(cli_database_url)
    execute_sql(
        cli_database_url,
        "INSERT INTO sessions (token_hash, user_id, expires_at)"
        " VALUES (:h, :uid, now() + interval '30 days')",
        h=f"hash-{user.id}-session",
        uid=user.id,
    )
    execute_sql(
        cli_database_url,
        "INSERT INTO api_tokens (user_id, name, token_hash) VALUES (:uid, 'tok', :h)",
        h=f"hash-{user.id}-token",
        uid=user.id,
    )
    # A connected OAuth app: client, grant, live access + refresh tokens.
    client_id = f"cli-client-{user.id}"
    execute_sql(
        cli_database_url,
        "INSERT INTO oauth_clients (client_id, client_name, client_info)"
        " VALUES (:cid, 'Test app', '{}'::jsonb)",
        cid=client_id,
    )
    execute_sql(
        cli_database_url,
        "INSERT INTO oauth_grants (user_id, client_id) VALUES (:uid, :cid)",
        uid=user.id,
        cid=client_id,
    )
    for kind in ("access", "refresh"):
        execute_sql(
            cli_database_url,
            "INSERT INTO oauth_tokens (grant_id, kind, token_hash, family_id, scopes, expires_at)"
            " SELECT id, :kind, :h, 'fam', '[]'::jsonb, now() + interval '1 hour'"
            " FROM oauth_grants WHERE user_id = :uid",
            kind=kind,
            h=f"hash-{user.id}-oauth-{kind}",
            uid=user.id,
        )

    result = runner.invoke(app, ["user", "disable", user.username])
    assert result.exit_code == 0, result.output

    [(is_active,)] = fetch_all(
        cli_database_url, "SELECT is_active FROM users WHERE id = :uid", uid=user.id
    )
    assert is_active is False
    assert (
        fetch_all(cli_database_url, "SELECT 1 FROM sessions WHERE user_id = :uid", uid=user.id)
        == []
    )
    [(revoked_at,)] = fetch_all(
        cli_database_url, "SELECT revoked_at FROM api_tokens WHERE user_id = :uid", uid=user.id
    )
    assert revoked_at is not None
    [(grant_revoked_at,)] = fetch_all(
        cli_database_url, "SELECT revoked_at FROM oauth_grants WHERE user_id = :uid", uid=user.id
    )
    assert grant_revoked_at is not None
    token_stamps = fetch_all(
        cli_database_url,
        "SELECT t.revoked_at FROM oauth_tokens t JOIN oauth_grants g ON g.id = t.grant_id"
        " WHERE g.user_id = :uid",
        uid=user.id,
    )
    assert len(token_stamps) == 2
    assert all(stamp is not None for (stamp,) in token_stamps)


def test_user_list_shows_users(cli_database_url: str) -> None:
    user = create_user(cli_database_url)
    result = runner.invoke(app, ["user", "list"])
    assert result.exit_code == 0, result.output
    assert user.username in result.output


def _is_admin(database_url: str, username: str) -> bool:
    [(value,)] = fetch_all(
        database_url, "SELECT is_admin FROM users WHERE username = :u", u=username
    )
    return value


def test_user_add_admin_flag_creates_admin(cli_database_url: str) -> None:
    username = unique_username()
    result = runner.invoke(
        app,
        ["user", "add", username, "--admin", "--password-stdin", "--household", "1"],
        input="pw-pw-pw\n",
    )
    assert result.exit_code == 0, result.output
    assert _is_admin(cli_database_url, username) is True


def test_user_add_without_admin_flag_is_not_admin(cli_database_url: str) -> None:
    username = unique_username()
    result = runner.invoke(
        app, ["user", "add", username, "--password-stdin", "--household", "1"], input="pw-pw-pw\n"
    )
    assert result.exit_code == 0, result.output
    assert _is_admin(cli_database_url, username) is False


def test_user_set_admin_grants_and_revokes(cli_database_url: str) -> None:
    user = create_user(cli_database_url)
    assert _is_admin(cli_database_url, user.username) is False

    grant = runner.invoke(app, ["user", "set-admin", user.username])
    assert grant.exit_code == 0, grant.output
    assert _is_admin(cli_database_url, user.username) is True

    revoke = runner.invoke(app, ["user", "set-admin", user.username, "--revoke"])
    assert revoke.exit_code == 0, revoke.output
    assert _is_admin(cli_database_url, user.username) is False


def test_user_set_admin_unknown_user_fails(cli_database_url: str) -> None:
    result = runner.invoke(app, ["user", "set-admin", "no-such-user-xyz"])
    assert result.exit_code != 0
    assert "no such user" in result.output


def test_backfill_embeddings_enqueues_only_unindexed(cli_database_url: str) -> None:
    needs = _seed_document(cli_database_url, "needs", ocr_text="real text", with_chunk=False)
    no_text = _seed_document(cli_database_url, "no-text", ocr_text=None, with_chunk=False)
    already = _seed_document(cli_database_url, "done", ocr_text="real text", with_chunk=True)

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill-embeddings"])
    assert result.exit_code == 0, result.output

    enqueued = {
        job["args"]["document_id"]
        for job in connector.jobs.values()
        if job["task_name"] == "library.jobs.embed_document"
    }
    assert needs in enqueued
    assert already not in enqueued  # already has chunks
    assert no_text not in enqueued  # no OCR text to embed


def test_backfill_embeddings_include_existing(cli_database_url: str) -> None:
    already = _seed_document(cli_database_url, "again", ocr_text="real text", with_chunk=True)
    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill-embeddings", "--include-existing"])
    assert result.exit_code == 0, result.output
    enqueued = {
        job["args"]["document_id"]
        for job in connector.jobs.values()
        if job["task_name"] == "library.jobs.embed_document"
    }
    assert already in enqueued


def _seed_validation_document(
    database_url: str,
    *,
    document_date: datetime.date | None,
    extra: dict[str, object] | None = None,
) -> int:
    """Insert a document with the given document_date (and extra) and return its id."""

    async def _insert() -> int:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                document = Document(
                    sha256=uuid.uuid4().hex * 2,
                    mime_type="application/pdf",
                    source=DocumentSource.UPLOAD,
                    ocr_text="some text",
                    status=DocumentStatus.INDEXED,
                    document_date=document_date,
                    extra=extra or {},
                )
                session.add(document)
                await session.commit()
                return document.id
        finally:
            await engine.dispose()

    return asyncio.run(_insert())


def _fetch_review_status(database_url: str, document_id: int) -> tuple[str, object]:
    """Return (review_status, extra) for the given document id."""
    [(review_status, extra)] = fetch_all(
        database_url,
        "SELECT review_status, extra FROM documents WHERE id = :id",
        id=document_id,
    )
    return review_status, extra


def test_backfill_validation_carries_a_resolution_forward(cli_database_url: str) -> None:
    """A finding a person resolved stays resolved; one resolved at another value flags."""
    future_date = datetime.date.today() + datetime.timedelta(days=30)

    def resolved_at(value: str) -> dict[str, object]:
        resolution = {
            "rule": "date_plausibility",
            "field": "document_date",
            "value": value,
            "resolved_at": "2026-12-13T10:00:00+00:00",
            "resolved_by": None,
        }
        return {"validation": {"findings": [], "resolved": [resolution]}}

    kept = _seed_validation_document(
        cli_database_url, document_date=future_date, extra=resolved_at(future_date.isoformat())
    )
    stale = _seed_validation_document(
        cli_database_url, document_date=future_date, extra=resolved_at("2020-01-01")
    )

    result = runner.invoke(app, ["backfill-validation"])

    assert result.exit_code == 0, result.output
    kept_status, kept_extra = _fetch_review_status(cli_database_url, kept)
    assert kept_status == ReviewStatus.UNREVIEWED
    assert isinstance(kept_extra, dict)
    assert kept_extra["validation"]["findings"] == []
    assert len(kept_extra["validation"]["resolved"]) == 1
    stale_status, stale_extra = _fetch_review_status(cli_database_url, stale)
    assert stale_status == ReviewStatus.NEEDS_REVIEW
    assert isinstance(stale_extra, dict)
    assert stale_extra["validation"]["resolved"] == []


def test_backfill_validation_sets_review_status(cli_database_url: str) -> None:
    future_date = datetime.date.today() + datetime.timedelta(days=30)
    future_doc = _seed_validation_document(cli_database_url, document_date=future_date)
    # A past date avoids the date_plausibility finding; no other fields trigger rules.
    past_date = datetime.date(2024, 1, 15)
    clean_doc = _seed_validation_document(cli_database_url, document_date=past_date)

    result = runner.invoke(app, ["backfill-validation"])

    assert result.exit_code == 0, result.output
    assert "revalidated" in result.output

    future_status, future_extra = _fetch_review_status(cli_database_url, future_doc)
    assert future_status == ReviewStatus.NEEDS_REVIEW
    assert isinstance(future_extra, dict)
    assert "validation" in future_extra
    assert len(future_extra["validation"]["findings"]) > 0

    clean_status, clean_extra = _fetch_review_status(cli_database_url, clean_doc)
    assert clean_status == ReviewStatus.UNREVIEWED
    assert isinstance(clean_extra, dict)
    assert "validation" in clean_extra


def _seed_eval_documents(database_url: str) -> tuple[int, int]:
    """Insert one reviewed doc (with corrections + fields_set) and one plain doc with OCR text.

    Returns (reviewed_id, plain_id).
    """

    async def _insert() -> tuple[int, int]:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                reviewed = Document(
                    sha256=uuid.uuid4().hex * 2,
                    mime_type="application/pdf",
                    source=DocumentSource.UPLOAD,
                    ocr_text="Invoice from Acme Corp dated 2024-01-15 total 99.00 EUR",
                    status=DocumentStatus.INDEXED,
                    extra={
                        "extraction": {
                            "prompt_version": "v1",
                            "model": "claude-3-5-sonnet-20241022",
                            "fields_set": ["title", "amount_total"],
                        },
                        "corrections": [{"field": "amount_total", "old": "99.00", "new": "109.00"}],
                    },
                )
                plain = Document(
                    sha256=uuid.uuid4().hex * 2,
                    mime_type="application/pdf",
                    source=DocumentSource.UPLOAD,
                    ocr_text="Receipt for office supplies 2024-02-20",
                    status=DocumentStatus.INDEXED,
                    extra={
                        "extraction": {
                            "prompt_version": "v1",
                            "model": "claude-3-5-sonnet-20241022",
                            "fields_set": ["title"],
                        },
                    },
                )
                session.add(reviewed)
                session.add(plain)
                await session.commit()
                return reviewed.id, plain.id
        finally:
            await engine.dispose()

    return asyncio.run(_insert())


def test_eval_extractions_persists_run(
    cli_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """eval-extractions --all inserts one EvalRun row with correct per_field and sample_size."""
    _seed_eval_documents(cli_database_url)

    # Stub the judge so no real Anthropic call is made. Both eligible docs have
    # OCR text, so the stub will be called twice (once per doc).
    async def _fake_judge(document: Document, *, client: object, settings: object) -> JudgeResult:
        return JudgeResult(verdicts=[FieldVerdict(field="title", verdict="correct", note=None)])

    monkeypatch.setenv("LIBRARY_ANTHROPIC_API_KEY", "sk-fake-key-for-testing")
    get_settings.cache_clear()
    monkeypatch.setattr(cli_module, "judge", _fake_judge)

    result = runner.invoke(app, ["eval-extractions", "--all"])
    assert result.exit_code == 0, result.output

    rows = fetch_all(cli_database_url, "SELECT sample_size, per_field FROM eval_runs")
    assert len(rows) == 1, f"Expected 1 eval_runs row, got {len(rows)}"
    sample_size, per_field = rows[0]
    # At least the two seeded docs (both have OCR text) must be judged. The
    # shared api_database_url accumulates rows across tests, so the count can
    # exceed 2 — assert a lower bound rather than an exact value.
    assert sample_size >= 2
    assert "title" in per_field


def test_backfill_markdown_enqueues_documents_without_pages(cli_database_url: str) -> None:
    needs = _seed_document(cli_database_url, "md-needs", ocr_text="some text", with_chunk=False)
    already = _seed_document(
        cli_database_url, "md-done", ocr_text="some text", with_chunk=False, with_page=True
    )

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill-markdown"])
    assert result.exit_code == 0, result.output

    enqueued = {
        job["args"]["document_id"]
        for job in connector.jobs.values()
        if job["task_name"] == "library.jobs.markdown_document"
    }
    assert needs in enqueued
    assert already not in enqueued  # already has pages


def test_backfill_summaries_enqueues_documents_without_summary(cli_database_url: str) -> None:
    needs = _seed_document(cli_database_url, "sum-needs", ocr_text="real text", with_chunk=True)
    already = _seed_document(
        cli_database_url, "sum-done", ocr_text="real text", with_chunk=True, summary="A summary."
    )

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill-summaries"])
    assert result.exit_code == 0, result.output

    enqueued = {
        job["args"]["document_id"]
        for job in connector.jobs.values()
        if job["task_name"] == "library.jobs.extract_document"
    }
    assert needs in enqueued
    assert already not in enqueued  # already has a summary


def test_backfill_summaries_respects_limit(cli_database_url: str) -> None:
    _seed_document(cli_database_url, "sum-a", ocr_text="real text", with_chunk=True)
    _seed_document(cli_database_url, "sum-b", ocr_text="real text", with_chunk=True)

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill-summaries", "--limit", "1"])
    assert result.exit_code == 0, result.output

    enqueued = [
        job
        for job in connector.jobs.values()
        if job["task_name"] == "library.jobs.extract_document"
    ]
    assert len(enqueued) == 1


def _seed_matter_document(database_url: str, marker: str, *, classified: bool) -> int:
    """Insert a non-deleted document, optionally already matter-classified."""

    async def _insert() -> int:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                document = Document(
                    sha256=uuid.uuid4().hex * 2,
                    mime_type="application/pdf",
                    source=DocumentSource.UPLOAD,
                    status=DocumentStatus.INDEXED,
                    extra={"matter_classification": {"model": "x"}} if classified else {},
                )
                session.add(document)
                await session.commit()
                return document.id
        finally:
            await engine.dispose()

    return asyncio.run(_insert())


def _sweep_enqueued(connector: InMemoryConnector) -> set[int]:
    return {
        job["args"]["document_id"]
        for job in connector.jobs.values()
        if job["task_name"] == "library.jobs.classify_document_matters"
    }


def test_sweep_matters_enqueues_only_unclassified_by_default(cli_database_url: str) -> None:
    fresh = _seed_matter_document(cli_database_url, "matter-fresh", classified=False)
    done = _seed_matter_document(cli_database_url, "matter-done", classified=True)

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["sweep-matters"])
    assert result.exit_code == 0, result.output

    enqueued = _sweep_enqueued(connector)
    assert fresh in enqueued
    assert done not in enqueued  # already classified


def test_sweep_matters_all_reclassifies_everything(cli_database_url: str) -> None:
    fresh = _seed_matter_document(cli_database_url, "matter-all-fresh", classified=False)
    done = _seed_matter_document(cli_database_url, "matter-all-done", classified=True)

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["sweep-matters", "--all"])
    assert result.exit_code == 0, result.output

    enqueued = _sweep_enqueued(connector)
    assert {fresh, done} <= enqueued  # --all includes the already-classified doc


def test_sweep_matters_dry_run_enqueues_nothing(cli_database_url: str) -> None:
    _seed_matter_document(cli_database_url, "matter-dry", classified=False)

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["sweep-matters", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "would be queued" in result.output
    assert _sweep_enqueued(connector) == set()


def test_sweep_matters_reclassify_targets_all_in_replace_mode(cli_database_url: str) -> None:
    fresh = _seed_matter_document(cli_database_url, "matter-recl-fresh", classified=False)
    done = _seed_matter_document(cli_database_url, "matter-recl-done", classified=True)

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["sweep-matters", "--reclassify"])
    assert result.exit_code == 0, result.output

    jobs = [
        job
        for job in connector.jobs.values()
        if job["task_name"] == "library.jobs.classify_document_matters"
    ]
    ids = {job["args"]["document_id"] for job in jobs}
    assert {fresh, done} <= ids  # reclassify includes already-classified docs
    assert jobs and all(job["args"]["replace"] is True for job in jobs)  # replace mode


def test_sweep_matters_default_enqueues_in_merge_mode(cli_database_url: str) -> None:
    _seed_matter_document(cli_database_url, "matter-merge-default", classified=False)

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["sweep-matters"])
    assert result.exit_code == 0, result.output

    jobs = [
        job
        for job in connector.jobs.values()
        if job["task_name"] == "library.jobs.classify_document_matters"
    ]
    assert jobs and all(job["args"]["replace"] is False for job in jobs)  # merge mode


def _seed_extraction_document(
    database_url: str,
    *,
    kind_slug: str | None,
    prompt_version: str | None,
) -> int:
    """Insert a document with the given kind slug and extraction prompt_version.

    ``prompt_version=None`` leaves ``extra`` empty (never extracted); otherwise
    it sets ``extra["extraction"]["prompt_version"]``.
    """

    async def _insert() -> int:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                kind_id = None
                if kind_slug is not None:
                    kind_id = (
                        await session.execute(select(Kind.id).where(Kind.slug == kind_slug))
                    ).scalar_one()
                extra: dict[str, object] = {}
                if prompt_version is not None:
                    extra = {"extraction": {"prompt_version": prompt_version}}
                document = Document(
                    sha256=uuid.uuid4().hex * 2,
                    mime_type="application/pdf",
                    source=DocumentSource.UPLOAD,
                    ocr_text="some text",
                    status=DocumentStatus.INDEXED,
                    kind_id=kind_id,
                    extra=extra,
                )
                session.add(document)
                await session.commit()
                return document.id
        finally:
            await engine.dispose()

    return asyncio.run(_insert())


def _deferred_ids(connector: InMemoryConnector, task_name: str) -> set[int]:
    return {
        job["args"]["document_id"]
        for job in connector.jobs.values()
        if job["task_name"] == task_name
    }


def test_backfill_dry_run_enqueues_nothing(cli_database_url: str) -> None:
    _seed_extraction_document(cli_database_url, kind_slug="reference", prompt_version="old-version")

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "would queue" in result.output
    assert connector.jobs == {}


def test_backfill_default_targets_old_prompt_general_kinds(cli_database_url: str) -> None:
    invoice_old = _seed_extraction_document(
        cli_database_url, kind_slug="invoice", prompt_version="old-version"
    )
    ref_old = _seed_extraction_document(
        cli_database_url, kind_slug="reference", prompt_version="old-version"
    )
    ref_current = _seed_extraction_document(
        cli_database_url, kind_slug="reference", prompt_version=PROMPT_VERSION
    )

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill"])
    assert result.exit_code == 0, result.output

    extract_ids = _deferred_ids(connector, "library.jobs.extract_document")
    markdown_ids = _deferred_ids(connector, "library.jobs.markdown_document")
    assert ref_old in extract_ids
    assert ref_old in markdown_ids  # markdown re-embeds
    assert invoice_old not in extract_ids  # not a general kind
    assert ref_current not in extract_ids  # already at current prompt version


def test_backfill_all_kinds_includes_invoice(cli_database_url: str) -> None:
    invoice_old = _seed_extraction_document(
        cli_database_url, kind_slug="invoice", prompt_version="old-version"
    )

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill", "--all-kinds"])
    assert result.exit_code == 0, result.output

    assert invoice_old in _deferred_ids(connector, "library.jobs.extract_document")


def test_backfill_kinds_filter_scopes_to_named_kinds(cli_database_url: str) -> None:
    """--kinds overrides the general-only default and restricts to the given slugs."""
    letter_old = _seed_extraction_document(
        cli_database_url, kind_slug="letter", prompt_version="old-version"
    )
    invoice_old = _seed_extraction_document(
        cli_database_url, kind_slug="invoice", prompt_version="old-version"
    )
    manual_old = _seed_extraction_document(
        cli_database_url, kind_slug="manual", prompt_version="old-version"
    )

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill", "--kinds", "letter,invoice"])
    assert result.exit_code == 0, result.output

    extract_ids = _deferred_ids(connector, "library.jobs.extract_document")
    assert letter_old in extract_ids  # a named kind
    assert invoice_old in extract_ids  # a named kind (transactional, normally excluded)
    assert manual_old not in extract_ids  # a general kind, but not named -> excluded


def test_backfill_include_current_includes_up_to_date(cli_database_url: str) -> None:
    ref_current = _seed_extraction_document(
        cli_database_url, kind_slug="reference", prompt_version=PROMPT_VERSION
    )

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill", "--include-current"])
    assert result.exit_code == 0, result.output

    assert ref_current in _deferred_ids(connector, "library.jobs.extract_document")


def test_backfill_respects_limit(cli_database_url: str) -> None:
    _seed_extraction_document(cli_database_url, kind_slug="reference", prompt_version="old-version")
    _seed_extraction_document(cli_database_url, kind_slug="research", prompt_version="old-version")

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill", "--limit", "1"])
    assert result.exit_code == 0, result.output

    assert len(_deferred_ids(connector, "library.jobs.extract_document")) == 1
    assert len(_deferred_ids(connector, "library.jobs.markdown_document")) == 1


def _seed_sweep_document(
    database_url: str,
    *,
    mime_type: str,
    ocr_text: str | None,
    original_filename: str,
    size: int | None = None,
) -> int:
    """Insert a document (optionally with a 'received' event carrying size) and return its id."""

    async def _insert() -> int:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                document = Document(
                    sha256=uuid.uuid4().hex * 2,
                    mime_type=mime_type,
                    source=DocumentSource.EMAIL,
                    ocr_text=ocr_text,
                    status=DocumentStatus.INDEXED,
                    original_filename=original_filename,
                )
                session.add(document)
                await session.flush()
                if size is not None:
                    session.add(
                        IngestionEvent(
                            document_id=document.id,
                            event="received",
                            detail={
                                "filename": original_filename,
                                "size": size,
                                "mime_type": mime_type,
                                "source": DocumentSource.EMAIL.value,
                            },
                        )
                    )
                await session.commit()
                return document.id
        finally:
            await engine.dispose()

    return asyncio.run(_insert())


def _sweep_marker() -> str:
    return uuid.uuid4().hex[:12]


def test_sweep_junk_dry_run_lists_candidates_only(cli_database_url: str) -> None:
    """Dry run lists tiny/short-OCR images but not dense documents, and deletes nothing."""
    marker = _sweep_marker()
    junk = _seed_sweep_document(
        cli_database_url,
        mime_type="image/png",
        ocr_text="logo",
        original_filename=f"junk-{marker}.png",
        size=4321,
    )
    dense_pdf = _seed_sweep_document(
        cli_database_url,
        mime_type="application/pdf",
        ocr_text="dense prose " * 50,
        original_filename=f"real-{marker}.pdf",
        size=250_000,
    )
    big_image = _seed_sweep_document(
        cli_database_url,
        mime_type="image/png",
        ocr_text="scanned page text " * 20,
        original_filename=f"scan-{marker}.png",
        size=500_000,
    )

    result = runner.invoke(app, ["sweep-junk"])
    assert result.exit_code == 0, result.output

    assert f"junk-{marker}.png" in result.output
    assert "4321" in result.output
    assert f"real-{marker}.pdf" not in result.output  # not an image
    assert f"scan-{marker}.png" not in result.output  # dense OCR and large size
    assert "--apply --ids" in result.output  # hint on how to apply

    # Nothing was deleted by the dry run.
    for document_id in (junk, dense_pdf, big_image):
        [(deleted_at,)] = fetch_all(
            cli_database_url, "SELECT deleted_at FROM documents WHERE id = :id", id=document_id
        )
        assert deleted_at is None


def test_sweep_junk_dry_run_shows_unknown_size(cli_database_url: str) -> None:
    """A candidate without a 'received' size (e.g. paperless import) shows '?' for bytes."""
    marker = _sweep_marker()
    junk = _seed_sweep_document(
        cli_database_url,
        mime_type="image/gif",
        ocr_text=None,
        original_filename=f"nosize-{marker}.gif",
    )

    result = runner.invoke(app, ["sweep-junk"])
    assert result.exit_code == 0, result.output
    [line] = [line for line in result.output.splitlines() if f"nosize-{marker}.gif" in line]
    assert line.startswith(f"{junk}\t")
    assert "?" in line


def test_sweep_junk_apply_soft_deletes_and_is_idempotent(cli_database_url: str) -> None:
    marker = _sweep_marker()
    junk = _seed_sweep_document(
        cli_database_url,
        mime_type="image/png",
        ocr_text="",
        original_filename=f"apply-{marker}.png",
        size=1234,
    )

    result = runner.invoke(app, ["sweep-junk", "--apply", "--ids", str(junk)])
    assert result.exit_code == 0, result.output

    [(deleted_at,)] = fetch_all(
        cli_database_url, "SELECT deleted_at FROM documents WHERE id = :id", id=junk
    )
    assert deleted_at is not None
    events = fetch_all(
        cli_database_url,
        "SELECT detail FROM ingestion_events WHERE document_id = :id AND event = 'deleted'",
        id=junk,
    )
    assert len(events) == 1
    assert events[0][0] == {}  # same detail shape as the API delete endpoint

    # Second run: reported as already deleted, skipped, no second event.
    again = runner.invoke(app, ["sweep-junk", "--apply", "--ids", str(junk)])
    assert again.exit_code == 0, again.output
    assert "already deleted" in again.output
    events = fetch_all(
        cli_database_url,
        "SELECT detail FROM ingestion_events WHERE document_id = :id AND event = 'deleted'",
        id=junk,
    )
    assert len(events) == 1


def test_sweep_junk_apply_refuses_non_candidate(cli_database_url: str) -> None:
    marker = _sweep_marker()
    dense_pdf = _seed_sweep_document(
        cli_database_url,
        mime_type="application/pdf",
        ocr_text="dense prose " * 50,
        original_filename=f"keep-{marker}.pdf",
        size=250_000,
    )

    result = runner.invoke(app, ["sweep-junk", "--apply", "--ids", str(dense_pdf)])
    assert result.exit_code != 0
    assert "not" in result.output and str(dense_pdf) in result.output

    [(deleted_at,)] = fetch_all(
        cli_database_url, "SELECT deleted_at FROM documents WHERE id = :id", id=dense_pdf
    )
    assert deleted_at is None


def test_sweep_junk_apply_refusal_deletes_nothing_in_the_batch(cli_database_url: str) -> None:
    """One refused id aborts the whole batch: valid candidates in it stay undeleted."""
    marker = _sweep_marker()
    junk = _seed_sweep_document(
        cli_database_url,
        mime_type="image/png",
        ocr_text="x",
        original_filename=f"batch-{marker}.png",
        size=999,
    )
    dense_pdf = _seed_sweep_document(
        cli_database_url,
        mime_type="application/pdf",
        ocr_text="dense prose " * 50,
        original_filename=f"batch-keep-{marker}.pdf",
        size=250_000,
    )

    result = runner.invoke(app, ["sweep-junk", "--apply", "--ids", f"{junk},{dense_pdf}"])
    assert result.exit_code != 0

    [(deleted_at,)] = fetch_all(
        cli_database_url, "SELECT deleted_at FROM documents WHERE id = :id", id=junk
    )
    assert deleted_at is None


def test_sweep_junk_apply_without_ids_errors(cli_database_url: str) -> None:
    result = runner.invoke(app, ["sweep-junk", "--apply"])
    assert result.exit_code != 0
    assert "--ids" in result.output


def test_backfill_markdown_include_existing(cli_database_url: str) -> None:
    already = _seed_document(
        cli_database_url, "md-again", ocr_text="some text", with_chunk=False, with_page=True
    )
    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["backfill-markdown", "--include-existing"])
    assert result.exit_code == 0, result.output
    enqueued = {
        job["args"]["document_id"]
        for job in connector.jobs.values()
        if job["task_name"] == "library.jobs.markdown_document"
    }
    assert already in enqueued


#: The unlock password the sweep-encrypted tests configure and encrypt with.
#: Any value works — what matters is that it is set explicitly, not defaulted.
CLI_FIXTURE_PDF_PASSWORD = "fixture-pw-1234"


@pytest.fixture
def cli_data_dir(cli_database_url: str, tmp_path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Point storage at a temp data dir (originals live on disk for the sweep).

    Also configures an unlock password, because every ``sweep-encrypted`` test
    below depends on one being set. It used to come from the application default
    — which shipped a real personal password in this public repo and is now
    empty — so the dependency is made explicit here rather than inherited.
    """
    monkeypatch.setenv("LIBRARY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIBRARY_PDF_UNLOCK_PASSWORDS", CLI_FIXTURE_PDF_PASSWORD)
    get_settings.cache_clear()
    yield cli_database_url
    get_settings.cache_clear()


def _seed_stored_pdf(
    database_url: str,
    content: bytes,
    *,
    filename: str,
    status: DocumentStatus = DocumentStatus.FAILED,
    store_file: bool = True,
) -> int:
    """Insert a PDF document (with its bytes on disk) and return its id."""
    sha = hashlib.sha256(content).hexdigest()

    async def _insert() -> int:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                document = Document(
                    sha256=sha,
                    mime_type="application/pdf",
                    source=DocumentSource.UPLOAD,
                    status=status,
                    original_filename=filename,
                    ocr_text=None,
                )
                session.add(document)
                await session.commit()
                return document.id
        finally:
            await engine.dispose()

    document_id = asyncio.run(_insert())
    if store_file:
        store(content, household_id=1)  # writes under get_settings().data_dir (the temp dir)
    return document_id


def _make_pdf(tmp_path, text: str) -> bytes:
    return make_text_pdf(tmp_path / f"{uuid.uuid4().hex}.pdf", lines=[text]).read_bytes()


def test_sweep_encrypted_dry_run_classifies(cli_data_dir: str, tmp_path) -> None:
    plain = _make_pdf(tmp_path, "Onbeveiligd")
    unlockable_id = _seed_stored_pdf(
        cli_data_dir,
        encrypt_pdf(plain, user_password=CLI_FIXTURE_PDF_PASSWORD),
        filename="known.pdf",
    )
    locked_id = _seed_stored_pdf(
        cli_data_dir, encrypt_pdf(plain, user_password="not-configured"), filename="locked.pdf"
    )
    plain_failed_id = _seed_stored_pdf(cli_data_dir, plain, filename="plain.pdf")

    result = runner.invoke(app, ["sweep-encrypted"])
    assert result.exit_code == 0, result.output
    assert f"{unlockable_id}\tknown.pdf\tunlockable" in result.output
    assert f"{locked_id}\tlocked.pdf\tlocked" in result.output
    assert f"{plain_failed_id}\t" not in result.output  # not encrypted → not listed
    assert "3 failed PDF(s) scanned, 2 encrypted, 1 unlockable" in result.output
    assert f"--apply --ids {unlockable_id}" in result.output


def test_sweep_encrypted_apply_unlocks_in_place(cli_data_dir: str, tmp_path) -> None:
    plain = _make_pdf(tmp_path, "Vertrouwelijk")
    encrypted = encrypt_pdf(plain, user_password=CLI_FIXTURE_PDF_PASSWORD)
    old_sha = hashlib.sha256(encrypted).hexdigest()
    document_id = _seed_stored_pdf(cli_data_dir, encrypted, filename="known.pdf")

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["sweep-encrypted", "--apply", "--ids", str(document_id)])
    assert result.exit_code == 0, result.output
    assert f"unlocked {document_id}" in result.output

    # Row now points at the decrypted content and is reset for reprocessing. The
    # new sha is read from the DB, not recomputed: pikepdf.save is not guaranteed
    # to be byte-stable across calls on every libqpdf build, so the assertion is
    # "the row changed to a decrypted, password-free file", not a fixed hash.
    [(new_sha, status, ocr_text)] = fetch_all(
        cli_data_dir,
        "SELECT sha256, status, ocr_text FROM documents WHERE id = :id",
        id=document_id,
    )
    assert new_sha != old_sha
    assert (status, ocr_text) == ("received", None)

    # The stored original reopens without a password; the old file is gone.
    with pikepdf.open(io.BytesIO(path_for(new_sha, household_id=1).read_bytes())):
        pass
    assert not path_for(old_sha, household_id=1).exists()

    # Provenance event records the exact old→new transition, and a
    # process_document job was re-queued.
    events = fetch_all(
        cli_data_dir,
        "SELECT detail->>'old_sha256', detail->>'new_sha256' FROM ingestion_events "
        "WHERE document_id = :id AND event = 'pdf_unlocked_backfill'",
        id=document_id,
    )
    assert events == [(old_sha, new_sha)]
    queued = [
        j for j in connector.jobs.values() if j["task_name"] == "library.jobs.process_document"
    ]
    assert [j["args"]["document_id"] for j in queued] == [document_id]


def test_sweep_encrypted_apply_refuses_non_candidate(cli_data_dir: str, tmp_path) -> None:
    plain = _make_pdf(tmp_path, "Geheim")
    locked_id = _seed_stored_pdf(
        cli_data_dir, encrypt_pdf(plain, user_password="not-configured"), filename="locked.pdf"
    )
    before = fetch_all(cli_data_dir, "SELECT sha256 FROM documents WHERE id = :id", id=locked_id)

    result = runner.invoke(app, ["sweep-encrypted", "--apply", "--ids", str(locked_id)])
    assert result.exit_code == 1
    assert "refusing" in result.output
    assert "nothing changed" in result.output
    # Untouched.
    after = fetch_all(cli_data_dir, "SELECT sha256 FROM documents WHERE id = :id", id=locked_id)
    assert after == before


def test_sweep_encrypted_apply_skips_collision(
    cli_data_dir: str, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plain = _make_pdf(tmp_path, "Dubbel")
    encrypted = encrypt_pdf(plain, user_password=CLI_FIXTURE_PDF_PASSWORD)
    old_sha = hashlib.sha256(encrypted).hexdigest()
    # Force a deterministic decrypted payload so the collision is exact
    # regardless of pikepdf.save byte-stability across libqpdf builds.
    decrypted = b"%PDF-1.7 fake-decrypted-collision\n"
    decrypted_sha = hashlib.sha256(decrypted).hexdigest()
    monkeypatch.setattr(cli_module, "unlock_pdf", lambda content, passwords: decrypted)
    document_id = _seed_stored_pdf(cli_data_dir, encrypted, filename="known.pdf")
    # Another document already holds the decrypted content (sha collision).
    existing_id = _seed_stored_pdf(
        cli_data_dir,
        b"placeholder",
        filename="already.pdf",
        status=DocumentStatus.INDEXED,
        store_file=False,
    )
    execute_sql(
        cli_data_dir,
        "UPDATE documents SET sha256 = :sha WHERE id = :id",
        sha=decrypted_sha,
        id=existing_id,
    )

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["sweep-encrypted", "--apply", "--ids", str(document_id)])
    assert result.exit_code == 0, result.output
    assert (
        f"{document_id} skipped — decrypted content already exists as document {existing_id}"
        in (result.output)
    )
    # The locked document is untouched (still the encrypted sha).
    rows = fetch_all(cli_data_dir, "SELECT sha256 FROM documents WHERE id = :id", id=document_id)
    assert rows == [(old_sha,)]


def test_sweep_encrypted_apply_ignores_another_households_copy(
    cli_data_dir: str, tmp_path, monkeypatch: pytest.MonkeyPatch, second_household: int
) -> None:
    """Another household already holds the decrypted bytes: no collision here.

    The CLI runs on the owner's connection, so row-level security hides
    nothing: only the collision check's household filter keeps the other
    household's document out. The unlock goes ahead, and the other
    household's file, under its own root, is untouched.
    """
    plain = _make_pdf(tmp_path, "Elders")
    encrypted = encrypt_pdf(plain, user_password=CLI_FIXTURE_PDF_PASSWORD)
    decrypted = b"%PDF-1.7 fake-decrypted-elsewhere\n"
    decrypted_sha = hashlib.sha256(decrypted).hexdigest()
    monkeypatch.setattr(cli_module, "unlock_pdf", lambda content, passwords: decrypted)
    document_id = _seed_stored_pdf(cli_data_dir, encrypted, filename="known.pdf")
    theirs_id = _seed_stored_pdf(
        cli_data_dir,
        b"placeholder elsewhere",
        filename="theirs.pdf",
        status=DocumentStatus.INDEXED,
        store_file=False,
    )
    execute_sql(
        cli_data_dir,
        "UPDATE documents SET sha256 = :sha, household_id = :household WHERE id = :id",
        sha=decrypted_sha,
        household=second_household,
        id=theirs_id,
    )
    store(decrypted, household_id=second_household)

    connector = InMemoryConnector()
    with job_app.replace_connector(connector):
        result = runner.invoke(app, ["sweep-encrypted", "--apply", "--ids", str(document_id)])

    assert result.exit_code == 0, result.output
    assert f"unlocked {document_id}" in result.output
    assert "skipped" not in result.output.replace("skipped 0", "")
    rows = fetch_all(cli_data_dir, "SELECT sha256 FROM documents WHERE id = :id", id=document_id)
    assert rows == [(decrypted_sha,)]
    assert path_for(decrypted_sha, household_id=1).read_bytes() == decrypted
    assert path_for(decrypted_sha, household_id=second_household).read_bytes() == decrypted


# CSI sequences (colour/style) and OSC sequences (hyperlinks), which is
# everything rich emits into help output.
_ANSI = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")


def _unstyled(output: str) -> str:
    """Strip ANSI escapes so an option name is one contiguous run of text.

    Typer renders ``--help`` through rich, and rich's ``OptionHighlighter``
    matches BOTH of its patterns on the same token: ``--only`` as an option and
    ``-only`` as a short switch. The two spans overlap, so rich closes and
    reopens a style between the hyphens and the rendered bytes read
    ``-\x1b[...m-only``. A plain ``"--only" in output`` check therefore depends
    on whether rich decided to style at all — which is a property of the
    environment, not of the CLI.
    """
    return _ANSI.sub("", output)


def test_unstyled_strips_the_escapes_rich_emits() -> None:
    """`_unstyled` removes CSI styling and OSC hyperlinks, and nothing else."""
    assert _unstyled("\x1b[1m--only\x1b[0m") == "--only"
    assert _unstyled("-\x1b[36m-only\x1b[0m TEXT") == "--only TEXT"
    assert _unstyled("\x1b]8;;http://x\x1b\\link\x1b]8;;\x1b\\") == "link"
    assert _unstyled("plain --only text") == "plain --only text"


def test_eval_recall_help_lists_ask_and_write_baseline() -> None:
    """``--help`` lists every flag, whatever rich decides about styling.

    Asserted against de-styled text because rich's ``OptionHighlighter`` matches
    both of its patterns on the same token — ``--only`` as a long option and
    ``-only`` as a short switch — and the overlapping spans put an escape
    sequence between the two hyphens when styling is on. Checking the raw output
    for ``"--only"`` therefore tests rich's environment detection rather than the
    CLI, which is how the first version of this test passed here and failed on CI.
    """
    result = runner.invoke(app, ["eval-recall", "--help"])
    assert result.exit_code == 0, result.output
    output = _unstyled(result.output)
    assert "--only" in output
    assert "--ask" in output
    assert "--write-baseline" in output


def test_eval_disclosure_help_lists_show_answer() -> None:
    """`--show-answer` prints the model's answer on a PASS as well as a FAIL.

    It exists because a passing disclosure scenario tells you nothing about
    whether it *discriminates*. `comparative-uneven-coverage` was found to pass
    with the system prompt's cross-call rule reverted, which was only visible by
    reading the two answers side by side — the verdict was `PASS` both times.

    De-styled for the same reason as the `eval-recall` tests above: rich puts an
    escape between the two hyphens when styling is on, so a raw `"--show-answer"
    in output` check tests rich's environment detection rather than the CLI.
    """
    result = runner.invoke(app, ["eval-disclosure", "--help"])
    assert result.exit_code == 0, result.output
    output = _unstyled(result.output)
    assert "--only" in output
    assert "--show-answer" in output


def test_eval_recall_help_lists_its_flags_when_rich_is_styling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same, with styling forced on — the rendering CI actually produces.

    Deliberately one-directional. Forcing styling ON is reliable; forcing it OFF
    is not, because ``NO_COLOR`` suppresses colour while rich still emits bold
    and dim, so there is no portable way to demand escape-free output. This test
    asserts styling happened and that the flags survive stripping; the test above
    covers whatever the ambient environment does.
    """
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)
    # rich refuses to style a dumb terminal even under FORCE_COLOR, and CI
    # runners vary in what they set TERM to, so pin all three inputs rather
    # than leaving the assertion below at the mercy of the ambient value.
    monkeypatch.setenv("TERM", "xterm-256color")

    result = runner.invoke(app, ["eval-recall", "--help"])
    assert result.exit_code == 0, result.output
    assert "\x1b[" in result.output, "FORCE_COLOR did not make rich style its output"

    output = _unstyled(result.output)
    assert "--only" in output
    assert "--ask" in output
    assert "--write-baseline" in output


def test_eval_recall_ask_with_write_baseline_exits_without_seeding(
    cli_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--ask and --write-baseline measure different things (Ask citations vs raw
    retrieval); combining them must be refused before any seeding happens, not
    merely before the baseline file is overwritten."""

    async def _fail_if_called(session: object) -> dict[str, int]:
        raise AssertionError("_seed_corpus must not run when the guard rejects the flags")

    monkeypatch.setattr(cli_module, "_seed_corpus", _fail_if_called)

    result = runner.invoke(app, ["eval-recall", "--ask", "--write-baseline"])
    assert result.exit_code == 1, result.output
    assert "--write-baseline records retrieval recall; drop --ask" in result.output


def test_eval_recall_only_with_write_baseline_exits_without_seeding(
    cli_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--write-baseline writes ``{v.case: v.recall for v in verdicts}`` over
    the FILTERED case list, so combining it with --only would silently
    clobber every other case's recorded recall with nothing — must be
    refused before any seeding happens, same as the --ask guard above."""

    async def _fail_if_called(session: object) -> dict[str, int]:
        raise AssertionError("_seed_corpus must not run when the guard rejects the flags")

    monkeypatch.setattr(cli_module, "_seed_corpus", _fail_if_called)

    result = runner.invoke(
        app, ["eval-recall", "--only", "sender-named-bare-chunk", "--write-baseline"]
    )
    assert result.exit_code == 1, result.output
    assert "--write-baseline must cover every case; drop --only" in result.output


def _passing_verdict(case: str = "control-unique-term") -> RecallVerdict:
    return score_recall(case, [1], [1], k=10)


def test_report_recall_records_the_archive_it_measured_against(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The baseline carries the haystack size, not just the scores.

    Every case scores over the whole documents table, so the same corpus is
    much harder on a populated archive than on a fresh CI stack. Without this,
    a delta between the two reads as a retrieval change.
    """
    baseline = tmp_path / "recall-baseline.json"
    monkeypatch.setattr(cli_module, "RECALL_BASELINE_PATH", baseline)

    cli_module._report_recall(
        [_passing_verdict()], write_baseline=True, archive_documents=259, corpus_chunks=447
    )

    recorded = json.loads(baseline.read_text())
    assert recorded["measured_against"]["archive_documents"] == 259
    assert recorded["measured_against"]["corpus_documents"] == len(CORPUS)
    # Chunks too: the retriever ranks chunks, and the corpus can change size in
    # chunks (crowders growing, chunk settings moving) without changing size in
    # documents. Without this a rebuilt corpus reads as a retrieval delta.
    assert recorded["measured_against"]["corpus_chunks"] == 447
    # Counts only — this file is committed to a public repository.
    assert "database" not in recorded["measured_against"]
    assert "@" not in baseline.read_text()


def test_report_recall_warns_when_the_baseline_archive_differs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline = tmp_path / "recall-baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "mean": 1.0,
                "cases": {"control-unique-term": 1.0},
                "measured_against": {
                    "archive_documents": 259,
                    "corpus_documents": 90,
                    "corpus_chunks": 447,
                },
            }
        )
    )
    monkeypatch.setattr(cli_module, "RECALL_BASELINE_PATH", baseline)

    cli_module._report_recall(
        [_passing_verdict()], write_baseline=False, archive_documents=3, corpus_chunks=447
    )

    output = capsys.readouterr().out
    assert "WARNING: baseline was measured against 259 archive documents" in output
    assert "this run against 3" in output


def test_report_recall_is_quiet_when_the_archive_only_drifted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ordinary archive growth must not cry wolf, or the warning gets ignored."""
    baseline = tmp_path / "recall-baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "mean": 1.0,
                "cases": {"control-unique-term": 1.0},
                "measured_against": {
                    "archive_documents": 259,
                    "corpus_documents": 90,
                    "corpus_chunks": 447,
                },
            }
        )
    )
    monkeypatch.setattr(cli_module, "RECALL_BASELINE_PATH", baseline)

    cli_module._report_recall(
        [_passing_verdict()], write_baseline=False, archive_documents=272, corpus_chunks=447
    )

    assert "WARNING" not in capsys.readouterr().out


def test_report_recall_warns_when_the_corpus_itself_changed_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The other half of the haystack, which used to be recorded and never read.

    `corpus_documents` was written into `measured_against` from the start and
    never compared against anything. It could not have served as a proxy either:
    the corpus can more than double in CHUNKS while its document count barely
    moves — exactly what adding crowders does — and chunks are what the retriever
    ranks. A rebuilt corpus would then show a delta that reads as a retrieval
    change.
    """
    baseline = tmp_path / "recall-baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "mean": 1.0,
                "cases": {"control-unique-term": 1.0},
                "measured_against": {
                    "archive_documents": 259,
                    "corpus_documents": 201,
                    "corpus_chunks": 201,
                },
            }
        )
    )
    monkeypatch.setattr(cli_module, "RECALL_BASELINE_PATH", baseline)

    cli_module._report_recall(
        [_passing_verdict()], write_baseline=False, archive_documents=259, corpus_chunks=447
    )

    output = capsys.readouterr().out
    assert "WARNING: baseline was measured against a corpus of 201 chunks" in output
    assert "this run against 447" in output
    # The archive did not move, so only the corpus warning should fire.
    assert "archive documents" not in output


def test_report_recall_is_quiet_when_the_corpus_only_drifted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fixture edited by a few chunks is not a rebuilt corpus."""
    baseline = tmp_path / "recall-baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "mean": 1.0,
                "cases": {"control-unique-term": 1.0},
                "measured_against": {
                    "archive_documents": 259,
                    "corpus_documents": 251,
                    "corpus_chunks": 447,
                },
            }
        )
    )
    monkeypatch.setattr(cli_module, "RECALL_BASELINE_PATH", baseline)

    cli_module._report_recall(
        [_passing_verdict()], write_baseline=False, archive_documents=259, corpus_chunks=452
    )

    assert "WARNING" not in capsys.readouterr().out


def test_report_recall_is_quiet_about_chunks_for_a_baseline_without_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An older baseline has no `corpus_chunks`, and silence is the right answer.

    Warning there would be a claim about a comparison that cannot be made. The
    existing "predates provenance" note already covers a baseline with no
    provenance at all; this covers one recorded between the two changes.
    """
    baseline = tmp_path / "recall-baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "mean": 1.0,
                "cases": {"control-unique-term": 1.0},
                "measured_against": {"archive_documents": 259, "corpus_documents": 201},
            }
        )
    )
    monkeypatch.setattr(cli_module, "RECALL_BASELINE_PATH", baseline)

    cli_module._report_recall(
        [_passing_verdict()], write_baseline=False, archive_documents=259, corpus_chunks=447
    )

    assert "chunks" not in capsys.readouterr().out


def test_report_recall_notes_a_baseline_recorded_before_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline = tmp_path / "recall-baseline.json"
    baseline.write_text(json.dumps({"mean": 1.0, "cases": {"control-unique-term": 1.0}}))
    monkeypatch.setattr(cli_module, "RECALL_BASELINE_PATH", baseline)

    cli_module._report_recall(
        [_passing_verdict()], write_baseline=False, archive_documents=259, corpus_chunks=447
    )

    assert "predates provenance" in capsys.readouterr().out


def _seed_recipient_with_document(
    database_url: str, name: str, *, user_id: int | None = None
) -> tuple[int, int]:
    """Insert a recipient (optionally user-linked) and one document addressed to it.

    Returns ``(recipient_id, document_id)``.
    """

    async def _insert() -> tuple[int, int]:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                recipient = Recipient(name=name, user_id=user_id)
                session.add(recipient)
                await session.flush()
                document = Document(
                    sha256=uuid.uuid4().hex * 2,
                    mime_type="application/pdf",
                    source=DocumentSource.UPLOAD,
                    status=DocumentStatus.INDEXED,
                    recipient_id=recipient.id,
                    title=f"recipient-cli:{name}:{uuid.uuid4()}",
                )
                session.add(document)
                await session.commit()
                return recipient.id, document.id
        finally:
            await engine.dispose()

    return asyncio.run(_insert())


def test_recipients_merge_moves_documents_via_cli(cli_database_url: str) -> None:
    tag = uuid.uuid4().hex[:6].upper()
    keep, keep_doc = _seed_recipient_with_document(cli_database_url, f"{tag} A")
    drop, drop_doc = _seed_recipient_with_document(cli_database_url, f"{tag} B")

    result = runner.invoke(app, ["recipients", "--merge", f"{keep}:{drop}"])
    assert result.exit_code == 0, result.output
    assert "moved 1 documents" in result.output

    rows = fetch_all(
        cli_database_url,
        "SELECT recipient_id FROM documents WHERE id IN (:a, :b)",
        a=keep_doc,
        b=drop_doc,
    )
    assert rows == [(keep,), (keep,)]
    assert fetch_all(cli_database_url, "SELECT 1 FROM recipients WHERE id = :d", d=drop) == []


def test_recipients_merge_malformed_argument_errors_cleanly(cli_database_url: str) -> None:
    result = runner.invoke(app, ["recipients", "--merge", "not-an-int:also-not"])
    assert result.exit_code != 0
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "error:" in result.output


def test_recipients_merge_missing_drops_errors_cleanly(cli_database_url: str) -> None:
    result = runner.invoke(app, ["recipients", "--merge", "1"])
    assert result.exit_code != 0
    assert "KEEP_ID:DROP_ID" in result.output


def test_recipients_merge_conflicting_user_links_errors_and_exits_nonzero(
    cli_database_url: str,
) -> None:
    user_a = create_user(cli_database_url)
    user_b = create_user(cli_database_url)
    tag = uuid.uuid4().hex[:6].upper()
    keep, _ = _seed_recipient_with_document(cli_database_url, f"{tag} A", user_id=user_a.id)
    drop, _ = _seed_recipient_with_document(cli_database_url, f"{tag} B", user_id=user_b.id)

    result = runner.invoke(app, ["recipients", "--merge", f"{keep}:{drop}"])
    assert result.exit_code != 0
    assert "error:" in result.output
    assert fetch_all(cli_database_url, "SELECT 1 FROM recipients WHERE id = :d", d=drop) == [(1,)]


def test_recipients_list_shows_duplicate_groups(cli_database_url: str) -> None:
    tag = uuid.uuid4().hex[:6].upper()
    _seed_recipient_with_document(cli_database_url, f"{tag} Smith")
    _seed_recipient_with_document(cli_database_url, f"{tag}. Smith")

    result = runner.invoke(app, ["recipients", "--list"])
    assert result.exit_code == 0, result.output
    assert tag.lower() in result.output.lower()


def test_recipients_no_flags_prints_hint_only(cli_database_url: str) -> None:
    result = runner.invoke(app, ["recipients"])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == "(pass --list or --merge)"
