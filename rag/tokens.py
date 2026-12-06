"""Token accounting for the LLM context window.

`estimate_tokens` is calibrated on Gemini's tokenizer (countTokens): Vietnamese prose averages ~3.75
characters per token (diacritics split syllables into more pieces), ASCII/English ~4.2. It is used to
pack retrieved chunks into a fixed context budget before each LLM call, and the API reports the
estimate next to the provider's own usage metadata.
"""
from __future__ import annotations

import math
from typing import List, Sequence, Tuple, TypeVar

VI_CHARS_PER_TOKEN = 3.75
ASCII_CHARS_PER_TOKEN = 4.2
DEFAULT_CONTEXT_BUDGET = 6000   # tokens reserved for retrieved passages per agent call

T = TypeVar("T")


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    ratio = non_ascii / len(text)
    # Vietnamese text is ~15-25% non-ASCII characters; interpolate between the two calibrations.
    cpt = ASCII_CHARS_PER_TOKEN - min(1.0, ratio / 0.2) * (ASCII_CHARS_PER_TOKEN - VI_CHARS_PER_TOKEN)
    return max(1, math.ceil(len(text) / cpt))


def pack_by_budget(items: Sequence[T], texts: Sequence[str], budget_tokens: int) -> Tuple[List[T], int]:
    """Keep items in rank order until the token budget is spent (never truncates mid-passage)."""
    kept: List[T] = []
    used = 0
    for item, text in zip(items, texts):
        cost = estimate_tokens(text)
        if used + cost > budget_tokens:
            continue  # a later, shorter passage may still fit
        kept.append(item)
        used += cost
    return kept, used
