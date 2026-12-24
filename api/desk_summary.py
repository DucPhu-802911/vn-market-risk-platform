"""Today's public Risk Desk figures in the few fields the AI needs: proposed cuts and removals, accounts to call."""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

_TTL_S = 60.0
_CHANGES = ("cut_ratio", "remove")
_STATUS = {
    "proposed": "open, waiting for a decision", "decided": "decided by the maker, not yet submitted",
    "submitted": "waiting for the checker", "approved": "approved", "exported": "approved and published",
    "rejected": "rejected by the checker",
}
_lock = threading.Lock()
_cached: Optional[Tuple[float, Dict[str, Any]]] = None


def _reasons(proposal: Dict[str, Any]) -> List[str]:
    """The reasons as sentences; model internals (feature names, contributions) stay out."""
    out: List[str] = []
    for r in proposal.get("reasons") or []:
        text = r.get("message") or (f"{r.get('detail')} ({r.get('event_date')})" if r.get("detail") else None)
        if text and text not in out:
            out.append(str(text))
    return out[:4]


def summarize(proposals: List[Dict[str, Any]], calls: Dict[str, Any]) -> Dict[str, Any]:
    newest: Dict[str, Dict[str, Any]] = {}  # a refresh after an approval adds a revision beside the decided one
    for p in proposals:
        if p.get("status") == "superseded":
            continue
        seen = newest.get(p["ticker"])
        if seen is None or (str(p["as_of"]), p.get("revision") or 0) > (str(seen["as_of"]), seen.get("revision") or 0):
            newest[p["ticker"]] = p
    live = list(newest.values())
    as_of = max((str(p["as_of"]) for p in live), default=None)
    changes = []
    for p in live:
        if str(p["as_of"]) != as_of:
            continue
        chance = p.get("p_ineligible_next")
        changes.append({
            "ticker": p["ticker"], "exchange": p.get("exchange"), "action": p.get("action"),
            "current_ratio_pct": p.get("current_ratio_pct"), "proposed_ratio_pct": p.get("proposed_ratio_pct"),
            "status": _STATUS.get(str(p.get("status")), p.get("status")),
            "chance_of_joining_the_official_non_marginable_list_pct": None if chance is None else round(float(chance) * 100, 2),
            "reasons": _reasons(p),
        })
    out: Dict[str, Any] = {"as_of": as_of, "changes": changes}
    counts = calls.get("status_counts")
    if calls.get("status") == "ready" and counts:
        def words(c: Dict[str, int]) -> Dict[str, int]:
            return {"margin_call": c.get("MARGIN_CALL", 0), "force_sell": c.get("FORCE_SELL", 0), "ok": c.get("OK", 0)}

        out["accounts"] = {"as_of": calls.get("as_of"), "now": words(counts["now"]),
                           "after_one_price_limit_session": words(counts["stress"]), "synthetic_loan_book": True}
    else:
        out["accounts_note"] = "The call list is being recomputed; its counts are not available for a few minutes."
    return out


def desk_today() -> Dict[str, Any]:
    """Cached for a minute, so one conversation reads the database once."""
    global _cached
    from api.desk_routes import get_desk_repository

    with _lock:
        if _cached and time.monotonic() - _cached[0] < _TTL_S:
            return _cached[1]
        repo = get_desk_repository()
        workspace = repo.get_active_demo_workspace()
        if not workspace:
            raise LookupError("no active workspace")
        ws_id = UUID(str(workspace["id"]))
        page = repo.page("proposals", ws_id, cursor=None, limit=100, filters={"action": sorted(_CHANGES)})
        calls = repo.rpc("desk_read_calls", {"p_workspace_id": ws_id, "p_as_of": None, "p_cursor": None, "p_limit": 1})
        out = summarize(page.get("items") or [], calls or {})
        _cached = (time.monotonic(), out)
        return out
