"""The assistant can answer 'how did the market do today' from the numbers the home page shows."""
from pathlib import Path
from typing import Any, Dict

import pytest

from rag.agent import run_agent
from rag.fallback import render_fallback
from rag.grounding import verify
from rag.tools import TOOL_DECLARATIONS, ToolBox
from tests.test_ai_conversation import Scripted

BUNDLE: Dict[str, Any] = {
    "meta": {"as_of_date": "2026-12-24"},
    "scorecard": [{"ticker": "HPG"}, {"ticker": "DVM"}],
    "alerts": [],
    "market_overview": {
        "indices": [
            {"code": "VNINDEX", "name": "VN-Index", "close": 1571.11, "change_1d_pct": -2.15, "change_ytd_pct": -11.96},
            {"code": "HNXINDEX", "name": "HNX-Index", "close": 245.72, "change_1d_pct": None, "ended_on": "2026-12-23"},
        ],
        "breadth": {"advances": 3, "declines": 65, "unchanged": 2, "suspended": 30, "tier_counts": {"A": 26}},
    },
    "sectors": [{"sector": "Energy", "change_1d_pct": -3.9, "avg_risk_score": 60.79, "top_risk_ticker": "PVC"}],
}


def _box(bundle: Dict[str, Any] = BUNDLE) -> ToolBox:
    return ToolBox(lambda: bundle, lambda: [], {"HOSE": 0.07}, None)


def test_the_market_of_the_latest_session() -> None:
    out = _box().call("get_market", {})
    assert out["as_of_date"] == "2026-12-24" and out["covered_stocks"] == 2
    assert out["indices"][0]["change_1d_pct"] == -2.15
    assert out["indices"][1] == {"name": "HNX-Index", "close": 245.72, "ended_on": "2026-12-23"}  # ended: no change to quote
    assert out["breadth_of_covered_stocks"] == {"advances": 3, "declines": 65, "unchanged": 2, "suspended": 30}
    assert out["sectors"] == [{"sector": "Energy", "change_1d_pct": -3.9, "avg_risk_score": 60.79}]
    assert "error" in _box({"meta": {}, "scorecard": []}).call("get_market", {})


def test_a_falling_index_passes_the_number_check() -> None:
    llm = Scripted([[{"functionCall": {"name": "get_market", "args": {}}}],
                    [{"text": "VN-Index giảm 2,15% xuống 1.571,11 điểm; 65 mã giảm và 3 mã tăng."}]])
    out = run_agent("Hôm nay VN-Index giảm bao nhiêu?", _box(), llm)
    assert out["source"] == "gemini_agent" and out["guard"]["passed"], out["guard"]


@pytest.mark.parametrize(
    ("answer", "right"),
    [
        ("VN-Index còn 1.571,11 điểm.", True),
        ("VN-Index còn 1,571.11 điểm.", True),
        ("Có 4.927 tài khoản an toàn trong 1.234.567 lệnh.", True),
        ("Hệ số là 1.018.", True),  # a decimal of the data stays a decimal
        ("VN-Index còn 1.572,11 điểm.", False),
        ("Có 4.928 tài khoản an toàn.", False),
        ("Hệ số là 1.118.", False),
    ],
)
def test_numbers_written_the_vietnamese_way(answer: str, right: bool) -> None:
    assert verify(answer, ["1571.11", "4927", "1234567", "1.018"])[0] is right


def test_the_fallback_says_it_in_words() -> None:
    results = [("get_market", _box().get_market())]
    vi, en = render_fallback("Thị trường hôm nay?", results), render_fallback("How is the market today?", results)
    assert "VN-Index 1571.11 (-2.15%)" in vi and "65 mã giảm" in vi and "HNX-Index" not in vi
    assert "65 down" in en


def test_every_runtime_offers_it() -> None:
    from rag.langchain_agent import build_langchain_tools

    assert "get_market" in [t["name"] for t in TOOL_DECLARATIONS]
    assert "get_market" in [t.name for t in build_langchain_tools(_box(), [], [], "r")]
    assert "def get_market(" in (Path(__file__).parent.parent / "mcp_server.py").read_text(encoding="utf-8")
