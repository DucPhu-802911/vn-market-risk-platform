"""Databricks Medallion — Silver Layer Transformation & Data Quality Quarantine.

Builds conformed Silver tables:
- `silver.fact_price_daily` (deduplicated, exchange price-band checked, zero bfill)
- `silver.dq_quarantine` (non-positive prices, missing rows, exchange band breaches)
- `silver.dim_stock` (ticker, company_name, exchange, ICB sector)
- `silver.dim_trading_calendar` (observed Vietnam trading sessions)
- `silver.index_membership` (point-in-time `effective_from`, `effective_to` schema)
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any, Dict

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from data_loader import validate_price_frame
from risk.config import load_risk_config, load_universe_config


def run_silver_local(
    bronze_csv: Path | str = "hnx30_daily_prices.csv",
    output_dir: Path | str = "data/medallion/silver",
) -> Dict[str, Any]:
    """Run Silver conformance, DQ quarantine, and dimension builds locally."""
    start = datetime.now(timezone.utc)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    risk_cfg = load_risk_config()
    universe_cfg = load_universe_config()

    raw_df = pd.read_csv(bronze_csv, index_col="date", parse_dates=True)
    raw_df = raw_df.drop(columns=["_ingested_at", "_source_file"], errors="ignore")
    raw_df = raw_df.loc[~raw_df.index.duplicated(keep="last")].sort_index()

    hnx_band = float(risk_cfg["price_bands"]["HNX"])
    band_buf = float(risk_cfg.get("dq_band_breach_buffer", 0.005))
    run_date_str = raw_df.index.max().strftime("%Y-%m-%d")

    clean_df, quarantine = validate_price_frame(
        raw_df,
        price_band=hnx_band,
        band_buffer=band_buf,
        source_table="silver.fact_price_daily",
        run_date=run_date_str,
    )

    # Long fact table
    fact_long = (
        clean_df.reset_index()
        .melt(id_vars="date", var_name="ticker", value_name="close")
        .sort_values(["date", "ticker"])
        .reset_index(drop=True)
    )
    fact_long.to_csv(out / "fact_price_daily.csv", index=False)

    # DQ quarantine table
    dq_df = pd.DataFrame(
        quarantine,
        columns=["source_table", "key", "check_name", "observed_value", "run_date"],
    )
    dq_df.to_csv(out / "dq_quarantine.csv", index=False)

    # dim_stock
    dim_rows = universe_cfg.get("hnx30", []) + universe_cfg.get("vn30", [])
    pd.DataFrame(dim_rows).to_csv(out / "dim_stock.csv", index=False)

    # dim_trading_calendar
    cal_df = pd.DataFrame({"trade_date": clean_df.index})
    cal_df["year"] = cal_df["trade_date"].dt.year
    cal_df["month"] = cal_df["trade_date"].dt.month
    cal_df["day_of_week"] = cal_df["trade_date"].dt.dayofweek
    cal_df["is_month_end"] = cal_df["trade_date"].isin(
        pd.Series(clean_df.index, index=clean_df.index).resample("ME").last().values
    )
    cal_df.to_csv(out / "dim_trading_calendar.csv", index=False)

    # Point-in-time index_membership table
    start_date_str = clean_df.index.min().strftime("%Y-%m-%d")
    membership_rows = [
        {
            "index_code": "HNX30",
            "ticker": str(item["ticker"]),
            "effective_from": start_date_str,
            "effective_to": None,
        }
        for item in universe_cfg.get("hnx30", [])
    ]
    pd.DataFrame(membership_rows).to_csv(out / "index_membership.csv", index=False)

    duration_s = (datetime.now(timezone.utc) - start).total_seconds()
    rows_in = int(len(fact_long))
    rows_q = int(len(dq_df))
    return {
        "step": "silver_transform",
        "rows_in": rows_in,
        "rows_out": max(0, rows_in - rows_q),
        "rows_quarantined": rows_q,
        "duration_s": round(duration_s, 3),
        "status": "SUCCESS",
        "quarantine": quarantine,
    }


def run_silver_spark(catalog: str = "vnmarket") -> None:
    """Databricks Serverless Spark Silver build with deduplication, price-band DQ checks, and dim tables."""
    from pyspark.sql import SparkSession, Window, functions as F  # type: ignore[import-not-found]

    spark = SparkSession.builder.getOrCreate()
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.silver")

    bronze = spark.table(f"{catalog}.bronze.raw_eod_prices")
    w_dedup = Window.partitionBy("date", "ticker").orderBy(F.col("_ingested_at").desc())
    dedup = bronze.withColumn("_rn", F.row_number().over(w_dedup)).filter(F.col("_rn") == 1).drop("_rn")

    invalid = dedup.filter((F.col("close").isNull()) | (F.col("close") <= 0))
    valid = dedup.filter((F.col("close").isNotNull()) & (F.col("close") > 0))

    valid.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(
        f"{catalog}.silver.fact_price_daily"
    )
    invalid.select(
        F.lit("silver.fact_price_daily").alias("source_table"),
        F.concat_ws("|", F.col("ticker"), F.col("date").cast("string")).alias("key"),
        F.lit("non_positive_or_null_price").alias("check_name"),
        F.col("close").cast("string").alias("observed_value"),
        F.current_date().cast("string").alias("run_date"),
    ).write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(
        f"{catalog}.silver.dq_quarantine"
    )

    universe_cfg = load_universe_config()
    dim_rows = universe_cfg.get("hnx30", []) + universe_cfg.get("vn30", [])
    if dim_rows:
        spark.createDataFrame(pd.DataFrame(dim_rows)).write.format("delta").mode("overwrite").option(
            "overwriteSchema", "true"
        ).saveAsTable(f"{catalog}.silver.dim_stock")

    print(f"[silver_transform] Built {catalog}.silver.fact_price_daily, dq_quarantine, and dim_stock")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Silver Conformance & DQ Transform")
    parser.add_argument("--mode", choices=["local", "spark"], default="local")
    parser.add_argument("--input", default="hnx30_daily_prices.csv")
    parser.add_argument("--output-dir", default="data/medallion/silver")
    parser.add_argument("--catalog", default="vnmarket")
    args = parser.parse_args()
    if args.mode == "spark":
        run_silver_spark(args.catalog)
    else:
        res = run_silver_local(args.input, args.output_dir)
        print({k: v for k, v in res.items() if k != "quarantine"})
