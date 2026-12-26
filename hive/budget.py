"""Tracks approximate spend and stops the run at a hard limit."""

from __future__ import annotations

# USD per million tokens: input, output, cache read. 5-minute cache writes cost 1.25x input.
PRICES = {
    "claude-opus-5": (4.00, 20.00, 0.20),  # 5.5 and 5.6
    "claude-sonnet-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.50, 2.50, 0.05),  # the higher, over-100K-token rate
}
# Anything unrecognised is priced high, so the cap trips early rather than late.
UNKNOWN_PRICE = (10.00, 50.00, 1.00)
WEB_SEARCH_PRICE = 0.01


class BudgetExceeded(Exception):
    pass


def price_for(model: str) -> tuple[float, float, float]:
    if model in ("claude-opus-5", "claude-opus-4-8"):  # refusal fallback targets
        return (5.00, 25.00, 0.50)
    for prefix, price in PRICES.items():
        if model.startswith(prefix):
            return price
    return UNKNOWN_PRICE


class Budget:
    def __init__(self, limit: float):
        self.limit = limit
        self.spent = 0.0

    def check(self) -> None:
        if self.spent >= self.limit:
            raise BudgetExceeded(f"hit the ${self.limit:.2f} budget")

    def record(self, model: str, usage) -> None:
        # Compaction and refusal-fallback passes appear only in `iterations`, which
        # also repeats the main pass, so use it in place of the totals when present.
        for part in usage.iterations or [usage]:
            inp, out, read = price_for(getattr(part, "model", None) or model)
            self.spent += (
                (part.input_tokens or 0) * inp
                + (part.cache_creation_input_tokens or 0) * inp * 1.25
                + (part.cache_read_input_tokens or 0) * read
                + (part.output_tokens or 0) * out
            ) / 1_000_000
        if usage.server_tool_use:
            self.spent += (usage.server_tool_use.web_search_requests or 0) * WEB_SEARCH_PRICE
