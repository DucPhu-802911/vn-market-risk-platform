"""Databricks Medallion — Bronze Layer Ingestion (`bronze.raw_eod_prices`).

Reads landed CSV/Parquet EOD files from Unity Catalog Volume (`/Volumes/vnmarket/bronze/raw`)
or falls back to the repository's bundled `hnx30_daily_prices.csv` on first bootstrap,
normalizes both wide (`date, BVS, CAP, ...`) and long (`date, ticker, close, ...`) CSV layouts
into canonical long EOD rows, and writes immutable Bronze Delta tables with ingest metadata.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any, Dict, List

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _normalize_to_long_eod(df: pd.DataFrame, source_label: str, ingested_at: str) -> pd.DataFrame:
    """Convert either wide price matrix (`date, BVS, ...`) or long OHLCV CSV into canonical long EOD rows."""
    cols_lower = {c.lower(): c for c in df.columns}
    if "ticker" in cols_lower and "close" in cols_lower:
        out = pd.DataFrame(
            {
                "date": pd.to_datetime(df[cols_lower["date"]]).dt.strftime("%Y-%m-%d"),
                "ticker": df[cols_lower["ticker"]].astype(str).str.upper(),
                "open": pd.to_numeric(df[cols_lower["open"]], errors="coerce") if "open" in cols_lower else pd.NA,
                "high": pd.to_numeric(df[cols_lower["high"]], errors="coerce") if "high" in cols_lower else pd.NA,
                "low": pd.to_numeric(df[cols_lower["low"]], errors="coerce") if "low" in cols_lower else pd.NA,
                "close": pd.to_numeric(df[cols_lower["close"]], errors="coerce"),
                "volume": pd.to_numeric(df[cols_lower["volume"]], errors="coerce") if "volume" in cols_lower else pd.NA,
            }
        )
    else:
        date_col = cols_lower.get("date", df.columns[0])
        value_cols = [c for c in df.columns if c != date_col and not str(c).startswith("_") and not str(c).startswith("Unnamed")]
        melted = df.melt(id_vars=[date_col], value_vars=value_cols, var_name="ticker", value_name="close")
        out = pd.DataFrame(
            {
                "date": pd.to_datetime(melted[date_col]).dt.strftime("%Y-%m-%d"),
                "ticker": melted["ticker"].astype(str).str.upper(),
                "open": pd.NA,
                "high": pd.NA,
                "low": pd.NA,
                "close": pd.to_numeric(melted["close"], errors="coerce"),
                "volume": pd.NA,
            }
        )
    out["_ingested_at"] = ingested_at
    out["_source_file"] = source_label
    return out


def run_bronze_local(
    input_path: Path | str = "hnx30_daily_prices.csv",
    output_dir: Path | str = "data/medallion/bronze",
) -> Dict[str, Any]:
    """Local Bronze layer runner (pandas fallback when running outside Databricks)."""
    start = datetime.now(timezone.utc)
    src = Path(input_path)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(src)
    ingested_at = start.strftime("%Y-%m-%dT%H:%M:%SZ")
    df["_ingested_at"] = ingested_at
    df["_source_file"] = src.name

    target = out / "bronze_raw_eod_prices.csv"
    df.to_csv(target, index=False)
    duration_s = (datetime.now(timezone.utc) - start).total_seconds()
    return {
        "step": "bronze_ingest",
        "rows_in": int(len(df)),
        "rows_out": int(len(df)),
        "rows_quarantined": 0,
        "duration_s": round(duration_s, 3),
        "status": "SUCCESS",
        "output_path": str(target),
    }


def run_bronze_spark(
    volume_path: str = "/Volumes/vnmarket/bronze/raw",
    catalog: str = "vnmarket",
) -> None:
    """Databricks Serverless Spark Bronze ingestion into Unity Catalog Delta table.

    Reads all CSV files from `volume_path` when present; if the Volume is empty on
    first run, automatically bootstraps from the repository's `hnx30_daily_prices.csv`
    so the Serverless DAG succeeds end-to-end out of the box.
    """
    from pyspark.sql import SparkSession  # type: ignore[import-not-found]
    from pyspark.sql.types import DoubleType, StringType, StructField, StructType  # type: ignore[import-not-found]

    spark = SparkSession.builder.getOrCreate()
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.bronze")
    ingested_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    vol_dir = Path(volume_path)
    csv_files: List[Path] = []
    if vol_dir.exists() and vol_dir.is_dir():
        csv_files = sorted(vol_dir.rglob("*.csv"))

    if not csv_files:
        fallback_csv = REPO_ROOT / "hnx30_daily_prices.csv"
        if not fallback_csv.exists():
            raise FileNotFoundError(
                f"No CSV files found in Unity Catalog Volume '{volume_path}' and fallback '{fallback_csv}' is missing."
            )
        print(f"[bronze_ingest] Volume '{volume_path}' has no CSV files yet — bootstrapping from repo '{fallback_csv.name}'.")
        csv_files = [fallback_csv]

    frames: List[pd.DataFrame] = []
    for fpath in csv_files:
        pdf = pd.read_csv(fpath)
        frames.append(_normalize_to_long_eod(pdf, source_label=str(fpath), ingested_at=ingested_at))

    combined = pd.concat(frames, ignore_index=True)
    for col in ["open", "high", "low", "close", "volume"]:
        combined[col] = pd.to_numeric(combined[col], errors="coerce").astype("float64")

    schema = StructType(
        [
            StructField("date", StringType(), True),
            StructField("ticker", StringType(), True),
            StructField("open", DoubleType(), True),
            StructField("high", DoubleType(), True),
            StructField("low", DoubleType(), True),
            StructField("close", DoubleType(), True),
            StructField("volume", DoubleType(), True),
            StructField("_ingested_at", StringType(), True),
            StructField("_source_file", StringType(), True),
        ]
    )
    spark_df = spark.createDataFrame(combined, schema=schema)
    (
        spark_df.write.format("delta")
        .mode("overwrite")
        .option("overwriteSchema", "true")
        .saveAsTable(f"{catalog}.bronze.raw_eod_prices")
    )
    print(f"[bronze_ingest] Wrote {len(combined):,} canonical rows to {catalog}.bronze.raw_eod_prices")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Bronze EOD Ingestion")
    parser.add_argument("--mode", choices=["local", "spark"], default="local")
    parser.add_argument("--input", default="hnx30_daily_prices.csv")
    parser.add_argument("--output-dir", default="data/medallion/bronze")
    parser.add_argument("--volume-path", default="/Volumes/vnmarket/bronze/raw")
    parser.add_argument("--catalog", default="vnmarket")
    args = parser.parse_args()
    if args.mode == "spark":
        run_bronze_spark(args.volume_path, args.catalog)
    else:
        print(run_bronze_local(args.input, args.output_dir))
