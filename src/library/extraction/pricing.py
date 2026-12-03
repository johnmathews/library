"""Static model pricing table.

A leaf module (no intra-package imports) so ``config.py`` — which
validates configured ``*_model`` knobs against it at startup — ``extractor.py``
and ``llm/metering.py`` — which price each call — can import it without a
circular import.
"""

# USD per million tokens (input, output), June 2026 list prices.
MODEL_PRICING_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5": (1.0, 5.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-opus-4-8": (5.0, 25.0),
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimated USD cost of one call from the static pricing table.

    Raises :class:`KeyError` for a model with no pricing row — silently
    returning 0 would zero the recorded cost *and* the daily-spend budget
    gate. Configured ``*_model`` knobs are validated against the table at
    startup (see :class:`library.config.Settings`), so this only fires for a
    model passed programmatically that was never priced.
    """
    if model not in MODEL_PRICING_USD_PER_MTOK:
        raise KeyError(f"no pricing row for model {model!r}; add it to MODEL_PRICING_USD_PER_MTOK")
    input_price, output_price = MODEL_PRICING_USD_PER_MTOK[model]
    return input_tokens / 1_000_000 * input_price + output_tokens / 1_000_000 * output_price
