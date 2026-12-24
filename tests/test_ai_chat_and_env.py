"""Offline tests for `local_env.load_local_env`, the Gemini REST client, and `POST /api/ai/chat`.

All Gemini traffic is mocked — no network, no real key. Fake keys are plain non-secret strings.
"""
from __future__ import annotations

from pathlib import Path
import sys
from typing import Any, Dict, List

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import api.main as api_main  # noqa: E402
from brief import llm_summary  # noqa: E402
from local_env import load_local_env  # noqa: E402

client = TestClient(api_main.app)
FAKE_KEY = "test-key-not-a-secret"


class _Resp:
    def __init__(self, status: int, payload: Dict[str, Any]) -> None:
        self.status_code, self._payload = status, payload

    def json(self) -> Dict[str, Any]:
        return self._payload


def _ok(text: str) -> _Resp:
    return _Resp(200, {"candidates": [{"content": {"parts": [{"text": text}]}}]})


# --------------------------------------------------------------------------- local_env
def test_load_local_env_setdefault_semantics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "# comment\n\nexport FOO_A=alpha\nFOO_B='quoted value'\nFOO_C=already\nFOO_D=\nFOO_E=x # trailing\n"
        "not a line\n",
        encoding="utf-8",
    )
    for k in ("FOO_A", "FOO_B", "FOO_D", "FOO_E"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("FOO_C", "from-shell")
    applied = load_local_env(env)
    import os

    assert os.environ["FOO_A"] == "alpha" and os.environ["FOO_B"] == "quoted value"
    assert os.environ["FOO_C"] == "from-shell"  # real env always wins
    assert "FOO_D" not in os.environ  # empty placeholder never applied
    assert os.environ["FOO_E"] == "x"
    assert sorted(applied) == ["FOO_A", "FOO_B", "FOO_E"]


def test_load_local_env_missing_file_is_noop(tmp_path: Path) -> None:
    assert load_local_env(tmp_path / "nope.env") == []


def test_env_file_is_gitignored_and_consumers_load_it() -> None:
    import subprocess

    res = subprocess.run(["git", "check-ignore", ".env"], cwd=REPO_ROOT, capture_output=True, text=True)
    assert res.stdout.strip() == ".env"
    assert "load_local_env()" in (REPO_ROOT / "api" / "main.py").read_text(encoding="utf-8")
    assert "load_local_env" in (REPO_ROOT / "app.py").read_text(encoding="utf-8")
    assert "load_local_env" in (REPO_ROOT / "brief" / "llm_summary.py").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- Gemini client
def test_gemini_generate_header_auth_and_model_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[str] = []

    def fake_post(url: str, **kw: Any) -> _Resp:
        calls.append(url)
        assert kw["headers"]["x-goog-api-key"] == FAKE_KEY and "key=" not in url
        if len(calls) == 1:
            return _Resp(404, {"error": {"status": "NOT_FOUND", "message": f"retired {FAKE_KEY}"}})
        return _ok("hello")

    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setattr(llm_summary.requests, "post", fake_post)
    res = llm_summary.gemini_generate("hi", api_key=FAKE_KEY)
    assert res["text"] == "hello" and res["status"] == 200
    assert llm_summary.DEFAULT_GEMINI_MODEL in calls[0] and res["model"] == llm_summary.FALLBACK_GEMINI_MODELS[0]


def test_gemini_generate_stops_on_auth_error_and_masks_key(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[str] = []

    def fake_post(url: str, **kw: Any) -> _Resp:
        calls.append(url)
        return _Resp(403, {"error": {"status": "PERMISSION_DENIED", "message": f"bad key {FAKE_KEY}"}})

    monkeypatch.setattr(llm_summary.requests, "post", fake_post)
    res = llm_summary.gemini_generate("hi", api_key=FAKE_KEY)
    assert res["text"] is None and res["status"] == 403 and len(calls) == 1
    assert FAKE_KEY not in str(res)


def test_gemini_generate_respects_total_time_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Interactive chat must not walk 3 models x 30 s: the fallback chain stops when the budget is spent."""
    clock = {"t": 1000.0}
    timeouts: List[float] = []

    def fake_post(url: str, **kw: Any) -> _Resp:
        timeouts.append(kw["timeout"])
        clock["t"] += 14.0  # each overloaded model burns 14 s before answering 503
        return _Resp(503, {"error": {"status": "UNAVAILABLE", "message": "overloaded"}})

    monkeypatch.setattr(llm_summary.time, "perf_counter", lambda: clock["t"])
    monkeypatch.setattr(llm_summary.requests, "post", fake_post)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    res = llm_summary.gemini_generate("hi", api_key=FAKE_KEY, timeout=15.0, total_budget_s=30.0)
    assert res["text"] is None
    assert len(timeouts) == 3 and timeouts[0] == 15.0 and timeouts[2] == pytest.approx(2.0)
    assert clock["t"] - 1000.0 <= 30.0 + 14.0  # never a full extra 15 s call beyond the budget


def test_ai_chat_endpoint_bounds_gemini_time() -> None:
    src = (REPO_ROOT / "api" / "main.py").read_text(encoding="utf-8")
    assert "total_budget_s=30.0" in src


def test_gemini_model_chain_respects_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")
    chain = llm_summary.gemini_model_chain()
    assert chain[0] == "gemini-custom" and len(chain) == len(set(chain))
    assert not any(m in chain for m in ("gemini-2.0-flash", "gemini-2.5-flash")), "retired models"


def test_brief_summary_rejects_hallucinated_number(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setattr(llm_summary.requests, "post", lambda url, **kw: _ok("HNXINDEX rose 9.99% on 7 advancers."))
    brief = {
        "indices_summary": [{"code": "HNXINDEX", "close": 264.23, "change_pct": 0.0}],
        "breadth": {"advances": 7, "declines": 17, "unchanged": 6, "ceiling": 0, "floor": 1},
        "top_sectors": [], "bottom_sectors": [], "top_turnover": [], "risk_alerts": [],
    }
    res = llm_summary.generate_guarded_summary(brief, use_llm=True)
    assert res["guard_passed"] and res["source"] == "deterministic_fallback_guard_rejected"
    assert res["llm_rejected_numbers"] == ["9.99"] and "9.99" not in res["text"]


# --------------------------------------------------------------------------- /api/ai/chat
def _bundle() -> Dict[str, Any]:
    return api_main._load_bundle()


def test_chat_503_without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: "")
    res = client.post("/api/ai/chat", json={"question": "What is the riskiest ticker?"})
    assert res.status_code == 503 and "GEMINI_API_KEY" in res.json()["detail"]


def test_chat_validation_and_unknown_ticker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: FAKE_KEY)
    assert client.post("/api/ai/chat", json={"question": "x"}).status_code == 422
    assert client.post("/api/ai/chat", json={"question": "why?", "ticker": "BAD TICKER"}).status_code == 422
    assert client.post("/api/ai/chat", json={"question": "why?", "ticker": "ZZZZ"}).status_code == 404


def test_chat_grounded_answer_for_ticker(monkeypatch: pytest.MonkeyPatch) -> None:
    row = next(r for r in _bundle()["scorecard"] if r["ticker"] == "CEO")
    seen: Dict[str, Any] = {}

    def fake_generate(prompt: str, **kw: Any) -> Dict[str, Any]:
        seen["prompt"], seen["kw"] = prompt, kw
        text = (f"CEO carries a risk score of {row['risk_score']} (tier {row['risk_tier']}) with a suggested "
                f"margin ratio of {row['suggested_margin_ratio']}%.")
        return {"text": text, "model": "gemini-test", "status": 200, "latency_ms": 1.0, "error": None}

    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: FAKE_KEY)
    monkeypatch.setattr(api_main, "gemini_generate", fake_generate)
    res = client.post("/api/ai/chat", json={"question": "Analyze CEO margin risk"})  # ticker inferred
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ticker"] == "CEO" and body["source"] == "gemini" and body["guard_passed"]
    assert body["data_mode"] == _bundle()["meta"]["data_mode"] == "ohlcv_live"
    assert body["context"]["universe"] == _bundle()["meta"]["universe_name"]
    assert body["context"]["ticker_scorecard"]["exchange"] == row["exchange"]
    assert body["context"]["ticker_scorecard"]["risk_score"] == row["risk_score"]
    assert "pct_ranks" in body["context"]["ticker_scorecard"]
    assert str(row["risk_score"]) in seen["prompt"] and "system_instruction" in seen["kw"]
    assert FAKE_KEY not in res.text


def test_chat_hallucinated_number_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: FAKE_KEY)
    monkeypatch.setattr(api_main, "gemini_generate", lambda prompt, **kw: {
        "text": "The portfolio will lose 123456.78 bn VND tomorrow.", "model": "m", "status": 200,
        "latency_ms": 1.0, "error": None})
    body = client.post("/api/ai/chat", json={"question": "Which tickers are riskiest?"}).json()
    assert body["guard_passed"] is False and body["source"] == "grounded_fallback_guard_rejected"
    assert "123456.78" in body["rejected_numbers"] and "123456.78" not in body["answer"]
    assert body["context"]["top_risky_tickers"] and body["ticker"] is None


def test_chat_allows_metric_window_lengths_from_field_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """'120-day beta' is grounded by the `beta_120d` field name; an unrelated 777 is still rejected."""
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: FAKE_KEY)
    monkeypatch.setattr(api_main, "gemini_generate", lambda prompt, **kw: {
        "text": "CEO's 120-day beta and 20-day volatility drive the score.", "model": "m", "status": 200,
        "latency_ms": 1.0, "error": None})
    body = client.post("/api/ai/chat", json={"question": "Why is it risky?", "ticker": "CEO"}).json()
    assert body["guard_passed"] and body["source"] == "gemini"
    monkeypatch.setattr(api_main, "gemini_generate", lambda prompt, **kw: {
        "text": "CEO's 777-day beta drives the score.", "model": "m", "status": 200, "latency_ms": 1.0, "error": None})
    body = client.post("/api/ai/chat", json={"question": "Why is it risky?", "ticker": "CEO"}).json()
    assert not body["guard_passed"] and body["rejected_numbers"] == ["777"]


def test_chat_upstream_error_maps_to_502(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: FAKE_KEY)
    monkeypatch.setattr(api_main, "gemini_generate", lambda prompt, **kw: {
        "text": None, "model": "m", "status": 403, "latency_ms": 1.0, "error": "PERMISSION_DENIED"})
    assert client.post("/api/ai/chat", json={"question": "Top risks?"}).status_code == 502


def test_chat_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: FAKE_KEY)
    monkeypatch.setattr(api_main, "_chat_limiter", api_main._RateLimiter(0))
    assert client.post("/api/ai/chat", json={"question": "Top risks?"}).status_code == 429
