"""Fixtures for the account tests: mail kept in memory, and the mail job run on demand."""

import asyncio
import re
import secrets
from collections.abc import Iterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from library.accounts import mail
from library.accounts.models import TokenPurpose
from library.accounts.tasks import ACCOUNT_EXISTS, TASK_NAME, deliver_account_mail
from library.auth.oauth_provider import LibraryOAuthProvider
from library.auth.oauth_service import ACCESS_TOKEN_PREFIX, REFRESH_TOKEN_PREFIX
from library.auth.service import sha256_hex
from library.config import get_settings
from tests.conftest import fetch_all
from tests.test_auth import execute_sql

#: The base URL account mails link to in these tests.
BASE_URL: str = "https://library.example.com"

_TOKEN = re.compile(r"#token=([A-Za-z0-9_\-]+)")


@pytest.fixture(autouse=True)
def outbox(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[mail.MailMessage]]:
    """Mail goes to the in-memory outbox, which starts empty; links point at ``BASE_URL``."""
    monkeypatch.setenv("LIBRARY_MAIL_TRANSPORT", "memory")
    monkeypatch.setenv("LIBRARY_MAIL_FROM", "Library <library@example.com>")
    monkeypatch.setenv("LIBRARY_PUBLIC_BASE_URL", BASE_URL)
    get_settings.cache_clear()
    mail.MEMORY_OUTBOX.clear()
    yield mail.MEMORY_OUTBOX
    mail.MEMORY_OUTBOX.clear()
    get_settings.cache_clear()


def token_in(message: mail.MailMessage) -> str:
    """The token in ``message``'s link."""
    found = _TOKEN.search(message.body)
    assert found is not None, message.body
    return found.group(1)


def queued_mail_jobs(database_url: str) -> list[tuple[int, dict[str, object]]]:
    """The account mail jobs waiting in the queue: (id, args)."""
    return [
        (int(job_id), dict(args))  # type: ignore[call-overload]
        for job_id, args in fetch_all(
            database_url,
            "SELECT id, args FROM procrastinate_jobs WHERE task_name = :t AND status = 'todo' "
            "ORDER BY id",
            t=TASK_NAME,
        )
    ]


async def _deliver(system_database_url: str, jobs: list[tuple[int, dict[str, object]]]) -> int:
    engine = create_async_engine(system_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False, info={"system": True})
    sent = 0
    try:
        for _, args in jobs:
            kind = str(args["purpose"])
            purpose = kind if kind == ACCOUNT_EXISTS else TokenPurpose(kind)
            user_id = args["user_id"]
            assert isinstance(user_id, int)
            sent += await deliver_account_mail(user_id, purpose, sessionmaker=factory)
    finally:
        await engine.dispose()
    return sent


def run_mail_jobs(database_url: str, system_database_url: str) -> int:
    """Run every queued account mail job, as the worker would, then drop them; mails sent."""
    jobs = queued_mail_jobs(database_url)
    sent = asyncio.run(_deliver(system_database_url, jobs))
    for job_id, _ in jobs:
        execute_sql(database_url, "DELETE FROM procrastinate_jobs WHERE id = :i", i=job_id)
    return sent


def system_factory(system_database_url: str) -> tuple[object, async_sessionmaker[AsyncSession]]:
    """A NullPool engine on the system role and its session factory (dispose the engine)."""
    engine = create_async_engine(system_database_url, poolclass=NullPool)
    return engine, async_sessionmaker(engine, expire_on_commit=False, info={"system": True})


# ------------------------------------------------------------- connected apps

#: The resource OAuth tokens in these tests are for.
OAUTH_RESOURCE: str = f"{BASE_URL}/mcp"


def connect_app(database_url: str, user_id: int) -> str:
    """Give ``user_id`` a connected OAuth app: a client, a grant, and live access and
    refresh tokens. Returns the raw access token."""
    client_id = f"app-{secrets.token_hex(6)}"
    execute_sql(
        database_url,
        "INSERT INTO oauth_clients (client_id, client_name, client_info) "
        "VALUES (:c, 'Test app', '{}'::jsonb)",
        c=client_id,
    )
    execute_sql(
        database_url,
        "INSERT INTO oauth_grants (user_id, client_id) VALUES (:u, :c)",
        u=user_id,
        c=client_id,
    )
    access = f"{ACCESS_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    for kind, raw in (("access", access), ("refresh", f"{REFRESH_TOKEN_PREFIX}x{access}")):
        execute_sql(
            database_url,
            "INSERT INTO oauth_tokens "
            "(grant_id, kind, token_hash, family_id, resource, scopes, expires_at) "
            "SELECT id, :k, :h, 'family', :r, '[]'::jsonb, now() + interval '1 hour' "
            "FROM oauth_grants WHERE client_id = :c",
            k=kind,
            h=sha256_hex(raw),
            r=OAUTH_RESOURCE,
            c=client_id,
        )
    return access


def live_oauth_credentials(database_url: str, user_id: int) -> int:
    """How many of ``user_id``'s OAuth grants and tokens are not revoked."""
    [(grants, tokens)] = fetch_all(
        database_url,
        "SELECT (SELECT count(*) FROM oauth_grants WHERE user_id = :u AND revoked_at IS NULL), "
        "(SELECT count(*) FROM oauth_tokens t JOIN oauth_grants g ON g.id = t.grant_id "
        " WHERE g.user_id = :u AND t.revoked_at IS NULL)",
        u=user_id,
    )
    return int(grants) + int(tokens)  # type: ignore[call-overload]


def bearer_accepted(database_url: str, access: str) -> bool:
    """Whether the MCP OAuth provider accepts ``access`` as a bearer token now."""

    async def check() -> bool:
        engine = create_async_engine(database_url, poolclass=NullPool)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        provider = LibraryOAuthProvider(
            base_url=OAUTH_RESOURCE,
            resource_url=OAUTH_RESOURCE,
            consent_url=f"{BASE_URL}/oauth/consent",
            redirect_allowlist=[],
        )
        provider._session = factory  # type: ignore[method-assign]
        try:
            return await provider.load_access_token(access) is not None
        finally:
            await engine.dispose()

    return asyncio.run(check())
