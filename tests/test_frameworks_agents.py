"""Offline unit & API tests for LangChain/LangGraph ReAct agent and AutoGen 3-agent committee."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from rag.index import load_index  # noqa: E402
from rag.retriever import HybridRetriever  # noqa: E402
from rag.tools import ToolBox  # noqa: E402

BUNDLE = json.loads((REPO_ROOT / "web" / "public" / "data" / "dashboard_bundle.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def retriever() -> HybridRetriever:
    return HybridRetriever(load_index())


def _box(retriever: HybridRetriever) -> ToolBox:
    return ToolBox(lambda: BUNDLE, lambda: [], {"HOSE": 0.07, "HNX": 0.10}, retriever)


# ---------------------------------------------------------------------------
# 1. LangChain / LangGraph ReAct agent tests (offline scripted BaseChatModel)
# ---------------------------------------------------------------------------
def _make_scripted_lc_model(responses: List[Any]):
    """Build a minimal offline LangChain BaseChatModel that supports `.bind_tools()`."""
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import BaseMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    queue = list(responses)

    class _ScriptedLCModel(BaseChatModel):
        model_name: str = "scripted-lc-test"

        @property
        def _llm_type(self) -> str:
            return "scripted-test"

        def bind_tools(self, tools: Sequence[Any], **kwargs: Any):
            return self

        def _generate(
            self,
            messages: List[BaseMessage],
            stop: Optional[List[str]] = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            msg = queue.pop(0)
            return ChatResult(generations=[ChatGeneration(message=msg)])

    return _ScriptedLCModel()


def test_langchain_agent_tool_call_citation_and_guard_pass(retriever: HybridRetriever) -> None:
    from langchain_core.messages import AIMessage
    from rag.langchain_agent import run_langchain_agent

    top = sorted(BUNDLE["scorecard"], key=lambda r: -r["risk_score"])[0]
    model = _make_scripted_lc_model([
        AIMessage(
            content="",
            tool_calls=[
                {"name": "get_scorecard", "args": {"ticker": top["ticker"]}, "id": "call_1"},
                {"name": "search_regulations", "args": {"query": "hạn mức cho vay giao dịch ký quỹ"}, "id": "call_2"},
            ],
            usage_metadata={"input_tokens": 120, "output_tokens": 30, "total_tokens": 150},
        ),
        AIMessage(
            content=[
                {
                    "type": "text",
                    "text": (
                        f"{top['ticker']} có điểm rủi ro {top['risk_score']}, hạng {top['risk_tier']}, "
                        f"tỷ lệ ký quỹ đề xuất {top['suggested_margin_ratio']}%. "
                        "Theo Quyết định 87/QĐ-UBCK, Quy chế, Điều 9 [1], tổng dư nợ ký quỹ không quá 200% vốn chủ sở hữu."
                    ),
                }
            ],
            usage_metadata={"input_tokens": 400, "output_tokens": 80, "total_tokens": 480},
        ),
    ])

    out = run_langchain_agent(f"Đánh giá {top['ticker']} và hạn mức ký quỹ", _box(retriever), chat_model=model)
    assert out["engine"] == "langchain"
    assert out["source"] == "langchain_agent"
    assert out["guard"]["passed"] is True
    assert out["guard"]["rejected"] == []
    assert [s["tool"] for s in out["steps"]] == ["get_scorecard", "search_regulations"]
    assert all(s["ok"] for s in out["steps"])
    assert len(out["citations"]) >= 1
    assert out["tokens"]["total_tokens"] == 630


def test_langchain_agent_guard_repairs_or_falls_back(retriever: HybridRetriever) -> None:
    from langchain_core.messages import AIMessage
    from rag.langchain_agent import run_langchain_agent

    top = sorted(BUNDLE["scorecard"], key=lambda r: -r["risk_score"])[0]

    # Case 1: repair succeeds
    repair_model = _make_scripted_lc_model([
        AIMessage(content="", tool_calls=[{"name": "get_scorecard", "args": {"ticker": top["ticker"]}, "id": "c1"}]),
        AIMessage(content=f"{top['ticker']} có điểm rủi ro 99.88 và tỷ lệ ký quỹ 77%."),
        AIMessage(content=f"{top['ticker']} có điểm rủi ro {top['risk_score']} và tỷ lệ ký quỹ {top['suggested_margin_ratio']}%."),
    ])
    out_repaired = run_langchain_agent("Kiểm tra", _box(retriever), chat_model=repair_model)
    assert out_repaired["source"] == "langchain_agent"
    assert out_repaired["guard"]["passed"] is True
    assert out_repaired["guard"]["repaired"] is True
    assert "99.88" not in out_repaired["answer"]

    # Case 2: repair still fabricates -> deterministic fallback
    bad_model = _make_scripted_lc_model([
        AIMessage(content="", tool_calls=[{"name": "get_scorecard", "args": {"ticker": top["ticker"]}, "id": "c1"}]),
        AIMessage(content=f"{top['ticker']} có điểm rủi ro 99.88."),
        AIMessage(content="Vẫn giữ số bịa 99.88."),
    ])
    out_fb = run_langchain_agent("Kiểm tra", _box(retriever), chat_model=bad_model)
    assert out_fb["source"] == "guard_fallback"
    assert "99.88" not in out_fb["answer"]


# ---------------------------------------------------------------------------
# 2. AutoGen 3-Agent Committee tests (offline scripted ChatCompletionClient)
# ---------------------------------------------------------------------------
def _make_scripted_autogen_client(replies: List[Any]):
    """Build a minimal offline AutoGen ChatCompletionClient playing back CreateResult turns."""
    from autogen_core import FunctionCall
    from autogen_core.models import ChatCompletionClient, CreateResult, ModelCapabilities, ModelFamily, ModelInfo, RequestUsage

    queue = list(replies)

    class _ScriptedAutoGenClient(ChatCompletionClient):
        model = "scripted-autogen-test"

        def __init__(self) -> None:
            self._usage = RequestUsage(prompt_tokens=0, completion_tokens=0)

        async def create(
            self,
            messages: Sequence[Any],
            *,
            tools: Sequence[Any] = (),
            tool_choice: Any = "auto",
            json_output: Any = None,
            extra_create_args: Mapping[str, Any] = {},
            cancellation_token: Any = None,
        ) -> CreateResult:
            nxt = queue.pop(0)
            usage = RequestUsage(prompt_tokens=100, completion_tokens=40)
            self._usage = RequestUsage(
                prompt_tokens=self._usage.prompt_tokens + usage.prompt_tokens,
                completion_tokens=self._usage.completion_tokens + usage.completion_tokens,
            )
            if isinstance(nxt, list):
                calls = [FunctionCall(id=f"fc_{i}", name=c["name"], arguments=json.dumps(c["args"])) for i, c in enumerate(nxt)]
                return CreateResult(finish_reason="function_calls", content=calls, usage=usage, cached=False)
            return CreateResult(finish_reason="stop", content=str(nxt), usage=usage, cached=False)

        def create_stream(self, *args: Any, **kwargs: Any):
            raise NotImplementedError

        async def close(self) -> None:
            return None

        def actual_usage(self) -> RequestUsage:
            return self._usage

        def total_usage(self) -> RequestUsage:
            return self._usage

        def count_tokens(self, messages: Sequence[Any], *, tools: Sequence[Any] = ()) -> int:
            return 10

        def remaining_tokens(self, messages: Sequence[Any], *, tools: Sequence[Any] = ()) -> int:
            return 10000

        @property
        def capabilities(self) -> ModelCapabilities:
            return ModelCapabilities(vision=False, function_calling=True, json_output=True)

        @property
        def model_info(self) -> ModelInfo:
            return ModelInfo(
                vision=False,
                function_calling=True,
                json_output=True,
                family=ModelFamily.UNKNOWN,
                structured_output=True,
            )

    return _ScriptedAutoGenClient()


def test_autogen_committee_runs_three_agents_and_passes_guard(retriever: HybridRetriever) -> None:
    from rag.autogen_committee import DECISION_MARKER, run_autogen_committee

    top = sorted(BUNDLE["scorecard"], key=lambda r: -r["risk_score"])[0]
    client = _make_scripted_autogen_client([
        # Turn 1: Quant_Risk_Analyst calls get_scorecard
        [{"name": "get_scorecard", "args": {"ticker": top["ticker"]}}],
        # Turn 2: Compliance_Officer calls search_regulations
        [{"name": "search_regulations", "args": {"query": "hạn mức cho vay giao dịch ký quỹ"}}],
        # Turn 3: Risk_Committee_Chair synthesizes memo
        (
            f"- Định lượng: {top['ticker']} có điểm rủi ro {top['risk_score']}, hạng {top['risk_tier']}, "
            f"tỷ lệ ký quỹ đề xuất {top['suggested_margin_ratio']}%.\n"
            "- Pháp lý: Theo Quyết định 87/QĐ-UBCK, Quy chế, Điều 9 [1], tổng dư nợ ký quỹ tối đa 200% vốn chủ sở hữu.\n"
            "- Khuyến nghị: Giữ chặt hạn mức.\n"
            f"{DECISION_MARKER}"
        ),
    ])

    out = asyncio.run(
        run_autogen_committee(
            f"Thẩm định margin mã {top['ticker']}",
            _box(retriever),
            ticker=top["ticker"],
            model_client=client,
        )
    )
    assert out["engine"] == "autogen"
    assert out["source"] == "autogen_committee"
    assert out["guard"]["passed"] is True
    assert out["guard"]["rejected"] == []
    assert [t["agent"] for t in out["turns"]] == [
        "Quant_Risk_Analyst",
        "Compliance_Officer",
        "Risk_Committee_Chair",
    ]
    assert [s["tool"] for s in out["steps"]] == ["get_scorecard", "search_regulations"]
    assert len(out["citations"]) >= 1
    assert DECISION_MARKER not in out["answer"]


def test_autogen_committee_guard_fallback_blocks_fabricated_numbers(retriever: HybridRetriever) -> None:
    from rag.autogen_committee import DECISION_MARKER, run_autogen_committee

    top = sorted(BUNDLE["scorecard"], key=lambda r: -r["risk_score"])[0]
    client = _make_scripted_autogen_client([
        [{"name": "get_scorecard", "args": {"ticker": top["ticker"]}}],
        [{"name": "search_regulations", "args": {"query": "hạn mức ký quỹ"}}],
        f"- Kết luận: {top['ticker']} có điểm rủi ro bịa 88.77.\n{DECISION_MARKER}",
        # Repair call still fabricates
        f"- Vẫn giữ số bịa 88.77.\n{DECISION_MARKER}",
    ])

    out = asyncio.run(run_autogen_committee("Thẩm định", _box(retriever), model_client=client))
    assert out["source"] == "guard_fallback"
    assert "88.77" not in out["answer"]


# ---------------------------------------------------------------------------
# 3. FastAPI endpoint wiring tests (/api/health, /api/ai/agent, /api/ai/committee)
# ---------------------------------------------------------------------------
def test_api_health_and_framework_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    import api.main as api_main
    import rag.autogen_committee as ag_mod
    import rag.langchain_agent as lc_mod

    client = TestClient(api_main.app)

    # Without key: 503 on both LangChain agent and AutoGen committee, health flags False
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: "")
    h0 = client.get("/api/health").json()
    assert h0["ai_langchain_ready"] is False
    assert h0["ai_autogen_ready"] is False
    assert client.post("/api/ai/agent", json={"question": "Hạn mức ký quỹ?", "engine": "langchain"}).status_code == 503
    assert client.post("/api/ai/committee", json={"question": "Thẩm định margin"}).status_code == 503

    # With key + stubbed runners: 200 and clean dispatch
    monkeypatch.setattr(api_main, "get_gemini_api_key", lambda: "test-key")
    h1 = client.get("/api/health").json()
    assert h1["ai_langchain_ready"] is True
    assert h1["ai_autogen_ready"] is True

    monkeypatch.setattr(
        lc_mod,
        "run_langchain_agent",
        lambda q, tb, key, **kw: {
            "request_id": "lc1",
            "engine": "langchain",
            "answer": "OK LC",
            "source": "langchain_agent",
            "models": ["fake"],
            "steps": [],
            "citations": [],
            "stop_reason": "answered",
            "guard": {"passed": True, "checked": [], "rejected": [], "repaired": False},
            "tokens": {"prompt_tokens": 1, "output_tokens": 1, "total_tokens": 2, "estimated_context_tokens": 1},
            "latency_ms": 1.0,
        },
    )

    async def _fake_committee(q, tb, key, **kw):
        return {
            "request_id": "ag1",
            "engine": "autogen",
            "answer": "OK AG",
            "source": "autogen_committee",
            "models": ["fake"],
            "turns": [{"agent": "Risk_Committee_Chair", "content": "OK AG"}],
            "steps": [],
            "citations": [],
            "stop_reason": "answered",
            "guard": {"passed": True, "checked": [], "rejected": [], "repaired": False},
            "tokens": {"prompt_tokens": 1, "output_tokens": 1, "total_tokens": 2, "estimated_context_tokens": 1},
            "latency_ms": 2.0,
        }

    monkeypatch.setattr(ag_mod, "run_autogen_committee", _fake_committee)

    r_lc = client.post("/api/ai/agent", json={"question": "Hạn mức ký quỹ?", "engine": "langchain"})
    assert r_lc.status_code == 200
    assert r_lc.json()["engine"] == "langchain" and r_lc.json()["as_of_date"]

    r_ag = client.post("/api/ai/committee", json={"question": "Thẩm định margin GVR", "ticker": "GVR"})
    assert r_ag.status_code == 200
    assert r_ag.json()["engine"] == "autogen" and len(r_ag.json()["turns"]) == 1

    # Invalid engine -> 422
    assert client.post("/api/ai/agent", json={"question": "Test?", "engine": "invalid"}).status_code == 422
