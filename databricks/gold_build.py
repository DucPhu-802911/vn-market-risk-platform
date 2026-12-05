"""Databricks Medallion — Gold Layer Analytics Marts (`gold.margin_risk_daily`, `gold.alerts`)."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any, Dict

import pandas as pd

try:
    _SCRIPT = Path(__file__).resolve()
except NameError:  # Databricks Serverless spark_python_task exec()s the file without defining __file__
    _SCRIPT = Path(sys._getframe(0).f_code.co_filename).resolve()
_HERE = _SCRIPT.parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from medallion_common import bootstrap_sys_path, first_existing, read_price_matrix, to_spark_df  # noqa: E402
from ohlcv_medallion import gold_from_fact  # noqa: E402

REPO_ROOT = bootstrap_sys_path(str(_SCRIPT))

from data_loader import validate_price_frame  # noqa: E402
from risk.config import load_alerts_config, load_risk_config, load_universe_config  # noqa: E402
from risk.metrics import compute_point_in_time_metrics  # noqa: E402
from risk.scoring import compute_risk_scores, generate_alerts  # noqa: E402

DEFAULT_SILVER_LOCAL = Path("data/medallion/silver/fact_price_daily.csv")


def prepare_gold_export(scored_df: pd.DataFrame) -> pd.DataFrame:
    """Flatten list/dict columns and ISO-format dates for Delta / Supabase serialization."""
    export_df = scored_df.copy()
    export_df["date"] = pd.to_datetime(export_df["date"]).dt.strftime("%Y-%m-%d")
    if "reasons" in export_df.columns:
        export_df["reasons"] = export_df["reasons"].apply(
            lambda v: "; ".join(map(str, v)) if isinstance(v, (list, tuple)) else ("" if v is None else str(v))
        )
    return export_df.drop(columns=["pct_ranks"], errors="ignore")


def run_gold_local(
    price_csv: Path | str | None = None,
    output_dir: Path | str = "data/medallion/gold",
) -> Dict[str, Any]:
    """Compute Gold Margin Risk Mart and Alerts locally.

    Default input is the Silver long fact table (`data/medallion/silver/fact_price_daily.csv`),
    falling back to the repo's wide `hnx30_daily_prices.csv`.
    """
    start = datetime.now(timezone.utc)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    src = Path(price_csv) if price_csv else first_existing([DEFAULT_SILVER_LOCAL, REPO_ROOT / "hnx30_daily_prices.csv"])
    if src is None or not src.exists():
        raise FileNotFoundError(f"Gold input not found: {price_csv or DEFAULT_SILVER_LOCAL}")

    risk_cfg = load_risk_config()
    universe_cfg = load_universe_config()
    alerts_cfg = load_alerts_config()
    benchmark = str(universe_cfg.get("benchmark_index", "HNXINDEX"))

    clean_df, dq_rows = validate_price_frame(
        read_price_matrix(src),
        price_band=float(risk_cfg["price_bands"]["HNX"]),
        band_buffer=float(risk_cfg.get("dq_band_breach_buffer", 0.005)),
    )
    if benchmark not in clean_df.columns:
        raise RuntimeError(f"Benchmark column '{benchmark}' missing from {src}")

    metrics_df, data_mode = compute_point_in_time_metrics(clean_df, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
    scored_df = compute_risk_scores(metrics_df, risk_cfg=risk_cfg)
    as_of_date = scored_df["date"].max()
    alerts = generate_alerts(scored_df, as_of_date=as_of_date, alerts_cfg=alerts_cfg, risk_cfg=risk_cfg)

    prepare_gold_export(scored_df).to_csv(out / "gold_margin_risk_daily.csv", index=False)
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
        "input_path": str(src),
    }


def run_gold_spark(catalog: str = "vnmarket") -> None:
    """Databricks Serverless Spark entrypoint writing Gold tables (`margin_risk_daily`, `risk_alerts`, `pipeline_runs`)."""
    from pyspark.sql import SparkSession  # type: ignore[import-not-found]

    start = datetime.now(timezone.utc)
    spark = SparkSession.builder.getOrCreate()
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.gold")

    try:
        rows_quarantined = int(spark.table(f"{catalog}.silver.dq_quarantine").count())
    except Exception:  # noqa: BLE001 — table may not exist on the very first run
        rows_quarantined = 0

    risk_cfg = load_risk_config()
    universe_cfg = load_universe_config()
    alerts_cfg = load_alerts_config()

    ohlcv_table = f"{catalog}.silver.fact_ohlcv_daily"
    if spark.catalog.tableExists(ohlcv_table):
        # ohlcv_live: identical scoring to the web bundle (real volume/value, exchange-matched beta & bands).
        fact = spark.table(ohlcv_table).toPandas()
        scored_df, alerts, data_mode, as_of_date = gold_from_fact(fact, risk_cfg, universe_cfg, alerts_cfg)
        rows_in = int(len(fact))
    else:
        silver_pdf = spark.table(f"{catalog}.silver.fact_price_daily").select("date", "ticker", "close").toPandas()
        if silver_pdf.empty:
            raise RuntimeError(f"{catalog}.silver.fact_price_daily is empty — run bronze_ingest/silver_transform first.")
        silver_pdf["date"] = pd.to_datetime(silver_pdf["date"])
        silver_pdf["close"] = pd.to_numeric(silver_pdf["close"], errors="coerce")
        wide_df = silver_pdf.pivot_table(index="date", columns="ticker", values="close", aggfunc="last").sort_index()
        wide_df.columns.name = None
        # Same strictly-causal ffill (no bfill) as the local/bundle path, so Spark and local Gold match.
        wide_df = wide_df.ffill()
        metrics_df, data_mode = compute_point_in_time_metrics(wide_df, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
        scored_df = compute_risk_scores(metrics_df, risk_cfg=risk_cfg)
        as_of_date = scored_df["date"].max()
        alerts = generate_alerts(scored_df, as_of_date=as_of_date, alerts_cfg=alerts_cfg, risk_cfg=risk_cfg)
        rows_in = int(len(metrics_df))

    export_df = prepare_gold_export(scored_df)
    to_spark_df(spark, export_df).write.format("delta").mode("overwrite").option(
        "overwriteSchema", "true"
    ).saveAsTable(f"{catalog}.gold.margin_risk_daily")

    alerts_table = f"{catalog}.gold.risk_alerts"
    if alerts:
        to_spark_df(spark, pd.DataFrame(alerts)).write.format("delta").mode("overwrite").option(
            "overwriteSchema", "true"
        ).saveAsTable(alerts_table)
    elif spark.catalog.tableExists(alerts_table):
        # No alerts today: clear yesterday's rows instead of leaving them looking current.
        spark.sql(f"DELETE FROM {alerts_table}")

    duration_s = round((datetime.now(timezone.utc) - start).total_seconds(), 3)
    run_row = pd.DataFrame(
        [
            {
                "run_id": f"spark-{start.strftime('%Y%m%d-%H%M%S')}",
                "date": pd.Timestamp(as_of_date).strftime("%Y-%m-%d"),
                "step": "gold_build",
                "rows_in": rows_in,
                "rows_out": int(len(export_df)),
                "rows_quarantined": rows_quarantined,
                "duration_s": duration_s,
                "status": "SUCCESS",
                "data_mode": data_mode,
            }
        ]
    )
    to_spark_df(spark, run_row).write.format("delta").mode("append").option(
        "mergeSchema", "true"
    ).saveAsTable(f"{catalog}.gold.pipeline_runs")
    print(f"[gold_build] Wrote {len(export_df):,} rows to {catalog}.gold.margin_risk_daily and {len(alerts)} alerts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Gold Margin Risk Mart Builder")
    parser.add_argument("--mode", choices=["local", "spark"], default="local")
    parser.add_argument("--input", default=None, help="Default: data/medallion/silver output, else repo CSV.")
    parser.add_argument("--output-dir", default="data/medallion/gold")
    parser.add_argument("--catalog", default="vnmarket")
    args = parser.parse_args()
    if args.mode == "spark":
        run_gold_spark(args.catalog)
    else:
        print(run_gold_local(args.input, args.output_dir))
