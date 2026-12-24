"""The official non-marginable list wins in every AI answer (audit H1): DGC on the HOSE list of 2026-10-02."""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import api.main as api_main  # noqa: E402
from rag.index import load_index  # noqa: E402
from rag.official_list import contradicts, with_official_status  # noqa: E402
from rag.retriever import HybridRetriever  # noqa: E402
from rag.tools import ToolBox  # noqa: E402
from test_frameworks_agents import _make_scripted_autogen_client, _make_scripted_lc_model  # noqa: E402

Q = "DGC có được giao dịch ký quỹ không và tỷ lệ bao nhiêu?"
LIVE_BUG = "DGC được giao dịch ký quỹ. Tỷ lệ ký quỹ đề xuất là 30%."
NOTICE = "DGC không đủ điều kiện giao dịch ký quỹ (tỷ lệ ký quỹ 0%) theo danh sách HOSE công bố ngày 2026-10-02"
_NEW_FIELDS = ("regulatory_ineligible", "regulatory", "model_margin_ratio")


def _bundle(as_of: str = "2026-12-22", **dgc: Any) -> dict:
    """The committed bundle at a fixed session, without the build's own flag unless a test sets it."""
    b = json.loads((REPO_ROOT / "web/public/data/dashboard_bundle.json").read_text(encoding="utf-8"))
    b["meta"]["as_of_date"] = as_of
    for r in b["scorecard"]:
        for k in _NEW_FIELDS:
            r.pop(k, None)
        if r["ticker"] == "DGC":
            r.update({"suggested_margin_ratio": 30, "risk_tier": "C", **dgc})
    return b


def _box(bundle: dict) -> ToolBox:
    return ToolBox(lambda: bundle, lambda: [], {"HOSE": 0.07, "HNX": 0.10}, HybridRetriever(load_index()))


def test_scorecard_tool_gives_zero_and_the_source() -> None:
    box = _box(_bundle())
    out = box.get_scorecard("dgc")
    assert out["regulatory_ineligible"] is True and out["suggested_margin_ratio"] == 0
    assert out["regulatory"]["announce_date"] == "2026-10-02" and out["regulatory"]["source_url"].startswith("https://")
    cite = box.citations[out["regulatory"]["ref"] - 1]
    assert cite["url"] == out["regulatory"]["source_url"] and "DGC" in cite["citation"]
    assert box.get_scorecard("HPG")["regulatory_ineligible"] is False


def test_status_is_point_in_time() -> None:
    # DGC was first announced on 2026-04-09.
    assert _box(_bundle("2026-04-08")).get_scorecard("DGC")["suggested_margin_ratio"] == 30
    assert _box(_bundle("2026-04-09")).get_scorecard("DGC")["suggested_margin_ratio"] == 0


def test_the_bundle_flag_is_preferred_when_present() -> None:
    reg = {"exchange": "HOSE", "announce_date": "2026-11-11", "reason_code": "x", "reason_text": "y", "source_url": "https://e/x"}
    out = _box(_bundle(regulatory_ineligible=True, regulatory=reg, model_margin_ratio=30)).get_scorecard("DGC")
    assert out["regulatory"]["announce_date"] == "2026-11-11" and out["suggested_margin_ratio"] == 0
    assert "model_margin_ratio" not in out
    assert _box(_bundle(regulatory_ineligible=False)).get_scorecard("DGC")["suggested_margin_ratio"] == 30


def test_top_risk_and_unknown_tickers_carry_the_status() -> None:
    bundle = _bundle()
    next(r for r in bundle["scorecard"] if r["ticker"] == "DVM")["exchange"] = "HNX"  # as on that session
    box = _box(bundle)
    rows = {r["ticker"]: r for r in box.top_risk(20, "HNX")["tickers"]}
    assert rows["DVM"]["regulatory_ineligible"] is True
    from ingestion.margin_lists.store import ineligible_at, load_lists
    from datetime import date
    outside = sorted(ineligible_at(load_lists(), date(2026, 12, 22)) - {r["ticker"] for r in _bundle()["scorecard"]})[0]
    out = box.get_scorecard(outside)
    assert "error" in out and out["regulatory_ineligible"] is True


@pytest.mark.parametrize(("text", "expected"), [
    (LIVE_BUG, True),
    ("DGC đủ điều kiện giao dịch ký quỹ trên HOSE.", True),
    ("Cổ phiếu này vẫn được phép giao dịch ký quỹ.", True),
    ("DGC is eligible for margin trading.", True),
    ("Tỷ lệ ký quỹ của DGC là 30%.", True),
    ("DGC không được giao dịch ký quỹ, tỷ lệ ký quỹ 0% [1].", False),
    ("DGC is not eligible for margin trading.", False),
    ("DGC không đủ điều kiện giao dịch ký quỹ theo danh sách HOSE.", False),
    ("Chứng khoán được giao dịch ký quỹ phải niêm yết từ 6 tháng.", False),
    ("DGW có tỷ lệ ký quỹ 30%.", False),
])
def test_contradiction_check(text: str, expected: bool) -> None:
    assert contradicts(text, ["DGC"]) is expected


def _check(out: dict) -> None:
    assert out["answer"].startswith("Trạng thái chính thức: " + NOTICE)
    assert "30%" not in out["answer"] and "được giao dịch ký quỹ." not in out["answer"]
    assert any(c["url"] and "DGC" in c["citation"] for c in out["citations"])
    assert out["guard"]["passed"]


def test_custom_agent_even_when_the_model_calls_no_tool() -> None:
    from rag.agent import run_agent

    class _Llm:
        def generate(self, *_a: Any, **_k: Any) -> dict:
            return {"parts": [{"text": "DGC được giao dịch ký quỹ."}]}

    out = run_agent(Q, _box(_bundle()), _Llm())
    _check(out)
    assert out["source"] == "guard_fallback" and "trái với danh sách chính thức" in out["answer"]


def test_langchain_agent() -> None:
    from langchain_core.messages import AIMessage
    from rag.langchain_agent import run_langchain_agent

    model = _make_scripted_lc_model([
        AIMessage(content="", tool_calls=[{"name": "get_scorecard", "args": {"ticker": "DGC"}, "id": "c1"}]),
        AIMessage(content=LIVE_BUG), AIMessage(content=LIVE_BUG),
    ])
    _check(run_langchain_agent(Q, _box(_bundle()), chat_model=model))


def test_committee() -> None:
    from rag.autogen_committee import run_autogen_committee

    client = _make_scripted_autogen_client([
        [{"name": "get_scorecard", "args": {"ticker": "DGC"}}],
        [{"name": "search_regulations", "args": {"query": "ký quỹ"}}],
        "DGC được giao dịch ký quỹ.\nCOMMITTEE_DECISION_FINAL",
    ])
    _check(asyncio.run(run_autogen_committee(Q, _box(_bundle()), model_client=client)))


def test_a_correct_model_answer_is_kept() -> None:
    from rag.agent import run_agent

    class _Llm:
        def generate(self, *_a: Any, **_k: Any) -> dict:
            return {"parts": [{"text": "DGC không được giao dịch ký quỹ."}]}

    out = run_agent(Q, _box(_bundle()), _Llm())
    assert out["source"] == "gemini_agent" and out["answer"].endswith("DGC không được giao dịch ký quỹ.")


@pytest.mark.parametrize("model_text", [LIVE_BUG, "DGC được giao dịch ký quỹ.", "DGC không được giao dịch ký quỹ."])
def test_chat(monkeypatch: pytest.MonkeyPatch, model_text: str) -> None:
    from fastapi.testclient import TestClient

    bundle = _bundle()
    seen: list[str] = []
    monkeypatch.setattr(api_main, "_load_bundle", lambda: copy.deepcopy(bundle))
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: "k")

    def generate(prompt: str, **_k: Any) -> dict:
        seen.append(prompt)
        return {"text": model_text, "model": "m", "status": 200, "latency_ms": 1, "error": None}

    monkeypatch.setattr(api_main, "gemini_generate", generate)
    body = TestClient(api_main.app).post("/api/ai/chat", json={"question": Q}).json()
    row = body["context"]["ticker_scorecard"]
    assert row["suggested_margin_ratio"] == 0 and row["regulatory"]["announce_date"] == "2026-10-02"
    assert {r["ticker"] for r in body["context"]["officially_non_marginable"]} == {"DGC", "DVM"}
    assert '"regulatory_ineligible":true' in seen[0]
    assert NOTICE in body["answer"] and "Nguồn: https://staticfile.hsx.vn/" in body["answer"]
    assert "được giao dịch ký quỹ. Tỷ" not in body["answer"]
    assert body["source"] == ("gemini" if "không" in model_text else body["source"])
    assert ("fallback" in body["source"]) == ("không" not in model_text)


def test_rows_without_a_session_date_stay_unflagged() -> None:
    assert with_official_status({"ticker": "DGC", "exchange": "HOSE", "suggested_margin_ratio": 30}, None)[
        "regulatory_ineligible"] is False
