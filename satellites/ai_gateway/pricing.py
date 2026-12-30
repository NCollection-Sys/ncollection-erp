# -*- coding: utf-8 -*-
"""What a call costs, in US dollars.

Each workspace has a monthly allowance in dollars (kept in its own database: this process has none), so every answer
goes back with its cost. Prices are per million tokens, (input, output), read from the providers' own price pages on
the date below. A model that is not listed is REFUSED until its price is configured (NC_AI_PRICE_INPUT and
NC_AI_PRICE_OUTPUT): an unknown price would make the allowance count nothing.
"""
from __future__ import annotations

PRICES_READ_ON = "2026-12-30"
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-6": (2.0, 10.0),
    "claude-opus-5-6": (4.0, 20.0),
    "gpt-6-luna": (0.10, 0.50),
    "gpt-6.1-terra": (1.0, 5.0),
    "gpt-6.2-sol": (2.0, 10.0),
}
# A longer prompt is charged at another rate, for the whole call: model -> (over how many input tokens, prices).
LONG_PROMPT = {"claude-haiku-5-5": (100_000, (0.50, 2.50))}


class UnknownPrice(ValueError):
    """The configured model has no price here."""


class Pricing:
    def __init__(self, models, env):
        """``models``: the models this gateway may call; every one needs a price."""
        given = (env.get("NC_AI_PRICE_INPUT") or "", env.get("NC_AI_PRICE_OUTPUT") or "")
        self._given = tuple(float(value) for value in given) if all(given) else None
        if self._given and not all(0 < value < 10_000 for value in self._given):
            raise UnknownPrice("NC_AI_PRICE_INPUT and NC_AI_PRICE_OUTPUT must be dollars per million tokens")
        for model in models:
            if model and not self._given and model not in PRICES:
                raise UnknownPrice("no price is known for the model %r: set NC_AI_PRICE_INPUT and NC_AI_PRICE_OUTPUT"
                                   % model[:80])

    def cost(self, model: str, input_tokens: int, output_tokens: int) -> float:
        """``model`` is the CONFIGURED name: a provider may answer with a dated variant of it."""
        prices = self._given or PRICES[model]
        if not self._given and model in LONG_PROMPT and input_tokens > LONG_PROMPT[model][0]:
            prices = LONG_PROMPT[model][1]
        return round((input_tokens * prices[0] + output_tokens * prices[1]) / 1_000_000, 8)
