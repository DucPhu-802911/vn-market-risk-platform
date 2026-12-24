"""AutoGen multi-agent Margin Risk Committee (`Quant_Risk_Analyst` -> `Compliance_Officer` -> `Risk_Committee_Chair`).

Uses `autogen-agentchat` (`AssistantAgent`, `RoundRobinGroupChat`) backed by Gemini's OpenAI-compatible
endpoint (`https://generativelanguage.googleapis.com/v1beta/openai/`) with the same shared `ToolBox`
and Qdrant regulation RAG. The Chair's final committee decision passes through `verify_numeric_grounding`.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, Awaitable, Dict, List, Optional, Set, Tuple

from brief.llm_summary import extract_numeric_tokens, gemini_model_chain
from rag.agent import _numbers_from, answer_language, with_history
from rag.fallback import _risk_desk, is_english, render_fallback
from rag.grounding import check, rewrite_request, verify
from rag.jsonlog import log_event, new_request_id
from rag.llm import LLMError
from rag.tokens import estimate_tokens
from rag.tools import ToolBox, preview, result_tokens

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
DECISION_MARKER = "COMMITTEE_DECISION_FINAL"
# Wall-clock budget for the whole request: index load, every model attempt, tools, embeddings and the guard
# repair. Keeps the endpoint under the browser's 65 s abort in `web/src/utils/apiEngine.ts`.
TOTAL_BUDGET_S = 45.0
_CLOSE_TIMEOUT_S = 2.0
_abandoned: Set["asyncio.Future[Any]"] = set()   # keeps cancelled runs referenced until they really end


async def bounded(aw: Awaitable[Any], seconds: float) -> Any:
    """Await `aw` for at most `seconds`, then cancel it and raise `asyncio.TimeoutError` at once.

    `asyncio.wait_for` is not enough: it waits until the cancelled task has ended, and AutoGen's runtime only
    ends after its in-flight model or tool call returns, which kept the endpoint open for minutes.
    """
    task = asyncio.ensure_future(aw)
    try:
        done, _ = await asyncio.wait({task}, timeout=max(0.0, seconds))
    except asyncio.CancelledError:
        task.cancel()
        raise
    if done:
        return task.result()
    _abandoned.add(task)

    def _drop(t: "asyncio.Future[Any]") -> None:
        _abandoned.discard(t)
        if not t.cancelled():
            t.exception()  # retrieved, so asyncio does not log it as unhandled

    task.add_done_callback(_drop)
    task.cancel()
    raise asyncio.TimeoutError

_QUANT_PROMPT = (
    "You are Quant_Risk_Analyst on a Vietnamese brokerage Margin Risk Committee (VN100 universe). "
    "Call the most relevant quantitative tool (get_risk_desk for a proposed cut or accounts to call today; otherwise "
    "get_market for the market or an index, get_scorecard, top_risk, run_stress_test, or get_alerts) "
    "to fetch exact live numbers for the request."
)

_COMPLIANCE_PROMPT = (
    "You are Compliance_Officer on a Vietnamese brokerage Margin Risk Committee. "
    "Call search_regulations (query in Vietnamese works best) to retrieve applicable Vietnamese securities rules "
    "(Decision 87/QD-UBCK, Circular 120/2020/TT-BTC, Circular 121/2020/TT-BTC, HOSE 352/QD-SGDHCM, HNX rules)."
)

_CHAIR_RULES = (
    "You are Risk_Committee_Chair. Synthesize the quantitative tool data from Quant_Risk_Analyst and legal passages "
    "from Compliance_Officer into a concise Margin Committee Memo (under 170 words, plain text and '-' bullets only). "
    "{language} "
    "If the data says a ticker is on the exchange's official non-marginable list, state that first, with margin ratio 0% "
    "and its citation number, whatever its tier. "
    "If the Risk Desk proposes a cut or removal, the stance must say so and take a position on it. "
    "The committee advises, it does not decide: never write that a proposal is approved unless its status in the data says so. "
    "Answer the user's question in the first sentence. Under the findings use at most five figures, the ones that decide "
    "the question, in one or two sentences, each with its unit right after it: 72.4%, 119.83 tỷ đồng. Citation numbers belong "
    "only to rules of law; a figure from the market data or the Risk Desk never gets one. "
    "Strict rules: copy every number VERBATIM with exact decimals from tool outputs (e.g. write 39.75, NEVER round "
    "39.75 to 39.7; never compute sums/differences; never use numbered lists like 1. 2. 3.). "
    "End your response with the exact token COMMITTEE_DECISION_FINAL on its own line."
)

_CHAIR_LANGUAGE = {
    True: ("Write the whole memo in English, even where the legal passages are in Vietnamese. Use these three headings: "
           "'- Risk findings:', '- Regulatory basis:' citing the passages by their number, like [1] (and any amendment/status caveat), "
           "'- Margin stance:' (maintain / tighten / monitor)."),
    False: ("Viết toàn bộ biên bản bằng tiếng Việt có dấu, kể cả khi dữ liệu và các lượt trước bằng tiếng Anh. Dùng đúng ba "
            "đề mục: '- Rủi ro định lượng:', '- Cơ sở pháp lý:' trích dẫn theo số của đoạn luật, ví dụ [1] (và lưu ý sửa đổi, hiệu lực nếu có), "
            "'- Quan điểm về ký quỹ:' (giữ nguyên / thắt chặt / theo dõi)."),
}


def _chair_prompt(english: bool) -> str:
    return _CHAIR_RULES.replace("{language}", _CHAIR_LANGUAGE[english])


#: Names the model sees instead of the field names: (English, Vietnamese). Left out: "" in both.
_LABELS: Dict[str, Tuple[str, str]] = {
    "risk_score": ("risk score", "điểm rủi ro"),
    "risk_tier": ("risk tier", "hạng rủi ro"),
    "prev_tier_5d": ("risk tier 5 days ago", "hạng rủi ro 5 phiên trước"),
    "score_change_5d": ("score change in 5 days (points)", "điểm rủi ro thay đổi trong 5 phiên (điểm)"),
    "suggested_margin_ratio": ("margin ratio the score suggests (%)", "tỷ lệ ký quỹ theo điểm rủi ro (%)"),
    "close": ("closing price (thousand VND)", "giá đóng cửa (nghìn đồng)"),
    "change_1d_pct": ("price change in the last session (%)", "giá thay đổi trong phiên gần nhất (%)"),
    "vol_20d": ("20-day volatility (%)", "biến động 20 phiên (%)"),
    "beta_120d": ("120-day beta", "beta 120 phiên"),
    "adtv_20d_bn_vnd": ("20-day average trading value (bn VND)", "giá trị giao dịch bình quân 20 phiên (tỷ đồng)"),
    "max_drawdown_250d": ("largest fall in 250 days (%)", "mức giảm lớn nhất trong 250 phiên (%)"),
    "floor_streak": ("floor-price sessions in a row", "số phiên giảm sàn liên tiếp"),
    "floor_days_60d": ("floor-price sessions in 60 days", "số phiên giảm sàn trong 60 phiên"),
    "days_to_liquidate": ("days needed to sell the position", "số ngày cần để bán hết"),
    "regulatory_ineligible": ("on the exchange's official non-marginable list", "thuộc danh sách không được ký quỹ của Sở"),
    "top_risk_drivers": ("main reasons", "nguyên nhân chính"),
    "as_of_date": ("session", "phiên"), "as_of": ("session", "phiên"),
    "current_ratio_pct": ("margin ratio now (%)", "tỷ lệ ký quỹ hiện tại (%)"),
    "proposed_ratio_pct": ("proposed margin ratio (%)", "tỷ lệ ký quỹ đề xuất (%)"),
    "chance_of_joining_the_official_non_marginable_list_pct":
        ("chance of joining the official non-marginable list (%)", "xác suất vào danh sách không được ký quỹ (%)"),
    "accounts_called": ("accounts in margin call", "số tài khoản bị gọi ký quỹ"),
    "accounts_force_sell": ("accounts in force sell", "số tài khoản bị bán giải chấp"),
    "shortfall_bn_vnd": ("shortfall (bn VND)", "thiếu hụt (tỷ đồng)"),
    "amihud_20d": ("", ""), "vol_ratio_20d": ("", ""), "chunk_id": ("", ""), "vector_rank": ("", ""), "context_tokens": ("", ""),
}


def _spoken(obj: Any, english: bool) -> Any:
    """A tool result with names a reader understands, so that the memo cannot list raw field names."""
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for key, value in obj.items():
            label = _LABELS.get(str(key), (None, None))[0 if english else 1]
            if label is None:
                label = re.sub(r" pct$", " (%)", str(key).replace("_", " "))
            if label and value is not None:
                out[label] = _spoken(value, english)
        return out
    return [_spoken(v, english) for v in obj] if isinstance(obj, (list, tuple)) else obj


#: "[ref]" copied from the instructions, or a status in brackets, is not a citation.
_FAKE_CITATION_RE = re.compile(r"\s*\[(?:ref|[a-z][a-z _]*)\]", re.IGNORECASE)

#: "50.0 [%]", copied from the names of the measures.
_BRACKET_UNIT_RE = re.compile(r"(?<=\d)\s*\[\s*%\s*\]")


def _tidy(memo: str) -> str:
    return _BRACKET_UNIT_RE.sub("%", _FAKE_CITATION_RE.sub("", memo))


_VN_WORD_RE = re.compile(r"[À-ỹ]")  # no IGNORECASE: it makes "ſ" match every s
_FIELD_NAME_RE = re.compile(r"\b[a-z]+(?:_[a-z0-9]+)+\b")


def _form_request(memo: str, english: bool) -> Optional[str]:
    """What to ask the chair to rewrite when the memo is in the wrong language or shows raw field names."""
    words = [w for w in re.findall(r"[^\W\d_]{2,}", memo)]
    accented = sum(1 for w in words if _VN_WORD_RE.search(w)) / max(len(words), 1)
    fields = list(dict.fromkeys(_FIELD_NAME_RE.findall(memo)))
    wrong_language = accented > 0.4 if english else accented < 0.25
    asks = []
    if wrong_language:
        asks.append(f"The memo must be in {'English' if english else 'Vietnamese, with accents'}.")
    if fields:
        asks.append(f"Say these field names in plain words: {', '.join(fields[:10])}.")
    if not asks:
        return None
    return " ".join(asks) + " Write it again with the same figures, meaning and citations, every figure copied exactly."


_PROPOSAL_RE = re.compile(r"đề xuất|cắt giảm|hạ tỷ lệ|loại|proposal|proposed|cut|reduction|removal", re.IGNORECASE)
_APPROVED_RE = re.compile(r"(?:đã được|được|đã) (?:chấp thuận|phê duyệt|duyệt)|(?:is|are|was|were|been) approved", re.IGNORECASE)
_NOT_YET_RE = re.compile(r"(?:chưa|không|cần|chờ|nên|phải|sẽ|khi|nếu|đợi|until|once|if|when|unless|not|to be)(?: \w+){0,3} $", re.IGNORECASE)


def _claims_approval(memo: str, results: List[Tuple[str, Dict[str, Any]]]) -> bool:
    """The memo says a proposal is approved while none of the proposals the committee read has that status."""
    changes = [c for name, r in results if name == "get_risk_desk" for c in r.get("changes") or []]
    if not changes or any(str(c.get("status")).startswith("approved") for c in changes):
        return False
    for sentence in re.split(r"(?<=[.;!?])\s+|\n", memo):
        if _PROPOSAL_RE.search(sentence) and any(not _NOT_YET_RE.search(sentence[:m.start()]) for m in _APPROVED_RE.finditer(sentence)):
            return True
    return False


_WINDOW_KEY_RE = re.compile(r"_(\d{1,3})d\b")


def _window_numbers(obj: Any) -> List[str]:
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


def _make_gemini_openai_client(api_key: str, model_name: str) -> Any:
    from autogen_core.models import ModelFamily, ModelInfo
    from autogen_ext.models.openai import OpenAIChatCompletionClient

    return OpenAIChatCompletionClient(
        model=model_name,
        api_key=api_key,
        base_url=GEMINI_OPENAI_BASE_URL,
        temperature=0.0,
        max_tokens=1600,
        timeout=10.0,
        max_retries=0,
        model_info=ModelInfo(
            vision=False,
            function_calling=True,
            json_output=True,
            family=ModelFamily.UNKNOWN,
            structured_output=True,
        ),
    )


def _build_traced_tools(
    toolbox: ToolBox,
    steps: List[Dict[str, Any]],
    allowed: List[str],
    request_id: str,
    english: bool,
    raw_results: Dict[str, str],
):
    def _record(name: str, args: Dict[str, Any]) -> str:
        if toolbox.deadline is not None and time.monotonic() >= toolbox.deadline:
            return json.dumps({"error": "time budget exhausted"})  # an abandoned run must not keep working
        t0 = time.perf_counter()
        clean = {k: v for k, v in args.items() if v is not None}
        result = toolbox.call(name, clean)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        allowed.extend(_numbers_from(result))
        allowed.extend(_window_numbers(result))
        step_no = len(steps) + 1
        step = {
            "step": step_no,
            "thought": None,
            "tool": name,
            "args": clean,
            "latency_ms": ms,
            "llm_latency_ms": None,
            "result_tokens": result_tokens(result),
            "ok": "error" not in result,
            "result_preview": preview(result),
        }
        steps.append(step)
        log_event(
            "autogen.tool",
            request_id=request_id,
            step=step_no,
            tool=name,
            ok=step["ok"],
            latency_ms=ms,
            result_tokens=step["result_tokens"],
        )
        text = json.dumps(_spoken(result, english), ensure_ascii=False, default=str)
        raw_results[text] = json.dumps(result, ensure_ascii=False, default=str)
        return text

    def get_market() -> str:
        """Indices, rising and falling stocks and sector changes in the latest session."""
        return _record("get_market", {})

    def get_scorecard(ticker: str) -> str:
        """Point-in-time margin-risk scorecard of ONE ticker (score 0-100, tier A-E, suggested margin, 6 factors)."""
        return _record("get_scorecard", {"ticker": ticker})

    def top_risk(n: int = 5, exchange: str = "ALL", sector: Optional[str] = None) -> str:
        """Highest-risk tickers today, optionally filtered by exchange (ALL/HOSE/HNX) or ICB sector."""
        return _record("top_risk", {"n": n, "exchange": exchange, "sector": sector})

    def run_stress_test(
        shock_pct: float,
        floor_lock_days: int = 0,
        target_sector: str = "ALL",
        call_ltv: float = 0.70,
        force_sell_ltv: float = 0.85,
    ) -> str:
        """Run a margin stress test over the 5,000-account synthetic book with exchange-aware floor locks."""
        return _record(
            "run_stress_test",
            {
                "shock_pct": shock_pct,
                "floor_lock_days": floor_lock_days,
                "target_sector": target_sector,
                "call_ltv": call_ltv,
                "force_sell_ltv": force_sell_ltv,
            },
        )

    def get_alerts(ticker: Optional[str] = None, severity: Optional[str] = None, limit: int = 10) -> str:
        """Active automated risk alerts (tier downgrades, score spikes, volume spikes, high-risk entries)."""
        return _record("get_alerts", {"ticker": ticker, "severity": severity, "limit": limit})

    def search_regulations(query: str, k: int = 4) -> str:
        """Semantic search over Vietnamese securities regulations and methodology docs with [ref] citations."""
        return _record("search_regulations", {"query": query, "k": k})

    def get_risk_desk(ticker: Optional[str] = None) -> str:
        """Today's proposed margin cuts and removals with reasons, and how many accounts are in margin call now."""
        return _record("get_risk_desk", {"ticker": ticker})

    return [get_market, get_scorecard, top_risk, run_stress_test, get_alerts, get_risk_desk], [search_regulations]


async def _run_team_once(
    model_client: Any,
    user_text: str,
    quant_tools: List[Any],
    compliance_tools: List[Any],
    max_messages: int,
    english: bool = False,
) -> Any:
    from autogen_agentchat.agents import AssistantAgent
    from autogen_agentchat.conditions import MaxMessageTermination, TextMentionTermination
    from autogen_agentchat.teams import RoundRobinGroupChat

    # `reflect_on_tool_use=False`: Gemini's OpenAI-compatible endpoint rejects AutoGen's internal tool-reflection
    # follow-up when thinking models require `thought_signature` on echoed function calls (HTTP 400). Passing tool
    # outputs directly into the RoundRobinGroupChat stream also halves LLM calls & latency.
    quant = AssistantAgent(
        name="Quant_Risk_Analyst",
        model_client=model_client,
        tools=quant_tools,
        reflect_on_tool_use=False,
        system_message=_QUANT_PROMPT,
    )
    compliance = AssistantAgent(
        name="Compliance_Officer",
        model_client=model_client,
        tools=compliance_tools,
        reflect_on_tool_use=False,
        system_message=_COMPLIANCE_PROMPT,
    )
    chair = AssistantAgent(
        name="Risk_Committee_Chair",
        model_client=model_client,
        system_message=_chair_prompt(english),
    )

    termination = TextMentionTermination(DECISION_MARKER) | MaxMessageTermination(max_messages)
    team = RoundRobinGroupChat(
        participants=[quant, compliance, chair],
        termination_condition=termination,
    )
    return await team.run(task=user_text)


def _strip_marker(text: str) -> str:
    return text.replace(DECISION_MARKER, "").strip()


def _format_turn_content(agent: str, raw: str) -> str:
    """Render raw ToolCallSummaryMessage JSON into concise committee notes for UI display."""
    cleaned = _strip_marker(raw)
    if not cleaned.startswith("{"):
        return cleaned
    try:
        payload = json.loads(cleaned)
    except Exception:
        return cleaned[:420]
    if not isinstance(payload, dict):
        return cleaned[:420]
    if "passages" in payload and isinstance(payload["passages"], list):
        refs = [f"[{p.get('ref')}] {p.get('citation')}" for p in payload["passages"][:4] if isinstance(p, dict)]
        mode = payload.get("retrieval_mode", "vector")
        return f"Retrieved {len(payload['passages'])} legal passage(s) via {mode}: " + "; ".join(refs)
    if "ticker" in payload and "risk_score" in payload:
        return (
            f"{payload.get('ticker')} ({payload.get('exchange')}, {payload.get('sector')}): "
            f"risk_score {payload.get('risk_score')}, tier {payload.get('risk_tier')}, "
            f"suggested_margin {payload.get('suggested_margin_ratio')}%"
            f"{' (officially non-marginable)' if payload.get('regulatory_ineligible') else ''}, "
            f"vol_20d {payload.get('vol_20d')}%, adtv_20d {payload.get('adtv_20d_bn_vnd')} bn VND."
        )
    if isinstance(payload.get("changes"), list):
        return _risk_desk(payload, True).removeprefix("- ")
    if "tickers" in payload and isinstance(payload["tickers"], list):
        top = ", ".join(
            f"{t.get('ticker')} ({t.get('risk_score')}, Tier {t.get('risk_tier')})"
            for t in payload["tickers"][:5]
            if isinstance(t, dict)
        )
        return f"Top risk ({payload.get('exchange', 'ALL')}): {top}"
    if "accounts_called" in payload:
        return (
            f"Stress test ({payload.get('shock_pct')}% shock, {payload.get('floor_lock_days', 0)}D lock): "
            f"{payload.get('accounts_called')} called, {payload.get('accounts_force_sell')} force-sell, "
            f"shortfall {payload.get('shortfall_bn_vnd')} bn VND."
        )
    if "alerts" in payload and isinstance(payload["alerts"], list):
        return f"Fetched {len(payload['alerts'])} active alert(s)."
    return cleaned[:320]


async def _repair_chair_memo(
    client: Any,
    answer: str,
    request: str,
    allowed: List[str],
    english: bool,
) -> Optional[str]:
    try:
        from autogen_core.models import SystemMessage, UserMessage

        prompt = (
            f"{request}\n\nPrevious memo:\n{answer}"
        )
        res = await client.create([SystemMessage(content=_chair_prompt(english)), UserMessage(content=prompt, source="user")])
        txt = _strip_marker(str(getattr(res, "content", "") or ""))
        if txt:
            second = check(txt, allowed, min_share=0.4)
            if second.passed:
                return second.answer
    except Exception:
        return None
    return None


async def run_autogen_committee(
    question: str,
    toolbox: ToolBox,
    api_key: Optional[str] = None,
    *,
    model: Optional[str] = None,
    ticker: Optional[str] = None,
    request_id: Optional[str] = None,
    max_messages: int = 9,
    model_client: Any = None,
    budget_s: Optional[float] = None,
    history: Any = (),
) -> Dict[str, Any]:
    """Run the 3-agent AutoGen Margin Risk Committee and verify the final memo via `verify_numeric_grounding`."""
    rid = request_id or new_request_id()
    t_start = time.perf_counter()
    budget_s = TOTAL_BUDGET_S if budget_s is None else budget_s
    toolbox.start_run(budget_s)
    user_text = with_history(question, history) + (f"\n(Scope: ticker {ticker.upper()})" if ticker else "") + toolbox.market_notice() + f"\n({answer_language(question)})"
    english = is_english(question)
    allowed: List[str] = extract_numeric_tokens(user_text)
    steps: List[Dict[str, Any]] = []
    models_used: List[str] = []

    raw_results: Dict[str, str] = {}  # what the model read -> the result as the page formats it
    quant_tools, compliance_tools = _build_traced_tools(toolbox, steps, allowed, rid, english, raw_results)

    task_result: Any = None
    active_model: Optional[str] = None
    last_err: Optional[Exception] = None
    deadline = t_start + budget_s
    timed_out = False

    if model_client is not None:
        models_used.append(getattr(model_client, "model", None) or "custom_autogen_model")
        try:
            task_result = await bounded(
                _run_team_once(model_client, user_text, quant_tools, compliance_tools, max_messages, english),
                deadline - time.perf_counter(),
            )
        except asyncio.TimeoutError:
            timed_out = True
    else:
        if not api_key:
            raise LLMError("GEMINI_API_KEY is required for AutoGen committee.")
        for cand in _model_candidates(model) * 2:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                timed_out = True
                break
            steps.clear()
            toolbox.start_run(remaining)
            allowed[:] = extract_numeric_tokens(user_text)
            client = _make_gemini_openai_client(api_key, cand)
            try:
                task_result = await bounded(
                    _run_team_once(client, user_text, quant_tools, compliance_tools, max_messages, english),
                    remaining,
                )
                models_used = [cand]
                active_model = cand
                break
            except asyncio.TimeoutError:
                # Budget spent mid-deliberation: keep the tool calls already traced and fall back to them.
                timed_out, models_used = True, [cand]
                break
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                if any(
                    tok in msg
                    for tok in ("429", "RESOURCE_EXHAUSTED", "404", "NOT_FOUND", "500", "502", "503", "504", "DEADLINE_EXCEEDED", "UNAVAILABLE", "timed out", "Timeout")
                ):
                    continue
                raise LLMError(f"AutoGen Gemini error ({cand}): {msg[:180]}") from exc
            finally:
                try:
                    await bounded(client.close(), _CLOSE_TIMEOUT_S)
                except Exception:
                    pass
        if task_result is None and not timed_out:
            raise LLMError(f"AutoGen Gemini models exhausted: {str(last_err)[:180]}")

    # Copies: a run abandoned at the deadline may still be finishing its last tool call.
    steps, allowed = list(steps), list(allowed)
    results = list(toolbox.results)
    flagged = toolbox.official_tickers(question, ticker)
    official = toolbox.official_notice(flagged, english)
    citations = list(toolbox.citations)

    # Extract per-agent text turns & token usage from AutoGen TaskResult.messages
    turns: List[Dict[str, Any]] = []
    usage = {"prompt_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    agent_names = {"Quant_Risk_Analyst", "Compliance_Officer", "Risk_Committee_Chair"}

    for msg in getattr(task_result, "messages", []) or []:
        mu = getattr(msg, "models_usage", None)
        if mu is not None:
            pt = int(getattr(mu, "prompt_tokens", 0) or 0)
            ct = int(getattr(mu, "completion_tokens", 0) or 0)
            usage["prompt_tokens"] += pt
            usage["output_tokens"] += ct
            usage["total_tokens"] += pt + ct
        src = getattr(msg, "source", "")
        content = getattr(msg, "content", None)
        if src in agent_names and isinstance(content, str) and content.strip():
            turns.append({"agent": src, "content": _tidy(_format_turn_content(src, raw_results.get(content, content)))})

    chair_turn = next((t["content"] for t in reversed(turns) if t["agent"] == "Risk_Committee_Chair"), "")
    answer = chair_turn or (turns[-1]["content"] if turns else "")

    for c in citations:
        allowed.extend(extract_numeric_tokens(f"{c['citation']} {c.get('doc_number') or ''} [{c['ref']}]"))
        allowed.append(str(c["ref"]))

    answer, passed, checked, rejected, dropped = check(answer, allowed)
    repaired = False
    form = _form_request(answer, english) if chair_turn else None
    if chair_turn and _claims_approval(answer, results):
        form = " ".join(filter(None, (form, "No proposal here is approved yet: give its status from the data instead.")))
    if answer and (not passed or form) and time.perf_counter() < deadline:
        repair_client = model_client
        owned_client = False
        if repair_client is None and api_key and active_model:
            repair_client = _make_gemini_openai_client(api_key, active_model)
            owned_client = True
        if repair_client is not None:
            try:
                fixed = await bounded(
                    _repair_chair_memo(repair_client, answer,
                                       " ".join(filter(None, (None if passed else rewrite_request(rejected), form))),
                                       allowed, english), deadline - time.perf_counter())
                if fixed:
                    fixed = answer = _tidy(fixed)
                    passed, checked, rejected = verify(answer, allowed)
                    repaired = True
                    for t in reversed(turns):
                        if t["agent"] == "Risk_Committee_Chair":
                            t["content"] = fixed
                            break
            except asyncio.TimeoutError:
                pass  # a memo with bad numbers is replaced below; one with only a wrong form is kept
            finally:
                if owned_client:
                    try:
                        await bounded(repair_client.close(), _CLOSE_TIMEOUT_S)
                    except Exception:
                        pass

    source = "autogen_committee"
    contradicted = toolbox.contradicts_official(answer, flagged)
    if not answer or not passed or contradicted or _claims_approval(answer, results):
        reason = "time_budget" if timed_out else "official" if contradicted else "guard" if answer else "empty"
        answer = render_fallback(question, results, reason)
        source = "time_budget_fallback" if timed_out else "guard_fallback"
        passed, checked, _ = verify(answer, allowed)
        dropped = 0
    if official:
        answer = f"{official}\n{answer}"

    total_ms = round((time.perf_counter() - t_start) * 1000, 1)
    est_ctx = estimate_tokens("\n".join(t["content"] for t in turns))
    out = {
        "request_id": rid,
        "engine": "autogen",
        "answer": answer,
        "source": source,
        "models": models_used,
        "turns": turns,
        "steps": steps,
        "citations": citations,
        "stop_reason": "time_budget" if timed_out else str(getattr(task_result, "stop_reason", "answered") or "answered"),
        "guard": {"passed": passed, "checked": checked, "rejected": rejected, "repaired": repaired, "dropped": dropped},
        "tokens": {**usage, "estimated_context_tokens": est_ctx},
        "latency_ms": total_ms,
    }
    log_event(
        "autogen.final",
        request_id=rid,
        turns=len(turns),
        steps=len(steps),
        tools=[s["tool"] for s in steps],
        source=source,
        guard_passed=passed,
        rejected=len(rejected),
        citations=len(citations),
        latency_ms=total_ms,
        total_tokens=usage["total_tokens"],
        models=models_used,
    )
    return out
