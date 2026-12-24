"""AI endpoints answer inside a fixed time budget and fall back readably (audit H3, M1, M5). No network."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import re
import sys
import time
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import api.main as api_main  # noqa: E402
import rag.autogen_committee as committee  # noqa: E402
from rag.embeddings import QUERY_BUDGET_S, EmbeddingError, GeminiEmbedder, interactive_embedder  # noqa: E402
from rag.index import load_index  # noqa: E402
from rag.retriever import HybridRetriever  # noqa: E402
from test_frameworks_agents import _box, _make_scripted_autogen_client, _make_scripted_lc_model  # noqa: E402

Q_RATE = "Tỷ lệ ký quỹ ban đầu tối thiểu là bao nhiêu?"


class _Resp:
    def __init__(self, status: int) -> None:
        self.status_code, self.text = status, "quota"

    def json(self) -> Any:
        return {"embeddings": [{"values": [1.0] * 768}]}


class _Http:
    def __init__(self, statuses: list[int]) -> None:
        self.statuses, self.timeouts = statuses, []

    def post(self, *_a: Any, timeout: float, **_k: Any) -> _Resp:
        self.timeouts.append(timeout)
        return _Resp(self.statuses.pop(0))


# ------------------------------------------------------------------------------------------ M1
def test_interactive_embedding_retries_once_then_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []
    monkeypatch.setattr("rag.embeddings.time.sleep", slept.append)
    emb = interactive_embedder("k")
    emb._http = _Http([429] * 7)  # type: ignore[assignment]
    with pytest.raises(EmbeddingError):
        emb.embed_query("ký quỹ")
    assert len(emb._http.timeouts) == 2 and sum(slept) < QUERY_BUDGET_S
    assert max(emb._http.timeouts) <= QUERY_BUDGET_S

    emb._http = _Http([503, 200])  # type: ignore[assignment]
    assert emb.embed_query("ký quỹ").shape == (768,)


def test_index_builds_keep_the_patient_back_off(monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []
    monkeypatch.setattr("rag.embeddings.time.sleep", slept.append)
    emb = GeminiEmbedder("k", session=_Http([429, 429, 200]))  # type: ignore[arg-type]
    emb.embed_documents(["a"])
    assert slept == [5.0, 10.0]


def test_api_retriever_uses_the_interactive_embedder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: "k")
    monkeypatch.setattr(api_main, "_rag_state", {})
    assert api_main._rag_retriever().embed_query.__self__.query_budget_s == QUERY_BUDGET_S


def test_toolbox_passes_its_deadline_to_the_embedding() -> None:
    seen: list[float] = []

    def embed(_q: str, deadline: float) -> Any:
        seen.append(deadline)
        raise EmbeddingError("late")

    box = _box(HybridRetriever(load_index(), embed_query=embed))
    box.start_run(3.0)
    out = box.call("search_regulations", {"query": "ký quỹ"})
    assert seen == [box.deadline] and out["retrieval_mode"].startswith("bm25") and out["passages"]


# ------------------------------------------------------------------------------------------ H3
def _committee_client(monkeypatch: pytest.MonkeyPatch, slow_llm_s: float = 0.0) -> None:
    client = _make_scripted_autogen_client([
        [{"name": "get_scorecard", "args": {"ticker": "L14"}}],
        [{"name": "search_regulations", "args": {"query": "ký quỹ"}}],
        "xong",
    ])
    if slow_llm_s:
        async def create(*_a: Any, **_k: Any) -> Any:
            await asyncio.sleep(slow_llm_s)
        client.create = create
    monkeypatch.setattr(committee, "_make_gemini_openai_client", lambda *_a: client)


def test_committee_deadline_holds_while_the_first_model_call_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    _committee_client(monkeypatch, slow_llm_s=5.0)

    async def run() -> tuple[dict, float]:
        t0 = time.perf_counter()
        out = await committee.run_autogen_committee("L14?", _box(HybridRetriever(load_index())), "k", budget_s=1.0)
        return out, time.perf_counter() - t0

    out, took = asyncio.run(run())
    assert took < 3.0
    assert out["source"] == "time_budget_fallback" and out["stop_reason"] == "time_budget"
    assert "chưa phải là kết luận" in out["answer"] and "Chưa tra cứu được dữ liệu nào" in out["answer"]


def test_committee_endpoint_returns_tool_data_when_an_embedding_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    def slow_embed(_q: str, deadline: float | None = None) -> Any:
        time.sleep(5.0)
        raise EmbeddingError("late")

    _committee_client(monkeypatch)
    monkeypatch.setattr(committee, "TOTAL_BUDGET_S", 1.5)
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: "k")
    monkeypatch.setattr(api_main, "_toolbox", lambda: _box(HybridRetriever(load_index(), embed_query=slow_embed)))
    with TestClient(api_main.app) as client:
        t0 = time.perf_counter()
        r = client.post("/api/ai/committee", json={"question": "Thẩm định margin L14"})
        took = time.perf_counter() - t0
    body = r.json()
    assert r.status_code == 200 and took < 4.0, took
    assert body["source"] == "time_budget_fallback" and body["guard"]["passed"]
    assert re.search(r"- L14 \((HNX|HOSE)", body["answer"])  # HOSE from 2026-12-28


def test_committee_endpoint_504_when_the_index_does_not_load(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    monkeypatch.setattr(committee, "TOTAL_BUDGET_S", 0.3)
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: "k")
    monkeypatch.setattr(api_main, "_toolbox", lambda: time.sleep(1.0))
    assert TestClient(api_main.app).post("/api/ai/committee", json={"question": "Thẩm định"}).status_code == 504


def test_custom_agent_out_of_time_returns_the_data_it_has() -> None:
    from rag.agent import run_agent
    from rag.llm import LLMTimeBudgetError

    class _Llm:
        calls = 0

        def generate(self, *_a: Any, **_k: Any) -> dict:
            self.calls += 1
            if self.calls > 1:
                raise LLMTimeBudgetError("time budget exhausted")
            return {"parts": [{"functionCall": {"name": "get_scorecard", "args": {"ticker": "HPG"}}}]}

    out = run_agent("HPG?", _box(HybridRetriever(load_index())), _Llm())
    assert out["source"] == "time_budget_fallback" and "- HPG (HOSE" in out["answer"] and out["guard"]["passed"]


# ------------------------------------------------------------------------------------------ M5
def test_rejected_regulation_answer_quotes_the_passage_not_json() -> None:
    from langchain_core.messages import AIMessage
    from rag.langchain_agent import run_langchain_agent

    model = _make_scripted_lc_model([
        AIMessage(content="", tool_calls=[{"name": "search_regulations", "args": {"query": Q_RATE}, "id": "c1"}]),
        AIMessage(content="Tỷ lệ là 77.77%."),
        AIMessage(content="Vẫn là 77.77%."),
    ])
    box = _box(HybridRetriever(load_index()))
    out = run_langchain_agent(Q_RATE, box, chat_model=model)
    top = box.results[0][1]["passages"][0]
    assert out["source"] == "guard_fallback" and out["guard"]["passed"] and "77.77" in out["guard"]["rejected"]
    assert f"[1] {top['citation']}" in out["answer"] and top["text"].strip() in out["answer"]
    assert '{"' not in out["answer"] and "77.77" not in out["answer"] and "search_regulations" not in out["answer"]


def test_fallback_answers_pass_the_strict_guard_and_follow_the_language() -> None:
    from brief.llm_summary import extract_numeric_tokens, verify_numeric_grounding
    from rag.agent import _numbers_from
    from rag.fallback import render_fallback

    box = _box(HybridRetriever(load_index()))
    questions = [json.loads(line)["question"] for line in
                 (api_main.PROJECT_ROOT / "data/rag/eval/questions.jsonl").read_text(encoding="utf-8").splitlines()]
    for q in [Q_RATE, *questions]:
        box.start_run()
        box.call("search_regulations", {"query": q})
        for name in ("top_risk", "get_alerts"):
            box.call(name, {})
        box.call("get_scorecard", {"ticker": "HPG"})
        allowed = [n for _, r in box.results for n in _numbers_from(r)]
        for c in box.citations:
            allowed += [str(c["ref"]), *extract_numeric_tokens(str(c["citation"]))]
        ok, _, rejected = verify_numeric_grounding(render_fallback(q, box.results), allowed)
        assert ok, (q, rejected)
    assert render_fallback("What is the margin rule?", box.results).startswith("The model's answer")
    assert render_fallback("Quy định?", box.results).startswith("Câu trả lời của mô hình")
