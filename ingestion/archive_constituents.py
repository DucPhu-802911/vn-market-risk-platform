"""Archive daily VN30 & HNX30 index constituents snapshots from SSI iBoard public API.

Source endpoints (plain HTTP JSON, no auth):
  - https://iboard-query.ssi.com.vn/stock/group/VN30
  - https://iboard-query.ssi.com.vn/stock/group/HNX30

Why:
  No free public API serves historical point-in-time VN30/HNX30 constituent tables by date.
  Archiving daily snapshots going forward builds an honest, auditable PIT membership history.

Behavior:
  - Saves `data/constituents/YYYY-MM-DD.json` ONLY when the sorted VN30/HNX30 ticker lists
    differ from the latest archived snapshot (or when no prior snapshot exists).
  - Polite <= 1 req/s pacing with bounded retries.
  - Non-fatal by design: any network, HTTP, or schema error logs a `::warning::` message and
    exits 0 so a transient SSI iBoard outage never fails the daily EOD workflow.

Usage:
  .\\.venv\\Scripts\\python.exe ingestion/archive_constituents.py
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
import time
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from risk.venues import index_is_live  # noqa: E402

SSI_ENDPOINTS: Dict[str, str] = {
    "VN30": "https://iboard-query.ssi.com.vn/stock/group/VN30",
    "HNX30": "https://iboard-query.ssi.com.vn/stock/group/HNX30",
}
DEFAULT_OUTPUT_DIR = _REPO_ROOT / "data" / "constituents"
DEFAULT_USER_AGENT = "vn-market-risk-platform/1.0"
MIN_CONSTITUENTS_PER_INDEX = 20
_SNAPSHOT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.json$")


def _vietnam_today_str() -> str:
    try:
        tz = ZoneInfo("Asia/Ho_Chi_Minh")
    except ZoneInfoNotFoundError:
        tz = timezone(timedelta(hours=7))
    return datetime.now(tz).strftime("%Y-%m-%d")


def _extract_symbols(payload: Any, index_name: str) -> List[str]:
    """Parse and validate sorted unique uppercase ticker symbols from an SSI iBoard group payload."""
    if not isinstance(payload, dict):
        raise ValueError(f"{index_name}: expected JSON object from SSI iBoard")
    rows = payload.get("data")
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{index_name}: empty or missing 'data' list from SSI iBoard")

    symbols = sorted(
        {
            str(item.get("stockSymbol") or item.get("symbol") or "").strip().upper()
            for item in rows
            if isinstance(item, dict) and str(item.get("stockSymbol") or item.get("symbol") or "").strip()
        }
    )
    if len(symbols) < MIN_CONSTITUENTS_PER_INDEX:
        raise ValueError(
            f"{index_name}: expected >= {MIN_CONSTITUENTS_PER_INDEX} constituents, got {len(symbols)}"
        )
    return symbols


def fetch_ssi_group(
    index_name: str,
    url: str,
    *,
    session: Any,
    timeout_s: float = 20.0,
    max_retries: int = 3,
    backoff_base_s: float = 1.5,
    sleep: Callable[[float], None] = time.sleep,
) -> List[str]:
    """Fetch one index group's constituent tickers from SSI iBoard with bounded retries."""
    last_err: Optional[Exception] = None
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}
    for attempt in range(max_retries):
        try:
            resp = session.get(url, headers=headers, timeout=timeout_s)
            if getattr(resp, "status_code", 200) != 200:
                raise RuntimeError(f"HTTP {resp.status_code} from {url}")
            payload = resp.json()
            return _extract_symbols(payload, index_name)
        except Exception as exc:  # noqa: BLE001 — bounded retry before soft-fail
            last_err = exc
            if attempt < max_retries - 1:
                sleep(backoff_base_s * (2 ** attempt))
    raise RuntimeError(f"Failed to fetch {index_name} constituents: {last_err}")


def find_latest_snapshot(output_dir: Path) -> Optional[Path]:
    """Return the newest `YYYY-MM-DD.json` snapshot in `output_dir`, or None."""
    if not output_dir.exists():
        return None
    files = sorted(p for p in output_dir.iterdir() if p.is_file() and _SNAPSHOT_RE.match(p.name))
    return files[-1] if files else None


def _compute_diff(
    previous: Dict[str, List[str]], current: Dict[str, List[str]]
) -> Dict[str, Dict[str, List[str]]]:
    diff: Dict[str, Dict[str, List[str]]] = {}
    for idx_name in sorted(set(previous) | set(current)):
        prev_set = set(previous.get(idx_name, []))
        curr_set = set(current.get(idx_name, []))
        added = sorted(curr_set - prev_set)
        removed = sorted(prev_set - curr_set)
        if added or removed:
            diff[idx_name] = {"added": added, "removed": removed}
    return diff


def archive_constituents(
    *,
    output_dir: Path | str = DEFAULT_OUTPUT_DIR,
    snapshot_date: Optional[str] = None,
    session: Any = None,
    timeout_s: float = 20.0,
    max_retries: int = 3,
    sleep: Callable[[float], None] = time.sleep,
) -> Dict[str, Any]:
    """Fetch VN30/HNX30 constituents and write `YYYY-MM-DD.json` only if changed vs latest snapshot."""
    out_dir = Path(output_dir)
    date_str = snapshot_date or _vietnam_today_str()
    sess = session or requests.Session()

    # An index that has ended has no members: the last snapshot with it stays as its history.
    endpoints = {name: url for name, url in SSI_ENDPOINTS.items() if index_is_live(name, date_str)}
    constituents: Dict[str, List[str]] = {}
    for i, (idx_name, url) in enumerate(endpoints.items()):
        if i > 0:
            sleep(1.0)  # polite <= 1 req/s
        constituents[idx_name] = fetch_ssi_group(
            idx_name,
            url,
            session=sess,
            timeout_s=timeout_s,
            max_retries=max_retries,
            sleep=sleep,
        )

    latest_path = find_latest_snapshot(out_dir)
    prev_constituents: Optional[Dict[str, List[str]]] = None
    if latest_path is not None:
        try:
            prev_data = json.loads(latest_path.read_text(encoding="utf-8"))
            if isinstance(prev_data, dict) and isinstance(prev_data.get("constituents"), dict):
                prev_constituents = {
                    str(k): sorted(str(t).upper() for t in v)
                    for k, v in prev_data["constituents"].items()
                    if isinstance(v, list)
                }
        except (OSError, ValueError):
            prev_constituents = None

    if prev_constituents is not None and prev_constituents == constituents:
        return {
            "status": "UNCHANGED",
            "snapshot_date": date_str,
            "latest_snapshot": str(latest_path),
            "counts": {k: len(v) for k, v in constituents.items()},
            "diff": {},
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{date_str}.json"
    snapshot = {
        "snapshot_date": date_str,
        "source": "ssi_iboard",
        "endpoints": endpoints,
        "constituents": constituents,
        "counts": {k: len(v) for k, v in constituents.items()},
    }
    target.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    diff = _compute_diff(prev_constituents or {}, constituents)
    return {
        "status": "SAVED",
        "snapshot_date": date_str,
        "output_path": str(target),
        "previous_snapshot": str(latest_path) if latest_path else None,
        "counts": snapshot["counts"],
        "diff": diff,
    }


def main(
    argv: Optional[List[str]] = None,
    *,
    session: Any = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = argparse.ArgumentParser(
        description="Archive daily VN30/HNX30 constituents snapshot from SSI iBoard (only if changed; non-fatal)."
    )
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="Directory for YYYY-MM-DD.json snapshots.")
    parser.add_argument("--date", default=None, help="Snapshot date YYYY-MM-DD (default: Asia/Ho_Chi_Minh today).")
    parser.add_argument("--timeout", type=float, default=20.0, help="HTTP timeout seconds.")
    args = parser.parse_args(argv)

    try:
        res = archive_constituents(
            output_dir=Path(args.output_dir),
            snapshot_date=args.date,
            session=session,
            timeout_s=args.timeout,
            sleep=sleep,
        )
    except Exception as exc:  # noqa: BLE001 — non-fatal warning only
        print(f"::warning::[constituents] Failed to archive SSI iBoard VN30/HNX30 snapshot: {exc} (non-fatal)")
        return 0

    # Only the indices that still exist: HNX30 ended on 2026-12-23.
    counts = ", ".join(f"{name}={n}" for name, n in res["counts"].items())
    if res["status"] == "UNCHANGED":
        print(
            f"[constituents] Unchanged vs {res['latest_snapshot']} "
            f"({counts}); skipping write."
        )
    else:
        print(
            f"[constituents] Saved {res['output_path']} "
            f"({counts}, diff={res['diff']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
