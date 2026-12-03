"""Only a household the operator allowed runs Ask on the subscription (docs/llm-backends.md §2.1).

The subscription is the operator's own Claude login, and Anthropic's terms do
not let it serve other people. So the instance's backend setting reaches the
subscription only in a household with ``households.allow_subscription``
(household 1 from migration 0058, any other by ``library household
subscription``); every other household runs Ask on the API key, and without
one Ask answers ``503`` rather than falling back to the login.

The acceptance criterion this proves (plan W25): a household without the flag
is refused the subscription.
"""

import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library.api import ask as ask_api
from library.ask.engine import TitleResult
from library.cli import app
from library.config import Settings, get_settings
from library.llm import backends, subscription
from library.models import HouseholdRole, InstanceSetting
from tests.conftest import AuthUser, OpenClient, create_user, fetch_all
from tests.test_api_ask import _install_anthropic, _Response, _TextBlock, _Usage
from tests.test_cli import cli_database_url, runner  # noqa: F401  (fixture)
from tests.test_tenancy_context import execute

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("created_households")]


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {"database_url": "postgresql+asyncpg://u:p@localhost/db"}
    return Settings(_env_file=None, **{**base, **overrides})


def _household(database_url: str, *members: AuthUser) -> int:
    """A bare household, without the flag, with these owners."""
    [(household_id,)] = execute(
        database_url,
        "INSERT INTO households (name) VALUES (:n) RETURNING id",
        n=f"Gate {uuid.uuid4().hex[:8]}",
    )
    for user in members:
        execute(
            database_url,
            "INSERT INTO household_memberships (household_id, user_id, role) VALUES (:h, :u, :r)",
            h=household_id,
            u=user.id,
            r=HouseholdRole.OWNER.value,
        )
    return int(household_id)


def _allowed(database_url: str, household_id: int) -> bool:
    [(allowed,)] = fetch_all(
        database_url, "SELECT allow_subscription FROM households WHERE id = :h", h=household_id
    )
    return bool(allowed)


@pytest.fixture
async def owner_session(api_database_url: str) -> AsyncIterator[AsyncSession]:
    """An owner's session with no backend override stored."""
    engine = create_async_engine(api_database_url, poolclass=NullPool)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await session.execute(delete(InstanceSetting))
            await session.commit()
            yield session
            await session.execute(delete(InstanceSetting))
            await session.commit()
    finally:
        await engine.dispose()


@pytest.fixture
def bare_household(api_database_url: str) -> int:
    """A household without the flag, made before an async test's event loop runs."""
    return _household(api_database_url)


@pytest.fixture
def on_the_subscription(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The instance's Ask backend is the subscription, as it ships."""
    monkeypatch.setenv("LIBRARY_ASK_LLM_BACKEND", "subscription")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def no_subscription_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if Ask reaches the subscription at all."""

    async def _refuse(**kwargs: Any) -> Any:
        raise AssertionError("Ask reached the subscription")

    monkeypatch.setattr(subscription, "tool_loop", _refuse)
    monkeypatch.setattr(subscription, "text_call", _refuse)


# ------------------------------------------------------------------ resolving


async def test_household_1_keeps_the_subscription_and_a_new_household_gets_the_api(
    owner_session: AsyncSession, bare_household: int
) -> None:
    settings = _settings(ask_llm_backend="subscription")
    other = bare_household

    assert await backends.subscription_allowed(owner_session, 1) is True
    assert await backends.subscription_allowed(owner_session, other) is False
    assert await backends.resolve_backend(owner_session, "ask", settings, household_id=1) == (
        "subscription"
    )
    assert await backends.resolve_backend(owner_session, "ask", settings, household_id=other) == (
        "api"
    )
    # The instance's own setting is still the subscription.
    assert await backends.instance_backend(owner_session, "ask", settings) == "subscription"


async def test_an_operator_override_to_the_subscription_does_not_reach_a_household_without_it(
    owner_session: AsyncSession, bare_household: int
) -> None:
    settings = _settings(ask_llm_backend="api")
    other = bare_household
    owner_session.add(InstanceSetting(key="llm_backend.ask", value="subscription"))
    await owner_session.commit()

    assert await backends.resolve_backend(owner_session, "ask", settings, household_id=other) == (
        "api"
    )
    assert await backends.resolve_backend(owner_session, "ask", settings, household_id=1) == (
        "subscription"
    )


async def test_the_api_stays_the_api_in_every_household(owner_session: AsyncSession) -> None:
    """The flag only permits the subscription; it never asks for it."""
    settings = _settings(ask_llm_backend="api")
    assert await backends.resolve_backend(owner_session, "ask", settings, household_id=1) == "api"


async def test_a_household_that_does_not_exist_is_refused_the_subscription(
    owner_session: AsyncSession,
) -> None:
    settings = _settings(ask_llm_backend="subscription")
    assert await backends.resolve_backend(
        owner_session, "ask", settings, household_id=2_000_000_000
    ) == ("api")


# ------------------------------------------------------------------ Ask


@pytest.mark.parametrize("key", [None, ""])
def test_ask_in_a_household_without_it_and_no_api_key_is_unavailable(
    client_for: OpenClient,
    api_database_url: str,
    on_the_subscription: None,
    no_subscription_call: None,
    monkeypatch: pytest.MonkeyPatch,
    key: str | None,
) -> None:
    """No key at all, or the empty one compose passes for an unset variable."""
    if key is not None:
        monkeypatch.setenv("LIBRARY_ANTHROPIC_API_KEY", key)
        get_settings.cache_clear()
    user = create_user(api_database_url)
    other = _household(api_database_url, user)
    client = client_for(user)
    assert client.post("/api/auth/active-household", json={"household_id": other}).status_code == (
        200
    )

    response = client.post("/api/ask", json={"question": "What do we pay for insurance?"})

    assert response.status_code == 503, response.text
    assert response.json()["detail"] == "Ask is unavailable: no Anthropic API key configured."
    assert fetch_all(
        api_database_url, "SELECT count(*) FROM ask_threads WHERE household_id = :h", h=other
    ) == [(0,)]


def test_ask_in_a_household_without_it_answers_on_the_api_key(
    client_for: OpenClient,
    api_database_url: str,
    on_the_subscription: None,
    no_subscription_call: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LIBRARY_ANTHROPIC_API_KEY", "test-key")
    get_settings.cache_clear()

    async def _no_title(client: Any, **kwargs: Any) -> TitleResult:
        return TitleResult(title="", cost_usd=0.0)

    monkeypatch.setattr(ask_api, "generate_thread_title", _no_title)
    fake = _install_anthropic(
        monkeypatch,
        [
            _Response(
                stop_reason="end_turn", content=[_TextBlock(text="An answer.")], usage=_Usage(8, 3)
            )
        ],
    )
    user = create_user(api_database_url)
    other = _household(api_database_url, user)
    client = client_for(user)
    assert client.post("/api/auth/active-household", json={"household_id": other}).status_code == (
        200
    )

    response = client.post("/api/ask", json={"question": "What do we pay for insurance?"})

    assert response.status_code == 200, response.text
    assert response.json()["answer"] == "An answer."
    assert len(fake.messages.calls) == 1
    assert fetch_all(
        api_database_url,
        "SELECT backend FROM llm_spend WHERE household_id = :h AND surface = 'ask'",
        h=other,
    ) == [("api",)]


# ------------------------------------------------------------------ the settings view


def test_the_settings_view_says_what_this_household_uses(
    client_for: OpenClient, api_database_url: str, on_the_subscription: None
) -> None:
    user = create_user(api_database_url)
    other = _household(api_database_url, user)
    client = client_for(user)
    assert client.post("/api/auth/active-household", json={"household_id": 1}).status_code == 200

    in_household_1 = client.get("/api/settings/llm-backends").json()
    assert in_household_1["subscription_allowed"] is True
    [ask] = in_household_1["surfaces"]
    assert (ask["backend"], ask["instance_backend"]) == ("subscription", None)

    assert client.post("/api/auth/active-household", json={"household_id": other}).status_code == (
        200
    )
    elsewhere = client.get("/api/settings/llm-backends").json()
    assert elsewhere["subscription_allowed"] is False
    [ask] = elsewhere["surfaces"]
    assert (ask["backend"], ask["instance_backend"]) == ("api", None)


def test_the_operator_in_no_household_sees_the_instance_setting(
    client_for: OpenClient, api_database_url: str, on_the_subscription: None
) -> None:
    operator = create_user(api_database_url, is_admin=True)
    execute(api_database_url, "DELETE FROM household_memberships WHERE user_id = :u", u=operator.id)
    client = client_for(operator)

    # The household's read needs a household; the operator's route does not.
    assert client.get("/api/settings/llm-backends").status_code == 403
    read = client.get("/api/admin/llm-backends")
    reverted = client.delete("/api/settings/llm-backends/ask")

    for response in (read, reverted):
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["subscription_allowed"] is None
        [ask] = body["surfaces"]
        assert (ask["backend"], ask["instance_backend"]) == ("subscription", "subscription")


def test_the_operator_route_reports_the_instance_from_a_household_without_it(
    client_for: OpenClient, api_database_url: str, on_the_subscription: None
) -> None:
    """The Admin view sets the instance's backend, so it shows the instance's, even
    to an operator working in a household that may not use the subscription."""
    operator = create_user(api_database_url, is_admin=True)
    execute(api_database_url, "DELETE FROM household_memberships WHERE user_id = :u", u=operator.id)
    _household(api_database_url, operator)
    client = client_for(operator)

    household_view = client.get("/api/settings/llm-backends").json()
    [ask] = household_view["surfaces"]
    assert ask["backend"] == "api"

    for response in (
        client.get("/api/admin/llm-backends"),
        client.delete("/api/settings/llm-backends/ask"),
    ):
        assert response.status_code == 200, response.text
        body = response.json()
        [ask] = body["surfaces"]
        assert (ask["backend"], ask["instance_backend"]) == ("subscription", "subscription")
        assert body["subscription_allowed"] is None
        assert body["credentials_status"] is not None


def test_a_household_member_is_not_shown_how_the_operator_s_host_is_set_up(
    client_for: OpenClient, api_database_url: str, on_the_subscription: None
) -> None:
    """A stranger's household reads which backend it uses, and nothing of the
    operator's credentials or the instance's own setting."""
    user = create_user(api_database_url)
    execute(api_database_url, "DELETE FROM household_memberships WHERE user_id = :u", u=user.id)
    _household(api_database_url, user)
    body = client_for(user).get("/api/settings/llm-backends").json()

    assert body["credentials_status"] is None
    assert body["credentials_detail"] is None
    [ask] = body["surfaces"]
    assert ask["backend"] == "api"
    assert ask["instance_backend"] is None


def test_the_operator_route_refuses_an_owner_who_is_not_the_operator(
    client_for: OpenClient, api_database_url: str
) -> None:
    owner = client_for(create_user(api_database_url, role=HouseholdRole.OWNER))
    assert owner.get("/api/admin/llm-backends").status_code == 403
    assert owner.get("/api/settings/llm-backends").status_code == 200


# ------------------------------------------------------------------ the operator's command


def test_the_operator_allows_and_denies_a_household(cli_database_url: str) -> None:  # noqa: F811
    other = _household(cli_database_url)

    allowed = runner.invoke(
        app, ["household", "subscription", "--household", str(other), "--allow"]
    )
    assert allowed.exit_code == 0, allowed.output
    assert f"household {other} may run Ask on the subscription" in allowed.output
    assert _allowed(cli_database_url, other) is True

    denied = runner.invoke(app, ["household", "subscription", "--household", str(other), "--deny"])
    assert denied.exit_code == 0, denied.output
    assert f"household {other} may not run Ask on the subscription" in denied.output
    assert _allowed(cli_database_url, other) is False
    assert _allowed(cli_database_url, 1) is True


def test_the_command_refuses_a_household_that_does_not_exist(
    cli_database_url: str,  # noqa: F811
) -> None:
    result = runner.invoke(
        app, ["household", "subscription", "--household", "2000000000", "--allow"]
    )
    assert result.exit_code == 1
    assert "there is no household 2000000000" in result.output
