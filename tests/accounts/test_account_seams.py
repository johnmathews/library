"""W31 where it meets the rest: invites, the CLI, the mail job and the migration."""

import asyncio
import smtplib
from datetime import UTC, datetime

import pytest
from alembic import command
from procrastinate import PsycopgConnector
from typer.testing import CliRunner

from library.accounts import mail
from library.accounts.models import TokenPurpose
from library.accounts.tasks import (
    MAIL_RETRY,
    TASK_NAME,
    TRANSIENT_MAIL_ERRORS,
    deliver_account_mail,
    send_account_email,
)
from library.cli import app as cli_app
from library.config import get_settings
from library.households.invites import email_refusal
from library.jobs import job_app, procrastinate_conninfo
from library.models import User
from tests.accounts.conftest import (
    BASE_URL,
    queued_mail_jobs,
    run_mail_jobs,
    system_factory,
    token_in,
)
from tests.accounts.test_account_email import _address, give_email
from tests.conftest import (
    APP_ROLE,
    AuthUser,
    OpenClient,
    alembic_config,
    create_database,
    create_user,
    fetch_all,
)
from tests.test_auth import execute_sql, make_token

pytestmark = pytest.mark.integration

runner = CliRunner()


# --------------------------------------------------------------------- invites


def _user(email: str | None, verified: bool) -> User:
    return User(
        username="u",
        password_hash="x",
        email=email,
        email_verified_at=datetime.now(UTC) if verified else None,
    )


@pytest.mark.parametrize(
    ("email", "verified", "refused"),
    [
        ("person@example.com", True, None),
        ("Person@Example.com", True, None),
        ("person@example.com", False, "Confirm your email address first"),
        ("other@example.com", True, "This invite is for another email address"),
        (None, False, None),
    ],
    ids=["verified-same", "case", "unverified", "different", "no-email"],
)
def test_an_invite_needs_the_accounts_verified_email(
    email: str | None, verified: bool, refused: str | None
) -> None:
    refusal = email_refusal(_user(email, verified), "person@example.com")
    if refused is None:
        assert refusal is None
    else:
        assert refusal is not None and refusal.startswith(refused)


def test_an_invite_is_mailed_with_its_link_and_refused_to_another_address(
    client_for: OpenClient,
    api_database_url: str,
    second_household: int,
    outbox: list[mail.MailMessage],
) -> None:
    owner = create_user(api_database_url, is_admin=True)
    invited = _address()

    created = client_for(owner).post(
        "/api/household/invites", json={"email": invited, "role": "member"}
    )

    assert created.status_code == 201, created.text
    [message] = outbox
    assert message.to == invited
    assert token_in(message) == created.json()["token"]
    assert f"{BASE_URL}/invite#token=" in message.body
    [(name,)] = fetch_all(api_database_url, "SELECT name FROM households WHERE id = 1")
    assert str(name) in message.subject

    stranger = create_user(api_database_url, household_id=second_household)
    give_email(api_database_url, stranger, _address())
    refused = client_for(stranger).post(
        "/api/invites/accept", json={"token": created.json()["token"]}
    )
    assert refused.status_code == 403
    assert "another email address" in refused.json()["detail"]


def test_an_invite_is_still_created_with_mail_disabled(
    client_for: OpenClient,
    api_database_url: str,
    outbox: list[mail.MailMessage],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIBRARY_MAIL_TRANSPORT", "disabled")
    get_settings.cache_clear()
    owner = create_user(api_database_url, is_admin=True)

    created = client_for(owner).post(
        "/api/household/invites", json={"email": _address(), "role": "member"}
    )

    assert created.status_code == 201
    assert outbox == []


# ------------------------------------------------------------------ the mail job


def test_the_mail_job_retries_only_transient_failures() -> None:
    task = job_app.tasks[TASK_NAME]
    assert task is send_account_email
    assert task.retry_strategy is MAIL_RETRY
    assert MAIL_RETRY.max_attempts == 5
    assert set(MAIL_RETRY.retry_exceptions or ()) == set(TRANSIENT_MAIL_ERRORS)
    for deterministic in (ValueError, KeyError, smtplib.SMTPDataError, mail.MailDisabledError):
        assert not issubclass(deterministic, TRANSIENT_MAIL_ERRORS), deterministic


@pytest.mark.parametrize("purpose", list(TokenPurpose))
def test_the_mail_job_sends_nothing_to_an_account_that_no_longer_wants_it(
    api_database_url: str,
    system_database_url: str,
    outbox: list[mail.MailMessage],
    purpose: TokenPurpose,
) -> None:
    """Verified since a verification was asked for; reset asked for, then the account
    was disabled. Neither gets a mail, and no token is minted."""
    user = create_user(api_database_url)
    give_email(api_database_url, user, _address(), verified=purpose is TokenPurpose.VERIFY_EMAIL)
    if purpose is TokenPurpose.RESET_PASSWORD:
        execute_sql(api_database_url, "UPDATE users SET is_active = false WHERE id = :i", i=user.id)

    async def run() -> bool:
        engine, factory = system_factory(system_database_url)
        try:
            return await deliver_account_mail(user.id, purpose, sessionmaker=factory)
        finally:
            await engine.dispose()  # type: ignore[attr-defined]

    assert asyncio.run(run()) is False
    assert outbox == []
    assert fetch_all(
        api_database_url, "SELECT count(*) FROM account_tokens WHERE user_id = :i", i=user.id
    ) == [(0,)]


# ----------------------------------------------------------------------- the CLI


@pytest.fixture
def cli_database_url(
    api_database_url: str, system_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> str:
    monkeypatch.setenv("LIBRARY_DATABASE_URL", api_database_url)
    monkeypatch.setenv("LIBRARY_SYSTEM_DATABASE_URL", system_database_url)
    get_settings.cache_clear()
    return api_database_url


def test_set_email_queues_a_verification_mail(cli_database_url: str) -> None:
    user = create_user(cli_database_url)
    email = _address()
    connector = PsycopgConnector(conninfo=procrastinate_conninfo(cli_database_url))

    with job_app.replace_connector(connector):
        result = runner.invoke(cli_app, ["user", "set-email", user.username, email.upper()])

    assert result.exit_code == 0, result.output
    assert "verification mail is queued" in result.output
    assert fetch_all(
        cli_database_url, "SELECT email, email_verified_at FROM users WHERE id = :i", i=user.id
    ) == [(email, None)]
    assert [args for _, args in queued_mail_jobs(cli_database_url)] == [
        {"user_id": user.id, "purpose": "verify_email"}
    ]


def test_set_email_verified_needs_no_mail(cli_database_url: str) -> None:
    user = create_user(cli_database_url)

    result = runner.invoke(cli_app, ["user", "set-email", user.username, _address(), "--verified"])

    assert result.exit_code == 0, result.output
    [(verified_at,)] = fetch_all(
        cli_database_url, "SELECT email_verified_at FROM users WHERE id = :i", i=user.id
    )
    assert verified_at is not None
    assert queued_mail_jobs(cli_database_url) == []


def test_set_email_refuses_an_address_another_account_has(cli_database_url: str) -> None:
    first, second = create_user(cli_database_url), create_user(cli_database_url)
    email = _address()
    give_email(cli_database_url, first, email)

    result = runner.invoke(
        cli_app, ["user", "set-email", second.username, email.upper(), "--verified"]
    )

    assert result.exit_code == 1
    assert "Another account has this email address" in result.output
    assert fetch_all(cli_database_url, "SELECT email FROM users WHERE id = :i", i=second.id) == [
        (None,)
    ]


def test_set_email_refuses_something_that_is_not_an_address(cli_database_url: str) -> None:
    user = create_user(cli_database_url)
    result = runner.invoke(cli_app, ["user", "set-email", user.username, "not-an-address"])
    assert result.exit_code == 1
    assert "does not look like an email address" in result.output


def test_user_passwd_signs_the_user_out_everywhere(
    cli_database_url: str, client_for: OpenClient
) -> None:
    user = create_user(cli_database_url)
    signed_in = client_for(user)
    bearer = str(make_token(signed_in)["token"])

    result = runner.invoke(
        cli_app,
        ["user", "passwd", user.username, "--password-stdin"],
        input="a quiet lantern over seven hills\n",
    )

    assert result.exit_code == 0, result.output
    assert signed_in.get("/api/auth/me").status_code == 401
    assert (
        client_for(None)
        .get("/api/auth/me", headers={"Authorization": f"Bearer {bearer}"})
        .status_code
        == 401
    )


def _open_reset_link(
    database_url: str, system_url: str, client: OpenClient
) -> tuple[AuthUser, str]:
    """A user with a verified email and a reset link minted for it, not yet used."""
    user = create_user(database_url)
    email = _address()
    give_email(database_url, user, email)
    assert client(None).post("/api/auth/forgot-password", json={"email": email}).status_code == 202
    assert run_mail_jobs(database_url, system_url) == 1
    [message] = [m for m in mail.MEMORY_OUTBOX if m.to == email]
    return user, token_in(message)


def _reset_with(client: OpenClient, token: str) -> int:
    return (
        client(None)
        .post(
            "/api/auth/reset-password",
            json={"token": token, "password": "four bright kettles in the hallway"},
        )
        .status_code
    )


def test_disabling_an_account_kills_its_open_links(
    cli_database_url: str, system_database_url: str, client_for: OpenClient
) -> None:
    """A reset link minted before ``user disable`` does not work once the account is
    enabled again (by the admin API; here its effect, by hand)."""
    user, token = _open_reset_link(cli_database_url, system_database_url, client_for)

    result = runner.invoke(cli_app, ["user", "disable", user.username])
    assert result.exit_code == 0, result.output
    execute_sql(cli_database_url, "UPDATE users SET is_active = true WHERE id = :i", i=user.id)

    assert fetch_all(
        cli_database_url,
        "SELECT count(*) FROM account_tokens WHERE user_id = :i AND used_at IS NULL",
        i=user.id,
    ) == [(0,)]
    assert _reset_with(client_for, token) == 400


def test_user_passwd_kills_open_links(
    cli_database_url: str, system_database_url: str, client_for: OpenClient
) -> None:
    user, token = _open_reset_link(cli_database_url, system_database_url, client_for)

    result = runner.invoke(
        cli_app,
        ["user", "passwd", user.username, "--password-stdin"],
        input="a quiet lantern over seven hills\n",
    )

    assert result.exit_code == 0, result.output
    assert _reset_with(client_for, token) == 400


# ----------------------------------------------------------------- the migration

_ACCOUNT_STATE = """
SELECT
  (SELECT array_agg(column_name ORDER BY column_name) FROM information_schema.columns
   WHERE table_name = 'users'
     AND column_name IN ('email', 'email_verified_at', 'terms_version', 'terms_accepted_at')),
  to_regclass('public.uq_users_email_lower') IS NOT NULL,
  (SELECT array_agg(conname ORDER BY conname) FROM pg_constraint
   WHERE conrelid = to_regclass('public.account_tokens'))
"""


def test_0080_round_trip_adds_and_removes_account_email(admin_database_url: str) -> None:
    """0080 -> 0060 -> 0080, twice; existing users keep every row and get no email."""
    url = create_database(admin_database_url, "library_account_email_roundtrip")
    config = alembic_config(url)
    command.upgrade(config, "0060")
    execute_sql(
        url, "INSERT INTO users (username, password_hash, display_name) VALUES ('kept', 'x', '')"
    )
    before = (None, False, None)
    after = (
        ["email", "email_verified_at", "terms_accepted_at", "terms_version"],
        True,
        [
            "ck_account_tokens_purpose",
            "fk_account_tokens_user_id_users",
            "pk_account_tokens",
            "uq_account_tokens_token_hash",
        ],
    )
    assert fetch_all(url, _ACCOUNT_STATE) == [before]
    for _ in range(2):
        command.upgrade(config, "0080")
        assert fetch_all(url, _ACCOUNT_STATE) == [after]
        assert fetch_all(url, "SELECT username, email FROM users") == [("kept", None)]
        command.downgrade(config, "0060")
        assert fetch_all(url, _ACCOUNT_STATE) == [before]
        assert fetch_all(url, "SELECT username FROM users") == [("kept",)]


def test_0080_makes_an_email_unique_whatever_its_case(admin_database_url: str) -> None:
    url = create_database(admin_database_url, "library_account_email_unique")
    config = alembic_config(url)
    command.upgrade(config, "0080")
    execute_sql(
        url,
        "INSERT INTO users (username, password_hash, display_name, email) VALUES "
        "('a', 'x', '', 'p@example.com'), ('b', 'x', '', NULL), ('c', 'x', '', NULL)",
    )
    with pytest.raises(Exception, match="uq_users_email_lower"):
        execute_sql(
            url,
            "INSERT INTO users (username, password_hash, display_name, email) "
            "VALUES ('d', 'x', '', 'P@Example.com')",
        )


def test_0080_refuses_a_column_it_did_not_create(admin_database_url: str) -> None:
    url = create_database(admin_database_url, "library_account_email_guard")
    config = alembic_config(url)
    command.upgrade(config, "0057")
    execute_sql(url, "ALTER TABLE users ADD COLUMN email text")

    with pytest.raises(RuntimeError, match=r"users\.email already exists"):
        command.upgrade(config, "0080")

    assert fetch_all(url, "SELECT version_num FROM alembic_version") == [("0057",)]
    assert fetch_all(url, "SELECT to_regclass('public.account_tokens')") == [(None,)]


def test_the_app_role_may_use_account_tokens(api_database_url: str) -> None:
    assert fetch_all(
        api_database_url,
        "SELECT has_table_privilege(:r, 'account_tokens', 'SELECT, INSERT, UPDATE, DELETE')",
        r=APP_ROLE,
    ) == [(True,)]


def test_deleting_an_account_deletes_its_tokens(
    client_for: OpenClient, api_database_url: str, system_database_url: str
) -> None:
    user: AuthUser = create_user(api_database_url)
    give_email(api_database_url, user, _address())
    client_for(None).post(
        "/api/auth/forgot-password",
        json={
            "email": fetch_all(
                api_database_url, "SELECT email FROM users WHERE id = :i", i=user.id
            )[0][0]
        },
    )
    assert run_mail_jobs(api_database_url, system_database_url) == 1
    execute_sql(api_database_url, "DELETE FROM users WHERE id = :i", i=user.id)
    assert fetch_all(
        api_database_url, "SELECT count(*) FROM account_tokens WHERE user_id = :i", i=user.id
    ) == [(0,)]
