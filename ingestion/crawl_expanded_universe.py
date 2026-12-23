"""Crawl REAL 2020+ daily OHLCV + traded value for the expanded HOSE + HNX universe (`ohlcv_live`).

Sources (both live-verified, both quote prices in THOUSANDS of VND):
  * Primary  - CafeF PriceHistory  (raw traded OHLC, adjusted close, matched volume, matched value in bn VND)
  * Fallback - VNDirect dchart      (split/dividend-ADJUSTED OHLC + matched volume)

Output schema (`data/vn_market_ohlcv.csv.gz`, one row per ticker-session):
  date, ticker, exchange, open, high, low, close, adj_close, volume, value_vnd, source

  * open/high/low/close : RAW traded prices (thousand VND) - what the exchange price band applies to.
  * adj_close           : corporate-action adjusted close (thousand VND) - use for returns.
                          Adjusted OHL = raw OHL * adj_close / close.
  * volume              : order-matched shares (put-through excluded).
  * value_vnd           : order-matched traded value in VND (CafeF matched value; close*volume*1000 for equity gap-fills, 0 for index gap-fills).
  * source              : `cafef` | `vndirect_gapfill` | `vndirect` (whole-history fallback; OHLC adjusted).

Nothing is fabricated: a session exists only if a source reported it, a gap row is only spliced in when the
adjustment basis on both sides of the gap agrees, structurally invalid rows are quarantined, and symbols with
fewer than `min_valid_sessions` clean sessions are dropped and logged.

Usage:
    .\\.venv\\Scripts\\python.exe ingestion/crawl_expanded_universe.py              # full crawl
    .\\.venv\\Scripts\\python.exe ingestion/crawl_expanded_universe.py --use-cache  # rebuild from bronze cache
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ingestion.client import fill_gaps_from_fallback  # noqa: E402
from ingestion.sources.cafef import CafeFSource  # noqa: E402
from ingestion.sources.fallback_api import EntradeIndexSource, FallbackAPISource  # noqa: E402
from risk.config import load_risk_config, load_universe_config  # noqa: E402
from risk.venues import point_in_time_rows  # noqa: E402

OUTPUT_COLUMNS = [
    "date", "ticker", "exchange", "open", "high", "low", "close", "adj_close", "volume", "value_vnd", "source",
]
BRONZE_CACHE_DIR = _REPO_ROOT / "data" / "bronze_ohlcv" / "expanded"
RAW_TOL = 1e-6          # OHLC envelope tolerance (prices are 2-3 dp)
BASIS_TOL = 0.005       # adj/raw factor agreement across a gap (rounding noise of 2dp quotes)
INDEX_CLOSE_TOL = 0.0005  # two sources agree on an index close within 0.05% (rounding only)
INDEX_MOVE_MARGIN = 0.01  # an index cannot move further than its exchange's price band; 1pp for rounding
INDEX_VALUE_WINDOW = 20
INDEX_VALUE_MIN_PRIOR = 5
INDEX_VALUE_MAX_RATIO = 8.0
INDEX_VALUE_MIN_RATIO = 1e-3


@dataclass(frozen=True)
class Symbol:
    ticker: str
    exchange: str
    index_group: str
    cafef_symbol: str
    vndirect_symbol: str
    is_index: bool


class RateLimiter:
    """Process-wide minimum interval between HTTP requests (polite crawling across threads)."""

    def __init__(self, max_per_second: float) -> None:
        self.min_interval = 1.0 / max_per_second
        self._lock = threading.Lock()
        self._next_at = 0.0

    def wrap(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        def limited(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                now = time.monotonic()
                wait = self._next_at - now
                self._next_at = max(now, self._next_at) + self.min_interval
            if wait > 0:
                time.sleep(wait)
            return fn(*args, **kwargs)

        return limited


def build_symbol_list(universe_cfg: Dict[str, Any]) -> List[Symbol]:
    exp = universe_cfg.get("expanded_universe", {})
    symbols: List[Symbol] = []
    seen: set = set()
    for group in exp.get("groups", ["vn30", "hose_mid", "hnx30"]):
        for item in universe_cfg.get(group, []):
            t = str(item["ticker"]).upper()
            if t in seen:
                raise ValueError(f"Duplicate ticker in universe: {t}")
            seen.add(t)
            symbols.append(Symbol(t, str(item["exchange"]), str(item.get("index_group", group.upper())), t, t, False))
    for item in universe_cfg.get("indices", []):
        t = str(item["ticker"]).upper()
        symbols.append(
            Symbol(t, str(item["exchange"]), "INDEX", str(item["cafef_symbol"]), str(item["vndirect_symbol"]), True)
        )
    return symbols


# --------------------------------------------------------------------------------------------- fetch
def _thread_sources(limiter: RateLimiter, local: threading.local) -> Tuple[CafeFSource, FallbackAPISource]:
    if not hasattr(local, "cafef"):
        local.cafef = CafeFSource(max_retries=4, page_delay_s=0.0)  # pacing is enforced by the shared limiter
        local.vnd = FallbackAPISource(max_retries=4)
        local.cafef.session.get = limiter.wrap(local.cafef.session.get)  # type: ignore[method-assign]
        local.vnd.session.get = limiter.wrap(local.vnd.session.get)  # type: ignore[method-assign]
    return local.cafef, local.vnd


def fetch_symbol_raw(
    sym: Symbol, start: datetime, end: datetime, limiter: RateLimiter, local: threading.local
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    cafef, vnd = _thread_sources(limiter, local)
    # CafeF caps a query at ~1 calendar year (TotalCount is truncated to the trailing ~12 months of a longer
    # range) and serves 30 rows/page, so pull it in calendar-year chunks.
    chunks: List[pd.DataFrame] = []
    for year in range(start.year, end.year + 1):
        y0 = max(start, datetime(year, 1, 1))
        y1 = min(end, datetime(year, 12, 31))
        part = cafef.fetch_ohlcv(sym.cafef_symbol, y0, y1)
        if not part.empty:
            chunks.append(part)
    primary = (
        pd.concat(chunks, ignore_index=True).drop_duplicates(subset=["date"], keep="last").sort_values("date")
        if chunks
        else pd.DataFrame(columns=["date", "ticker", "open", "high", "low", "close", "raw_close", "volume", "value_vnd", "source"])
    )
    fallback = vnd.fetch_ohlcv(sym.vndirect_symbol, start, end)
    return primary.assign(ticker=sym.ticker), fallback.assign(ticker=sym.ticker)


def fetch_index_referee(sym: Symbol, start: datetime, end: datetime) -> pd.Series:
    """Entrade closes for an index; empty for a stock."""
    if not sym.is_index:
        return pd.Series(dtype=float)
    return EntradeIndexSource().fetch_closes(sym.vndirect_symbol, start, end)


def _cache_paths(ticker: str) -> Tuple[Path, Path]:
    return BRONZE_CACHE_DIR / f"{ticker}_cafef.csv", BRONZE_CACHE_DIR / f"{ticker}_vndirect.csv"


def _read_cache(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_csv(path, parse_dates=["date"])
    return df


# ------------------------------------------------------------------------------- index close cross-check
def reconcile_index_closes(
    primary: pd.DataFrame, fallback: pd.DataFrame, referee: pd.Series, max_move: float
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Keep only index closes that two sources agree on.

    A self-consistent but wrong CafeF row passes every OHLC check (VN30 closed at "118.75" on 2025-12-18).
    Each session needs two of CafeF (`primary`), VNDirect (`fallback`) and Entrade (`referee`) within
    `INDEX_CLOSE_TOL`; rows on the losing side are dropped, so VNDirect fills a rejected CafeF session only
    when Entrade confirms it. A close no other source reports stays unless it moves more than `max_move` from
    the last accepted close. Without agreement the session is left out: nothing is guessed.
    Returns `(primary, fallback, rejected primary rows with a reason)`.
    """
    def closes(df: pd.DataFrame) -> Dict[pd.Timestamp, float]:
        if df.empty:
            return {}
        return dict(zip(pd.to_datetime(df["date"]).dt.normalize(), df["close"].astype(float)))

    def agree(a: Optional[float], b: Optional[float]) -> bool:
        return bool(a and b and a > 0 and b > 0 and abs(a / b - 1.0) <= INDEX_CLOSE_TOL)

    p, v = closes(primary), closes(fallback)
    e = {pd.Timestamp(d): float(x) for d, x in referee.dropna().items()}
    bad_primary: Dict[pd.Timestamp, str] = {}
    bad_fallback: set = set()
    last: Optional[float] = None
    for day in sorted(set(p) | set(v)):
        pc, vc, ec = p.get(day), v.get(day), e.get(day)
        accepted: Optional[float] = None
        if agree(pc, vc) or agree(pc, ec):
            accepted = pc
        elif agree(vc, ec):
            accepted = vc
            if pc is not None:
                bad_primary[day] = "index_close_source_mismatch"
        else:
            reported = [x for x in (pc, vc, ec) if x]
            if len(reported) == 1 and ec is None and (last is None or abs(reported[0] / last - 1.0) <= max_move):
                accepted = reported[0]
            else:
                if pc is not None:
                    bad_primary[day] = (
                        "index_move_implausible" if len(reported) == 1 else "index_close_source_mismatch"
                    )
                bad_fallback.add(day)
        last = accepted or last

    def split(df: pd.DataFrame, bad: Any) -> Tuple[pd.DataFrame, pd.DataFrame]:
        if df.empty or not bad:
            return df, df.iloc[0:0]
        mask = pd.to_datetime(df["date"]).dt.normalize().isin(set(bad))
        return df.loc[~mask], df.loc[mask]

    kept_p, rejected = split(primary, bad_primary)
    kept_v, _ = split(fallback, bad_fallback)
    if not rejected.empty:
        rejected = rejected.assign(reason=pd.to_datetime(rejected["date"]).dt.normalize().map(bad_primary))
    return kept_p, kept_v, rejected


def index_move_issues(ohlcv: pd.DataFrame, max_move_by_index: Dict[str, float]) -> List[str]:
    """Data-quality check on a stored dataset: index sessions whose move no price band allows."""
    issues: List[str] = []
    for ticker, limit in max_move_by_index.items():
        s = ohlcv.loc[ohlcv["ticker"] == ticker].sort_values("date").set_index("date")["close"].astype(float)
        move = s.pct_change()
        issues += [f"{ticker} {str(d)[:10]}: {m:+.1%}" for d, m in move[move.abs() > limit].items()]
    return issues


def index_move_limits(universe_cfg: Dict[str, Any], risk_cfg: Dict[str, Any]) -> Dict[str, float]:
    bands = risk_cfg["price_bands"]
    return {s.ticker: float(bands[s.exchange]) + INDEX_MOVE_MARGIN for s in build_symbol_list(universe_cfg) if s.is_index}


# ------------------------------------------------------------------------------------------ normalize
def normalize_symbol(
    sym: Symbol, primary: pd.DataFrame, fallback: pd.DataFrame
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Convert source frames into the canonical raw-OHLC + adj_close schema (no validation yet)."""
    stats: Dict[str, Any] = {"cafef_rows": int(len(primary)), "vndirect_rows": int(len(fallback))}
    if not primary.empty:
        primary = primary.assign(date=pd.to_datetime(primary["date"]).dt.normalize())
    if not fallback.empty:
        fallback = fallback.assign(date=pd.to_datetime(fallback["date"]).dt.normalize())

    # ---- source cross-checks on the overlap (adjusted closes on both sides) ----
    if not primary.empty and not fallback.empty:
        ov = pd.merge(primary[["date", "close"]], fallback[["date", "close"]], on="date", suffixes=("_c", "_v"))
        ov = ov.loc[(ov["close_c"] > 0) & (ov["close_v"] > 0)]
        if not ov.empty:
            r = ov["close_c"] / ov["close_v"]
            rel = (r - 1.0).abs()
            stats["overlap_sessions"] = int(len(ov))
            stats["cafef_vs_vndirect_median_close_ratio"] = round(float(r.median()), 5)
            stats["cafef_vs_vndirect_pct_sessions_gt_1pct"] = round(float((rel > 0.01).mean() * 100), 3)
            # A 1000x unit mismatch shows up as |log10(ratio)| ~ 3. Ratios like 0.4 are adjustment-basis
            # differences (the sources disagree on a historical corporate-action factor), not unit errors.
            log_r = float(np.log10(r.median()))
            stats["unit_mismatch_1000x"] = bool(abs(log_r) > 1.5)
            stats["adjustment_basis_differs"] = bool(float((rel > 0.01).mean()) > 0.05)

    if primary.empty:
        if fallback.empty:
            return pd.DataFrame(columns=OUTPUT_COLUMNS), stats
        # Whole-history fallback: VNDirect quotes are adjusted, raw prices are not available.
        f = fallback
        out = pd.DataFrame(
            {
                "date": f["date"], "ticker": sym.ticker, "exchange": sym.exchange,
                "open": f["open"], "high": f["high"], "low": f["low"], "close": f["close"],
                "adj_close": f["close"], "volume": f["volume"],
                # Index close is index points, not thousand VND/share; VNDirect has no index turnover field.
                "value_vnd": 0.0 if sym.is_index else f["close"] * f["volume"] * 1000.0, "source": "vndirect",
            }
        )
        stats["whole_history_fallback"] = True
        return out, stats

    p = primary.copy()
    # CafeFSource returns adjusted OHL (raw * adj/raw); invert to recover the exact raw traded quotes.
    # (Index levels: raw == adjusted; CafeF value/volume are the real exchange-wide matched aggregates.)
    k = np.where(p["close"] > 0, p["raw_close"] / p["close"], np.nan)
    p_value = p["value_vnd"].astype(float)
    approx_value = p["raw_close"] * p["volume"] * 1000.0
    if not sym.is_index:
        valid_v = (p_value > 0) & (approx_value > 0)
        if valid_v.any():
            stats["cafef_value_vs_close_x_volume_median_ratio"] = round(
                float((p_value[valid_v] / approx_value[valid_v]).median()), 4
            )
        # CafeF rounds matched value to 0.01bn; fall back to close*volume only when it rounded to zero.
        p_value = p_value.where((p_value > 0) | (p["volume"] <= 0), approx_value)

    canon = pd.DataFrame(
        {
            "date": p["date"], "ticker": sym.ticker, "exchange": sym.exchange,
            "open": p["open"] * k, "high": p["high"] * k, "low": p["low"] * k,
            "close": p["raw_close"], "adj_close": p["close"], "volume": p["volume"],
            "value_vnd": p_value, "source": "cafef",
        }
    )

    # ---- gap fill: sessions VNDirect has but CafeF lacks, inside/after CafeF's coverage ----
    gap_rows = 0
    gap_skipped = 0
    if not fallback.empty:
        if sym.is_index:  # index points have no adjustment basis: take the close as published
            missing = fallback.loc[~fallback["date"].isin(set(primary["date"]))]
            filled = missing.assign(source=missing["source"].astype(str) + "_gapfill")
        else:
            filled = fill_gaps_from_fallback(primary, fallback)
        new = filled.loc[filled["source"].astype(str).str.endswith("_gapfill")]
        new = new.loc[new["date"] >= canon["date"].min()]
        if not new.empty:
            basis = canon[["date", "close", "adj_close"]].sort_values("date").reset_index(drop=True)
            basis_k = (basis["adj_close"] / basis["close"]).to_numpy()
            bdates = basis["date"].to_numpy()
            rows = []
            for _, g in new.iterrows():
                d = g["date"].to_datetime64()
                i_prev = np.searchsorted(bdates, d) - 1
                i_next = i_prev + 1
                if i_prev < 0:
                    gap_skipped += 1
                    continue
                k_prev = basis_k[i_prev]
                if sym.is_index:
                    k_gap = 1.0
                elif i_next < len(basis_k):
                    k_next = basis_k[i_next]
                    if abs(k_prev / k_next - 1.0) > BASIS_TOL:  # corporate action next to the gap
                        gap_skipped += 1
                        continue
                    k_gap = k_prev
                else:
                    k_gap = k_prev  # trailing session(s) CafeF has not published yet
                # Snap the de-adjusted quotes to the 0.01 (10 VND) grid: the factor carries 2-dp rounding noise.
                raw_close = round(g["close"] / k_gap, 2)
                rows.append(
                    {
                        "date": g["date"], "ticker": sym.ticker, "exchange": sym.exchange,
                        "open": round(g["open"] / k_gap, 2),
                        "high": round(g["high"] / k_gap, 2),
                        "low": round(g["low"] / k_gap, 2),
                        "close": raw_close, "adj_close": g["close"], "volume": g["volume"],
                        # Index close is index points, not thousand VND/share -> never compute close*volume*1000.
                        "value_vnd": 0.0 if sym.is_index else raw_close * g["volume"] * 1000.0,
                        "source": "vndirect_gapfill",
                    }
                )
            if rows:
                gap_rows = len(rows)
                canon = pd.concat([canon, pd.DataFrame(rows)], ignore_index=True)
    stats["gapfill_rows"] = gap_rows
    stats["gapfill_skipped_basis_mismatch"] = gap_skipped
    return canon.sort_values("date").reset_index(drop=True), stats


# ------------------------------------------------------------------------------------------ validate
def validate_rows(
    df: pd.DataFrame, start: datetime, end: datetime, is_index: bool = False
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, int]]:
    """Round, repair no-trade sessions, and quarantine structurally invalid rows."""
    counts: Dict[str, int] = {}
    if df.empty:
        return df, df.assign(reason=pd.Series(dtype=str)), counts
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    df = df.loc[(df["date"] >= pd.Timestamp(start)) & (df["date"] <= pd.Timestamp(end))]
    df = df.drop_duplicates(subset=["date"], keep="first").sort_values("date").reset_index(drop=True)
    for c in ("open", "high", "low", "close", "adj_close", "volume", "value_vnd"):
        df[c] = pd.to_numeric(df[c], errors="coerce")

    # No-trade sessions: CafeF reports O/H/L = 0 with the reference price as close. The session is real
    # (it carries the illiquidity signal), so pin O/H/L to the close instead of discarding it.
    notrade = (df["volume"].fillna(0) <= 0) & (df[["open", "high", "low"]].fillna(0) <= 0).any(axis=1) & (df["close"] > 0)
    counts["notrade_ohl_pinned_to_close"] = int(notrade.sum())
    for c in ("open", "high", "low"):
        df.loc[notrade, c] = df.loc[notrade, "close"]

    for c in ("open", "high", "low", "close"):
        df[c] = df[c].round(3)
    df["adj_close"] = df["adj_close"].round(4)
    df["volume"] = df["volume"].round(0)
    df["value_vnd"] = df["value_vnd"].round(0)

    reasons = pd.Series("", index=df.index, dtype=object)

    def flag(mask: pd.Series, reason: str) -> None:
        mask = mask.fillna(True) & (reasons == "")
        reasons.loc[mask] = reason
        counts[reason] = int(mask.sum())

    num = df[["open", "high", "low", "close", "adj_close", "volume", "value_vnd"]]
    flag(~np.isfinite(num).all(axis=1), "non_finite_value")
    flag((df["close"] <= 0) | (df["adj_close"] <= 0), "non_positive_close")
    flag(df["volume"] < 0, "negative_volume")
    flag(df["value_vnd"] < 0, "negative_value")
    flag(df["date"].dt.day_of_week >= 5, "weekend_session")
    lo_oc = df[["open", "close"]].min(axis=1)
    hi_oc = df[["open", "close"]].max(axis=1)
    flag(
        (df["low"] > lo_oc + RAW_TOL) | (hi_oc > df["high"] + RAW_TOL) | (df["low"] <= 0),
        "ohlc_envelope_violation",
    )
    if is_index:
        # Catch unit/scale errors on index turnover (e.g. index_points * volume * 1000 -> ~10-70x median);
        # value_vnd == 0 is allowed when the upstream source omits exchange turnover.
        pos_val = df["value_vnd"].where((reasons == "") & (df["value_vnd"] > 0))
        trailing_med = pos_val.shift(1).rolling(INDEX_VALUE_WINDOW, min_periods=INDEX_VALUE_MIN_PRIOR).median()
        ratio = df["value_vnd"] / trailing_med
        absurd = (df["value_vnd"] > 0) & trailing_med.notna() & (
            (ratio > INDEX_VALUE_MAX_RATIO) | (ratio < INDEX_VALUE_MIN_RATIO)
        )
        flag(absurd, "index_value_outlier")

    bad = reasons != ""
    quarantine = df.loc[bad].assign(reason=reasons[bad])
    clean = df.loc[~bad]
    counts = {k: v for k, v in counts.items() if v}
    return clean, quarantine, counts


def band_audit(df: pd.DataFrame, band: float) -> Dict[str, int]:
    """Count sessions per year whose RAW close-to-close move exceeds the exchange band (ex-dates excluded).

    Breaches are expected (a) before a UPCoM/HNX -> HOSE transfer and (b) on listing days. They are reported,
    not deleted - the data is real; the static `exchange` label is the current listing venue.
    """
    s = df.sort_values("date")
    k = s["adj_close"] / s["close"]
    same_basis = (k / k.shift(1) - 1.0).abs() <= BASIS_TOL
    raw_ret = s["close"] / s["close"].shift(1) - 1.0
    breach = same_basis & (raw_ret.abs() > band + 0.005)
    years = s.loc[breach, "date"].dt.year.value_counts().sort_index()
    return {str(y): int(n) for y, n in years.items()}


# ------------------------------------------------------------------------------------------------ run
def _only_sessions(sym: Symbol, raw: pd.DataFrame) -> pd.DataFrame:
    """Raw pull without the placeholder quotes of days on which `sym` had no session (`config/venue_changes.yml`)."""
    if raw.empty:
        return raw
    keep = point_in_time_rows(raw.assign(ticker=sym.ticker), exchange=sym.exchange).index
    return raw.loc[keep]


def process_symbol(
    sym: Symbol,
    p: pd.DataFrame,
    f: pd.DataFrame,
    start: datetime,
    end: datetime,
    index_referee: Optional[pd.Series] = None,
    index_max_move: float = 0.08,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]:
    """Normalize + validate one symbol's raw pulls; re-source defective CafeF sessions from VNDirect.

    Returns (clean canonical rows, quarantined rows, stats). Shared by the full crawl and the
    incremental daily refresh (ingestion/update_ohlcv_incremental.py) so both apply identical rules.
    """
    p, f = _only_sessions(sym, p), _only_sessions(sym, f)
    rejected_index = pd.DataFrame()
    if sym.is_index and not p.empty:
        p, f, rejected_index = reconcile_index_closes(
            p, f, index_referee if index_referee is not None else pd.Series(dtype=float), index_max_move
        )
    canon, stats = normalize_symbol(sym, p, f)
    clean, quar, qcounts = validate_rows(canon, start, end, is_index=sym.is_index)
    bad_primary = quar.loc[quar["source"] == "cafef", "date"] if not quar.empty else pd.Series(dtype="datetime64[ns]")
    if not bad_primary.empty and not f.empty:
        # Repair pass: drop the defective CafeF sessions and let the basis-checked VNDirect gap-fill
        # re-source them. Sessions that still fail stay quarantined.
        p2 = p.loc[~pd.to_datetime(p["date"]).dt.normalize().isin(set(bad_primary))]
        canon2, stats2 = normalize_symbol(sym, p2, f)
        clean2, quar2, qcounts2 = validate_rows(canon2, start, end, is_index=sym.is_index)
        repaired = int(clean2["date"].isin(set(bad_primary)).sum())
        stats2.update({k: v for k, v in stats.items() if k.startswith("cafef_vs") or k == "overlap_sessions"})
        stats2["cafef_rows"] = stats["cafef_rows"]
        canon, stats, clean = canon2, stats2, clean2
        # Keep every rejected row for audit; `repaired_from_fallback` marks sessions re-sourced from VNDirect.
        quar = pd.concat([quar, quar2], ignore_index=True).drop_duplicates(subset=["date", "source"])
        quar["repaired_from_fallback"] = quar["date"].isin(set(clean2["date"]))
        qcounts = {"primary_rows_rejected": qcounts, "after_fallback_repair": qcounts2}
        stats["primary_rows_repaired_from_vndirect"] = repaired
    if not rejected_index.empty:
        bad_rows, _ = normalize_symbol(sym, rejected_index, pd.DataFrame())
        bad_rows = bad_rows.assign(
            reason=bad_rows["date"].map(
                dict(zip(pd.to_datetime(rejected_index["date"]).dt.normalize(), rejected_index["reason"]))
            ),
            repaired_from_fallback=bad_rows["date"].isin(set(clean["date"])),
        )
        quar = pd.concat([quar, bad_rows], ignore_index=True) if not quar.empty else bad_rows
        stats["index_rows_rejected"] = {
            d.strftime("%Y-%m-%d"): r for d, r in zip(bad_rows["date"], bad_rows["reason"])
        }
        for row in bad_rows.itertuples():
            print(
                f"::warning::{sym.ticker} {row.date:%Y-%m-%d}: CafeF close {row.close} rejected ({row.reason}); "
                f"{'VNDirect used, confirmed by Entrade' if row.repaired_from_fallback else 'session left out'}",
                flush=True,
            )
    clean = point_in_time_rows(clean)
    stats.update(
        {
            "exchange": sym.exchange if clean.empty else str(clean.sort_values("date")["exchange"].iloc[-1]),
            "index_group": sym.index_group,
            "valid_sessions": int(len(clean)),
            "quarantined": qcounts,
        }
    )
    return clean, quar, stats


def run_crawl(
    start: datetime,
    end: datetime,
    output_path: Path,
    workers: int = 4,
    max_rps: float = 5.0,
    use_cache: bool = False,
    only: Optional[List[str]] = None,
) -> Dict[str, Any]:
    universe_cfg = load_universe_config()
    risk_cfg = load_risk_config()
    bands = {str(k).upper(): float(v) for k, v in risk_cfg.get("price_bands", {}).items()}
    exp = universe_cfg.get("expanded_universe", {})
    min_sessions = int(exp.get("min_valid_sessions", 250))

    symbols = build_symbol_list(universe_cfg)
    index_limits = index_move_limits(universe_cfg, risk_cfg)
    if only:
        wanted = {t.upper() for t in only}
        symbols = [s for s in symbols if s.ticker in wanted]
    BRONZE_CACHE_DIR.mkdir(parents=True, exist_ok=True)

    limiter = RateLimiter(max_rps)
    local = threading.local()
    raw: Dict[str, Tuple[pd.DataFrame, pd.DataFrame]] = {}

    def task(sym: Symbol) -> Tuple[str, pd.DataFrame, pd.DataFrame]:
        cp, vp = _cache_paths(sym.ticker)
        if use_cache and cp.exists() and vp.exists():
            return sym.ticker, _read_cache(cp), _read_cache(vp)
        p, f = fetch_symbol_raw(sym, start, end, limiter, local)
        p.to_csv(cp, index=False)
        f.to_csv(vp, index=False)
        return sym.ticker, p, f

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(task, s): s for s in symbols}
        for i, fut in enumerate(as_completed(futures), 1):
            sym = futures[fut]
            try:
                ticker, p, f = fut.result()
                raw[ticker] = (p, f)
                print(f"[{i:3d}/{len(symbols)}] {ticker:9s} cafef={len(p):5d} vndirect={len(f):5d}", flush=True)
            except Exception as exc:  # network failure on both retries -> logged, never fabricated
                raw[sym.ticker] = (pd.DataFrame(), pd.DataFrame())
                print(f"[{i:3d}/{len(symbols)}] {sym.ticker:9s} FETCH ERROR: {exc!r}", flush=True)

    frames: List[pd.DataFrame] = []
    quarantines: List[pd.DataFrame] = []
    per_ticker: Dict[str, Any] = {}
    dropped: Dict[str, str] = {}
    for sym in symbols:
        p, f = raw.get(sym.ticker, (pd.DataFrame(), pd.DataFrame()))
        clean, quar, stats = process_symbol(
            sym, p, f, start, end, fetch_index_referee(sym, start, end),
            index_limits.get(sym.ticker, 0.08),
        )
        canon = clean if not clean.empty else quar
        if not quar.empty:
            quarantines.append(quar)
        if len(clean) < min_sessions:
            reason = "no data from either source" if canon.empty else f"only {len(clean)} valid sessions < {min_sessions}"
            dropped[sym.ticker] = reason
            stats["dropped"] = reason
            per_ticker[sym.ticker] = stats
            continue
        stats["first_date"] = clean["date"].min().strftime("%Y-%m-%d")
        stats["last_date"] = clean["date"].max().strftime("%Y-%m-%d")
        stats["zero_volume_sessions"] = int((clean["volume"] <= 0).sum())
        if not sym.is_index:
            stats["band_breaches_by_year"] = band_audit(clean, bands.get(sym.exchange.upper(), 0.07))
        per_ticker[sym.ticker] = stats
        frames.append(clean)

    if not frames:
        raise RuntimeError("Crawl produced no valid symbols; refusing to overwrite the dataset.")

    out = pd.concat(frames, ignore_index=True)[OUTPUT_COLUMNS]
    out["volume"] = out["volume"].astype("int64")
    out["value_vnd"] = out["value_vnd"].astype("int64")
    out = out.sort_values(["ticker", "date"]).reset_index(drop=True)
    out["date"] = out["date"].dt.strftime("%Y-%m-%d")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(output_path, index=False, compression={"method": "gzip", "compresslevel": 9, "mtime": 0})

    quar_path = output_path.with_name("vn_market_ohlcv_quarantine.csv")
    if quarantines:
        q = pd.concat(quarantines, ignore_index=True)
        q["date"] = pd.to_datetime(q["date"]).dt.strftime("%Y-%m-%d")
        q.to_csv(quar_path, index=False)
    elif quar_path.exists():
        quar_path.unlink()

    equities = out.loc[~out["ticker"].isin([s.ticker for s in symbols if s.is_index])]
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_mode": "ohlcv_live",
        "universe_name": exp.get("name", "HOSE_HNX_100"),
        "output_path": output_path.resolve().relative_to(_REPO_ROOT).as_posix()
        if output_path.resolve().is_relative_to(_REPO_ROOT)
        else output_path.name,
        "output_bytes": output_path.stat().st_size,
        "requested_range": [start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")],
        "date_range": [str(out["date"].min()), str(out["date"].max())],
        "rows": int(len(out)),
        "trading_sessions": int(out["date"].nunique()),
        "symbols_requested": len(symbols),
        "symbols_kept": int(out["ticker"].nunique()),
        "equities_kept": int(equities["ticker"].nunique()),
        "equities_by_exchange": equities.groupby("exchange")["ticker"].nunique().to_dict(),
        "rows_by_source": out["source"].value_counts().to_dict(),
        "rows_rejected": int(sum(len(q) for q in quarantines)),
        "rows_repaired_from_vndirect": int(
            sum(int(q["repaired_from_fallback"].sum()) for q in quarantines if "repaired_from_fallback" in q)
        ),
        "dropped_symbols": dropped,
        "crawl_seconds": round(time.monotonic() - t0, 1),
        "units": {"prices": "thousand VND", "volume": "shares (order-matched)", "value_vnd": "VND (order-matched)"},
        "per_ticker": per_ticker,
    }
    audit_path = output_path.with_name("vn_market_ohlcv_audit.json")
    audit_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return summary


def main() -> None:
    from ingestion.update_ohlcv_incremental import last_completed_session_date

    parser = argparse.ArgumentParser(description="Crawl the expanded HOSE+HNX OHLCV universe (ohlcv_live).")
    parser.add_argument("--start", default=None, help="YYYY-MM-DD (default: expanded_universe.start_date)")
    parser.add_argument("--end", default=None, help="YYYY-MM-DD (clamped to last completed session in Asia/Ho_Chi_Minh).")
    parser.add_argument("--output", default=None)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-rps", type=float, default=5.0, help="Global request rate cap across threads.")
    parser.add_argument("--use-cache", action="store_true", help="Reuse data/bronze_ohlcv/expanded raw pulls.")
    parser.add_argument("--only", nargs="*", default=None, help="Restrict to these tickers (debugging).")
    args = parser.parse_args()

    universe_cfg = load_universe_config()
    exp = universe_cfg.get("expanded_universe", {})
    start = datetime.strptime(args.start or str(exp.get("start_date", "2020-01-01")), "%Y-%m-%d")
    cutoff_d = last_completed_session_date(universe_cfg=universe_cfg)
    cutoff_dt = datetime(cutoff_d.year, cutoff_d.month, cutoff_d.day)
    end = min(datetime.strptime(args.end, "%Y-%m-%d"), cutoff_dt) if args.end else cutoff_dt
    output = Path(args.output) if args.output else _REPO_ROOT / str(exp.get("output_path", "data/vn_market_ohlcv.csv.gz"))
    summary = run_crawl(start, end, output, args.workers, args.max_rps, args.use_cache, args.only)
    brief = {k: v for k, v in summary.items() if k != "per_ticker"}
    print(json.dumps(brief, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
