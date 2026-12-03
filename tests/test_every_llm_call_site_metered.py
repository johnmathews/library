"""Every model call goes through the metering wrapper (docs/llm-backends.md §9).

``library.llm.metering`` is the one module that may construct an Anthropic
client or call the Agent SDK's ``query()``: it reserves each call against the
household's monthly cap, settles it from the response's usage and releases it
on a failure. A module that built its own client would call the model with no
reservation, no cap and no ledger row, so this reads every module under
``src/`` and ``scripts/`` and fails on any other construction.

What counts as a construction:

- a call to ``AsyncAnthropic`` or ``Anthropic`` (or any other client class the
  ``anthropic`` package exports), by name or as ``anthropic.<Client>``;
- importing ``query`` or ``ClaudeSDKClient`` from ``claude_agent_sdk``, or
  using either as ``claude_agent_sdk.<name>``;
- a call to ``new_anthropic_client``, by name or as ``<module>.new_anthropic_client``:
  it builds the bare client a ``MeteredClient`` wraps;
- ``<...>.inner.messages``: the bare client's calls, under a ``MeteredClient``
  but past its metering. Handing ``client.inner`` to a new ``MeteredClient``
  (a different meter) is allowed.

A type annotation (``client: AsyncAnthropic``) constructs nothing and is
allowed; an ``isinstance`` check would be too, but none exists.
"""

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: The one module allowed to construct a client.
METERING = REPO / "src" / "library" / "llm" / "metering.py"

#: Client classes of the ``anthropic`` package.
CLIENT_CLASSES: frozenset[str] = frozenset(
    {
        "AsyncAnthropic",
        "Anthropic",
        "AsyncAnthropicBedrock",
        "AnthropicBedrock",
        "AsyncAnthropicVertex",
        "AnthropicVertex",
    }
)

#: What the Agent SDK calls the model with.
AGENT_SDK_ENTRY_POINTS: frozenset[str] = frozenset({"query", "ClaudeSDKClient"})

#: metering's construction of the bare client.
BARE_CLIENT_FACTORY: str = "new_anthropic_client"


def _constructions(tree: ast.AST) -> list[tuple[int, str]]:
    """``(line, what)`` for each client construction or Agent SDK entry point in ``tree``."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in CLIENT_CLASSES | {BARE_CLIENT_FACTORY}:
                found.append((node.lineno, f"{func.id}(...)"))
            elif isinstance(func, ast.Attribute) and func.attr in CLIENT_CLASSES | {
                BARE_CLIENT_FACTORY
            }:
                found.append((node.lineno, f"<...>.{func.attr}(...)"))
        elif (
            isinstance(node, ast.Attribute)
            and node.attr == "messages"
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "inner"
        ):
            found.append((node.lineno, "<...>.inner.messages"))
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
            "claude_agent_sdk"
        ):
            for alias in node.names:
                if alias.name in AGENT_SDK_ENTRY_POINTS:
                    found.append((node.lineno, f"from {node.module} import {alias.name}"))
        elif (
            isinstance(node, ast.Attribute)
            and node.attr in AGENT_SDK_ENTRY_POINTS
            and isinstance(node.value, ast.Name)
            and node.value.id == "claude_agent_sdk"
        ):
            found.append((node.lineno, f"claude_agent_sdk.{node.attr}"))
    return found


def _python_files() -> list[Path]:
    files = sorted((REPO / "src").rglob("*.py")) + sorted((REPO / "scripts").rglob("*.py"))
    return [path for path in files if "__pycache__" not in path.parts]


def test_every_llm_call_site_metered() -> None:
    offenders: list[str] = []
    for path in _python_files():
        if path == METERING:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        offenders.extend(
            f"{path.relative_to(REPO)}:{line}: {what}" for line, what in _constructions(tree)
        )
    assert offenders == [], (
        "these construct a model client outside library.llm.metering, so their calls are "
        "not reserved, capped or recorded; use metering.metered_client() or "
        "subscription.text_call/tool_loop with a Meter:\n" + "\n".join(offenders)
    )


def test_the_metering_module_is_the_one_that_constructs() -> None:
    """The control: the scan finds the constructions that do exist, in the wrapper itself."""
    tree = ast.parse(METERING.read_text(encoding="utf-8"))
    found = {what for _, what in _constructions(tree)}
    assert "AsyncAnthropic(...)" in found
    assert "new_anthropic_client(...)" in found
    assert "from claude_agent_sdk import query" in found


def test_the_scan_sees_each_form() -> None:
    """Each form the guard names is found; an annotation is not."""
    source = """
import anthropic
import claude_agent_sdk
from anthropic import AsyncAnthropic
from claude_agent_sdk import query, ClaudeSDKClient

def annotated(client: AsyncAnthropic) -> None: ...

a = AsyncAnthropic(api_key="k")
b = anthropic.Anthropic(api_key="k")
c = claude_agent_sdk.query
d = new_anthropic_client("k")
e = metering.new_anthropic_client("k")
f = await client.inner.messages.create(model="m")
g = MeteredClient(client.inner, meter)
"""
    found = sorted(what for _, what in _constructions(ast.parse(source)))
    assert found == [
        "<...>.Anthropic(...)",
        "<...>.inner.messages",
        "<...>.new_anthropic_client(...)",
        "AsyncAnthropic(...)",
        "claude_agent_sdk.query",
        "from claude_agent_sdk import ClaudeSDKClient",
        "from claude_agent_sdk import query",
        "new_anthropic_client(...)",
    ]
