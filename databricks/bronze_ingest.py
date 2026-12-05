"""Databricks Medallion — Bronze Layer Ingestion (`bronze.raw_eod_prices`).

Canonical Bronze = long EOD rows ``date, ticker, open, high, low, close, volume, _ingested_at, _source_file``.

Sources (in precedence order, later wins on duplicate ``(date, ticker)``):
1. Historical base: the repository's ``hnx30_daily_prices.csv`` (wide close matrix, 2020+). Always
   included so Gold rolling windows (52W drawdown, 60D beta, ...) have full history even when the
   Volume only holds the current-year partition uploaded by GitHub Actions.
2. Every EOD CSV landed in the Unity Catalog Volume (``/Volumes/vnmarket/bronze/raw``), wide or long.
   DQ side-files (``*_dq_*.csv``) and anything that is not a price file are skipped.

If the Volume is empty or missing (first run), the job bootstraps from the repo CSV alone.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

import pandas as pd

try:
    _SCRIPT = Path(__file__).resolve()
except NameError:  # Databricks Serverless spark_python_task exec()s the file without defining __file__
    _SCRIPT = Path(sys._getframe(0).f_code.co_filename).resolve()
_HERE = _SCRIPT.parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from ohlcv_medallion import iter_ohlcv_files, read_bronze_ohlcv  # noqa: E402
from medallion_common import (  # noqa: E402
    bootstrap_sys_path,
    combine_bronze_frames,
    is_eod_price_frame,
    iter_volume_csvs,
    normalize_to_long_eod,
    to_spark_df,
)

REPO_ROOT = bootstrap_sys_path(str(_SCRIPT))
DEFAULT_BASE_CSV = REPO_ROOT / "hnx30_daily_prices.csv"
# Multi-exchange ohlcv_live dataset committed to the repo (refreshed daily by GitHub Actions).
DEFAULT_OHLCV_GZ = REPO_ROOT / "data" / "vn_market_ohlcv.csv.gz"


def ohlcv_sources(volume_path: Optional[str]) -> List[Path]:
    """Repo OHLCV dataset first, then any landed `vn_market_ohlcv*.csv[.gz]` (later files win)."""
    base = [DEFAULT_OHLCV_GZ] if DEFAULT_OHLCV_GZ.exists() else []
    return base + (iter_ohlcv_files(volume_path) if volume_path else [])


def collect_bronze_frames(
    base_csv: Optional[Path],
    extra_csvs: List[Path],
    ingested_at: str,
) -> Dict[str, Any]:
    """Read, filter and normalize all candidate files into one canonical long Bronze frame."""
    frames: List[pd.DataFrame] = []
    used: List[str] = []
    skipped: List[str] = []

    sources: List[Path] = ([base_csv] if base_csv is not None and base_csv.exists() else []) + list(extra_csvs)
    for fpath in sources:
        if "_dq_" in fpath.name.lower():
            skipped.append(f"{fpath} (dq side-file)")
            continue
        try:
            pdf = pd.read_csv(fpath)
        except Exception as exc:  # noqa: BLE001 — a single corrupt landing file must not kill the DAG
            skipped.append(f"{fpath} (unreadable: {exc})")
            continue
        if not is_eod_price_frame(pdf):
            skipped.append(f"{fpath} (not an EOD price file)")
            continue
        frames.append(normalize_to_long_eod(pdf, source_label=str(fpath), ingested_at=ingested_at))
        used.append(str(fpath))

    combined = combine_bronze_frames(frames)
    return {"frame": combined, "used": used, "skipped": skipped}


def run_bronze_local(
    input_path: Path | str = DEFAULT_BASE_CSV,
    output_dir: Path | str = "data/medallion/bronze",
    landing_dir: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """Local Bronze runner (pandas). Mirrors the Spark path and writes canonical long CSV."""
    start = datetime.now(timezone.utc)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    ingested_at = start.strftime("%Y-%m-%dT%H:%M:%SZ")

    extra = iter_volume_csvs(str(landing_dir)) if landing_dir else []
    result = collect_bronze_frames(Path(input_path), extra, ingested_at)
    combined = result["frame"]
    if combined.empty:
        raise FileNotFoundError(f"No EOD price rows found in '{input_path}' or landing dir '{landing_dir}'.")

    target = out / "bronze_raw_eod_prices.csv"
    combined.to_csv(target, index=False)
    ohlcv = read_bronze_ohlcv(ohlcv_sources(str(landing_dir) if landing_dir else None), ingested_at)
    if not ohlcv.empty:
        ohlcv.to_csv(out / "bronze_raw_ohlcv.csv.gz", index=False)
    duration_s = (datetime.now(timezone.utc) - start).total_seconds()
    return {
        "step": "bronze_ingest",
        "rows_in": int(len(combined)),
        "rows_out": int(len(combined)),
        "rows_quarantined": 0,
        "files_used": len(result["used"]),
        "files_skipped": len(result["skipped"]),
        "ohlcv_rows": int(len(ohlcv)),
        "duration_s": round(duration_s, 3),
        "status": "SUCCESS",
        "output_path": str(target),
    }


def run_bronze_spark(
    volume_path: str = "/Volumes/vnmarket/bronze/raw",
    catalog: str = "vnmarket",
    include_history_base: bool = True,
) -> None:
    """Databricks Serverless Spark Bronze ingestion into a Unity Catalog Delta table."""
    from pyspark.sql import SparkSession  # type: ignore[import-not-found]

    spark = SparkSession.builder.getOrCreate()
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.bronze")
    ingested_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    volume_csvs = iter_volume_csvs(volume_path)
    if not volume_csvs:
        print(f"[bronze_ingest] Volume '{volume_path}' has no CSV files yet — bootstrapping from repo history only.")
    base = DEFAULT_BASE_CSV if include_history_base or not volume_csvs else None
    if base is not None and not base.exists():
        print(f"[bronze_ingest] WARNING: history base '{base}' not found (REPO_ROOT={REPO_ROOT}).")

    result = collect_bronze_frames(base, volume_csvs, ingested_at)
    for s in result["skipped"]:
        print(f"[bronze_ingest] skipped {s}")
    combined = result["frame"]
    if combined.empty:
        raise FileNotFoundError(
            f"No EOD price rows found in Volume '{volume_path}' and history base '{DEFAULT_BASE_CSV}'."
        )

    spark_df = to_spark_df(spark, combined)
    (
        spark_df.write.format("delta")
        .mode("overwrite")
        .option("overwriteSchema", "true")
        .saveAsTable(f"{catalog}.bronze.raw_eod_prices")
    )
    print(
        f"[bronze_ingest] Wrote {len(combined):,} canonical rows from {len(result['used'])} file(s) "
        f"to {catalog}.bronze.raw_eod_prices"
    )

    # ohlcv_live: full OHLCV + adj_close + exchange for the HOSE + HNX universe and 3 indices.
    ohlcv_files = ohlcv_sources(volume_path)
    ohlcv = read_bronze_ohlcv(ohlcv_files, ingested_at)
    if ohlcv.empty:
        print(f"[bronze_ingest] No OHLCV dataset found ({DEFAULT_OHLCV_GZ}); skipping {catalog}.bronze.raw_ohlcv")
        return
    (
        to_spark_df(spark, ohlcv)
        .write.format("delta")
        .mode("overwrite")
        .option("overwriteSchema", "true")
        .saveAsTable(f"{catalog}.bronze.raw_ohlcv")
    )
    print(
        f"[bronze_ingest] Wrote {len(ohlcv):,} OHLCV rows ({ohlcv['ticker'].nunique()} symbols) from "
        f"{len(ohlcv_files)} file(s) to {catalog}.bronze.raw_ohlcv"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Bronze EOD Ingestion")
    parser.add_argument("--mode", choices=["local", "spark"], default="local")
    parser.add_argument("--input", default=str(DEFAULT_BASE_CSV))
    parser.add_argument("--landing-dir", default=None, help="Local stand-in for the Volume (e.g. data/bronze_ohlcv).")
    parser.add_argument("--output-dir", default="data/medallion/bronze")
    parser.add_argument("--volume-path", default="/Volumes/vnmarket/bronze/raw")
    parser.add_argument("--catalog", default="vnmarket")
    parser.add_argument("--no-history-base", action="store_true", help="Spark mode: ingest Volume files only.")
    args = parser.parse_args()
    if args.mode == "spark":
        run_bronze_spark(args.volume_path, args.catalog, include_history_base=not args.no_history_base)
    else:
        print(run_bronze_local(args.input, args.output_dir, landing_dir=args.landing_dir))
