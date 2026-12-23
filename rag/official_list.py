"""The exchanges' official non-marginable lists win over the model tier wherever the AI talks about a ticker.

Scorecard rows normally carry `regulatory_ineligible` and the citation from the bundle build. A bundle without
that field is completed here from `data/margin_ineligible_lists.csv`, point-in-time at the bundle's session.
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional

from ingestion.margin_lists.store import load_lists
from rag.jsonlog import log_event

REG_FIELDS = ("exchange", "announce_date", "reason_code", "reason_text", "source_url")


@lru_cache(maxsize=4)
def _details_at(as_of: str) -> Dict[str, Dict[str, Dict[str, str]]]:
    """{ticker: {exchange: citation}} from lists announced on or before `as_of`."""
    from risk.desk.proposals import official_ineligibility_details_at

    out: Dict[str, Dict[str, Dict[str, str]]] = {}
    try:
        for (exchange, ticker), info in official_ineligibility_details_at(load_lists(), date.fromisoformat(as_of)).items():
            out.setdefault(ticker, {})[exchange] = {k: str(info.get(k) or "") for k in REG_FIELDS}
    except (OSError, ValueError, KeyError) as exc:
        log_event("official_list.unavailable", error=str(exc)[:200])
    return out


def official_citation(ticker: str, exchange: Optional[str], as_of: Optional[str]) -> Optional[Dict[str, str]]:
    by_exchange = _details_at(str(as_of or "")[:10]).get(ticker, {})
    # A ticker that has just changed venue is still barred by the list it was put on.
    return by_exchange.get(str(exchange or "").upper()) or next(iter(by_exchange.values()), None)


def with_official_status(row: Mapping[str, Any], as_of: Optional[str]) -> Dict[str, Any]:
    """Copy of a scorecard row with `regulatory_ineligible`, its citation and, when listed, a 0% margin ratio."""
    out = dict(row)
    if "regulatory_ineligible" not in out:
        out["regulatory"] = official_citation(str(row.get("ticker")), row.get("exchange"), as_of)
        out["regulatory_ineligible"] = out["regulatory"] is not None
    if out["regulatory_ineligible"]:
        out["suggested_margin_ratio"] = 0
        out["regulatory"] = dict(out.get("regulatory") or {})
    else:
        out.pop("regulatory", None)
    return out


def flagged_tickers(question: str, scope: Optional[str], rows: Iterable[Mapping[str, Any]],
                    as_of: Optional[str]) -> Dict[str, Dict[str, str]]:
    """Officially non-marginable tickers the question is about. `rows` have passed `with_official_status`."""
    universe = {str(r.get("ticker")): r for r in rows}
    typed = re.findall(r"\b[A-Za-z][A-Za-z0-9]{2}\b", question)
    asked = [str(scope).upper()] if scope else []
    # Lower-case words only count for tickers of the scorecard: "thi" or "sau" are not tickers.
    asked += [w if w.isupper() else w.upper() for w in typed if w.isupper() or w.upper() in universe]
    out: Dict[str, Dict[str, str]] = {}
    for tk in dict.fromkeys(asked):
        row = universe.get(tk)
        reg = (row.get("regulatory") if row.get("regulatory_ineligible") else None) if row is not None \
            else official_citation(tk, None, as_of)
        if reg is not None:
            out[tk] = dict(reg)
    return out


def notice(ticker: str, reg: Mapping[str, str], english: bool, source: str) -> str:
    """One line of fixed wording (not model text) that opens every answer about a listed ticker."""
    ex, day = reg.get("exchange") or "HOSE/HNX", reg.get("announce_date") or "?"
    if english:
        return (f"Official status: {ticker} is not eligible for margin trading (margin ratio 0%), per the {ex} list "
                f"announced {day}. Source: {source}")
    return (f"Trạng thái chính thức: {ticker} không đủ điều kiện giao dịch ký quỹ (tỷ lệ ký quỹ 0%) theo danh sách "
            f"{ex} công bố ngày {day}. Nguồn: {source}")


_ALLOWED_RE = re.compile(
    r"(?:được|đủ điều kiện|có thể)\s+(?:phép\s+)?(?:thực hiện\s+)?(?:giao dịch\s+|cho vay\s+|vay\s+|cấp\s+)?(?:ký quỹ|margin)"
    r"|\b(?:is|are|remains?|stays?)\s+(?:still\s+)?(?:fully\s+)?(?:marginable|(?:margin[- ])?eligible)"
    r"|\bcan\s+(?:still\s+)?be\s+(?:margined|traded on margin|bought on margin)", re.IGNORECASE)
_NEGATED_RE = re.compile(r"không|chưa|cấm|ngừng|nếu|\bnot\b|\bno longer\b|\bif\b|whether", re.IGNORECASE)
_RATIO_RE = re.compile(r"(?:ký quỹ|cho vay|margin)[^.%\d]*(\d+(?:\.\d+)?)\s*%", re.IGNORECASE)
_NOT_TICKERS = {"HNX", "VND", "LTV", "ICB"}


def contradicts(answer: str, tickers: Iterable[str]) -> bool:
    """True when a sentence about a listed ticker says it can be margined or gives it a ratio above zero."""
    flagged = set(tickers)
    if not flagged:
        return False
    sentences: List[str] = re.split(r"(?<=[.!;])\s+|\n", answer)
    for s in sentences:
        codes = set(re.findall(r"\b[A-Z][A-Z0-9]{2}\b", s)) - _NOT_TICKERS
        if not codes & flagged and not re.search(r"(?:mã|cổ phiếu) này|\bthis (?:stock|ticker)\b", s, re.IGNORECASE):
            continue
        for m in _ALLOWED_RE.finditer(s):
            clause = re.split(r"[,:]", s[:m.start()])[-1]
            if not _NEGATED_RE.search(clause + m.group(0)):
                return True
        if codes <= flagged and any(float(m.group(1)) > 0 for m in _RATIO_RE.finditer(s)):
            return True
    return False
