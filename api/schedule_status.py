"""Result of the pg_cron workflow starts, read from Supabase (`public.ops_dispatch_status`, ops/vn_schedules.sql).

Kept out of `/api/health` because the keep-alive probe must not call other services.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import threading
import time
from typing import Any, Dict, Optional, Tuple

import requests

from risk.desk.repository import resolve_credentials, supabase_headers

CACHE_S = 60.0
TIMEOUT_S = 5.0
STALE_AFTER = timedelta(minutes=30)  # the check runs every 10 minutes

_lock = threading.Lock()
_cache: Optional[Tuple[float, Dict[str, Any]]] = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fetch() -> Dict[str, Any]:
    url, key = resolve_credentials()
    if not url or not key:
        raise EnvironmentError("Supabase is not configured")
    resp = requests.post(f"{url.strip().rstrip('/')}/rest/v1/rpc/ops_dispatch_status", headers=supabase_headers(key.strip()),
                         json={}, timeout=TIMEOUT_S)
    resp.raise_for_status()
    return resp.json()


def _evaluate(raw: Dict[str, Any]) -> Dict[str, Any]:
    checked = raw.get("last_checked_at")
    workflows = raw.get("workflows") or []
    if not checked or _now() - datetime.fromisoformat(checked) > STALE_AFTER:
        status = "stale"
    elif any(w.get("ok") is not True for w in workflows):
        status = "failing"
    else:
        status = "ok" if workflows else "unknown"
    return {"status": status, "last_checked_at": checked, "failures_7d": raw.get("failures_7d"), "workflows": workflows}


def read_schedule_status() -> Dict[str, Any]:
    """Cached for a minute, failures included, so public traffic cannot hammer the database."""
    global _cache
    with _lock:
        if _cache is None or time.monotonic() - _cache[0] >= CACHE_S:
            try:
                result = _evaluate(_fetch())
            except Exception as exc:  # noqa: BLE001 - a status page reports, it does not fail; no details leak
                result = {"status": "unknown", "last_checked_at": None, "failures_7d": None, "workflows": [],
                          "error": type(exc).__name__}
            _cache = (time.monotonic(), result)
        return _cache[1]
