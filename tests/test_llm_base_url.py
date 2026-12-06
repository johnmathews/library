"""Where the API-key client sends its calls (``LIBRARY_ANTHROPIC_BASE_URL``).

The home server's LLM gateway speaks the Anthropic Messages API, so pointing
the API-key client at it is a base URL and a gateway token in
``LIBRARY_ANTHROPIC_API_KEY``. It is library's own setting, not the SDK's
``ANTHROPIC_BASE_URL``, because the Claude CLI behind the subscription backend
reads that variable too and would send subscription calls to the gateway.
"""

from pathlib import Path

import httpx
import pytest

from library.config import Settings
from library.llm import metering, subscription
from library.llm.metering import Meter, Surface

GATEWAY = "http://llm-gateway.test:4000"
ANTHROPIC = "https://api.anthropic.com"

_MESSAGE = {
    "id": "msg_test",
    "type": "message",
    "role": "assistant",
    "model": "claude-haiku-4-5",
    "content": [{"type": "text", "text": "ok"}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 1, "output_tokens": 1},
}


@pytest.fixture(autouse=True)
def _no_sdk_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    # The SDK falls back to ANTHROPIC_BASE_URL when given no base_url: keep a
    # developer's shell from deciding what "the default" is here.
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)


def _settings(**overrides: object) -> Settings:
    return Settings(anthropic_api_key="llmgw-test", **overrides)  # type: ignore[arg-type]


def test_the_setting_is_unset_by_default() -> None:
    assert Settings().anthropic_base_url is None


def test_a_blank_setting_is_no_setting() -> None:
    # Compose passes an unset ${LIBRARY_ANTHROPIC_BASE_URL:-} as "".
    assert Settings(anthropic_base_url="  ").anthropic_base_url is None


async def test_the_client_goes_to_the_configured_base_url() -> None:
    async with metering.metered_client(
        _settings(anthropic_base_url=GATEWAY), Meter(Surface.EVAL, recorded=False)
    ) as client:
        assert str(client.inner.base_url).rstrip("/") == GATEWAY


async def test_the_client_goes_to_anthropic_when_the_setting_is_unset() -> None:
    async with metering.metered_client(_settings(), Meter(Surface.EVAL, recorded=False)) as client:
        assert str(client.inner.base_url).rstrip("/") == ANTHROPIC


async def test_a_call_reaches_the_base_url_with_the_token_as_its_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_MESSAGE)

    client = metering.new_anthropic_client(
        "llmgw-test", base_url=GATEWAY, transport=httpx.MockTransport(handler)
    )
    async with client:
        await client.messages.create(
            model="claude-haiku-4-5", max_tokens=8, messages=[{"role": "user", "content": "hi"}]
        )

    assert [str(r.url) for r in seen] == [f"{GATEWAY}/v1/messages"]
    assert seen[0].headers["x-api-key"] == "llmgw-test"


@pytest.mark.parametrize("name", ["ANTHROPIC_BASE_URL", "ANTHROPIC_API_URL"])
def test_the_subscription_cli_never_inherits_a_base_url(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A container-wide base URL must not reroute the subscription.

    The SDK merges ``env`` over the inherited environment, so the variable is
    blanked rather than left out: unset here, the container's value would
    reach the CLI.
    """
    monkeypatch.setenv(name, GATEWAY)
    options = subscription.build_options(
        model="m", system_prompt="s", config_dir=tmp_path, max_turns=1
    )
    assert options.env[name] == ""
