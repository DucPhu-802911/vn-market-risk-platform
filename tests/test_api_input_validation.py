"""Bad API input gets a clean 4xx, never a 500 or a false all-clear (audit M6, M7, L3, L5, L7)."""
from __future__ import annotations

from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import api.main as api_main  # noqa: E402

client = TestClient(api_main.app, raise_server_exceptions=False)
JSON = {"Content-Type": "application/json"}


# ------------------------------------------------------------------------------------------ M6
@pytest.mark.parametrize("body", [
    '{"shock_pct": NaN}', '{"shock_pct": -1e999}', '{"shock_pct": Infinity}', '{"call_ltv": NaN}',
    '{"ticker_shocks_pct": {"HPG": NaN}}', '{"ticker_shocks_pct": {"HPG": -1e999}}', '{"question": NaN}',
])
def test_non_finite_numbers_are_422(body: str) -> None:
    path = "/api/ai/chat" if "question" in body else "/api/stress-test"
    r = client.post(path, content=body, headers=JSON)
    assert r.status_code == 422, r.text
    assert r.json()["detail"][0]["msg"] and "input" not in r.json()["detail"][0]


