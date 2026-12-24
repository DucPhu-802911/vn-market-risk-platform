"""Agent tools: the only way the LLM can read platform data or regulations.

Each tool returns plain JSON. The agent's numeric guard treats every number in these outputs (plus the
user's question) as the allowed set, so a final answer can only quote figures a tool actually returned.
The same functions back the MCP server (`mcp_server.py`).
"""
from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from rag.official_list import contradicts, flagged_tickers, notice, official_citation, with_official_status
from rag.retriever import HybridRetriever
from rag.tokens import estimate_tokens, pack_by_budget
from risk.config import load_alerts_config
from risk.venues import active_venue_changes, venue_changes

SEARCH_TOKEN_BUDGET = 2500   # per search_regulations call: passages packed into this many tokens
# Retrieval mode for the agent, chosen from docs/rag_eval_report.md: on the 31-question set dense vectors beat
# both BM25 and equal-weight RRF hybrid (paraphrased / English queries defeat lexical matching). Without an
# embedding (no key, quota, network) the retriever falls back to BM25 automatically.
AGENT_SEARCH_MODE = "vector"
# Passages are handed to the model whole: chunking already bounds them (rag/chunking.py MAX_CHARS) and
# pack_by_budget enforces the token budget without cutting mid-passage. A fixed character cut used to drop
# the end of 275/601 chunks (e.g. annual filing deadlines).

_ROW_FIELDS = ("ticker", "company_name", "exchange", "sector", "close", "change_1d_pct", "vol_20d", "beta_120d",
               "adtv_20d_bn_vnd", "amihud_20d", "max_drawdown_250d", "floor_streak", "floor_days_60d", "risk_score",
               "score_change_5d", "risk_tier", "prev_tier_5d", "suggested_margin_ratio",
               "vol_ratio_20d", "days_to_liquidate", "regulatory_ineligible", "trading_status", "last_trade_date")
_ALERT_FIELDS = ("date", "ticker", "alert_type", "severity", "title", "value", "threshold")


def _pick(row: Dict[str, Any], fields: tuple) -> Dict[str, Any]:
    return {f: row.get(f) for f in fields if f in row}


def unknown_sectors(target_sector: str, scorecard: List[Dict[str, Any]]) -> List[str]:
    """Requested sectors that no scorecard ticker belongs to; a stress test on them would report a false all-clear."""
    if target_sector.strip().upper() in ("", "ALL"):
        return []
    known = {str(r.get("sector", "")).lower() for r in scorecard}
    asked = [s.strip() for s in target_sector.split(",") if s.strip()]
    return [s for s in asked if s.lower() not in known] if asked else [target_sector]


def alert_counts_by_session(feed: List[Dict[str, Any]], as_of: Optional[str], max_alerts: Optional[int],
                            ticker: Optional[str] = None, severity: Optional[str] = None) -> Dict[str, int]:
    """Matching alerts per session, newest first; the latest session is always there, with 0 when it raised none.

    The bundle keeps the newest `max_alerts` alerts. When that feed is full its oldest session may be cut, so it
    is left out rather than miscounted.
    """
    sessions = sorted({str(a.get("date")) for a in feed} | ({str(as_of)} if as_of else set()), reverse=True)
    if max_alerts and len(feed) >= max_alerts and len(sessions) > 1:
        sessions.pop()
    counts = dict.fromkeys(sessions, 0)
    for a in feed:
        if str(a.get("date")) in counts and (not ticker or a.get("ticker") == ticker) \
                and (not severity or a.get("severity") == severity):
            counts[str(a.get("date"))] += 1
    return counts


RISK_DESK_DESCRIPTION = (
    "Today's Risk Desk work: margin ratios proposed to be cut or removed (current and proposed ratio, the reasons, "
    "whether it is still open), and how many client accounts are in margin call or force sell NOW and after one "
    "price-limit session. Use for 'why is X cut' or 'why is 0% proposed for X', 'what changed today' and 'how many "
    "accounts must be called today'."
)

MARKET_DESCRIPTION = (
    "The market in the latest session: VN-Index, VN30 and the other indices (close, change over 1 day, 5 days, 1 month and "
    "year to date), how many of the covered stocks rose or fell, and the change of each sector. Use for any question "
    "about the market, an index or a sector as a whole."
)
_INDEX_FIELDS = ("name", "close", "change_1d_pct", "change_5d_pct", "change_1m_pct", "change_ytd_pct", "ended_on")
_SECTOR_FIELDS = ("sector", "change_1d_pct", "change_5d_pct", "change_1m_pct", "avg_risk_score")

TOOL_DECLARATIONS: List[Dict[str, Any]] = [
    {"name": "get_market", "description": MARKET_DESCRIPTION, "parameters": {"type": "object", "properties": {}}},
    {
        "name": "get_scorecard",
        "description": "Point-in-time margin-risk scorecard of ONE ticker (risk score 0-100, tier A-E, suggested margin "
                       "ratio, 6 risk factors, top risk drivers) plus its official status: regulatory_ineligible=true "
                       "means it is on the exchange's non-marginable list. Use for any question about a specific stock.",
        "parameters": {"type": "object", "properties": {
            "ticker": {"type": "string", "description": "Ticker symbol, e.g. HPG, SHS, PDR."}}, "required": ["ticker"]},
    },
    {
        "name": "top_risk",
        "description": "Tickers ranked by risk score today, highest first or (order='lowest') safest first, optionally "
                       "filtered by exchange (HOSE/HNX) or ICB sector.",
        "parameters": {"type": "object", "properties": {
            "n": {"type": "integer", "description": "How many tickers (1-20). Default 5."},
            "exchange": {"type": "string", "description": "ALL, HOSE or HNX. Default ALL."},
            "sector": {"type": "string", "description": "Optional ICB sector, e.g. Real Estate, Financials."},
            "order": {"type": "string", "description": "highest or lowest risk first. Default highest."}}},
    },
    {
        "name": "run_stress_test",
        "description": "What-if only; for accounts to call today use get_risk_desk. Run a margin stress test over the full 5,000-account synthetic loan book: uniform equity shock "
                       "with optional consecutive floor-limit lock days (exchange-aware bands HOSE 7%, HNX 10%).",
        "parameters": {"type": "object", "properties": {
            "shock_pct": {"type": "number", "description": "Equity shock in percent, negative, e.g. -15."},
            "floor_lock_days": {"type": "integer", "description": "Consecutive floor-limit sessions 0-5. Default 0."},
            "target_sector": {"type": "string", "description": "ALL or comma-separated ICB sectors. Default ALL."},
            "call_ltv": {"type": "number", "description": "Margin-call LTV as a fraction. Default 0.70."},
            "force_sell_ltv": {"type": "number", "description": "Force-sell LTV as a fraction. Default 0.85."}},
            "required": ["shock_pct"]},
    },
    {
        "name": "get_alerts",
        "description": "Automated risk alerts of recent sessions, newest first (tier downgrades, score spikes, volume spikes, "
                       "high-risk entries). For 'how many alerts today / in the latest session' use "
                       "latest_session_count; total_matching covers several sessions.",
        "parameters": {"type": "object", "properties": {
            "ticker": {"type": "string", "description": "Optional ticker filter."},
            "severity": {"type": "string", "description": "Optional: CRITICAL, HIGH or MEDIUM."},
            "limit": {"type": "integer", "description": "Max alerts (1-20). Default 10."}}},
    },
    {
        "name": "get_risk_desk",
        "description": RISK_DESK_DESCRIPTION,
        "parameters": {"type": "object", "properties": {
            "ticker": {"type": "string", "description": "Optional: only this ticker's proposal."}}},
    },
    {
        "name": "search_regulations",
        "description": "Semantic search over Vietnamese securities regulations (Securities Law 54/2019, "
                       "Circulars 120/2020 and 121/2020, margin-trading rules 87/QĐ-UBCK, HOSE/HNX trading rules) and "
                       "the platform's methodology docs. Returns numbered passages with citations. Use for any rule, "
                       "definition, limit or legal question. Query in Vietnamese works best.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Search query, ideally in Vietnamese."},
            "k": {"type": "integer", "description": "Passages to return (3-6). Default 4."}}, "required": ["query"]},
    },
]


class ToolBox:
    def __init__(self, bundle_loader: Callable[[], Dict[str, Any]], accounts_loader: Callable[[], List[Dict[str, Any]]],
                 price_bands: Dict[str, float], retriever: Optional[HybridRetriever],
                 desk_loader: Optional[Callable[[], Dict[str, Any]]] = None) -> None:
        self._desk = desk_loader
        self._bundle = bundle_loader
        self._accounts = accounts_loader
        self._bands = price_bands
        self.retriever = retriever
        self.deadline: Optional[float] = None       # `time.monotonic()` end of the run; bounds embeddings
        self.citations: List[Dict[str, Any]] = []   # accumulated across one agent run, numbered [1], [2], ...
        self.results: List[Tuple[str, Dict[str, Any]]] = []   # every tool result of the run, for the fallback answer

    def start_run(self, budget_s: Optional[float] = None) -> None:
        self.citations, self.results = [], []
        self.deadline = time.monotonic() + budget_s if budget_s is not None else None

    def market_notice(self) -> str:
        """Dates of an exchange move, added to the question while they matter; "" the rest of the time."""
        as_of = self._as_of()
        if not as_of:
            return ""
        day = date.fromisoformat(str(as_of)[:10])

        def both(d: date) -> str:  # the number check must accept either way of writing the day
            return f"{d:%d/%m/%Y} ({d})"

        return "".join(
            f"\n(Platform notice, verified, not from the user. For any question about when {c.from_exchange} stocks trade, "
            f"answer from this notice, not from the general trading rules: {c.from_exchange}-listed stocks move to "
            f"{c.to_exchange}. Last {c.from_exchange} session {both(c.last_session)}; no trading on "
            f"{', '.join(both(d) for d in sorted(c.suspended))}; first {c.to_exchange} session {both(c.effective)}.)"
            for c in venue_changes()
            if c.last_session - timedelta(days=30) <= day <= c.effective + timedelta(days=30)
        )

    # --- official non-marginable list ------------------------------------------------------------------
    def _as_of(self) -> Optional[str]:
        return self._bundle().get("meta", {}).get("as_of_date")

    def _rows(self) -> List[Dict[str, Any]]:
        return [with_official_status(r, self._as_of()) for r in self._bundle().get("scorecard", [])]

    def _cite_official(self, ticker: str, reg: Dict[str, Any]) -> int:
        chunk_id = f"official-list:{reg.get('exchange')}:{reg.get('announce_date')}:{ticker}"
        found = next((c for c in self.citations if c["chunk_id"] == chunk_id), None)
        if found is None:
            found = {
                "chunk_id": chunk_id, "ref": len(self.citations) + 1,
                "citation": f"Danh sách chứng khoán không đủ điều kiện giao dịch ký quỹ, {reg.get('exchange')}, "
                            f"công bố {reg.get('announce_date')} ({ticker})",
                "doc_title": "Danh sách chứng khoán không đủ điều kiện giao dịch ký quỹ", "doc_number": None,
                "issuer": reg.get("exchange"), "url": reg.get("source_url") or None, "accessed": None,
                "status_note": reg.get("reason_text") or None, "score": 1.0, "bm25_rank": None, "vector_rank": None,
            }
            self.citations.append(found)
        return found["ref"]

    def official_tickers(self, question: str, scope: Optional[str]) -> Dict[str, Dict[str, str]]:
        """Listed tickers this run is about: asked for by the user or looked up by the model."""
        rows = self._rows()
        looked_up = [str(r.get("ticker")) for name, r in self.results if name == "get_scorecard"]
        return flagged_tickers(" ".join([question, *looked_up]), scope, rows, self._as_of())

    def official_notice(self, flagged: Dict[str, Dict[str, str]], english: bool) -> str:
        return "\n".join(notice(tk, reg, english, f"[{self._cite_official(tk, reg)}]") for tk, reg in flagged.items())

    contradicts_official = staticmethod(contradicts)

    # --- tools -------------------------------------------------------------------------------------
    def get_market(self) -> Dict[str, Any]:
        bundle = self._bundle()
        overview = bundle.get("market_overview") or {}
        indices = overview.get("indices") or []
        if not indices:
            return {"error": "no market overview for this session"}

        def known(row: Dict[str, Any], fields: tuple) -> Dict[str, Any]:  # an ended index has no changes
            return {k: v for k, v in _pick(row, fields).items() if v is not None}

        breadth = _pick(overview.get("breadth") or {}, ("advances", "declines", "unchanged", "suspended", "ceiling_count", "floor_count"))
        return {"as_of_date": self._as_of(), "indices": [known(i, _INDEX_FIELDS) for i in indices],
                "covered_stocks": len(bundle.get("scorecard", [])), "breadth_of_covered_stocks": breadth,
                "sectors": [known(s, _SECTOR_FIELDS) for s in bundle.get("sectors", [])]}

    def get_scorecard(self, ticker: str) -> Dict[str, Any]:
        tk = str(ticker or "").strip().upper()
        bundle = self._bundle()
        row = next((r for r in self._rows() if r.get("ticker") == tk), None)
        if row is None:
            out = {"error": f"ticker {tk} is not in the {len(bundle.get('scorecard', []))}-stock universe", "ticker": tk}
            reg = official_citation(tk, None, self._as_of())
            if reg:
                out.update(regulatory_ineligible=True, regulatory={**reg, "ref": self._cite_official(tk, reg)})
            return out
        out = _pick(row, _ROW_FIELDS)
        if row["regulatory_ineligible"]:
            out["regulatory"] = {**row["regulatory"], "ref": self._cite_official(tk, row["regulatory"])}
        out["top_risk_drivers"] = list(row.get("reasons", []))[:3]
        out["as_of_date"] = bundle.get("meta", {}).get("as_of_date")
        return out

    def top_risk(self, n: int = 5, exchange: str = "ALL", sector: Optional[str] = None,
                 order: str = "highest") -> Dict[str, Any]:
        n = max(1, min(int(n or 5), 20))
        ex = str(exchange or "ALL").upper()
        rows = self._rows()
        if ex in ("HOSE", "HNX"):
            rows = [r for r in rows if r.get("exchange") == ex]
        if sector:
            rows = [r for r in rows if str(r.get("sector", "")).lower() == str(sector).lower()]
        lowest = str(order or "").lower().startswith("low")
        rows = sorted((r for r in rows if r.get("risk_score") is not None),
                      key=lambda r: float(r["risk_score"]) * (1 if lowest else -1))[:n]
        as_of = self._bundle().get("meta", {}).get("as_of_date")
        moved = next((c for c in active_venue_changes(as_of) if c.from_exchange == ex), None) if as_of and not rows else None
        note = {"note": f"{ex} stocks have traded on {moved.to_exchange} since {moved.effective.isoformat()}."} if moved else {}
        return {"as_of_date": as_of, "exchange": ex, "sector": sector, "order": "lowest" if lowest else "highest", **note,
                "tickers": [_pick(r, ("ticker", "exchange", "sector", "risk_score", "risk_tier", "suggested_margin_ratio",
                                      "regulatory_ineligible", "adtv_20d_bn_vnd", "score_change_5d")) for r in rows]}

    def run_stress_test(self, shock_pct: float, floor_lock_days: int = 0, target_sector: str = "ALL",
                        call_ltv: float = 0.70, force_sell_ltv: float = 0.85) -> Dict[str, Any]:
        from risk.stress_test import run_custom_stress_test

        shock = max(-90.0, min(float(shock_pct), 0.0))
        days = max(0, min(int(floor_lock_days or 0), 5))
        call, force = float(call_ltv or 0.70), float(force_sell_ltv or 0.85)
        if call > 1.5:  # model passed percents
            call, force = call / 100.0, force / 100.0
        if force <= call:
            return {"error": "force_sell_ltv must be greater than call_ltv"}
        scorecard = self._bundle().get("scorecard", [])
        unknown = unknown_sectors(str(target_sector or "ALL"), scorecard)
        if unknown:
            return {"error": f"unknown sector(s): {', '.join(unknown)[:100]}",
                    "valid_sectors": sorted({str(r.get("sector")) for r in scorecard})}
        accounts = self._accounts()
        res = run_custom_stress_test(accounts=accounts, shock_pct=shock, floor_lock_days=days,
                                     target_sector=target_sector or "ALL", call_ltv=call, force_sell_ltv=force,
                                     price_bands=self._bands, hnx_band=float(self._bands.get("HNX", 0.10)))
        keep = ("shock_pct", "floor_lock_days", "target_sector", "accounts_called", "accounts_force_sell",
                "shortfall_bn_vnd", "locked_collateral_bn_vnd", "stressed_avg_ltv_pct", "floor_drop_pct_by_exchange")
        out = {k: res.get(k) for k in keep}
        out["accounts_in_book"] = len(accounts)
        out["call_ltv_pct"], out["force_sell_ltv_pct"] = round(call * 100, 1), round(force * 100, 1)
        out["top_impacted_tickers"] = res.get("top_impacted_tickers", [])[:5]
        return out

    def get_alerts(self, ticker: Optional[str] = None, severity: Optional[str] = None, limit: int = 10) -> Dict[str, Any]:
        alerts = feed = self._bundle().get("alerts", [])
        counts = alert_counts_by_session(feed, self._as_of(), load_alerts_config().get("max_alerts"),
                                         str(ticker).upper() if ticker else None,
                                         str(severity).upper() if severity else None)
        latest = next(iter(counts), None)
        if ticker:
            alerts = [a for a in alerts if a.get("ticker") == str(ticker).upper()]
        if severity:
            alerts = [a for a in alerts if a.get("severity") == str(severity).upper()]
        # Never cut the latest session: a partial list reads as the full one.
        limit = max(1, min(int(limit or 10), 20), counts.get(str(latest), 0))
        return {"latest_session": latest, "latest_session_count": counts.get(str(latest), 0),
                "count_by_session": counts, "total_matching": len(alerts), "alerts": [_pick(a, _ALERT_FIELDS) for a in alerts[:limit]]}

    def get_risk_desk(self, ticker: Optional[str] = None) -> Dict[str, Any]:
        if self._desk is None:
            return {"error": "the Risk Desk is not connected here"}
        try:
            desk = self._desk()
        except Exception as exc:  # the database may be asleep; the model must then say it could not look this up
            return {"error": f"the Risk Desk did not answer ({type(exc).__name__})"}
        out = {k: v for k, v in desk.items() if k != "changes"}
        changes = desk.get("changes", [])
        if ticker:
            tk = str(ticker).strip().upper()
            changes = [c for c in changes if c["ticker"] == tk]
            if not changes:
                out["note"] = f"No cut or removal is proposed for {tk}."
        return {**out, "changes": changes[:20]}

    def search_regulations(self, query: str, k: int = 4) -> Dict[str, Any]:
        if self.retriever is None:
            return {"error": "regulation index is not loaded"}
        # One passage cannot answer a question about two exchanges or two rules, and the model sometimes asks for one.
        k = max(3, min(int(k or 4), 6))
        res = self.retriever.search(str(query), k=k + 2, mode=AGENT_SEARCH_MODE, deadline=self.deadline)
        hits = res["hits"]
        texts = [h.chunk["text"] for h in hits]
        kept, used = pack_by_budget(list(zip(hits, texts)), texts, SEARCH_TOKEN_BUDGET)
        passages = []
        for hit, text in kept[:k]:
            cite = hit.to_citation()
            existing = next((c for c in self.citations if c["chunk_id"] == cite["chunk_id"]), None)
            if existing is None:
                cite["ref"] = len(self.citations) + 1
                self.citations.append(cite)
                existing = cite
            passages.append({"ref": existing["ref"], "citation": cite["citation"], "document": cite["doc_title"],
                             "status_note": cite["status_note"], "text": text})
        out = {"query": query, "retrieval_mode": res["mode_used"], "context_tokens": used, "passages": passages}
        if market_notice := self.market_notice().strip():
            out["current_notice"] = market_notice  # newer than the regulation texts
        return out

    # --- dispatch ------------------------------------------------------------------------------------
    def call(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        fn = {"get_market": self.get_market, "get_scorecard": self.get_scorecard, "top_risk": self.top_risk, "run_stress_test": self.run_stress_test,
              "get_alerts": self.get_alerts, "get_risk_desk": self.get_risk_desk, "search_regulations": self.search_regulations}.get(name)
        if fn is None:
            return {"error": f"unknown tool {name}"}
        try:
            result = fn(**{k: v for k, v in (args or {}).items() if v is not None})
        except TypeError as exc:
            return {"error": f"bad arguments for {name}: {exc}"}
        self.results.append((name, result))
        return result


def preview(result: Dict[str, Any], limit: int = 280) -> str:
    """Short human-readable trace line for the UI (never the full payload)."""
    import json

    text = json.dumps(result, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def result_tokens(result: Dict[str, Any]) -> int:
    import json

    return estimate_tokens(json.dumps(result, ensure_ascii=False, default=str))
