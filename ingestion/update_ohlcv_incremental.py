"""Incremental daily refresh of `data/vn_market_ohlcv.csv.gz` (the `ohlcv_live` dataset).

A full re-crawl of 103 symbols x 7 years takes ~20 minutes and thousands of requests. After the
market close we only need the last few sessions, so this script:

1. Pulls a short trailing window (default 45 calendar days) per symbol from CafeF, with the VNDirect
   fallback, and runs it through the SAME normalize / validate / repair rules as the full crawl
   (`crawl_expanded_universe.process_symbol`).
2. Splices the window onto the stored history, ticker by ticker, only when the overlap agrees:
   * raw traded closes on the overlap must match (|diff| <= 0.5%) - otherwise the window is rejected;
   * the adjustment basis (adj_close / close) must differ by ONE constant factor across the overlap.
     A factor other than 1.0 means a dividend / bonus issue / split re-adjusted the source history,
     so the stored adj_close history is rescaled by that factor (returns stay exact). Inconsistent
     factors reject the window for that ticker.
3. Applies `data/ohlcv_corrections.csv` to the stored rows and to the fresh window, and adds to it any new
   corporate action that CafeF left unadjusted, once two other sources confirm it (`ohlcv_corrections`).
4. Rejected tickers keep their stored history (they are simply not advanced that day) and are
   reported; nothing is ever fabricated.

Usage:
    python ingestion/update_ohlcv_incremental.py                   # refresh to today
    python ingestion/update_ohlcv_incremental.py --lookback-days 60
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ingestion.crawl_expanded_universe import (  # noqa: E402
    OUTPUT_COLUMNS,
    RateLimiter,
    Symbol,
    build_symbol_list,
    fetch_index_referee,
    fetch_symbol_raw,
    index_move_issues,
    index_move_limits,
    process_symbol,
)
from ingestion.ohlcv_corrections import apply_corrections, find_new_corrections, load_corrections  # noqa: E402
from risk.config import load_risk_config, load_universe_config  # noqa: E402
from risk.trading_calendar import trading_day_on_or_before  # noqa: E402
from risk.venues import expected_missing, index_ended_on  # noqa: E402

RAW_CLOSE_TOL = 0.005   # raw traded close may differ by rounding only
BASIS_TOL = 0.005       # adj/raw factors must agree within 0.5% across the overlap
MIN_OVERLAP = 3         # sessions shared by stored history and the fresh window


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _load_tz(tz_name: str):
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        if tz_name == "Asia/Ho_Chi_Minh":
            return timezone(timedelta(hours=7))
        raise


def last_completed_session_date(
    *,
    clock: Callable[[], datetime] = _utc_now,
    tz_name: Optional[str] = None,
    cutoff_hhmm: Optional[str] = None,
    universe_cfg: Optional[Dict[str, Any]] = None,
) -> date:
    """Return the last COMPLETED Vietnam session date, independent of machine local timezone.

    Today's date is eligible only once local time in `market_timezone` (config/universe.yml) is
    >= `market_close_cutoff` (e.g. 15:30 ICT); otherwise yesterday. Weekends and exchange holidays
    (config/trading_holidays.yml) step back to the session before.
    """
    exp = (universe_cfg if universe_cfg is not None else load_universe_config()).get("expanded_universe", {})
    tz_str = tz_name or str(exp.get("market_timezone", "Asia/Ho_Chi_Minh"))
    cutoff_str = cutoff_hhmm or str(exp.get("market_close_cutoff", "15:30"))
    cut_h, cut_m = (int(p) for p in cutoff_str.split(":", 1))
    tz = _load_tz(tz_str)

    now = clock()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local_now = now.astimezone(tz)
    d = local_now.date() if (local_now.hour, local_now.minute) >= (cut_h, cut_m) else local_now.date() - timedelta(days=1)
    return trading_day_on_or_before(d)


def is_data_stale(
    as_of_date: Optional[str | date | datetime],
    *,
    clock: Callable[[], datetime] = _utc_now,
    tz_name: Optional[str] = None,
    cutoff_hhmm: Optional[str] = None,
    universe_cfg: Optional[Dict[str, Any]] = None,
    last_completed: Optional[date] = None,
) -> bool:
    """True when `as_of_date` is missing/unparseable or strictly older than the last completed trading session."""
    if as_of_date is None:
        return True
    if isinstance(as_of_date, datetime):
        as_of_d = as_of_date.date()
    elif isinstance(as_of_date, date):
        as_of_d = as_of_date
    else:
        s = str(as_of_date).strip()
        if not s:
            return True
        try:
            as_of_d = date.fromisoformat(s[:10])
        except ValueError:
            return True
    expected = (
        last_completed
        if last_completed is not None
        else last_completed_session_date(
            clock=clock, tz_name=tz_name, cutoff_hhmm=cutoff_hhmm, universe_cfg=universe_cfg
        )
    )
    return as_of_d < expected


def merge_ticker(
    old: pd.DataFrame, new: pd.DataFrame, min_overlap: int = MIN_OVERLAP
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Splice a fresh window `new` onto stored history `old` for ONE ticker.

    Both frames use the canonical schema with `date` as datetime64. Returns (merged, report) where
    report["status"] is one of: unchanged, appended, rescaled_and_appended, corrected_last_session,
    rejected_*.
    """
    report: Dict[str, Any] = {"stored_last": old["date"].max().strftime("%Y-%m-%d") if not old.empty else None}
    if new.empty:
        return old, {**report, "status": "rejected_no_fresh_data"}
    if old.empty:
        return old, {**report, "status": "rejected_no_stored_history"}

    stored_last_dt = old["date"].max()
    overlap = old.merge(new, on="date", suffixes=("_old", "_new")).sort_values("date").reset_index(drop=True)
    report["overlap_sessions"] = int(len(overlap))
    if len(overlap) < min_overlap:
        return old, {**report, "status": "rejected_insufficient_overlap"}

    close_dev = (overlap["close_new"] / overlap["close_old"] - 1.0).abs()
    mismatch = (~np.isfinite(close_dev)) | (close_dev > RAW_CLOSE_TOL)
    is_last_stored = overlap["date"] == stored_last_dt

    corrected_last_close = False
    if bool(mismatch.any()):
        non_last_mismatch = mismatch & (~is_last_stored)
        agreeing = overlap.loc[~mismatch]
        if bool(non_last_mismatch.any()) or len(agreeing) < min_overlap:
            return old, {
                **report,
                "status": "rejected_raw_close_mismatch",
                "max_close_dev_pct": round(float(close_dev.max()) * 100, 3),
            }
        # Self-heal: mismatch is confined to the last stored session (e.g. a partial intraday bar)
        # and at least `min_overlap` other overlap sessions agree -> let fresh replace it and
        # compute the adjustment basis factor on the agreeing sessions only.
        corrected_last_close = True
        report["last_session_close_dev_pct"] = round(float(close_dev.loc[mismatch].max()) * 100, 3)
        basis_overlap = agreeing
    else:
        basis_overlap = overlap

    f_old = basis_overlap["adj_close_old"] / basis_overlap["close_old"]
    f_new = basis_overlap["adj_close_new"] / basis_overlap["close_new"]
    ratio = (f_new / f_old).replace([np.inf, -np.inf], np.nan).dropna()
    if ratio.empty:
        return old, {**report, "status": "rejected_basis_undefined"}
    factor = float(ratio.median())
    if float((ratio / factor - 1.0).abs().max()) > BASIS_TOL:
        return old, {**report, "status": "rejected_basis_inconsistent"}

    last_ov = overlap.loc[is_last_stored]
    last_session_changed = False
    if not last_ov.empty:
        r_last = last_ov.iloc[0]
        last_session_changed = (
            not np.isclose(float(r_last["close_old"]), float(r_last["close_new"]), rtol=0.0, atol=1e-6)
            or not np.isclose(float(r_last["volume_old"]), float(r_last["volume_new"]), rtol=0.0, atol=0.5)
            or not np.isclose(float(r_last["value_vnd_old"]), float(r_last["value_vnd_new"]), rtol=0.0, atol=0.5)
        )

    merged_old = old.copy()
    rescaled = abs(factor - 1.0) > BASIS_TOL
    if rescaled:
        # Source re-adjusted its whole history after a corporate action: move stored adj_close onto the
        # new basis so returns across the splice stay exact.
        merged_old["adj_close"] = merged_old["adj_close"] * factor
        report["basis_factor"] = round(factor, 6)

    # Fresh rows win on shared dates; stored sessions the window lacks (e.g. quarantined today) are kept.
    merged = pd.concat([merged_old, new], ignore_index=True)
    merged = merged.sort_values("date", kind="stable").drop_duplicates(subset=["date"], keep="last").reset_index(drop=True)
    added = int((merged["date"] > stored_last_dt).sum())
    report["sessions_added"] = added
    report["new_last"] = merged["date"].max().strftime("%Y-%m-%d")
    if corrected_last_close:
        report["status"] = "corrected_last_session"
    elif added == 0 and not rescaled:
        report["status"] = "corrected_last_session" if last_session_changed else "unchanged"
    else:
        report["status"] = "rescaled_and_appended" if rescaled else "appended"
    return merged, report


def _fetch_window(
    symbols: List[Symbol], start: datetime, end: datetime, workers: int, max_rps: float,
    index_limits: Optional[Dict[str, float]] = None,
) -> Dict[str, Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]]:
    limiter = RateLimiter(max_rps)
    local = threading.local()
    out: Dict[str, Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]] = {}

    def task(sym: Symbol) -> Tuple[str, pd.DataFrame, pd.DataFrame, Dict[str, Any]]:
        p, f = fetch_symbol_raw(sym, start, end, limiter, local)
        clean, quar, stats = process_symbol(
            sym, p, f, start, end, fetch_index_referee(sym, start, end), (index_limits or {}).get(sym.ticker, 0.08)
        )
        return sym.ticker, clean, quar, stats

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(task, s): s for s in symbols}
        for i, fut in enumerate(as_completed(futures), 1):
            sym = futures[fut]
            try:
                tk, clean, quar, stats = fut.result()
                out[tk] = (clean, quar, stats)
                print(f"[{i:3d}/{len(symbols)}] {tk:9s} fresh={len(clean):3d} quarantined={len(quar):2d}", flush=True)
            except Exception as exc:  # network failure -> ticker not advanced today, never fabricated
                out[sym.ticker] = (pd.DataFrame(columns=OUTPUT_COLUMNS), pd.DataFrame(), {"error": repr(exc)})
                print(f"[{i:3d}/{len(symbols)}] {sym.ticker:9s} FETCH ERROR: {exc!r}", flush=True)
    return out


def run_incremental(
    dataset_path: Path,
    end: Optional[datetime] = None,
    lookback_days: int = 45,
    workers: int = 4,
    max_rps: float = 4.0,
    only: Optional[List[str]] = None,
    clock: Callable[[], datetime] = _utc_now,
) -> Dict[str, Any]:
    t0 = time.monotonic()
    universe_cfg = load_universe_config()
    cutoff_date = last_completed_session_date(clock=clock, universe_cfg=universe_cfg)
    cutoff_dt = datetime(cutoff_date.year, cutoff_date.month, cutoff_date.day)
    if end is None:
        effective_end = cutoff_dt
    else:
        req_end = datetime(end.year, end.month, end.day)
        effective_end = min(req_end, cutoff_dt)

    stored = pd.read_csv(dataset_path, parse_dates=["date"])
    corrections = load_corrections(dataset_path.with_name("ohlcv_corrections.csv"))
    stored = apply_corrections(stored, corrections)
    stored_last = stored["date"].max()
    start = min((stored_last - timedelta(days=lookback_days)).to_pydatetime(), effective_end)

    symbols = build_symbol_list(universe_cfg)
    if only:
        wanted = {t.upper() for t in only}
        symbols = [s for s in symbols if s.ticker in wanted]
    # An index that has ended is complete once its last session is stored: nothing left to ask the sources.
    last_by_ticker = stored.groupby("ticker")["date"].max()
    ended = {
        s.ticker for s in symbols
        if index_ended_on(s.ticker) and s.ticker in last_by_ticker
        and last_by_ticker[s.ticker].date() >= index_ended_on(s.ticker)
    }
    symbols = [s for s in symbols if s.ticker not in ended]

    index_limits = index_move_limits(universe_cfg, load_risk_config())
    fresh = _fetch_window(symbols, start, effective_end, workers, max_rps, index_limits)

    frames: List[pd.DataFrame] = []
    per_ticker: Dict[str, Any] = {}
    new_quarantine: List[pd.DataFrame] = []
    symbol_set = {s.ticker for s in symbols}
    cutoff_ts = pd.Timestamp(effective_end)
    for tk, old in stored.groupby("ticker", sort=True):
        tk = str(tk)
        if tk not in symbol_set:
            if tk in ended:
                per_ticker[tk] = {"status": "ended", "stored_last": old["date"].max().strftime("%Y-%m-%d")}
            frames.append(old)
            continue
        clean, quar, _stats = fresh.get(tk, (pd.DataFrame(columns=OUTPUT_COLUMNS), pd.DataFrame(), {}))
        if not quar.empty:
            new_quarantine.append(quar)
        clean = clean.copy()
        if not clean.empty:
            clean["date"] = pd.to_datetime(clean["date"])
            # Defense in depth: never accept fresh rows dated after the completed-session cutoff.
            clean = apply_corrections(clean.loc[clean["date"] <= cutoff_ts], corrections)
        merged, rep = merge_ticker(old.reset_index(drop=True), clean)
        per_ticker[tk] = rep
        frames.append(merged)

    out = pd.concat(frames, ignore_index=True)[OUTPUT_COLUMNS]
    recent = out.loc[out["date"] >= pd.Timestamp(start)]
    known = len(corrections)
    corrections, unadjusted = find_new_corrections(recent, dataset_path.parent)
    out = apply_corrections(out, corrections)
    out["volume"] = out["volume"].astype("int64")
    out["value_vnd"] = out["value_vnd"].astype("int64")
    out = out.sort_values(["ticker", "date"]).reset_index(drop=True)

    # A stock between two venues has no session, whatever the sources quote; any other gap is reported.
    home = {s.ticker: s.exchange for s in build_symbol_list(universe_cfg) if not only or s.ticker in symbol_set}
    not_expected = expected_missing(home, new_last := out["date"].max())
    printed = set(out.loc[out["date"] == new_last, "ticker"].astype(str))
    missing = sorted(set(home) - printed - set(not_expected))
    if missing:
        print(f"::warning::No row for {new_last:%Y-%m-%d}: {', '.join(missing)}", flush=True)

    dq_issues = index_move_issues(out, index_limits)
    for issue in dq_issues:
        print(f"::error::Implausible index move in the stored dataset: {issue}", flush=True)

    statuses: Dict[str, int] = {}
    for rep in per_ticker.values():
        statuses[rep["status"]] = statuses.get(rep["status"], 0) + 1
    ran_now = clock()
    if ran_now.tzinfo is None:
        ran_now = ran_now.replace(tzinfo=timezone.utc)
    summary: Dict[str, Any] = {
        "ran_at_utc": ran_now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "eod_cutoff_date": cutoff_dt.strftime("%Y-%m-%d"),
        "window_start": start.strftime("%Y-%m-%d"),
        "window_end": effective_end.strftime("%Y-%m-%d"),
        "stored_last_date": stored_last.strftime("%Y-%m-%d"),
        "new_last_date": new_last.strftime("%Y-%m-%d"),
        "rows_before": int(len(stored)),
        "rows_after": int(len(out)),
        "status_counts": statuses,
        "rejected": {tk: r for tk, r in per_ticker.items() if r["status"].startswith("rejected")},
        "rescaled": {tk: r["basis_factor"] for tk, r in per_ticker.items() if "basis_factor" in r},
        "dq_issues": dq_issues,
        "missing_last_session": missing,
        "expected_missing": not_expected,
        "corrections_added": len(corrections) - known,
        "unconfirmed_adjustments": unadjusted,
        "seconds": round(time.monotonic() - t0, 1),
    }

    changed = (
        statuses.get("appended", 0)
        + statuses.get("rescaled_and_appended", 0)
        + statuses.get("corrected_last_session", 0)
        + len(corrections) - known
        > 0
    )
    if changed:
        out_csv = out.copy()
        out_csv["date"] = out_csv["date"].dt.strftime("%Y-%m-%d")
        out_csv.to_csv(dataset_path, index=False, compression={"method": "gzip", "compresslevel": 9, "mtime": 0})

        quar_path = dataset_path.with_name("vn_market_ohlcv_quarantine.csv")
        if new_quarantine:
            q = pd.concat(new_quarantine, ignore_index=True)
            q["date"] = pd.to_datetime(q["date"]).dt.strftime("%Y-%m-%d")
            if quar_path.exists():
                q = pd.concat([pd.read_csv(quar_path), q], ignore_index=True)
                q = q.drop_duplicates(subset=[c for c in ("date", "ticker", "source") if c in q.columns], keep="last")
            q.to_csv(quar_path, index=False)

        audit_path = dataset_path.with_name("vn_market_ohlcv_audit.json")
        audit: Dict[str, Any] = {}
        if audit_path.exists():
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
        audit.update(
            {
                "rows": int(len(out)),
                "trading_sessions": int(out["date"].nunique()),
                "date_range": [out["date"].min().strftime("%Y-%m-%d"), new_last.strftime("%Y-%m-%d")],
                "output_bytes": dataset_path.stat().st_size,
                "last_incremental_update": summary,
            }
        )
        audit_path.write_text(json.dumps(audit, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    summary["dataset_written"] = changed
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Incrementally refresh data/vn_market_ohlcv.csv.gz.")
    parser.add_argument("--dataset", default=None, help="Defaults to expanded_universe.output_path.")
    parser.add_argument("--end", default=None, help="YYYY-MM-DD (clamped to last completed session in Asia/Ho_Chi_Minh).")
    parser.add_argument("--lookback-days", type=int, default=45)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-rps", type=float, default=4.0)
    parser.add_argument("--only", nargs="*", default=None)
    args = parser.parse_args()

    exp = load_universe_config().get("expanded_universe", {})
    dataset = Path(args.dataset) if args.dataset else _REPO_ROOT / str(exp.get("output_path", "data/vn_market_ohlcv.csv.gz"))
    if not dataset.exists():
        raise SystemExit(f"{dataset} not found - run ingestion/crawl_expanded_universe.py for the initial backfill.")
    end = datetime.strptime(args.end, "%Y-%m-%d") if args.end else None
    summary = run_incremental(
        dataset, end, args.lookback_days, args.workers, args.max_rps, args.only
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    if summary["dq_issues"]:
        raise SystemExit("Implausible index moves in the stored dataset (see dq_issues); nothing should be published.")


if __name__ == "__main__":
    main()
