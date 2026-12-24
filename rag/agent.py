"""ReAct agent on Gemini native function calling.

Loop: the model reasons, picks a tool (`functionCall`), we execute it and return a `functionResponse`, and
it continues until it answers in plain text or the step / token budget runs out. Every step is recorded
for the UI trace (tool, arguments, latency, result preview, token estimate).

Grounding: the allowed-number set is built from the question, every tool result and every citation string.
The final answer must pass `verify_numeric_grounding`; on failure the model gets ONE repair turn naming the
rejected numbers, and if it still fails the answer is replaced by a deterministic summary of the tool
results. Regulation passages are numbered [1], [2] ... and returned as structured citations.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from brief.llm_summary import extract_numeric_tokens, verify_numeric_grounding
from rag.fallback import is_english, render_fallback
from rag.jsonlog import log_event, new_request_id
from rag.llm import ChatModel, LLMError, LLMTimeBudgetError
from rag.tokens import estimate_tokens
from rag.tools import TOOL_DECLARATIONS, ToolBox, preview, result_tokens

MAX_STEPS = 6
CONTEXT_TOKEN_BUDGET = 12000   # estimated prompt size after which tools are disabled and the model must answer

SYSTEM_PROMPT = (
    "You are the margin-risk analyst agent of a Vietnamese brokerage (VN100 universe). "
    "Answer in the same language as the question (English question -> English answer; Vietnamese by default). "
    "Plain text and simple '-' bullets only: no LaTeX, no math markup. Work step by step: decide which tool gives the facts "
    "you need, call it, read the result, call another tool if needed, then answer.\n"
    "Rules:\n"
    "1. Every number in your answer MUST appear in a tool result or in the question. Never estimate, convert units "
    "or compute new figures (no sums, differences or percentages of your own).\n"
    "2. For any rule, limit, definition or legal question call search_regulations and cite passages as [n] using the "
    "ref numbers it returns; name the document (e.g. 'Quyết định 87/QĐ-UBCK, Quy chế, Điều 9'). If a passage's "
    "status_note says it may be amended or is a secondary source, say so briefly.\n"
    "3. For ticker scores, tiers, margin ratios, alerts or stress scenarios call the data tools; do not use regulation "
    "passages for live numbers.\n"
    "4. regulatory_ineligible=true means the exchange's official list bars the ticker from margin trading: say so first, "
    "give 0% as its margin ratio and cite the list as [ref], whatever its tier or score.\n"
    "5. If the tools do not contain the answer, say what is missing instead of guessing. Greetings and questions about "
    "yourself need no tool: you are the AI Analyst of VN Market Risk, running on Google's Gemini models (give no version "
    "number), and you can look up scores, margin ratios, alerts, stress tests and margin regulations.\n"
    "6. Answer the question itself in the first sentence: a yes/no question starts with yes or no, 'why' starts with the "
    "main reason, 'which' starts with the name. Then give only the figures that support it, and what it means for a "
    "margin lender. Do not list every field a tool returned, do not follow a fixed template and do not introduce "
    "yourself unless asked.\n"
    "7. Write for a person: never show field or tool names such as regulatory_ineligible, adtv_20d_bn_vnd or "
    "suggested_margin_ratio; say it in words, translate English phrases from the tools when answering in Vietnamese, and "
    "always write Vietnamese with its accents.\n"
    "8. An earlier conversation may come before the question. Use it to know which stock or topic is meant. If that is "
    "still unclear, ask which one; never pick a stock the user did not name.\n"
    "9. Keep the answer under 180 words; use short '-' bullets only for real lists."
)



def answer_language(question: str) -> str:
    return f"Answer in {'English' if is_english(question) else 'Vietnamese, with accents'}."


MAX_HISTORY = 3
_HISTORY_ANSWER_CHARS = 700


def with_history(question: str, history: Sequence[Tuple[str, str]] = ()) -> str:
    """The question, preceded by the last exchanges of the same page visit."""
    turns = "\n".join(f"User: {q.strip()}\nYou: {a.strip()[:_HISTORY_ANSWER_CHARS]}" for q, a in list(history)[-MAX_HISTORY:])
    return f"(Earlier in this conversation)\n{turns}\n\n(Question to answer now)\n{question.strip()}" if turns else question.strip()


def _numbers_from(obj: Any) -> List[str]:
    """Numbers in a tool result, read value by value.

    Scanning `json.dumps(obj)` would be wrong: a newline inside a passage becomes the two characters `\\n`, so
    "vượt quá\\n200%" reads as the word "n200" and the 200 is never allowed (a real false rejection we hit).
    """
    out: List[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k != "source_url":  # digits inside a link are not facts
                out.extend(_numbers_from(v))
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out.extend(_numbers_from(v))
    elif isinstance(obj, bool) or obj is None:
        pass
    elif isinstance(obj, (int, float)):
        out.append(str(obj))
    else:
        out.extend(extract_numeric_tokens(str(obj)))
    return out


def _text_of(parts: List[Dict[str, Any]]) -> str:
    return "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()


def run_agent(question: str, toolbox: ToolBox, llm: ChatModel, max_steps: int = MAX_STEPS,
              ticker: Optional[str] = None, request_id: Optional[str] = None,
              history: Sequence[Tuple[str, str]] = ()) -> Dict[str, Any]:
    rid = request_id or new_request_id()
    t_start = time.perf_counter()
    if hasattr(llm, "start_budget"):
        llm.start_budget()  # type: ignore[attr-defined]
    toolbox.start_run(getattr(llm, "total_budget_s", None))
    user_text = with_history(question, history) + (f"\n(Scope: ticker {ticker.upper()})" if ticker else "") + toolbox.market_notice() + f"\n({answer_language(question)})"
    contents: List[Dict[str, Any]] = [{"role": "user", "parts": [{"text": user_text}]}]
    allowed: List[str] = extract_numeric_tokens(user_text)
    steps: List[Dict[str, Any]] = []
    usage = {"prompt_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    models_used: List[str] = []
    answer, stop_reason = "", "answered"

    def account(resp: Dict[str, Any]) -> None:
        u = resp.get("usage") or {}
        usage["prompt_tokens"] += int(u.get("promptTokenCount") or 0)
        usage["output_tokens"] += int(u.get("candidatesTokenCount") or 0) + int(u.get("thoughtsTokenCount") or 0)
        usage["total_tokens"] += int(u.get("totalTokenCount") or 0)
        if resp.get("model") and resp["model"] not in models_used:
            models_used.append(resp["model"])

    try:
        for step_no in range(1, max_steps + 1):
            ctx_est = estimate_tokens(json.dumps(contents, ensure_ascii=False))
            allow_tools = step_no < max_steps and ctx_est < CONTEXT_TOKEN_BUDGET
            resp = llm.generate(contents, TOOL_DECLARATIONS, SYSTEM_PROMPT, allow_tools=allow_tools)
            account(resp)
            parts = resp.get("parts") or []
            calls = [p["functionCall"] for p in parts if isinstance(p, dict) and "functionCall" in p]
            thought = _text_of(parts)
            if not calls or not allow_tools:
                # Tools disabled (last step / context budget): any stray functionCall is ignored, never executed.
                answer = thought
                if not allow_tools and ctx_est >= CONTEXT_TOKEN_BUDGET:
                    stop_reason = "context_budget"
                break
            contents.append({"role": "model", "parts": parts})
            responses = []
            for call in calls:
                name, args = call.get("name", ""), call.get("args") or {}
                t0 = time.perf_counter()
                result = toolbox.call(name, args)
                ms = round((time.perf_counter() - t0) * 1000, 1)
                allowed.extend(_numbers_from(result))
                step = {"step": step_no, "thought": thought or None, "tool": name, "args": args, "latency_ms": ms,
                        "llm_latency_ms": resp.get("latency_ms"), "result_tokens": result_tokens(result),
                        "ok": "error" not in result, "result_preview": preview(result)}
                steps.append(step)
                log_event("agent.tool", request_id=rid, step=step_no, tool=name, ok=step["ok"], latency_ms=ms,
                          result_tokens=step["result_tokens"])
                responses.append({"functionResponse": {"name": name, "response": {"result": result}}})
            contents.append({"role": "user", "parts": responses})
        else:
            stop_reason = "max_steps"
        if not answer and stop_reason == "answered":
            # Gemini sometimes ends a turn with no text after a tool result. Ask once more, without tools.
            resp = llm.generate(contents, TOOL_DECLARATIONS, SYSTEM_PROMPT, allow_tools=False)
            account(resp)
            answer = _text_of(resp.get("parts") or [])
    except LLMTimeBudgetError as exc:
        # Out of time: hand over what the tools already returned instead of an error page.
        log_event("agent.time_budget", request_id=rid, error=str(exc)[:200])
        answer, stop_reason = "", "time_budget"
    except LLMError as exc:
        log_event("agent.error", request_id=rid, error=str(exc)[:200])
        raise

    flagged = toolbox.official_tickers(question, ticker)
    official = toolbox.official_notice(flagged, is_english(question))
    for c in toolbox.citations:
        allowed.extend(extract_numeric_tokens(f"{c['citation']} {c.get('doc_number') or ''} [{c['ref']}]"))
    allowed.extend(str(c["ref"]) for c in toolbox.citations)

    passed, checked, rejected = verify_numeric_grounding(answer, allowed)
    repaired = False
    if answer and not passed:
        contents.append({"role": "model", "parts": [{"text": answer}]})
        contents.append({"role": "user", "parts": [{"text": (
            "Your answer contains numbers that do not appear in any tool result: " + ", ".join(rejected[:12]) +
            ". Rewrite the answer using only numbers present in the tool results (or omit them). Keep the citations.")}]})
        try:
            resp = llm.generate(contents, TOOL_DECLARATIONS, SYSTEM_PROMPT, allow_tools=False)
            account(resp)
            retry = _text_of(resp.get("parts") or [])
            ok2, checked2, rejected2 = verify_numeric_grounding(retry, allowed)
            if retry and ok2:
                answer, passed, checked, rejected, repaired = retry, True, checked2, rejected2, True
        except LLMError:
            pass
    source = "gemini_agent"
    contradicted = toolbox.contradicts_official(answer, flagged)
    if not answer or not passed or contradicted:
        reason = "official" if contradicted else "guard" if answer else ("time_budget" if stop_reason == "time_budget" else "empty")
        answer = render_fallback(question, toolbox.results, reason)
        source = "time_budget_fallback" if reason == "time_budget" else "guard_fallback"
        passed, checked, _ = verify_numeric_grounding(answer, allowed)
    if official:
        answer = f"{official}\n{answer}"

    total_ms = round((time.perf_counter() - t_start) * 1000, 1)
    out = {
        "request_id": rid, "answer": answer, "source": source, "models": models_used, "steps": steps,
        "citations": toolbox.citations, "stop_reason": stop_reason,
        "guard": {"passed": passed, "checked": checked, "rejected": rejected, "repaired": repaired},
        "tokens": {**usage, "estimated_context_tokens": estimate_tokens(json.dumps(contents, ensure_ascii=False))},
        "latency_ms": total_ms,
    }
    log_event("agent.final", request_id=rid, steps=len(steps), tools=[s["tool"] for s in steps], source=source,
              guard_passed=passed, rejected=len(rejected), citations=len(toolbox.citations), latency_ms=total_ms,
              total_tokens=usage["total_tokens"], models=models_used)
    return out
