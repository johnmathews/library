"""Claude Agent SDK adapter — the subscription-backed LLM backend.

Subscription access is not a different credential on the Messages API; it comes
from *being the Claude Code CLI*. ``claude-agent-sdk`` bundles that CLI and
speaks to it over a subprocess, and the CLI reads the OAuth credentials a
Claude subscription writes. This module wraps that in the two shapes library
needs:

* :func:`text_call` — one prompt in, one string out. Used by series-insight
  descriptions and ask thread titles.
* :func:`tool_loop` — an agentic loop over library's own tools, bridged into
  the SDK as an in-process MCP server. Used by ``ask``.

**The CLI offers library's tools and nothing else** (:func:`build_options`).
Left at its defaults it offers its own built-ins and every connector on the
claude.ai account behind the credentials (Gmail, Slack, Drive, ...). Under
``bypassPermissions`` that would let a prompt-injected document act on those
accounts, and the tool descriptions alone cost ~100k tokens per call. Locked
down, an empty prompt costs a few hundred tokens; see ``docs/llm-backends.md`` §3.

Usage reported back to callers counts cache-creation and cache-read tokens in
``input_tokens``, so the total is the true context size, and keeps the split so
the cost can weight each kind as the API would (``ask.engine._subscription_cost_usd``).

Every run is metered: ``query()`` is called only through
``library.llm.metering.agent_run``, under the caller's ``Meter``, and is
stopped after ``metering.AGENT_RUN_TIMEOUT`` (docs/llm-backends.md §9).
"""

import json
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKError,
    SdkMcpTool,
    create_sdk_mcp_server,
)
from claude_agent_sdk.types import (
    AssistantMessage,
    Message,
    ResultMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from library.config import Settings, get_settings
from library.llm import metering, oauth
from library.llm.metering import Meter

logger = logging.getLogger(__name__)

# Every Claude Code built-in. Library supplies all of its own tools; the CLI
# must not be able to touch the filesystem, run commands, or reach the network
# on its own. Blocking ToolSearch matters for a second reason: with it
# available the model burns turns discovering tools it has already been given.
_BLOCKED_BUILTINS = [
    "Read",
    "Write",
    "Edit",
    "MultiEdit",
    "NotebookRead",
    "NotebookEdit",
    "Bash",
    "BashOutput",
    "KillShell",
    "Glob",
    "Grep",
    "LS",
    "WebFetch",
    "WebSearch",
    "TodoRead",
    "TodoWrite",
    "Task",
    "Agent",
    "computer_use",
    "ToolSearch",
]

# The SDK namespaces MCP tools as ``mcp__<server>__<tool>``. Library's tools go
# in one server so a single wildcard authorises them all.
_MCP_SERVER = "library"
_MCP_PREFIX = f"mcp__{_MCP_SERVER}__"

# The CLI's inactivity timer is not reset by MCP tool responses
# (anthropics/claude-agent-sdk-typescript#114), so a long tool dance can have
# stdin closed underneath it. An hour is far past any ask turn.
_STREAM_CLOSE_TIMEOUT_MS = "3600000"

# ``ResultMessage.subtype`` when the agent ran out of turns mid-dance.
_MAX_TURNS_SUBTYPE = "error_max_turns"


class SubscriptionBackendError(RuntimeError):
    """The subscription backend could not complete a call."""


@dataclass
class Usage:
    """Token usage for one subscription call.

    ``input_tokens`` is the *total* context billed against the subscription —
    fresh input plus cache creation plus cache reads. Under-reporting it would
    make the backend look cheaper than it is.

    The components are ALSO kept, individually, so telemetry can report a cache
    hit rate for this backend the same way it does for the API one. They are
    additive: ``input_tokens`` keeps its existing meaning as the total, and the
    breakdown sits beside it. Redefining ``input_tokens`` as fresh-only would be
    the tempting alternative and is a trap — it silently changes the meaning of
    every recorded ``cost_usd`` and of ``ask_turns.input_tokens``, making
    historical rows non-comparable with new ones.

    Invariant: ``input_tokens == fresh_input_tokens + cache_creation_input_tokens
    + cache_read_input_tokens``. Maintained by ``add`` being the only writer.
    """

    input_tokens: int = 0
    output_tokens: int = 0
    fresh_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    # The part of ``cache_creation_input_tokens`` written to the 1-hour cache,
    # which the API bills at 2x rather than the 5-minute cache's 1.25x. The CLI
    # uses the 1-hour cache; pricing needs the split (docs/llm-backends.md §3.3).
    cache_write_1h_tokens: int = 0
    # Model requests the CLI made in the run (``ResultMessage.num_turns``).
    model_calls: int = 0

    def add(self, raw: dict[str, Any] | None) -> None:
        if not raw:
            return
        fresh = int(raw.get("input_tokens", 0) or 0)
        cache_write = int(raw.get("cache_creation_input_tokens", 0) or 0)
        cache_read = int(raw.get("cache_read_input_tokens", 0) or 0)
        self.fresh_input_tokens += fresh
        self.cache_creation_input_tokens += cache_write
        self.cache_read_input_tokens += cache_read
        self.input_tokens += fresh + cache_write + cache_read
        self.output_tokens += int(raw.get("output_tokens", 0) or 0)
        by_ttl = raw.get("cache_creation") or {}
        self.cache_write_1h_tokens += int(by_ttl.get("ephemeral_1h_input_tokens", 0) or 0)


@dataclass
class TextResult:
    text: str
    usage: Usage = field(default_factory=Usage)


@dataclass
class ToolLoopResult:
    """Outcome of an agentic turn, in library's own vocabulary.

    ``blocks`` is the turn rendered as Anthropic message blocks — the same shape
    the Messages API backend produces — so a thread stays rehydratable no matter
    which backend answered any given turn.
    """

    answer: str
    blocks: list[dict[str, Any]] = field(default_factory=list)
    used_tools: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    hit_turn_limit: bool = False


# Claude Code's own telemetry can log CONTENT, not just counts. These four
# variables would ship the user's document text off the host: Ask prompts embed
# retrieved passages, and tool results ARE document passages. The app's stated
# contract (docs/ask.md) is that document text never leaves the host for
# indexing; a telemetry side-channel would break that just as thoroughly as an
# indexing one, and far less visibly.
#
# They are neutralised in the CLI's environment rather than merely left unset,
# because `env` is MERGED over the inherited environment — so a variable set on
# the container would otherwise reach the CLI. Same defence as the
# ANTHROPIC_API_KEY blanking below. `_assert_no_content_logging` additionally
# refuses at startup, so a misconfiguration is loud rather than silent.
_CONTENT_LOGGING_VARS = (
    "OTEL_LOG_USER_PROMPTS",
    "OTEL_LOG_ASSISTANT_RESPONSES",
    "OTEL_LOG_TOOL_DETAILS",
    "OTEL_LOG_TOOL_CONTENT",
    "OTEL_LOG_RAW_API_BODIES",
)


def assert_no_content_logging(environ: Mapping[str, str] | None = None) -> None:
    """Refuse to run with Claude Code content logging enabled.

    Raises rather than warns. A warning in a container log is not a control —
    nobody reads it, and the failure it guards against (document text leaving
    the host) is silent, irreversible, and exactly the class of mistake that is
    obvious only in hindsight.
    """
    env = os.environ if environ is None else environ
    offenders = [name for name in _CONTENT_LOGGING_VARS if (env.get(name) or "").strip()]
    if offenders:
        raise SubscriptionBackendError(
            "Refusing to start the subscription backend: Claude Code content logging is "
            f"enabled via {', '.join(sorted(offenders))}. These export prompt, response and "
            "tool CONTENT — which for Ask is the text of your documents. Unset them. "
            "Token and cost metrics need none of them (see docs/observability.md)."
        )


def _telemetry_env(settings: Settings) -> dict[str, str]:
    """Claude Code telemetry variables for the CLI subprocess.

    Counts and costs only. Every content-logging variable is explicitly blanked,
    whether or not telemetry itself is on, so this function is the single place
    that decides what the CLI may emit.
    """
    env = dict.fromkeys(_CONTENT_LOGGING_VARS, "")
    if not settings.claude_code_telemetry_enabled:
        # Explicitly off, not merely absent — the CLI would otherwise inherit a
        # host-level CLAUDE_CODE_ENABLE_TELEMETRY and start exporting from a
        # deployment that never asked for it.
        env["CLAUDE_CODE_ENABLE_TELEMETRY"] = ""
        return env

    env["CLAUDE_CODE_ENABLE_TELEMETRY"] = "1"
    # Metrics only: no logs exporter means no events, which is where content
    # would travel even with the variables above unset.
    env["OTEL_METRICS_EXPORTER"] = "otlp"
    env["OTEL_LOGS_EXPORTER"] = "none"
    env["OTEL_TRACES_EXPORTER"] = "none"
    env["OTEL_EXPORTER_OTLP_PROTOCOL"] = "http/protobuf"
    if settings.otel_exporter_otlp_endpoint:
        # The CLI wants the BASE endpoint and appends the signal path itself,
        # while the in-process exporter is configured with the full metrics URL.
        # Strip the suffix rather than making the operator configure two values
        # that must agree.
        base = settings.otel_exporter_otlp_endpoint.removesuffix("/v1/metrics").rstrip("/")
        env["OTEL_EXPORTER_OTLP_ENDPOINT"] = base
    if settings.otel_exporter_otlp_headers:
        env["OTEL_EXPORTER_OTLP_HEADERS"] = settings.otel_exporter_otlp_headers
    env["OTEL_METRIC_EXPORT_INTERVAL"] = str(settings.otel_metric_export_interval_ms)
    return env


def build_options(
    *,
    model: str,
    system_prompt: str,
    config_dir: Path,
    max_turns: int,
    mcp_servers: dict[str, Any] | None = None,
) -> ClaudeAgentOptions:
    """Build ``ClaudeAgentOptions`` for one call.

    Rebuilt per call because the system prompt carries today's date. Everything
    here is load-bearing — in particular the ``env`` override, which was
    silently dropped on an options rebuild in sre-agent and cost a production
    outage. It is therefore set in exactly one place: here.
    """
    env = {
        # The CLI ranks ANTHROPIC_API_KEY (sent as X-Api-Key) *above* the OAuth
        # credentials file. Library sets that variable for the API backend, and
        # leaving it visible here makes the CLI send an API-key header carrying
        # an OAuth token — which fails as "Invalid API key" rather than falling
        # through to the credentials that would work.
        "ANTHROPIC_API_KEY": "",
        # The subscription talks to Anthropic, never to a base URL set for the
        # API-key path. Blanked, not left out, because `env` is merged over the
        # inherited environment: a container-wide ANTHROPIC_BASE_URL would
        # otherwise send these calls to the LLM gateway. Library's own API-key
        # client reads LIBRARY_ANTHROPIC_BASE_URL instead.
        "ANTHROPIC_BASE_URL": "",
        "ANTHROPIC_API_URL": "",
        "CLAUDE_CODE_STREAM_CLOSE_TIMEOUT": _STREAM_CLOSE_TIMEOUT_MS,
    }
    # Point the CLI at the mounted credentials — but only when they are actually
    # there. CLAUDE_CONFIG_DIR is not a hint, it is an override: setting it makes
    # the CLI look *only* in that directory, so naming a directory with no
    # credentials file turns a working setup into "Not logged in · Please run
    # /login". That is exactly what happens on a macOS dev box, where the CLI
    # keeps credentials in the Keychain and there is no file to point at.
    # Deployment mounts them at a non-default path, so when the file does exist
    # the variable is required.
    if oauth.credentials_path(config_dir).exists():
        env["CLAUDE_CONFIG_DIR"] = str(config_dir)

    # Telemetry last: it owns the OTEL_* and CLAUDE_CODE_ENABLE_TELEMETRY keys
    # outright, including blanking the content-logging ones.
    assert_no_content_logging()
    env.update(_telemetry_env(get_settings()))

    return ClaudeAgentOptions(
        model=model,
        system_prompt=system_prompt,
        # Offer library's tools and nothing else. permission_mode below makes
        # every offered tool callable without a prompt, and ask reads documents
        # a stranger can write (ingested email). Defaults would offer the CLI's
        # built-ins and every connector on the claude.ai account behind the
        # credentials (Gmail, Slack, Drive, ...), which setting_sources=[] does
        # not remove — and their descriptions cost ~100k tokens a call.
        #   tools=[]                 every built-in off, including ones a later
        #                            CLI adds (a blocklist cannot name those)
        #   strict_mcp_config=True   only the MCP servers passed here
        #   skills=[]                no skills
        # Pinned against the real CLI by tests/test_llm_subscription_cli.py.
        tools=[],
        strict_mcp_config=True,
        skills=[],
        mcp_servers=mcp_servers or {},
        allowed_tools=[f"{_MCP_PREFIX}*"] if mcp_servers else [],
        # Second layer, kept from before tools=[] existed.
        disallowed_tools=_BLOCKED_BUILTINS,
        permission_mode="bypassPermissions",
        max_turns=max_turns,
        # Don't inherit the host's CLAUDE.md, settings or slash commands: the
        # prompt library sends must be the prompt library wrote.
        setting_sources=[],
        env=env,
    )


def _explain(failure: str, config_dir: Path) -> str:
    """Turn an SDK failure into something an operator can act on.

    The SDK's own message is often the right diagnosis wrapped in the wrong
    instruction: a container with no credentials reports "Not logged in ·
    Please run /login", but `/login` is an interactive slash command inside the
    CLI, which is not how this deployment authenticates. Appending the
    credential status and the actual command turns a dead end into a fix.
    """
    status, detail = oauth.token_health(config_dir, get_settings().claude_host_config_dir)
    if status == "healthy":
        # Credentials are fine, so this is something else — a CLI crash, a
        # network failure, a rate limit. Don't send anyone to re-authenticate
        # for a problem that is not about authentication.
        return f"the Claude subscription backend failed: {failure}"
    # The detail already ends with the login commands, written for the host
    # (oauth.login_instructions); `config_dir` is the container's view (#195).
    return (
        f"the Claude subscription backend could not authenticate: {detail} "
        f"(see docs/llm-backends.md §5.1). Original error: {failure}"
    )


async def _run(
    prompt: str | AsyncIterator[dict[str, Any]],
    options: ClaudeAgentOptions,
    config_dir: Path,
    *,
    meter: Meter,
    estimate: float,
) -> tuple[list[Message], Usage]:
    """Drive one ``query()`` to completion, returning its messages and usage.

    Two kinds of failure arrive by different routes, and both are translated to
    :class:`SubscriptionBackendError` so callers have one thing to catch:

    * The SDK raises :class:`ClaudeSDKError` mid-iteration — which is what a
      missing credential actually does, before any result message is seen.
      A run that outlasts ``metering.AGENT_RUN_TIMEOUT`` ends the same way.
    * A result message arrives flagged as an error. That one is recorded and
      raised *after* the loop, never from inside it: raising mid-iteration
      abandons the SDK's async generator while it is still running, and the
      unwind then fails with ``RuntimeError: aclose(): asynchronous generator
      is already running``, burying the real cause. The result message is the
      last thing yielded, so deferring costs nothing.
    """
    messages: list[Message] = []
    usage = Usage()
    failure: str | None = None

    try:
        run = await metering.agent_run(
            prompt=prompt, options=options, meter=meter, estimate=estimate
        )
    except ClaudeSDKError as exc:
        raise SubscriptionBackendError(_explain(str(exc), config_dir)) from exc
    except TimeoutError as exc:
        minutes = int(metering.AGENT_RUN_TIMEOUT.total_seconds() // 60)
        raise SubscriptionBackendError(
            f"the Claude subscription backend did not finish within {minutes} minutes"
        ) from exc
    for message in run:
        messages.append(message)
        if isinstance(message, ResultMessage):
            usage.add(message.usage)
            usage.model_calls += int(message.num_turns or 0)
            # Running out of turns is also reported as an error result, but
            # it is a normal outcome the caller handles — not a failure.
            if message.is_error and message.subtype != _MAX_TURNS_SUBTYPE:
                failure = message.result or message.subtype

    if failure is not None:
        raise SubscriptionBackendError(_explain(failure, config_dir))
    return messages, usage


def _text_of(messages: list[Message]) -> str:
    """Concatenate assistant text across the run."""
    return "".join(
        block.text
        for message in messages
        if isinstance(message, AssistantMessage)
        for block in message.content
        if isinstance(block, TextBlock)
    ).strip()


async def text_call(
    *,
    config_dir: Path,
    model: str,
    system_prompt: str,
    prompt: str,
    meter: Meter,
) -> TextResult:
    """One prompt in, one answer out — no tools. Metered under ``meter``.

    ``max_turns=1`` because with every tool blocked there is nothing a second
    turn could do.
    """
    await oauth.ensure_valid_token(config_dir)
    options = build_options(
        model=model, system_prompt=system_prompt, config_dir=config_dir, max_turns=1
    )
    estimate = metering.agent_estimate_usd(meter, model, system_prompt, prompt)
    messages, usage = await _run(prompt, options, config_dir, meter=meter, estimate=estimate)
    return TextResult(text=_text_of(messages), usage=usage)


# --------------------------------------------------------------------------
# Tool loop
# --------------------------------------------------------------------------

# A dispatcher takes (tool_name, arguments) and returns the tool's JSON-able
# output. Library already has exactly one of these; the bridge below wraps it
# rather than reimplementing any tool.
Dispatcher = Callable[[str, dict[str, Any]], Awaitable[Any]]


def _build_mcp_server(tools: list[dict[str, Any]], dispatch: Dispatcher, used: list[str]) -> Any:
    """Expose library's tool list to the SDK as one in-process MCP server.

    ``tools`` are library's Anthropic-format tool definitions (``name``,
    ``description``, ``input_schema``); each becomes an MCP tool whose handler
    defers to ``dispatch``. No tool *implementation* is duplicated here — this
    is a calling-convention adapter and nothing else.
    """

    def make_handler(name: str) -> Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]:
        async def handler(args: dict[str, Any]) -> dict[str, Any]:
            used.append(name)
            try:
                output = await dispatch(name, dict(args))
            except Exception as exc:
                # Surface the failure to the model as a tool error so it can
                # recover or explain, rather than killing the whole turn.
                logger.exception("Subscription tool %s failed", name)
                return {
                    "content": [{"type": "text", "text": f"Tool error: {exc}"}],
                    "isError": True,
                }
            return {"content": [{"type": "text", "text": json.dumps(output, default=str)}]}

        return handler

    sdk_tools = [
        SdkMcpTool(
            name=spec["name"],
            description=spec.get("description", ""),
            input_schema=spec.get("input_schema", {}),
            handler=make_handler(spec["name"]),
        )
        for spec in tools
    ]
    return create_sdk_mcp_server(name=_MCP_SERVER, version="1.0.0", tools=sdk_tools)


def _strip_prefix(name: str) -> str:
    """Undo the SDK's ``mcp__library__`` namespacing for library-facing names."""
    return name.removeprefix(_MCP_PREFIX)


def render_history(history_blocks: list[dict[str, Any]]) -> str:
    """Render prior turns as a text preamble for the SDK path.

    ``query()`` is stateless and its streaming input accepts user turns only, so
    conversation history is stuffed into the prompt rather than replayed as real
    turns. This is the approach sre-agent settled on. It is a genuine difference
    from the API backend, where history is replayed as message turns — recorded
    here and in ``docs/llm-backends.md`` rather than papered over.
    """
    if not history_blocks:
        return ""

    lines: list[str] = ["<conversation_history>"]
    for message in history_blocks:
        role = message.get("role", "user")
        content = message.get("content")
        if isinstance(content, str):
            lines.append(f"<{role}>{content}</{role}>")
            continue
        for block in content or []:
            kind = block.get("type")
            if kind == "text":
                lines.append(f"<{role}>{block.get('text', '')}</{role}>")
            elif kind == "tool_use":
                lines.append(
                    f'<tool_call name="{block.get("name")}">'
                    f"{json.dumps(block.get('input', {}), default=str)}</tool_call>"
                )
            elif kind == "tool_result":
                lines.append(f"<tool_result>{block.get('content', '')}</tool_result>")
            # Images from earlier turns are deliberately dropped: re-sending
            # every historical attachment would grow the prompt without bound.
    lines.append("</conversation_history>")
    return "\n".join(lines)


def _blocks_from_messages(messages: list[Message], answer: str) -> list[dict[str, Any]]:
    """Rebuild the turn as Anthropic message blocks.

    Threads are persisted in this shape and rehydrated by the API backend's
    history parsing — which reads ``tool_use`` blocks to decide what a later
    turn is allowed to edit — so the SDK path must speak the same vocabulary
    rather than invent a format of its own.
    """
    blocks: list[dict[str, Any]] = []
    for message in messages:
        if isinstance(message, AssistantMessage):
            content: list[dict[str, Any]] = []
            for block in message.content:
                if isinstance(block, TextBlock):
                    content.append({"type": "text", "text": block.text})
                elif isinstance(block, ToolUseBlock):
                    content.append(
                        {
                            "type": "tool_use",
                            "id": block.id,
                            "name": _strip_prefix(block.name),
                            "input": dict(block.input),
                        }
                    )
            if content:
                blocks.append({"role": "assistant", "content": content})
        elif isinstance(message, UserMessage) and isinstance(message.content, list):
            results = [
                {
                    "type": "tool_result",
                    "tool_use_id": block.tool_use_id,
                    "content": block.content
                    if isinstance(block.content, str)
                    else json.dumps(block.content, default=str),
                }
                for block in message.content
                if isinstance(block, ToolResultBlock)
            ]
            if results:
                blocks.append({"role": "user", "content": results})

    # The stored turn must end on an assistant message: a thread ending on a
    # tool_result would put two consecutive user turns in front of the next
    # question, which the Messages API rejects with a 400 if the backend is
    # ever switched back.
    if not blocks or blocks[-1].get("role") != "assistant":
        blocks.append({"role": "assistant", "content": [{"type": "text", "text": answer}]})
    return blocks


async def tool_loop(
    *,
    config_dir: Path,
    model: str,
    system_prompt: str,
    question: str,
    tools: list[dict[str, Any]],
    dispatch: Dispatcher,
    max_turns: int,
    history_blocks: list[dict[str, Any]] | None = None,
    images: list[dict[str, str]] | None = None,
    meter: Meter,
) -> ToolLoopResult:
    """Answer ``question`` by letting Claude drive library's own tools. Metered under ``meter``.

    ``tools`` and ``dispatch`` come straight from the caller — this function
    owns the transport, never the tool semantics.
    """
    await oauth.ensure_valid_token(config_dir)

    used: list[str] = []
    server = _build_mcp_server(tools, dispatch, used)
    options = build_options(
        model=model,
        system_prompt=system_prompt,
        config_dir=config_dir,
        max_turns=max_turns,
        mcp_servers={_MCP_SERVER: server},
    )

    preamble = render_history(history_blocks or [])
    text = f"{preamble}\n\n{question}" if preamble else question
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for image in images or []:
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": image["media_type"],
                    "data": image["data"],
                },
            }
        )

    async def stream() -> AsyncIterator[dict[str, Any]]:
        yield {
            "type": "user",
            "message": {"role": "user", "content": content},
            "parent_tool_use_id": None,
            "session_id": "library-ask",
        }

    estimate = metering.agent_estimate_usd(
        meter, model, system_prompt, content, tools, turns=max_turns
    )
    messages, usage = await _run(stream(), options, config_dir, meter=meter, estimate=estimate)
    answer = _text_of(messages)
    hit_limit = any(
        isinstance(message, ResultMessage) and message.subtype == _MAX_TURNS_SUBTYPE
        for message in messages
    )

    return ToolLoopResult(
        answer=answer,
        blocks=_blocks_from_messages(messages, answer),
        # De-duplicate preserving first-use order, matching the API backend.
        used_tools=list(dict.fromkeys(used)),
        usage=usage,
        hit_turn_limit=hit_limit,
    )
