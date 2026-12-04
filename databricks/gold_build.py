"""Databricks Medallion — Gold Layer Analytics Marts (`gold.margin_risk_daily`, `gold.alerts`)."""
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

from data_loader import load_data
from risk.config import load_alerts_config, load_risk_config, load_universe_config
from risk.metrics import compute_point_in_time_metrics
from risk.scoring import compute_risk_scores, generate_alerts


def run_gold_local(
    price_csv: Path | str = "hnx30_daily_prices.csv",
    output_dir: Path | str = "data/medallion/gold",
) -> Dict[str, Any]:
    """Compute Gold Margin Risk Mart and Alerts locally."""
    start = datetime.now(timezone.utc)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    risk_cfg = load_risk_config()
    universe_cfg = load_universe_config()
    alerts_cfg = load_alerts_config()

    clean_df, dq_rows = load_data(str(price_csv), return_quarantine=True)
    if clean_df is None:
        raise RuntimeError(f"Failed to load prices from {price_csv}")

    metrics_df, data_mode = compute_point_in_time_metrics(clean_df, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
    scored_df = compute_risk_scores(metrics_df, risk_cfg=risk_cfg)
    as_of_date = scored_df["date"].max()
    alerts = generate_alerts(scored_df, as_of_date=as_of_date, alerts_cfg=alerts_cfg, risk_cfg=risk_cfg)

    scored_df.to_csv(out / "gold_margin_risk_daily.csv", index=False)
    pd.DataFrame(alerts).to_csv(out / "gold_risk_alerts.csv", index=False)

    duration_s = (datetime.now(timezone.utc) - start).total_seconds()
    return {
        "step": "gold_build",
        "rows_in": int(len(metrics_df)),
        "rows_out": int(len(scored_df)),
        "rows_quarantined": int(len(dq_rows)),
        "duration_s": round(duration_s, 3),
        "status": "SUCCESS",
        "data_mode": data_mode,
        "as_of_date": pd.Timestamp(as_of_date).strftime("%Y-%m-%d"),
    }


def run_gold_spark(catalog: str = "vnmarket") -> None:
    """Databricks Serverless Spark entrypoint writing Gold tables (`margin_risk_daily`, `risk_alerts`, `pipeline_runs`)."""
    from pyspark.sql import SparkSession  # type: ignore[import-not-found]

    start = datetime.now(timezone.utc)
    spark = SparkSession.builder.getOrCreate()
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.gold")

    silver_pdf = spark.table(f"{catalog}.silver.fact_price_daily").toPandas()
    silver_pdf["date"] = pd.to_datetime(silver_pdf["date"])
    wide_df = silver_pdf.pivot_table(index="date", columns="ticker", values="close", aggfunc="last").sort_index()

    risk_cfg = load_risk_config()
    universe_cfg = load_universe_config()
    alerts_cfg = load_alerts_config()

    metrics_df, data_mode = compute_point_in_time_metrics(wide_df, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
    scored_df = compute_risk_scores(metrics_df, risk_cfg=risk_cfg)
    as_of_date = scored_df["date"].max()
    alerts = generate_alerts(scored_df, as_of_date=as_of_date, alerts_cfg=alerts_cfg, risk_cfg=risk_cfg)

    # Normalize complex / timestamp columns for clean Delta serialization
    export_df = scored_df.copy()
    export_df["date"] = pd.to_datetime(export_df["date"]).dt.strftime("%Y-%m-%d")
    if "reasons" in export_df.columns:
        export_df["reasons"] = export_df["reasons"].apply(
            lambda v: "; ".join(v) if isinstance(v, (list, tuple)) else str(v)
        )
    if "pct_ranks" in export_df.columns:
        export_df = export_df.drop(columns=["pct_ranks"])

    spark.createDataFrame(export_df).write.format("delta").mode("overwrite").option(
        "overwriteSchema", "true"
    ).saveAsTable(f"{catalog}.gold.margin_risk_daily")

    if alerts:
        spark.createDataFrame(pd.DataFrame(alerts)).write.format("delta").mode("overwrite").option(
            "overwriteSchema", "true"
        ).saveAsTable(f"{catalog}.gold.risk_alerts")

    duration_s = round((datetime.now(timezone.utc) - start).total_seconds(), 3)
    run_row = pd.DataFrame(
        [
            {
                "run_id": f"spark-{start.strftime('%Y%m%d-%H%M%S')}",
                "date": pd.Timestamp(as_of_date).strftime("%Y-%m-%d"),
                "step": "gold_build",
                "rows_in": int(len(metrics_df)),
                "rows_out": int(len(export_df)),
                "rows_quarantined": 0,
                "duration_s": duration_s,
                "status": "SUCCESS",
                "data_mode": data_mode,
            }
        ]
    )
    spark.createDataFrame(run_row).write.format("delta").mode("append").option(
        "mergeSchema", "true"
    ).saveAsTable(f"{catalog}.gold.pipeline_runs")
    print(f"[gold_build] Wrote {len(export_df):,} rows to {catalog}.gold.margin_risk_daily and {len(alerts)} alerts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Gold Margin Risk Mart Builder")
    parser.add_argument("--mode", choices=["local", "spark"], default="local")
    parser.add_argument("--input", default="hnx30_daily_prices.csv")
    parser.add_argument("--output-dir", default="data/medallion/gold")
    parser.add_argument("--catalog", default="vnmarket")
    args = parser.parse_args()
    if args.mode == "spark":
        run_gold_spark(args.catalog)
    else:
        print(run_gold_local(args.input, args.output_dir))
