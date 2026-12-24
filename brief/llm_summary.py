"""Anti-hallucination numeric grounding guard, Gemini REST client, and guarded summary generator."""
from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import requests

# ---------------------------------------------------------------------------------------------
# Gemini REST client (Google AI Studio, `generativelanguage.googleapis.com/v1beta`)
#
# Verified live 2026-12-05 with an AI Studio key (`AQ.` prefix): AI Studio v1beta + `x-goog-api-key`
# header returns HTTP 200 for gemini-2.5-flash-lite / gemini-3.5-flash / gemini-flash-lite-latest.
# `gemini-2.5-flash` and `gemini-2.0-flash` return 404 (retired for new users); Vertex Express
# (`aiplatform.googleapis.com`) returns 403 unless the Vertex API is enabled on the key's project.
# ---------------------------------------------------------------------------------------------
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# 2026-12-24: `gemini-2.5-flash-lite` hung for 15 s on every call before the next model could answer, so it is out.
# Overloads and free quotas differ per model: a longer chain means fewer questions without an answer.
DEFAULT_GEMINI_MODEL = "gemini-flash-lite-latest"
FALLBACK_GEMINI_MODELS: Tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-flash-latest", "gemini-3.6-flash")
SECOND_ROUND_DELAY_S = 1.5
# Statuses where another model may succeed (retired model / per-model quota / transient server error).
_RETRYABLE_STATUS = {404, 429, 500, 502, 503, 504}


def _ensure_local_env() -> None:
    """Pick up `GEMINI_API_KEY` / `GEMINI_MODEL` from the gitignored repo `.env` (no-op if absent)."""
    try:
        from local_env import load_local_env
    except ImportError:
        return
    load_local_env()


def get_gemini_api_key() -> str:
    _ensure_local_env()
    return os.getenv("GEMINI_API_KEY", "").strip()


def gemini_model_chain(preferred: Optional[str] = None) -> List[str]:
    """Preferred model (arg > `GEMINI_MODEL` env > default) followed by de-duplicated fallbacks."""
    first = (preferred or os.getenv("GEMINI_MODEL", "") or DEFAULT_GEMINI_MODEL).strip()
    chain: List[str] = []
    for m in (first, DEFAULT_GEMINI_MODEL, *FALLBACK_GEMINI_MODELS):
        if m and m not in chain:
            chain.append(m)
    return chain


def _extract_candidate_text(payload: Dict[str, Any]) -> str:
    """Join the visible text parts of the first candidate (skips `thought` parts of thinking models)."""
    parts = payload.get("candidates", [{}])[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()


def gemini_generate(
    prompt: str,
    *,
    system_instruction: Optional[str] = None,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    temperature: float = 0.1,
    max_output_tokens: int = 1024,
    timeout: float = 30.0,
    total_budget_s: Optional[float] = None,
) -> Dict[str, Any]:
    """Call Gemini `generateContent`, walking the model fallback chain on retryable errors.

    The key is sent ONLY in the `x-goog-api-key` header (never in the URL, logs, or the return value).
    Returns ``{"text", "model", "status", "latency_ms", "error"}``; ``text`` is None on failure.
    """
    key = (api_key if api_key is not None else get_gemini_api_key()).strip()
    result: Dict[str, Any] = {"text": None, "model": None, "status": None, "latency_ms": None, "error": None}
    if not key:
        result["error"] = "GEMINI_API_KEY not configured"
        return result

    body: Dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_output_tokens},
    }
    if system_instruction:
        body["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    deadline = time.perf_counter() + total_budget_s if total_budget_s else None
    chain = gemini_model_chain(model)
    # Overloads (503) often pass within seconds: with a time budget the whole chain gets a second round.
    for n, m in enumerate(chain * 2 if deadline is not None else chain):
        if n == len(chain):
            time.sleep(SECOND_ROUND_DELAY_S)
        per_call = timeout
        if deadline is not None:
            remaining = deadline - time.perf_counter()
            if remaining < 2.0:
                result["error"] = (result.get("error") or "") + " | time budget exhausted"
                break  # interactive callers (web chat) must answer before the browser gives up
            per_call = min(timeout, remaining)
        result["model"] = m
        t0 = time.perf_counter()
        try:
            resp = requests.post(
                GEMINI_ENDPOINT.format(model=m),
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json=body,
                timeout=per_call,
            )
        except requests.RequestException as exc:
            result.update(status=None, error=f"{type(exc).__name__}", latency_ms=None)
            continue
        result["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
        result["status"] = resp.status_code
        if resp.status_code == 200:
            try:
                text = _extract_candidate_text(resp.json())
            except (ValueError, KeyError, IndexError, AttributeError, TypeError):
                text = ""
            if text:
                result.update(text=text, error=None)
            else:
                # Safety-blocked / empty candidate: deterministic callers fall back, don't burn more quota.
                result["error"] = "empty or blocked candidate"
            return result
        try:
            err = resp.json().get("error", {})
            msg = f"{err.get('status', '')} {str(err.get('message', ''))[:160]}".strip()
        except (ValueError, AttributeError):
            msg = f"HTTP {resp.status_code}"
        result["error"] = msg.replace(key, "****")
        if resp.status_code not in _RETRYABLE_STATUS:
            return result  # 400/401/403: key or request problem — another model won't help
    return result

# Matches standalone numbers such as 225.40, -0.82, +2.1, 11, 1,234.56 (including unit suffixes like 189.35B, 4.00%, 3.2x)
# while excluding alphanumeric identifiers like L14, DP3, HNX30, 52W, 20D.
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9])([+\-\u2212]?(?:\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?))(?=(?:[%BKMx](?![A-Za-z0-9])|[^A-Za-z0-9]|$))"
)

# "+/-7%" is a two-sided band, the same as "±7%": its "-" is not a minus sign.
_PLUS_MINUS_RE = re.compile(r"\+(/?)[-\u2212](?=\d)")


def _neutral_plus_minus(text: str) -> str:
    """Blank the minus of "+/-" so the number reads as unsigned. Keeps the text length."""
    return _PLUS_MINUS_RE.sub(r"+\1 ", text)


# Directional cues immediately preceding a number (English + Vietnamese with and without diacritics).
# Multi-word cues are matched before single-word cues; bridge adverbs (up to 2) may sit between cue and number.
_POS_CUES: Tuple[str, ...] = (
    "tăng trưởng", "tang truong", "hồi phục", "hoi phuc", "phục hồi", "phuc hoi",
    "bật tăng", "bat tang", "tăng", "tang", "lãi",
    "rose", "risen", "rises", "rising", "gained", "gains", "gaining", "gain",
    "advanced", "advances", "advancing", "climbed", "climbs", "jumped", "jumps",
    "surged", "surges", "rebounded", "rebounds", "rallied", "rallies",
    "increased", "increases", "increasing", "higher", "up",
)
_NEG_CUES: Tuple[str, ...] = (
    "điều chỉnh giảm", "dieu chinh giam", "sụt giảm", "sut giam",
    "lao dốc", "lao doc", "bốc hơi", "boc hoi",
    "giảm", "giam", "sụt", "sut", "rơi", "mất", "âm",
    "fell", "fallen", "falls", "falling", "declined", "declines", "declining", "decline",
    "dropped", "drops", "dropping", "drop", "lost", "loses", "losing",
    "slid", "slides", "plunged", "plunges", "tumbled", "tumbles",
    "sank", "sinks", "slumped", "slumps", "decreased", "decreases", "decreasing",
    "lower", "down",
)
_BRIDGE_WORDS: Set[str] = {
    "by", "of", "about", "around", "roughly", "nearly", "over", "almost", "approx", "approximately",
    "mạnh", "manh", "nhẹ", "nhe", "sâu", "sau", "thêm", "them", "khoảng", "khoang",
    "gần", "gan", "hơn", "hon", "tới", "toi", "đến", "den", "tối", "đa", "da", "mức", "muc", "điểm", "diem",
}
_WORD_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def _infer_word_sign(text: str, start: int, end: int) -> int:
    """Infer +1 / -1 directional sign from directional verbs/adjectives immediately preceding a number."""
    _ = end
    prefix = text[max(0, start - 60):start]
    # Stop at the nearest clause boundary or preceding digit so earlier verbs don't bleed onto level numbers
    parts = re.split(r"[.;,:()\[\]\n\r0-9]", prefix)
    local_seg = parts[-1] if parts else ""
    words = [w.lower() for w in _WORD_TOKEN_RE.findall(local_seg)]

    # Strip at most 2 intensity/bridge words sitting directly before the number (e.g. "tăng mạnh 2.1%", "rose by 2.1%")
    trimmed = list(words)
    stripped = 0
    while trimmed and stripped < 2 and trimmed[-1] in _BRIDGE_WORDS:
        trimmed.pop()
        stripped += 1

    if trimmed:
        tail3 = " ".join(trimmed[-3:])
        tail2 = " ".join(trimmed[-2:])
        tail1 = trimmed[-1]
        for cue in _NEG_CUES:
            if tail3 == cue or tail2 == cue or tail1 == cue:
                return -1
        for cue in _POS_CUES:
            if tail3 == cue or tail2 == cue or tail1 == cue:
                return 1

    return 0


def _canonicalize_number(token: str) -> str:
    """Normalize numeric token to signed float canonical form (preserving negative sign)."""
    cleaned = token.replace(",", "").replace("\u2212", "-").strip().lstrip("+")
    try:
        val = float(cleaned)
        if abs(val) < 1e-9:
            return "0"
        if abs(val - round(val)) < 1e-9:
            return str(int(round(val)))
        return f"{val:.6f}".rstrip("0").rstrip(".")
    except ValueError:
        return cleaned


def extract_numeric_tokens(text: str) -> List[str]:
    """Extract all standalone numeric tokens from prose, preserving leading minus signs."""
    tokens: List[str] = []
    for match in _NUMBER_RE.finditer(_neutral_plus_minus(text)):
        raw = match.group(1).replace("\u2212", "-")
        tokens.append(raw.lstrip("+"))
    return tokens


def verify_numeric_grounding(
    summary_text: str,
    allowed_numbers: Iterable[float | int | str],
    tolerance: float = 1e-2,
) -> Tuple[bool, List[str], List[str]]:
    """Verify every numeric token in `summary_text` is grounded in `allowed_numbers`, including sign.

    Sign flips (e.g. `+2.1%` or `tăng 2.1%` when only `-2.1` is allowed, or `-2.1%` / `giảm 2.1%`
    when only `+2.1` is allowed, or contradictory wording like `tăng -2.1%`) are rejected.

    Returns
    -------
    (guard_passed, checked_numbers, rejected_numbers)
    """
    allowed_canon: Set[str] = set()
    allowed_floats: List[float] = []
    for num in allowed_numbers:
        if num is None:
            continue
        s = str(num).replace(",", "").replace("%", "").replace("\u2212", "-").strip().lstrip("+")
        if not s:
            continue
        allowed_canon.add(_canonicalize_number(s))
        try:
            f = float(s)
            if abs(f) < 1e-9:
                f = 0.0
            allowed_floats.append(f)
            # Also allow standard 1- and 2-decimal rounded representations of allowed floats (sign preserved)
            allowed_canon.add(_canonicalize_number(f"{f:.2f}"))
            allowed_canon.add(_canonicalize_number(f"{f:.1f}"))
        except ValueError:
            pass

    checked: List[str] = []
    rejected: List[str] = []

    summary_text = _neutral_plus_minus(summary_text)
    for match in _NUMBER_RE.finditer(summary_text):
        raw = match.group(1).replace("\u2212", "-")
        display_tok = raw if raw.startswith(("+", "-")) else raw
        checked.append(display_tok)

        explicit_sign = 1 if raw.startswith("+") else (-1 if raw.startswith("-") else 0)
        word_sign = _infer_word_sign(summary_text, match.start(), match.end())

        try:
            mag = abs(float(raw.replace(",", "")))
        except ValueError:
            rejected.append(display_tok)
            continue

        # Reject contradictory wording + sign on non-zero numbers (e.g. "tăng -2.1%", "giảm +2.1%", "rose -2.1%")
        if mag > tolerance and explicit_sign != 0 and word_sign != 0 and explicit_sign != word_sign:
            rejected.append(display_tok)
            continue

        if mag <= 1e-9:
            eff_val = 0.0
        elif explicit_sign != 0:
            eff_val = explicit_sign * mag
        elif word_sign != 0:
            eff_val = word_sign * mag
        else:
            eff_val = mag

        canon = _canonicalize_number(f"{eff_val:.6f}")
        if canon in allowed_canon:
            continue
        matched = any(abs(eff_val - a_val) <= tolerance for a_val in allowed_floats)
        if not matched:
            rejected.append(display_tok)

    return (len(rejected) == 0), checked, rejected


def _collect_allowed_numbers(brief_data: Dict[str, Any]) -> List[float | int]:
    """Gather all computed numeric values from a morning brief payload."""
    nums: List[float | int] = []
    for idx in brief_data.get("indices_summary", []):
        nums.extend([idx["close"], idx["change_pct"]])
    b = brief_data.get("breadth", {})
    for k in ("advances", "declines", "unchanged", "ceiling", "floor"):
        if k in b:
            nums.append(b[k])
    for s in brief_data.get("top_sectors", []) + brief_data.get("bottom_sectors", []):
        nums.append(s["change_pct"])
    for t in brief_data.get("top_turnover", []):
        nums.extend([t["value_bn_vnd"], t["change_pct"]])
    nums.append(_alert_total(brief_data))
    # Include any numbers already present in structured alert/signal details
    for item in brief_data.get("risk_alerts", []) + brief_data.get("unusual_signals", []):
        for tok in extract_numeric_tokens(str(item.get("detail", ""))):
            try:
                nums.append(float(tok.replace(",", "")))
            except ValueError:
                pass
    return nums


def _alert_total(brief_data: Dict[str, Any]) -> int:
    """All alerts of the session; `risk_alerts` holds only the ones listed in the brief."""
    return int(brief_data.get("risk_alerts_total", len(brief_data.get("risk_alerts", []))))


def _build_deterministic_summary(brief_data: Dict[str, Any]) -> str:
    """Build a crisp 3-sentence institutional summary using strictly computed data."""
    idx_list = brief_data.get("indices_summary", [])
    main_idx = idx_list[0] if idx_list else {"code": "HNXINDEX", "close": 0.0, "change_pct": 0.0}
    chg = float(main_idx["change_pct"])
    verb = "advanced" if chg > 0 else ("declined" if chg < 0 else "closed flat at")
    b = brief_data.get("breadth", {})
    adv = int(b.get("advances", 0))
    dec = int(b.get("declines", 0))
    flr = int(b.get("floor", 0))
    ceil_c = int(b.get("ceiling", 0))

    top_sec = brief_data.get("top_sectors", [])
    bot_sec = brief_data.get("bottom_sectors", [])
    top_turn = brief_data.get("top_turnover", [])
    n_alerts = _alert_total(brief_data)

    universe = str(brief_data.get("universe_label") or "HNX30")
    # "declined 0.86%", not "declined -0.86%": the verb already says the direction.
    s1 = (
        f"{main_idx['code']} {verb} {abs(chg):.2f}% to {float(main_idx['close']):.2f} with {universe} breadth at "
        f"{adv} advancers versus {dec} decliners ({ceil_c} ceiling, {flr} floor hits)."
    )

    if top_sec and bot_sec:
        s2 = (
            f"Sector performance was led by {top_sec[0]['sector']} ({float(top_sec[0]['change_pct']):+.2f}%) "
            f"while {bot_sec[0]['sector']} lagged ({float(bot_sec[0]['change_pct']):+.2f}%)."
        )
    else:
        s2 = f"Sector dispersion remained muted across the {universe} universe."

    if top_turn:
        t0 = top_turn[0]
        s3 = (
            f"Turnover concentration was highest in {t0['ticker']} at {float(t0['value_bn_vnd']):.2f} bn VND "
            f"({float(t0['change_pct']):+.2f}%), with {n_alerts} active margin risk alerts logged."
        )
    else:
        s3 = f"Risk monitoring logged {n_alerts} active margin alerts for the session."

    return f"{s1} {s2} {s3}"


def generate_guarded_summary(
    brief_data: Dict[str, Any],
    use_llm: bool = True,
) -> Dict[str, Any]:
    """Generate a 3-sentence summary and enforce the numeric grounding guard.

    If `GEMINI_API_KEY` is configured and `use_llm=True`, requests a concise summary
    from Gemini and validates every single number via `verify_numeric_grounding`.
    If any hallucinated number is detected—or when running offline without an API key—
    falls back cleanly to the deterministic grounded template.
    """
    allowed_numbers = _collect_allowed_numbers(brief_data)
    llm_meta: Dict[str, Any] = {"source": "deterministic_template", "model": None, "llm_rejected_numbers": []}

    api_key = get_gemini_api_key() if use_llm else ""
    if use_llm and api_key:
        system = (
            "You are a sell-side equity strategist writing the 07:30 ICT morning brief for a Vietnamese broker. "
            "Numeric discipline is mandatory: every number you write must appear verbatim in the DATA block. "
            "Never compute differences, ratios, sums or averages; never round differently; never write dates, "
            "years, list numbering or numbers that are not in DATA. Ticker codes may be used as-is."
        )
        prompt = (
            "Write exactly 3 sentences of plain prose (no markdown, no bullet points) summarising the session: "
            "(1) index move and breadth, (2) sector leadership vs laggards, (3) turnover concentration and the "
            "number of margin risk alerts.\n"
            f"DATA\nIndices: {brief_data.get('indices_summary')}\nBreadth: {brief_data.get('breadth')}\n"
            f"Top sectors: {brief_data.get('top_sectors')}\nBottom sectors: {brief_data.get('bottom_sectors')}\n"
            f"Top turnover: {brief_data.get('top_turnover')}\n"
            f"Alert count: {_alert_total(brief_data)}"
        )
        res = gemini_generate(prompt, system_instruction=system, api_key=api_key, max_output_tokens=400)
        llm_meta["model"] = res.get("model")
        candidate_text = res.get("text")
        if candidate_text:
            passed, checked, rejected = verify_numeric_grounding(candidate_text, allowed_numbers)
            if passed:
                return {
                    "text": candidate_text,
                    "guard_passed": True,
                    "checked_numbers": checked,
                    "rejected_numbers": rejected,
                    "source": "gemini",
                    "model": res.get("model"),
                    "llm_rejected_numbers": [],
                }
            # Hallucinated number(s) -> discard the LLM text entirely, record why.
            llm_meta.update(source="deterministic_fallback_guard_rejected", llm_rejected_numbers=rejected)
        else:
            llm_meta["source"] = "deterministic_fallback_llm_unavailable"

    fallback_text = _build_deterministic_summary(brief_data)
    passed, checked, rejected = verify_numeric_grounding(fallback_text, allowed_numbers)
    return {
        "text": fallback_text,
        "guard_passed": passed,
        "checked_numbers": checked,
        "rejected_numbers": rejected,
        **llm_meta,
    }
