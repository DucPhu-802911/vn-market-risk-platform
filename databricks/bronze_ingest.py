"""Databricks Medallion — Bronze Layer Ingestion (`bronze.raw_eod_prices`).

Reads landed CSV/Parquet EOD files from Unity Catalog Volume (`/Volumes/vn_market_risk/bronze/raw_eod`)
or local fallback CSV and writes immutable Bronze Delta tables with ingest metadata (`_ingested_at`, `_source_file`).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any

import pandas as pd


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
    volume_path: str = "/Volumes/vn_market_risk/bronze/raw_eod",
    catalog: str = "vn_market_risk",
) -> None:
    """Databricks Serverless Spark Bronze ingestion into Unity Catalog Delta table."""
    from pyspark.sql import SparkSession, functions as F  # type: ignore[import-not-found]

    spark = SparkSession.builder.getOrCreate()
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.bronze")
    raw_df = (
        spark.read.option("header", "true")
        .option("inferSchema", "true")
        .csv(f"{volume_path}/*.csv")
        .withColumn("_ingested_at", F.current_timestamp())
        .withColumn("_source_file", F.col("_metadata.file_path"))
    )
    (
        raw_df.write.format("delta")
        .mode("append")
        .option("mergeSchema", "true")
        .saveAsTable(f"{catalog}.bronze.raw_eod_prices")
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Bronze EOD Ingestion")
    parser.add_argument("--mode", choices=["local", "spark"], default="local")
    parser.add_argument("--input", default="hnx30_daily_prices.csv")
    parser.add_argument("--output-dir", default="data/medallion/bronze")
    parser.add_argument("--volume-path", default="/Volumes/vn_market_risk/bronze/raw_eod")
    parser.add_argument("--catalog", default="vn_market_risk")
    args = parser.parse_args()
    if args.mode == "spark":
        run_bronze_spark(args.volume_path, args.catalog)
    else:
        print(run_bronze_local(args.input, args.output_dir))
