"""The golden-corpus stand-ins for ``extractor._attempt`` keep its signature.

The replay test and the recorder both swap ``_attempt`` for a wrapper. The
replay tier runs only where the corpus is (CI), so a wrapper that no longer
takes what ``extract`` passes fails there and nowhere else. These tests need no
corpus: they call both wrappers with every argument ``_attempt`` declares.
"""

import inspect
from typing import Any

import pytest

from library.extraction import extractor
from library.extraction.extractor import CallUsage
from library.extraction.schema import ExtractedMetadata
from tests.golden_cassette import content_key, recording, replay

MODEL = "test-model"
CONTENT: list[dict[str, Any]] = [{"type": "text", "text": "An invented letter."}]
ENTRY: dict[str, Any] = {
    "metadata": {
        "kind_slug": "letter",
        "sender_name": None,
        "recipient_name": None,
        "title": "An invented letter",
        "summary": "A letter made up for this test.",
        "document_date": None,
        "amount_total": None,
        "currency": None,
        "due_date": None,
        "expiry_date": None,
        "language": "eng",
        "tags": [],
        "confidence": "high",
        "reasoning_note": None,
    },
    "model": MODEL,
    "input_tokens": 10,
    "output_tokens": 5,
    "cost_usd": 0.0,
}


def _keyword_arguments() -> dict[str, Any]:
    """One placeholder for each keyword-only argument of the real ``_attempt``."""
    parameters = inspect.signature(extractor._attempt).parameters.values()
    names = [p.name for p in parameters if p.kind is inspect.Parameter.KEYWORD_ONLY]
    assert names, "_attempt has no keyword-only arguments left: this test proves nothing"
    return {name: object() for name in names}


async def test_replay_takes_every_argument_extract_passes() -> None:
    stand_in = replay({content_key(MODEL, CONTENT): ENTRY})

    metadata, usage = await stand_in(None, MODEL, CONTENT, **_keyword_arguments())

    assert metadata.kind_slug == "letter"
    assert usage.model == MODEL


async def test_replay_still_names_a_missing_cassette() -> None:
    with pytest.raises(AssertionError, match="no recorded extraction"):
        await replay({})(None, MODEL, CONTENT, **_keyword_arguments())


async def test_recording_passes_the_request_on_and_keeps_the_answer() -> None:
    seen: dict[str, Any] = {}
    answer = ExtractedMetadata.model_validate(ENTRY["metadata"])

    async def real_attempt(
        client: Any, model: str, content: list[dict[str, Any]], **request: Any
    ) -> tuple[ExtractedMetadata, CallUsage]:
        seen.update(request)
        usage = CallUsage(model=model, input_tokens=10, output_tokens=5, cost_usd=0.0)
        return answer, usage

    cassettes: dict[str, dict[str, Any]] = {}
    request = _keyword_arguments()

    metadata, _usage = await recording(cassettes, real_attempt)(None, MODEL, CONTENT, **request)

    assert metadata is answer
    assert seen == request
    assert cassettes[content_key(MODEL, CONTENT)]["metadata"]["kind_slug"] == "letter"
