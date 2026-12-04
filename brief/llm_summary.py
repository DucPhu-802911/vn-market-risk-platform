"""Anti-hallucination numeric grounding guard and guarded summary generator."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Set, Tuple

import requests

# Matches standalone numbers such as 225.40, -0.82, 11, 1,234.56 (including unit suffixes like 189.35B, 4.00%, 3.2x)
# while excluding alphanumeric identifiers like L14, DP3, HNX30, 52W, 20D.
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9])([+-]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)(?=(?:[%BKMx](?![A-Za-z0-9])|[^A-Za-z0-9]|$))"
)


def _canonicalize_number(token: str) -> str:
    """Normalize numeric token to unsigned float canonical form for exact value matching."""
    cleaned = token.replace(",", "").lstrip("+-")
    try:
        val = float(cleaned)
        # Strip trailing .0 for exact numeric equivalence (e.g., 11.0 == 11)
        if abs(val - round(val)) < 1e-9:
            return str(int(round(val)))
        return f"{val:.6f}".rstrip("0").rstrip(".")
    except ValueError:
        return cleaned


def extract_numeric_tokens(text: str) -> List[str]:
    """Extract all standalone numeric tokens from prose (excluding alphanumeric ticker IDs like L14, DP3, 20D)."""
    tokens: List[str] = []
    for match in _NUMBER_RE.finditer(text):
        raw = match.group(1)
        # Strip leading sign for display/comparison
        tokens.append(raw.lstrip("+-"))
    return tokens


def verify_numeric_grounding(
    summary_text: str,
    allowed_numbers: Iterable[float | int | str],
    tolerance: float = 1e-2,
) -> Tuple[bool, List[str], List[str]]:
    """Verify every numeric token in `summary_text` is grounded in `allowed_numbers`.

    Returns
    -------
    (guard_passed, checked_numbers, rejected_numbers)
    """
    allowed_canon: Set[str] = set()
    allowed_floats: List[float] = []
    for num in allowed_numbers:
        if num is None:
            continue
        s = str(num).replace(",", "").replace("%", "").strip().lstrip("+-")
        if not s:
            continue
        allowed_canon.add(_canonicalize_number(s))
        try:
            f = abs(float(s))
            allowed_floats.append(f)
            # Also allow standard 1- and 2-decimal rounded representations of allowed floats
            allowed_canon.add(_canonicalize_number(f"{f:.2f}"))
            allowed_canon.add(_canonicalize_number(f"{f:.1f}"))
        except ValueError:
            pass

    extracted = extract_numeric_tokens(summary_text)
    checked: List[str] = []
    rejected: List[str] = []

    for tok in extracted:
        checked.append(tok)
        canon = _canonicalize_number(tok)
        if canon in allowed_canon:
            continue
        matched = False
        try:
            t_val = abs(float(tok.replace(",", "")))
            for a_val in allowed_floats:
                if abs(t_val - a_val) <= tolerance:
                    matched = True
                    break
        except ValueError:
            matched = False
        if not matched:
            rejected.append(tok)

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
    nums.append(len(brief_data.get("risk_alerts", [])))
    # Include any numbers already present in structured alert/signal details
    for item in brief_data.get("risk_alerts", []) + brief_data.get("unusual_signals", []):
        for tok in extract_numeric_tokens(str(item.get("detail", ""))):
            try:
                nums.append(float(tok.replace(",", "")))
            except ValueError:
                pass
    return nums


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
    alerts = brief_data.get("risk_alerts", [])

    s1 = (
        f"{main_idx['code']} {verb} {chg:+.2f}% to {float(main_idx['close']):.2f} with HNX30 breadth at "
        f"{adv} advancers versus {dec} decliners ({ceil_c} ceiling, {flr} floor hits)."
    )

    if top_sec and bot_sec:
        s2 = (
            f"Sector performance was led by {top_sec[0]['sector']} ({float(top_sec[0]['change_pct']):+.2f}%) "
            f"while {bot_sec[0]['sector']} lagged ({float(bot_sec[0]['change_pct']):+.2f}%)."
        )
    else:
        s2 = "Sector dispersion remained muted across the HNX30 universe."

    if top_turn:
        t0 = top_turn[0]
        s3 = (
            f"Turnover concentration was highest in {t0['ticker']} at {float(t0['value_bn_vnd']):.2f} bn VND "
            f"({float(t0['change_pct']):+.2f}%), with {len(alerts)} active margin risk alerts logged."
        )
    else:
        s3 = f"Risk monitoring logged {len(alerts)} active margin alerts for the session."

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
    candidate_text: str | None = None

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if use_llm and api_key:
        prompt = (
            "Write a strict 3-sentence institutional Vietnam equity market brief using ONLY the exact numbers below. "
            "Do not invent or round any number differently.\n"
            f"Data: {brief_data.get('indices_summary')}, Breadth: {brief_data.get('breadth')}, "
            f"Top sectors: {brief_data.get('top_sectors')}, Bottom sectors: {brief_data.get('bottom_sectors')}, "
            f"Top turnover: {brief_data.get('top_turnover')}, Alert count: {len(brief_data.get('risk_alerts', []))}."
        )
        try:
            # gemini-1.5-* models are retired; model is configurable via GEMINI_MODEL.
            model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            # Key goes in a header, not the query string, so it never lands in request/proxy logs.
            resp = requests.post(
                url,
                headers={"x-goog-api-key": api_key},
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=12,
            )
            if resp.status_code == 200:
                payload = resp.json()
                candidate_text = (
                    payload.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                    .strip()
                )
        except (requests.RequestException, ValueError, KeyError, IndexError, AttributeError, TypeError):
            # Network failure or malformed/blocked response (e.g. `candidates: []`) -> deterministic fallback.
            candidate_text = None

    if candidate_text:
        passed, checked, rejected = verify_numeric_grounding(candidate_text, allowed_numbers)
        if passed:
            return {
                "text": candidate_text,
                "guard_passed": True,
                "checked_numbers": checked,
                "rejected_numbers": rejected,
            }

    fallback_text = _build_deterministic_summary(brief_data)
    passed, checked, rejected = verify_numeric_grounding(fallback_text, allowed_numbers)
    return {
        "text": fallback_text,
        "guard_passed": passed,
        "checked_numbers": checked,
        "rejected_numbers": rejected,
    }
