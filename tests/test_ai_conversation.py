"""The AI must know what was said before, know the Risk Desk, and never pick a stock by itself."""
from __future__ import annotations

from typing import Any, Dict, List

import pytest

import api.main as main
from api.desk_summary import summarize
from rag.agent import MAX_HISTORY, SYSTEM_PROMPT, run_agent, with_history
from rag.fallback import render_fallback
from rag.tools import TOOL_DECLARATIONS, ToolBox

ROWS = [
    {"ticker": "PNJ", "exchange": "HOSE", "risk_score": 70.95, "risk_tier": "C", "suggested_margin_ratio": 30},
    {"ticker": "HDB", "exchange": "HOSE", "risk_score": 14.9, "risk_tier": "A", "suggested_margin_ratio": 50},
    {"ticker": "DVM", "exchange": "HNX", "risk_score": 88.75, "risk_tier": "E", "suggested_margin_ratio": 0},
]
BUNDLE: Dict[str, Any] = {"meta": {"as_of_date": "2026-11-02"}, "scorecard": ROWS, "alerts": []}
PROPOSALS = [
    {"ticker": "PNJ", "exchange": "HOSE", "as_of": "2026-11-02", "action": "remove", "current_ratio_pct": 30.0,
     "proposed_ratio_pct": 0.0, "p_ineligible_next": 0.8082, "status": "proposed",
     "reasons": [{"code": "x", "message": "Two quarters of losses."}, {"code": "model_factors", "top_reasons": [{"feature": "ev_late"}]},
                 {"code": "disclosure", "detail": "PNJ: chậm công bố", "event_date": "2026-10-01"}]},
    {"ticker": "PNJ", "exchange": "HOSE", "as_of": "2026-11-02", "action": "remove", "status": "superseded"},
    {"ticker": "VPX", "exchange": "HNX", "as_of": "2026-10-30", "action": "cut_ratio", "status": "proposed"},
]
CALLS = {"status": "ready", "as_of": "2026-11-02",
         "status_counts": {"now": {"OK": 4927, "FORCE_SELL": 8, "MARGIN_CALL": 65}, "stress": {"OK": 4366, "FORCE_SELL": 10, "MARGIN_CALL": 624}}}


class Scripted:
    def __init__(self, replies: List[List[Dict[str, Any]]]) -> None:
        self.replies, self.seen = replies, []

    def generate(self, contents: Any, tools: Any, system: str, allow_tools: bool = True) -> Dict[str, Any]:
        self.seen.append([dict(c) for c in contents])
        return {"parts": self.replies.pop(0), "model": "scripted", "usage": {}}


def _box(desk: Any = lambda: summarize(PROPOSALS, CALLS)) -> ToolBox:
    return ToolBox(lambda: BUNDLE, lambda: [], {"HOSE": 0.07, "HNX": 0.10}, None, desk)


def test_history_reaches_the_model_and_its_numbers_may_be_repeated() -> None:
    llm = Scripted([[{"text": "Điểm rủi ro của PNJ là 70.95."}]])
    out = run_agent("Còn điểm rủi ro của nó?", _box(), llm, history=[("PNJ thế nào?", "PNJ có điểm 70.95.")])
    first = llm.seen[0][0]["parts"][0]["text"]
    assert "PNJ thế nào?" in first and first.index("PNJ thế nào?") < first.index("Còn điểm rủi ro của nó?")
    assert out["source"] == "gemini_agent" and out["guard"]["passed"]


def test_history_is_bounded() -> None:
    text = with_history("q", [(f"question-{i}", "a" * 5000) for i in range(9)])
    assert "question-5" not in text and "question-8" in text
    assert len(text) < MAX_HISTORY * 900
    assert with_history(" q ") == "q"


def test_desk_summary_has_one_row_per_stock() -> None:
    old = {"ticker": "VPX", "exchange": "HOSE", "as_of": "2026-11-02", "action": "cut_ratio", "status": "rejected", "revision": 1}
    changes = summarize([*PROPOSALS, old, {**old, "status": "proposed", "revision": 2}], CALLS)["changes"]
    assert [(c["ticker"], c["status"]) for c in changes] == [("PNJ", "open, waiting for a decision"), ("VPX", "open, waiting for a decision")]


def test_agent_knows_the_desk() -> None:
    assert "get_risk_desk" in [t["name"] for t in TOOL_DECLARATIONS]
    desk = _box().call("get_risk_desk", {"ticker": "pnj"})
    assert [c["proposed_ratio_pct"] for c in desk["changes"]] == [0.0]
    assert desk["changes"][0]["reasons"] == ["Two quarters of losses.", "PNJ: chậm công bố (2026-10-01)"]
    assert "ev_late" not in str(desk)
    assert desk["accounts"]["now"] == {"margin_call": 65, "force_sell": 8, "ok": 4927}
    assert [c["ticker"] for c in _box().call("get_risk_desk", {})["changes"]] == ["PNJ"]  # newest session only
    llm = Scripted([[{"functionCall": {"name": "get_risk_desk", "args": {}}}], [{"text": "Hôm nay có 65 tài khoản bị gọi ký quỹ và 8 bị bán giải chấp."}]])
    assert run_agent("Hôm nay phải gọi bao nhiêu tài khoản?", _box(), llm)["source"] == "gemini_agent"


def test_desk_problems_are_said_not_guessed() -> None:
    def broken() -> Dict[str, Any]:
        raise ConnectionError("secret-host")

    out = _box(broken).call("get_risk_desk", {})
    assert "did not answer" in out["error"] and "secret-host" not in out["error"]
    assert "error" in _box(None).call("get_risk_desk", {})
    assert "accounts" not in summarize(PROPOSALS, {"status": "recomputing"})
    assert "No cut" in _box().call("get_risk_desk", {"ticker": "HDB"})["note"]


def test_safest_stocks_and_fallback_wording() -> None:
    low = _box().call("top_risk", {"n": 1, "order": "lowest"})
    assert low["tickers"][0]["ticker"] == "HDB"
    assert "thấp nhất" in render_fallback("Mã nào an toàn nhất?", [("top_risk", low)])
    text = render_fallback("Gọi ai hôm nay?", [("get_risk_desk", summarize(PROPOSALS, CALLS))])
    assert "PNJ loại khỏi danh mục 30.0% -> 0.0%" in text and "65" in text


@pytest.mark.parametrize("question,history,want", [
    ("And what is its beta?", [("Why is PNJ cut?", "...")], "PNJ"),
    ("And HDB?", [("Why is PNJ cut?", "...")], "HDB"),
    ("Why did the market fall?", [], None),
])
def test_quick_mode_takes_the_stock_from_the_conversation(question: str, history: list, want: Any) -> None:
    req = main.ChatRequest(question=question, history=[{"question": q, "answer": a} for q, a in history])
    assert main._resolve_ticker(req, {r["ticker"]: r for r in ROWS}) == want


def test_money_and_everyday_words_are_not_stocks() -> None:
    assert "VND" not in main._named_tickers("Which stock trades 5 bn VND a day? Còn mã nào dưới 10 tỷ VND?")
    assert "VND" in main._named_tickers("Is VND risky?") and "FPT" in main._named_tickers("fpt có rủi ro không?")
    assert not {"CAP", "CEO"} & main._named_tickers("does the cap apply, says the ceo?")
    assert "CEO" in main._named_tickers("Phân tích CEO")


def test_prompts_ask_for_a_direct_answer_in_plain_words() -> None:
    for prompt in (SYSTEM_PROMPT, main._CHAT_SYSTEM):
        assert "first sentence" in prompt and "field" in prompt


def test_quick_mode_gets_the_desk_and_the_language(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    sent: List[str] = []

    def fake(prompt: str, **_: Any) -> Dict[str, Any]:
        sent.append(prompt)
        return {"text": "65 accounts are in margin call and 8 in force sell.", "model": "m", "latency_ms": 1}

    monkeypatch.setattr(main, "get_gemini_api_key", lambda: "k")
    monkeypatch.setattr(main, "_enforce_ai_limit", lambda request: None)
    monkeypatch.setattr(main, "gemini_generate", fake)
    monkeypatch.setattr(main, "_toolbox", _box)
    body = TestClient(main.app).post("/api/ai/chat", json={"question": "How many accounts must be called today?"}).json()
    assert body["source"] == "gemini" and body["guard_passed"], body
    assert '"margin_call":65' in sent[0] and "Answer in English" in sent[0]
    monkeypatch.setattr(main, "_toolbox", lambda: _box(None))
    TestClient(main.app).post("/api/ai/chat", json={"question": "Hôm nay gọi ai?"})
    assert "risk_desk_today" not in sent[1] and "Vietnamese" in sent[1]
