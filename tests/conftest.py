"""Shared fixtures."""
from __future__ import annotations

import sys

import pytest


@pytest.fixture(autouse=True)
def _fresh_ai_rate_limit() -> None:
    """The AI limiter is process-wide and every TestClient is the same client: start each test with an empty window."""
    api_main = sys.modules.get("api.main")
    if api_main is not None:
        api_main._chat_limiter._calls.clear()
