"""Unified multi-source ingestion client with fallback and cross-source reconciliation."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from ingestion.sources.cafef import CafeFSource
from ingestion.sources.fallback_api import FallbackAPISource


# Index codes in hnx30_daily_prices.csv -> symbol each upstream source expects.
BENCHMARK_SOURCE_SYMBOLS: Dict[str, Dict[str, str]] = {
    "HNXINDEX": {"primary": "HNX-INDEX", "fallback": "HNX"},
    "VNINDEX": {"primary": "VNINDEX", "fallback": "VNINDEX"},
}


def check_price_discrepancy(
    primary_df: pd.DataFrame,
    secondary_df: pd.DataFrame,
    max_rel_diff: float = 0.01,
) -> List[Dict[str, Any]]:
    """Cross-check primary vs fallback adjusted closes and flag discrepancies > `max_rel_diff`."""
    if primary_df.empty or secondary_df.empty:
        return []

    merged = pd.merge(
        primary_df[["date", "ticker", "close"]],
        secondary_df[["date", "ticker", "close"]],
        on=["date", "ticker"],
        suffixes=("_primary", "_secondary"),
    )
    if merged.empty:
        return []

    discrepancies: List[Dict[str, Any]] = []
    for _, row in merged.iterrows():
        p1 = float(row["close_primary"])
        p2 = float(row["close_secondary"])
        if p1 <= 0 or p2 <= 0:
            continue
        rel_diff = abs(p1 - p2) / max(p1, p2)
        if rel_diff > max_rel_diff:
            discrepancies.append(
                {
                    "source_table": "bronze.cross_source_reconciliation",
                    "key": f"{row['ticker']}|{pd.Timestamp(row['date']).strftime('%Y-%m-%d')}",
                    "check_name": "cross_source_price_discrepancy",
                    "observed_value": f"primary={p1:.2f}, fallback={p2:.2f} (diff={rel_diff * 100:.2f}%)",
                    "run_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                }
            )
    return discrepancies


def fill_gaps_from_fallback(
    primary_df: pd.DataFrame,
    fallback_df: pd.DataFrame,
    window: int = 5,
    min_prior: int = 3,
    tolerance: float = 0.02,
) -> pd.DataFrame:
    """Add fallback rows for sessions the primary feed is missing, rebased onto the primary's basis.

    For each missing date the rebase factor is the median `primary / fallback` close ratio over the
    last `window` shared sessions strictly BEFORE that date (causal: no future data). The gap row is
    skipped when fewer than `min_prior` such sessions exist or the ratios disagree by > `tolerance`
    (e.g. a corporate-action ex-date in between), so a mismatched level is never spliced in.
    Filled rows are tagged `source = "<fallback>_gapfill"` for auditability.
    """
    if primary_df.empty or fallback_df.empty:
        return primary_df
    p = primary_df.assign(date=pd.to_datetime(primary_df["date"]).dt.normalize())
    f_all = fallback_df.assign(date=pd.to_datetime(fallback_df["date"]).dt.normalize())
    f = f_all.loc[(f_all["close"] > 0) & ~f_all["date"].isin(set(p["date"]))]
    if f.empty:
        return primary_df

    shared = pd.merge(p[["date", "close"]], f_all[["date", "close"]], on="date", suffixes=("_p", "_f"))
    shared = shared.loc[(shared["close_p"] > 0) & (shared["close_f"] > 0)].sort_values("date")
    ratios = (shared["close_p"] / shared["close_f"]).to_numpy(dtype=float)
    dates = shared["date"].to_numpy()

    price_cols = [c for c in ("open", "high", "low", "close") if c in f.columns]  # raw_close stays raw
    fills = []
    for _, row in f.sort_values("date").iterrows():
        prior = ratios[dates < row["date"].to_datetime64()][-window:]
        if len(prior) < min_prior:
            continue
        factor = float(np.median(prior))
        if np.any(np.abs(prior / factor - 1.0) > tolerance):
            continue
        new = row.copy()
        for c in price_cols:
            new[c] = row[c] * factor
        new["source"] = f"{row.get('source', 'fallback')}_gapfill"
        fills.append(new)

    if not fills:
        return primary_df
    out = pd.concat([p, pd.DataFrame(fills)], ignore_index=True)
    return out.sort_values("date").reset_index(drop=True)


class IngestionClient:
    """Fetches EOD OHLCV with automatic fallback and optional cross-source DQ audit."""

    def __init__(
        self,
        primary: Optional[CafeFSource] = None,
        fallback: Optional[FallbackAPISource] = None,
    ) -> None:
        self.primary = primary or CafeFSource()
        self.fallback = fallback or FallbackAPISource()

    def fetch_benchmark(
        self,
        code: str,
        start_date: datetime,
        end_date: datetime,
        cross_check: bool = False,
        gap_fill: bool = True,
    ) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
        """Fetch an index (e.g. HNXINDEX) using each source's own symbol, relabelled to `code`."""
        aliases = BENCHMARK_SOURCE_SYMBOLS.get(code.upper(), {"primary": code, "fallback": code})
        df, dq = self._fetch(aliases["primary"], aliases["fallback"], start_date, end_date, cross_check, gap_fill)
        if df.empty:
            return df, dq
        # An index has no single matched value comparable to close * volume.
        value = df["value_vnd"].where(df["source"] == "cafef", 0.0) if "source" in df else 0.0
        return df.assign(ticker=code.upper(), value_vnd=value), dq

    def fetch_ticker(
        self,
        symbol: str,
        start_date: datetime,
        end_date: datetime,
        cross_check: bool = False,
        gap_fill: bool = True,
    ) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
        """Fetch OHLCV for `symbol` from primary, falling back if empty; optionally cross-check.

        With `gap_fill`, sessions missing from the primary feed (CafeF has occasional whole-day holes)
        are filled from the fallback, rebased causally onto the primary's adjustment basis.
        """
        return self._fetch(symbol, symbol, start_date, end_date, cross_check, gap_fill)

    def _fetch(
        self,
        primary_symbol: str,
        fallback_symbol: str,
        start_date: datetime,
        end_date: datetime,
        cross_check: bool,
        gap_fill: bool,
    ) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
        dq_events: List[Dict[str, Any]] = []
        primary_df = self.primary.fetch_ohlcv(primary_symbol, start_date, end_date)

        if primary_df.empty:
            return self.fallback.fetch_ohlcv(fallback_symbol, start_date, end_date), dq_events

        if cross_check or gap_fill:
            fallback_df = self.fallback.fetch_ohlcv(fallback_symbol, start_date, end_date)
            if not fallback_df.empty:
                fallback_df = fallback_df.assign(ticker=primary_df["ticker"].iloc[0])
            if cross_check:
                dq_events.extend(check_price_discrepancy(primary_df, fallback_df))
            if gap_fill:
                primary_df = fill_gaps_from_fallback(primary_df, fallback_df)

        return primary_df, dq_events
