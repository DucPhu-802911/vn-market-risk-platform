"""Chunked-by-year historical OHLCV backfill utility for HNX30 and VN30 universes."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import List

import pandas as pd

# Allow `python ingestion/backfill.py` (GitHub Actions) as well as `python -m ingestion.backfill`.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ingestion.client import IngestionClient
from risk.config import load_universe_config


def run_backfill(
    start_year: int,
    end_year: int,
    universe: str = "hnx30",
    output_dir: Path | str = "data/bronze_ohlcv",
    cross_check: bool = False,
    include_benchmark: bool = True,
) -> Path:
    """Backfill daily OHLCV chunked by calendar year and write Parquet/CSV partitions."""
    universe_cfg = load_universe_config()
    tickers = [str(item["ticker"]) for item in universe_cfg.get(universe.lower(), [])]
    if not tickers:
        raise ValueError(f"No tickers configured for universe '{universe}'")

    benchmark = (
        str(universe_cfg.get("benchmark_index", "HNXINDEX")) if universe.lower() == "hnx30" else "VNINDEX"
    )

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    client = IngestionClient()

    for year in range(start_year, end_year + 1):
        start_dt = datetime(year, 1, 1)
        end_dt = min(datetime(year, 12, 31), datetime.now(timezone.utc).replace(tzinfo=None))
        year_frames: List[pd.DataFrame] = []
        dq_rows = []

        for ticker in tickers:
            df_t, dq_t = client.fetch_ticker(ticker, start_dt, end_dt, cross_check=cross_check)
            dq_rows.extend(dq_t)
            if not df_t.empty:
                year_frames.append(df_t)

        # The benchmark column is required by ingestion/merge_eod.py before any new date is appended.
        if include_benchmark:
            df_b, dq_b = client.fetch_benchmark(benchmark, start_dt, end_dt, cross_check=cross_check)
            dq_rows.extend(dq_b)
            if not df_b.empty:
                year_frames.append(df_b)

        if year_frames:
            year_df = pd.concat(year_frames, ignore_index=True).sort_values(["date", "ticker"])
            year_file = out_path / f"{universe.lower()}_ohlcv_{year}.csv"
            year_df.to_csv(year_file, index=False)

        if dq_rows:
            dq_file = out_path / f"{universe.lower()}_dq_{year}.csv"
            pd.DataFrame(dq_rows).to_csv(dq_file, index=False)

    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Chunked-by-year EOD OHLCV backfill.")
    parser.add_argument("--start-year", type=int, default=2020)
    parser.add_argument("--end-year", type=int, default=datetime.now(timezone.utc).year)
    parser.add_argument("--universe", type=str, default="hnx30", choices=["hnx30", "vn30"])
    parser.add_argument("--output-dir", type=str, default="data/bronze_ohlcv")
    parser.add_argument("--cross-check", action="store_true")
    parser.add_argument("--no-benchmark", action="store_true", help="Skip fetching the benchmark index.")
    args = parser.parse_args()
    run_backfill(
        start_year=args.start_year,
        end_year=args.end_year,
        universe=args.universe,
        output_dir=args.output_dir,
        cross_check=args.cross_check,
        include_benchmark=not args.no_benchmark,
    )


if __name__ == "__main__":
    main()
