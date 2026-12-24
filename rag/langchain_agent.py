"""LangChain / LangGraph ReAct agent over the shared ToolBox and Qdrant regulation RAG.

Wraps the exact same five tools in `rag/tools.py` as Pydantic-validated LangChain `StructuredTool`s,
executes a LangGraph ReAct loop (`StateGraph` + `ToolNode`) backed by `ChatGoogleGenerativeAI`, and enforces the
same value-level `verify_numeric_grounding` anti-hallucination guard and response contract as
`rag/agent.py`.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence

from pydantic import BaseModel, Field

from brief.llm_summary import extract_numeric_tokens, gemini_model_chain, verify_numeric_grounding
from rag.agent import SYSTEM_PROMPT, _numbers_from, answer_language, with_history
from rag.fallback import is_english, render_fallback
from rag.jsonlog import log_event, new_request_id
from rag.llm import LLMError
from rag.tokens import estimate_tokens
from rag.tools import RISK_DESK_DESCRIPTION, ToolBox, preview, result_tokens

MAX_STEPS = 6
# Wall-clock budget for the whole run (graph + model fallbacks + repair). One Gemini call is capped at
# 14 s, so the worst case stays under the browser's 50 s abort in `web/src/utils/apiEngine.ts`.
TOTAL_BUDGET_S = 32.0


class _ScorecardArgs(BaseModel):
    ticker: str = Field(..., description="Ticker symbol, e.g. HPG, SHS, PDR.")


class _TopRiskArgs(BaseModel):
    n: int = Field(5, description="How many tickers (1-20). Default 5.")
    exchange: str = Field("ALL", description="ALL, HOSE or HNX. Default ALL.")
    sector: Optional[str] = Field(None, description="Optional ICB sector, e.g. Real Estate, Financials.")
    order: str = Field("highest", description="highest or lowest risk first. Default highest.")


class _RiskDeskArgs(BaseModel):
    ticker: Optional[str] = Field(None, description="Optional: only this ticker's proposal.")


class _StressTestArgs(BaseModel):
    shock_pct: float = Field(..., description="Equity shock in percent, negative, e.g. -15.")
    floor_lock_days: int = Field(0, description="Consecutive floor-limit sessions 0-5. Default 0.")
    target_sector: str = Field("ALL", description="ALL or comma-separated ICB sectors. Default ALL.")
    call_ltv: float = Field(0.70, description="Margin-call LTV as a fraction. Default 0.70.")
    force_sell_ltv: float = Field(0.85, description="Force-sell LTV as a fraction. Default 0.85.")


class _AlertsArgs(BaseModel):
    ticker: Optional[str] = Field(None, description="Optional ticker filter.")
    severity: Optional[str] = Field(None, description="Optional: CRITICAL, HIGH or MEDIUM.")
    limit: int = Field(10, description="Max alerts (1-20). Default 10.")


class _SearchRegArgs(BaseModel):
    query: str = Field(..., description="Search query, ideally in Vietnamese.")
    k: int = Field(4, description="Passages to return (1-6). Default 4.")


def _extract_text(content: Any) -> str:
    """Normalize LangChain message content (str or Gemini multipart list) to plain text."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
        return "".join(parts).strip()
    return str(content or "").strip()


_WINDOW_KEY_RE = re.compile(r"_(\d{1,3})d\b")


def _window_numbers(obj: Any) -> List[str]:
    """Allow window lengths declared by metric keys (e.g. vol_20d -> '20', beta_120d -> '120')."""
    out: List[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(_WINDOW_KEY_RE.findall(str(k)))
            out.extend(_window_numbers(v))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            out.extend(_window_numbers(item))
    return out


def _model_candidates(preferred: Optional[str] = None) -> List[str]:
    return gemini_model_chain(preferred)


def build_langchain_tools(
    toolbox: ToolBox,
    steps: List[Dict[str, Any]],
    allowed: List[str],
    request_id: str,
) -> List[Any]:
    """Wrap the `ToolBox` functions as LangChain `StructuredTool`s with trace & guard capture."""
    from langchain_core.tools import StructuredTool

    def _wrap(name: str):
        def _runner(**kwargs: Any) -> str:
            t0 = time.perf_counter()
            clean_args = {k: v for k, v in kwargs.items() if v is not None}
            result = toolbox.call(name, clean_args)
            ms = round((time.perf_counter() - t0) * 1000, 1)
            allowed.extend(_numbers_from(result))
            allowed.extend(_window_numbers(result))
            step_no = len(steps) + 1
            step = {
                "step": step_no,
                "thought": None,
                "tool": name,
                "args": clean_args,
                "latency_ms": ms,
                "llm_latency_ms": None,
                "result_tokens": result_tokens(result),
                "ok": "error" not in result,
                "result_preview": preview(result),
            }
            steps.append(step)
            log_event(
                "langchain.tool",
                request_id=request_id,
                step=step_no,
                tool=name,
                ok=step["ok"],
                latency_ms=ms,
                result_tokens=step["result_tokens"],
            )
            return json.dumps(result, ensure_ascii=False, default=str)

        return _runner

    return [
        StructuredTool.from_function(
            func=_wrap("get_scorecard"),
            name="get_scorecard",
            description=(
                "Point-in-time margin-risk scorecard of ONE ticker (risk score 0-100, tier A-E, "
                "suggested margin ratio, 6 risk factors, top risk drivers)."
            ),
            args_schema=_ScorecardArgs,
        ),
        StructuredTool.from_function(
            func=_wrap("top_risk"),
            name="top_risk",
            description="Tickers by risk score, highest or lowest first, optionally filtered by exchange (HOSE/HNX) or ICB sector.",
            args_schema=_TopRiskArgs,
        ),
        StructuredTool.from_function(
            func=_wrap("run_stress_test"),
            name="run_stress_test",
            description=(
                "Run a margin stress test over the full 5,000-account synthetic loan book: uniform equity "
                "shock with optional consecutive floor-limit lock days (HOSE 7%, HNX 10%)."
            ),
            args_schema=_StressTestArgs,
        ),
        StructuredTool.from_function(
            func=_wrap("get_alerts"),
            name="get_alerts",
            description="Active automated risk alerts (tier downgrades, score spikes, volume spikes, high-risk entries).",
            args_schema=_AlertsArgs,
        ),
        StructuredTool.from_function(
            func=_wrap("get_risk_desk"),
            name="get_risk_desk",
            description=RISK_DESK_DESCRIPTION,
            args_schema=_RiskDeskArgs,
        ),
        StructuredTool.from_function(
            func=_wrap("search_regulations"),
            name="search_regulations",
            description=(
                "Semantic search over Vietnamese securities regulations (Securities Law 54/2019, Circulars 120/2020 "
                "and 121/2020, margin rules 87/QD-UBCK, HOSE/HNX trading rules) and methodology docs. "
                "Returns numbered passages with citations. Query in Vietnamese works best."
            ),
            args_schema=_SearchRegArgs,
        ),
    ]


def _extract_usage(messages: Sequence[Any]) -> Dict[str, int]:
    prompt_t, out_t, total_t = 0, 0, 0
    for msg in messages:
        meta = getattr(msg, "usage_metadata", None) or {}
        if isinstance(meta, dict):
            prompt_t += int(meta.get("input_tokens") or 0)
            out_t += int(meta.get("output_tokens") or 0)
            total_t += int(meta.get("total_tokens") or 0)
    if total_t == 0 and (prompt_t or out_t):
        total_t = prompt_t + out_t
    return {"prompt_tokens": prompt_t, "output_tokens": out_t, "total_tokens": total_t}


def _invoke_graph(
    chat_model: Any,
    lc_tools: List[Any],
    user_text: str,
    max_steps: int,
    deadline: float,
) -> Dict[str, Any]:
    """Explicit LangGraph ReAct loop (agent -> tools -> agent) on non-deprecated primitives.

    `langgraph.prebuilt.create_react_agent` is deprecated since LangGraph 1.0 in favour of
    `langchain.agents.create_agent`; this `StateGraph` + `ToolNode` + `tools_condition` graph is the
    same loop without adding the `langchain` package. Returns `{"messages", "stop_reason"}`.
    """
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
    from langgraph.errors import GraphRecursionError
    from langgraph.graph import START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode, tools_condition

    bound = chat_model.bind_tools(lc_tools)
    system = SystemMessage(content=SYSTEM_PROMPT)
    flags = {"stop_reason": "answered"}

    # Unannotated on purpose: with `from __future__ import annotations`, LangGraph's type-hint inspection
    # cannot resolve the function-local `MessagesState` import; the graph schema comes from StateGraph.
    def call_model(state):  # type: ignore[no-untyped-def]
        if time.perf_counter() >= deadline:
            # Out of wall-clock budget: end the loop (no tool calls) and let the caller fall back.
            flags["stop_reason"] = "time_budget"
            return {"messages": [AIMessage(content="")]}
        return {"messages": [bound.invoke([system, *state["messages"]])]}

    builder = StateGraph(MessagesState)
    builder.add_node("agent", call_model)
    builder.add_node("tools", ToolNode(lc_tools))
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", tools_condition)
    builder.add_edge("tools", "agent")
    graph = builder.compile()
    try:
        state = graph.invoke(
            {"messages": [HumanMessage(content=user_text)]},
            config={"recursion_limit": max(6, max_steps * 2 + 2)},
        )
    except GraphRecursionError:
        return {"messages": [], "stop_reason": "max_steps"}
    return {"messages": state.get("messages") or [], "stop_reason": flags["stop_reason"]}


def run_langchain_agent(
    question: str,
    toolbox: ToolBox,
    api_key: Optional[str] = None,
    *,
    model: Optional[str] = None,
    max_steps: int = MAX_STEPS,
    ticker: Optional[str] = None,
    request_id: Optional[str] = None,
    chat_model: Any = None,
    history: Any = (),
) -> Dict[str, Any]:
    """Run the LangChain/LangGraph ReAct agent and verify all output numbers via `verify_numeric_grounding`."""
    rid = request_id or new_request_id()
    t_start = time.perf_counter()
    deadline = t_start + TOTAL_BUDGET_S
    toolbox.start_run(TOTAL_BUDGET_S)
    user_text = with_history(question, history) + (f"\n(Scope: ticker {ticker.upper()})" if ticker else "") + toolbox.market_notice() + f"\n({answer_language(question)})"
    allowed: List[str] = extract_numeric_tokens(user_text)
    steps: List[Dict[str, Any]] = []
    models_used: List[str] = []

    lc_tools = build_langchain_tools(toolbox, steps, allowed, rid)

    result_state: Optional[Dict[str, Any]] = None
    active_llm: Any = None
    last_err: Optional[Exception] = None

    if chat_model is not None:
        models_used.append(getattr(chat_model, "model", None) or getattr(chat_model, "model_name", "custom_lc_model"))
        active_llm = chat_model
        result_state = _invoke_graph(chat_model, lc_tools, user_text, max_steps, deadline)
    else:
        if not api_key:
            raise LLMError("GEMINI_API_KEY is required for LangChain agent.")
        from langchain_google_genai import ChatGoogleGenerativeAI

        for cand in _model_candidates(model) * 2:
            if time.perf_counter() >= deadline:
                last_err = last_err or TimeoutError("time budget exhausted")
                break
            steps.clear()
            toolbox.start_run(max(0.0, deadline - time.perf_counter()))
            allowed[:] = extract_numeric_tokens(user_text)
            try:
                llm = ChatGoogleGenerativeAI(
                    model=cand,
                    google_api_key=api_key,
                    temperature=0.0,
                    max_output_tokens=2048,
                    max_retries=0,
                    timeout=10.0,
                )
                result_state = _invoke_graph(llm, lc_tools, user_text, max_steps, deadline)
                active_llm = llm
                models_used = [cand]
                break
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                # Try next model on quota / 404 / transient upstream errors before giving up.
                if any(
                    tok in msg
                    for tok in ("429", "RESOURCE_EXHAUSTED", "404", "NOT_FOUND", "500", "502", "503", "504", "DEADLINE_EXCEEDED", "UNAVAILABLE", "timed out", "Timeout")
                ):
                    continue
                raise LLMError(f"LangChain Gemini error ({cand}): {msg[:180]}") from exc
        if result_state is None:
            raise LLMError(f"LangChain Gemini models exhausted: {str(last_err)[:180]}")

    messages = result_state.get("messages") or []
    stop_reason = result_state.get("stop_reason") or "answered"
    usage = _extract_usage(messages)
    answer = ""
    # Only a run that ended on its own has a final answer; a budget/recursion stop falls back to tool data.
    for msg in reversed(messages if stop_reason == "answered" else []):
        if getattr(msg, "type", "") == "ai":
            txt = _extract_text(getattr(msg, "content", ""))
            if txt:
                answer = txt
                break

    flagged = toolbox.official_tickers(question, ticker)
    official = toolbox.official_notice(flagged, is_english(question))
    for c in toolbox.citations:
        allowed.extend(extract_numeric_tokens(f"{c['citation']} {c.get('doc_number') or ''} [{c['ref']}]"))
        allowed.append(str(c["ref"]))

    passed, checked, rejected = verify_numeric_grounding(answer, allowed)
    repaired = False
    if (
        answer
        and not passed
        and active_llm is not None
        and hasattr(active_llm, "invoke")
        and time.perf_counter() < deadline
    ):
        try:
            from langchain_core.messages import HumanMessage, SystemMessage

            repair_prompt = (
                f"Your previous answer contained ungrounded numbers not present verbatim in tool outputs: "
                f"{rejected}. Rewrite the answer keeping the exact same language and meaning, copying every "
                f"number verbatim with exact decimals from your tool results (no rounding, no new calculations, "
                f"no numbered lists — use '-' bullets only).\n\nPrevious answer:\n{answer}"
            )
            rep_msg = active_llm.invoke([SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=repair_prompt)])
            rep_txt = _extract_text(getattr(rep_msg, "content", ""))
            if rep_txt:
                rep_passed, rep_checked, rep_rejected = verify_numeric_grounding(rep_txt, allowed)
                if rep_passed:
                    answer, passed, checked, rejected, repaired = rep_txt, True, rep_checked, rep_rejected, True
        except Exception:
            pass

    source = "langchain_agent"
    contradicted = toolbox.contradicts_official(answer, flagged)
    if not answer or not passed or contradicted:
        reason = "official" if contradicted else "guard" if answer else ("time_budget" if stop_reason == "time_budget" else "empty")
        answer = render_fallback(question, toolbox.results, reason)
        source = "time_budget_fallback" if reason == "time_budget" else "guard_fallback"
        passed, checked, _ = verify_numeric_grounding(answer, allowed)
    if official:
        answer = f"{official}\n{answer}"

    total_ms = round((time.perf_counter() - t_start) * 1000, 1)
    est_ctx = estimate_tokens("\n".join(_extract_text(getattr(m, "content", "")) for m in messages))
    out = {
        "request_id": rid,
        "engine": "langchain",
        "answer": answer,
        "source": source,
        "models": models_used,
        "steps": steps,
        "citations": toolbox.citations,
        "stop_reason": stop_reason,
        "guard": {"passed": passed, "checked": checked, "rejected": rejected, "repaired": repaired},
        "tokens": {**usage, "estimated_context_tokens": est_ctx},
        "latency_ms": total_ms,
    }
    log_event(
        "langchain.final",
        request_id=rid,
        steps=len(steps),
        tools=[s["tool"] for s in steps],
        source=source,
        guard_passed=passed,
        rejected=len(rejected),
        citations=len(toolbox.citations),
        latency_ms=total_ms,
        total_tokens=usage["total_tokens"],
        models=models_used,
    )
    return out
