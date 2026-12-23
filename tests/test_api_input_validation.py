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


# ------------------------------------------------------------------------------------------ M7
@pytest.mark.parametrize("body", [
    {"target_sector": "Nonsense"}, {"target_sector": "Financials,Nonsense"}, {"target_sector": ","},
    {"target_sector": "x" * 100_000}, {"ticker_shocks_pct": {"HPG": -10, "ZZZ": -10}},
])
def test_unknown_sectors_and_tickers_are_422(body: dict) -> None:
    r = client.post("/api/stress-test", json={"shock_pct": -40, **body})
    assert r.status_code == 422 and len(r.text) < 1000


def test_known_sectors_and_tickers_still_run() -> None:
    for body in ({"target_sector": "real estate, Financials"}, {"target_sector": "all"}, {"ticker_shocks_pct": {"hpg": -10}}):
        r = client.post("/api/stress-test", json={"shock_pct": -40, **body})
        assert r.status_code == 200 and r.json()["accounts_called"] > 0


def test_agent_stress_tool_names_the_valid_sectors() -> None:
    from rag.tools import ToolBox

    box = ToolBox(api_main._load_bundle, lambda: [], {}, None)
    out = box.run_stress_test(-20, target_sector="Nonsense")
    assert "unknown sector" in out["error"] and "Financials" in out["valid_sectors"]


# ------------------------------------------------------------------------------------------ L3, L5, L7
@pytest.mark.parametrize(("method", "path", "allow"), [
    ("GET", "/api/stress-test", "POST"), ("GET", "/api/ai/committee", "POST"), ("POST", "/api/bundle", "GET"),
    ("DELETE", "/api/desk/workspaces/8a4fd2c6-0000-4000-8000-000000000000/calls", "GET"),
])
def test_wrong_method_is_405_with_allow(method: str, path: str, allow: str) -> None:
    r = client.request(method, path)
    assert r.status_code == 405 and r.headers["allow"] == allow


def test_unknown_api_path_is_still_404_and_health_answers_head() -> None:
    assert client.get("/api/nope").status_code == 404
    assert client.head("/api/health").status_code == 200


@pytest.mark.parametrize("k", [0, -5, 11, 99999])
def test_rag_search_rejects_k_out_of_range(k: int) -> None:
    assert client.get("/api/rag/search", params={"q": "ký quỹ", "k": k}).status_code == 422


@pytest.mark.parametrize("path", ["/api/health", "/api/nope", "/api-runtime.json", "/api/desk/workspaces/x/calls"])
def test_responses_are_nosniff(path: str) -> None:
    assert client.get(path).headers["x-content-type-options"] == "nosniff"
