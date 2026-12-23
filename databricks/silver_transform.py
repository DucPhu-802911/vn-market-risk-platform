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
from typing import Any, Dict, Optional

import pandas as pd

try:
    _SCRIPT = Path(__file__).resolve()
except NameError:  # Databricks Serverless spark_python_task exec()s the file without defining __file__
    _SCRIPT = Path(sys._getframe(0).f_code.co_filename).resolve()
_HERE = _SCRIPT.parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from medallion_common import bootstrap_sys_path, first_existing, read_price_matrix, to_spark_df  # noqa: E402
from ohlcv_medallion import dim_stock_rows, silver_ohlcv  # noqa: E402

REPO_ROOT = bootstrap_sys_path(str(_SCRIPT))

from data_loader import validate_price_frame  # noqa: E402
from risk.config import load_risk_config, load_universe_config  # noqa: E402
from utils import MONTH_END_FREQ  # noqa: E402

DEFAULT_BRONZE_LOCAL = Path("data/medallion/bronze/bronze_raw_eod_prices.csv")


def resolve_local_input(explicit: Optional[str]) -> Path:
    """Explicit `--input`, else the local Bronze output, else the repo history CSV."""
    if explicit:
        return Path(explicit)
    found = first_existing([DEFAULT_BRONZE_LOCAL, REPO_ROOT / "hnx30_daily_prices.csv"])
    if found is None:
        raise FileNotFoundError("No Bronze output or hnx30_daily_prices.csv found; run bronze_ingest.py first.")
    return found


def build_index_membership(universe_cfg: Dict[str, Any], start_date_str: str) -> pd.DataFrame:
    rows = [
        {"index_code": "HNX30", "ticker": str(item["ticker"]), "effective_from": start_date_str, "effective_to": None}
        for item in universe_cfg.get("hnx30", [])
    ]
    return pd.DataFrame(rows, columns=["index_code", "ticker", "effective_from", "effective_to"])


def build_trading_calendar(trade_dates: pd.DatetimeIndex) -> pd.DataFrame:
    idx = pd.DatetimeIndex(sorted(set(pd.to_datetime(trade_dates))))
    cal_df = pd.DataFrame({"trade_date": idx})
    cal_df["year"] = cal_df["trade_date"].dt.year
    cal_df["month"] = cal_df["trade_date"].dt.month
    cal_df["day_of_week"] = cal_df["trade_date"].dt.day_of_week
    month_ends = pd.Series(idx, index=idx).resample(MONTH_END_FREQ).last().dropna().values
    cal_df["is_month_end"] = cal_df["trade_date"].isin(month_ends)
    return cal_df


def run_silver_local(
    bronze_csv: Path | str | None = None,
    output_dir: Path | str = "data/medallion/silver",
) -> Dict[str, Any]:
    """Run Silver conformance, DQ quarantine, and dimension builds locally.

    Accepts the canonical long Bronze CSV (default) or a wide price matrix.
    """
    start = datetime.now(timezone.utc)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    src = resolve_local_input(str(bronze_csv) if bronze_csv else None)

    risk_cfg = load_risk_config()
    universe_cfg = load_universe_config()

    raw_df = read_price_matrix(src)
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
    build_trading_calendar(clean_df.index).to_csv(out / "dim_trading_calendar.csv", index=False)

    # Point-in-time index_membership table
    start_date_str = clean_df.index.min().strftime("%Y-%m-%d")
    build_index_membership(universe_cfg, start_date_str).to_csv(out / "index_membership.csv", index=False)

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
        "input_path": str(src),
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

    # NaN must be tested explicitly: Spark orders NaN above every double, so `NaN > 0` is TRUE.
    bad_close = F.col("close").isNull() | F.isnan(F.col("close")) | (F.col("close") <= 0)
    invalid = dedup.filter(bad_close)
    valid = dedup.filter(~bad_close)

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

    def _write(pdf: pd.DataFrame, table: str) -> None:
        to_spark_df(spark, pdf).write.format("delta").mode("overwrite").option(
            "overwriteSchema", "true"
        ).saveAsTable(f"{catalog}.silver.{table}")

    universe_cfg = load_universe_config()
    risk_cfg = load_risk_config()
    last_session = None

    # ohlcv_live: conformed multi-exchange OHLCV fact + exchange-aware DQ (HOSE ±7%, HNX ±10%).
    if spark.catalog.tableExists(f"{catalog}.bronze.raw_ohlcv"):
        bronze_ohlcv = spark.table(f"{catalog}.bronze.raw_ohlcv").toPandas()
        bands = {str(k).upper(): float(v) for k, v in risk_cfg["price_bands"].items()}
        fact, dq = silver_ohlcv(bronze_ohlcv, bands, float(risk_cfg.get("dq_band_breach_buffer", 0.005)))
        _write(fact, "fact_ohlcv_daily")
        last_session = pd.Timestamp(fact["date"].max())
        if not dq.empty:
            to_spark_df(spark, dq).write.format("delta").mode("append").saveAsTable(f"{catalog}.silver.dq_quarantine")
        print(
            f"[silver_transform] Built {catalog}.silver.fact_ohlcv_daily ({len(fact):,} rows, "
            f"{fact['ticker'].nunique()} symbols) + {len(dq)} OHLCV DQ rows"
        )

    dim_df = dim_stock_rows(universe_cfg, last_session)  # VN30 + HOSE midcaps + HNX30 (100 equities)
    if not dim_df.empty:
        _write(dim_df, "dim_stock")

    date_bounds = valid.agg(F.min("date").alias("d0")).collect()[0]
    trade_dates = [r["date"] for r in valid.select("date").distinct().collect()]
    if trade_dates:
        _write(build_trading_calendar(pd.DatetimeIndex(pd.to_datetime(trade_dates))), "dim_trading_calendar")
        _write(build_index_membership(universe_cfg, str(date_bounds["d0"])[:10]), "index_membership")

    print(
        f"[silver_transform] Built {catalog}.silver.fact_price_daily, dq_quarantine, dim_stock, "
        "dim_trading_calendar and index_membership"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Silver Conformance & DQ Transform")
    parser.add_argument("--mode", choices=["local", "spark"], default="local")
    parser.add_argument("--input", default=None, help="Default: data/medallion/bronze output, else repo CSV.")
    parser.add_argument("--output-dir", default="data/medallion/silver")
    parser.add_argument("--catalog", default="vnmarket")
    args = parser.parse_args()
    if args.mode == "spark":
        run_silver_spark(args.catalog)
    else:
        res = run_silver_local(args.input, args.output_dir)
        print({k: v for k, v in res.items() if k != "quarantine"})
