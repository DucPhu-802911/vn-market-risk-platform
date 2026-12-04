"""Unified multi-source ingestion client with fallback and cross-source reconciliation."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from ingestion.sources.cafef import CafeFSource
from ingestion.sources.fallback_api import FallbackAPISource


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


class IngestionClient:
    """Fetches EOD OHLCV with automatic fallback and optional cross-source DQ audit."""

    def __init__(
        self,
        primary: Optional[CafeFSource] = None,
        fallback: Optional[FallbackAPISource] = None,
    ) -> None:
        self.primary = primary or CafeFSource()
        self.fallback = fallback or FallbackAPISource()

    def fetch_ticker(
        self,
        symbol: str,
        start_date: datetime,
        end_date: datetime,
        cross_check: bool = False,
    ) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
        """Fetch OHLCV for `symbol` from primary, falling back if empty; optionally cross-check."""
        dq_events: List[Dict[str, Any]] = []
        primary_df = self.primary.fetch_ohlcv(symbol, start_date, end_date)

        if primary_df.empty:
            fallback_df = self.fallback.fetch_ohlcv(symbol, start_date, end_date)
            return fallback_df, dq_events

        if cross_check:
            fallback_df = self.fallback.fetch_ohlcv(symbol, start_date, end_date)
            dq_events.extend(check_price_discrepancy(primary_df, fallback_df))

        return primary_df, dq_events
