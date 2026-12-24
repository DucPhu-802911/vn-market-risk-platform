"""Deterministic answer shown when the model's own answer is missing, late or rejected.

Built only from what the tools returned in this run: ticker facts as short sentences and regulation passages
quoted whole, so nothing is computed, reworded or cut mid-rule.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence, Tuple

ToolResult = Tuple[str, Dict[str, Any]]
QUOTED_PASSAGES = 2   # best-ranked passages quoted in full; the rest are listed by citation

_VIETNAMESE_RE = re.compile(r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]", re.IGNORECASE)
_ENGLISH_RE = re.compile(r"\b(what|which|how|who|when|why|is|are|does|do|can|should|the|of|for|if|please|show|list|assess|review|and|its|compare|explain|tell|analy[sz]e|today|summari[sz]e)\b",
                         re.IGNORECASE)

_HEAD = {
    "guard": ("Câu trả lời của mô hình có số liệu không khớp với nguồn nên đã bị loại. Dữ liệu và trích dẫn gốc:",
              "The model's answer contained figures that do not match the sources, so it was discarded. Source data:"),
    "official": ("Câu trả lời của mô hình trái với danh sách chính thức của Sở giao dịch nên đã bị loại. Dữ liệu gốc:",
                 "The model's answer contradicted the exchange's official list, so it was discarded. Source data:"),
    "empty": ("Mô hình không đưa ra câu trả lời hoàn chỉnh. Dữ liệu và trích dẫn gốc đã tra cứu được:",
              "The model did not return a complete answer. Source data retrieved so far:"),
    "time_budget": ("AI chưa trả lời xong trong thời gian cho phép, nên đây chưa phải là kết luận. "
                    "Dữ liệu và trích dẫn gốc đã tra cứu được:",
                    "The AI did not finish in the time allowed, so this is not a conclusion. Source data retrieved so far:"),
}
_NOTHING = ("Chưa tra cứu được dữ liệu nào. Vui lòng thử lại sau ít phút.",
            "No data was retrieved. Please try again in a few minutes.")


def is_english(question: str) -> bool:
    return not _VIETNAMESE_RE.search(question) and bool(_ENGLISH_RE.search(question))


def _scorecard(r: Dict[str, Any], en: bool) -> str:
    where = ", ".join(str(r[k]) for k in ("exchange", "sector") if r.get(k))
    drivers = "; ".join(str(d).rstrip(".") for d in r.get("top_risk_drivers") or [])
    if en:
        return (f"- {r.get('ticker')} ({where}), session {r.get('as_of_date')}: risk score {r.get('risk_score')}, "
                f"tier {r.get('risk_tier')}, suggested margin ratio {r.get('suggested_margin_ratio')}%."
                + (f" Main drivers: {drivers}." if drivers else ""))
    return (f"- {r.get('ticker')} ({where}), phiên {r.get('as_of_date')}: điểm rủi ro {r.get('risk_score')}, "
            f"hạng {r.get('risk_tier')}, tỷ lệ ký quỹ đề xuất {r.get('suggested_margin_ratio')}%."
            + (f" Yếu tố chính: {drivers}." if drivers else ""))


def _top_risk(r: Dict[str, Any], en: bool) -> str:
    rows = "; ".join(f"{t.get('ticker')} {t.get('risk_score')} ({t.get('risk_tier')}, {t.get('suggested_margin_ratio')}%)"
                     for t in r.get("tickers", []))
    if en:
        return f"- {'Lowest' if r.get('order') == 'lowest' else 'Highest'} risk scores (tier, suggested margin), session {r.get('as_of_date')}: {rows or 'none'}."
    return f"- Điểm rủi ro {'thấp' if r.get('order') == 'lowest' else 'cao'} nhất (hạng, ký quỹ đề xuất), phiên {r.get('as_of_date')}: {rows or 'không có'}."


def _stress(r: Dict[str, Any], en: bool) -> str:
    if en:
        return (f"- Stress test: shock {r.get('shock_pct')}%, floor-lock sessions: {r.get('floor_lock_days')}; "
                f"accounts called: {r.get('accounts_called')}, force-sell: {r.get('accounts_force_sell')}, "
                f"shortfall: {r.get('shortfall_bn_vnd')} bn VND.")
    return (f"- Kiểm tra sức chịu đựng: cú sốc {r.get('shock_pct')}%, số phiên khóa sàn: {r.get('floor_lock_days')}; "
            f"tài khoản bị gọi ký quỹ: {r.get('accounts_called')}, bán giải chấp: {r.get('accounts_force_sell')}, "
            f"thiếu hụt: {r.get('shortfall_bn_vnd')} tỷ đồng.")


def _alerts(r: Dict[str, Any], en: bool) -> str:
    rows = "; ".join(f"{a.get('date')} {a.get('title')}" for a in r.get("alerts", [])[:5])
    if en:
        return f"- Alerts in session {r.get('latest_session')}: {r.get('latest_session_count')}. Most recent: {rows or 'none'}."
    return f"- Số cảnh báo trong phiên {r.get('latest_session')}: {r.get('latest_session_count')}. Gần nhất: {rows or 'không có'}."


_DESK_ACTIONS = {"cut_ratio": ("hạ", "cut"), "remove": ("loại khỏi danh mục", "remove")}


def _risk_desk(r: Dict[str, Any], en: bool) -> str:
    rows = "; ".join(f"{c.get('ticker')} {_DESK_ACTIONS.get(c.get('action'), (c.get('action'),) * 2)[1 if en else 0]} "
                     f"{c.get('current_ratio_pct')}% -> {c.get('proposed_ratio_pct')}%" for c in r.get("changes", [])[:8])
    now = (r.get("accounts") or {}).get("now") or {}
    if en:
        return (f"- Risk Desk, session {r.get('as_of')}: proposed changes: {rows or 'none'}."
                + (f" Accounts now in margin call: {now.get('margin_call')}, force sell: {now.get('force_sell')}." if now else ""))
    return (f"- Risk Desk, phiên {r.get('as_of')}: đề xuất: {rows or 'không có'}."
            + (f" Tài khoản đang bị gọi ký quỹ: {now.get('margin_call')}, bán giải chấp: {now.get('force_sell')}." if now else ""))


def _market(r: Dict[str, Any], en: bool) -> str:
    rows = "; ".join(f"{i.get('name')} {i.get('close')} ({i['change_1d_pct']:+}%)" for i in r.get("indices", []) if "change_1d_pct" in i)
    b = r.get("breadth_of_covered_stocks") or {}
    if en:
        return (f"- Market, session {r.get('as_of_date')}: {rows or 'none'}. Of the {r.get('covered_stocks')} stocks covered: "
                f"{b.get('advances')} up, {b.get('declines')} down.")
    return (f"- Thị trường, phiên {r.get('as_of_date')}: {rows or 'không có'}. Trong {r.get('covered_stocks')} mã theo dõi: "
            f"{b.get('advances')} mã tăng, {b.get('declines')} mã giảm.")


_RENDER = {"get_market": _market, "get_risk_desk": _risk_desk, "get_scorecard": _scorecard, "top_risk": _top_risk, "run_stress_test": _stress, "get_alerts": _alerts}


def render_fallback(question: str, results: Sequence[ToolResult], reason: str = "guard") -> str:
    en = is_english(question)
    lines: List[str] = []
    passages: Dict[Any, Dict[str, Any]] = {}
    for name, result in results:
        if "error" in result:
            continue
        if name == "search_regulations":
            for p in result.get("passages", []):
                passages.setdefault(p.get("ref"), p)
        elif name in _RENDER:
            line = _RENDER[name](result, en)
            if line not in lines:
                lines.append(line)
    quoted = list(passages.values())
    for p in quoted[:QUOTED_PASSAGES]:
        note = f" ({p['status_note']})" if p.get("status_note") else ""
        lines.append(f"- [{p.get('ref')}] {p.get('citation')}{note}:\n“{str(p.get('text') or '').strip()}”")
    if len(quoted) > QUOTED_PASSAGES:
        more = "; ".join(f"[{p.get('ref')}] {p.get('citation')}" for p in quoted[QUOTED_PASSAGES:])
        lines.append(f"- {'See also' if en else 'Xem thêm'}: {more}")
    head = _HEAD[reason][1 if en else 0]
    if not lines:
        return f"{re.split(r'(?<=[.]) ', head)[0]} {_NOTHING[1 if en else 0]}"
    return "\n".join([head, *lines])
