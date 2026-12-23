"""Medallion transforms for the multi-exchange `ohlcv_live` dataset (pure pandas, Spark-agnostic).

Bronze  `bronze.raw_ohlcv`        : the committed `data/vn_market_ohlcv.csv.gz` (long OHLCV, HOSE + HNX
                                    + 3 indices) plus any `vn_market_ohlcv*.csv[.gz]` landed in the Volume.
Silver  `silver.fact_ohlcv_daily` : deduplicated (latest ingest wins), structurally valid rows.
        `silver.dq_quarantine`    : invalid rows (removed) + unexplained exchange-band breaches (flagged,
                                    kept - venue transfers and listing days are real prices).
Gold    `gold.margin_risk_daily`  : the same point-in-time scoring the web bundle uses
                                    (`risk.metrics.compute_point_in_time_metrics` on long OHLCV).

The Spark entrypoints in bronze_ingest.py / silver_transform.py / gold_build.py call these functions on
pandas frames, so the local pipeline, the unit tests and Databricks Serverless share one implementation.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

OHLCV_COLUMNS = [
    "date", "ticker", "exchange", "open", "high", "low", "close", "adj_close", "volume", "value_vnd", "source",
]
DQ_COLUMNS = ["source_table", "key", "check_name", "observed_value", "run_date"]
OHLCV_FILE_PREFIX = "vn_market_ohlcv"
ENVELOPE_TOL = 1e-6
BASIS_TOL = 0.005


def is_ohlcv_file(path: Path) -> bool:
    name = path.name.lower()
    return name.startswith(OHLCV_FILE_PREFIX) and (name.endswith(".csv") or name.endswith(".csv.gz")) and (
        "quarantine" not in name and "audit" not in name
    )


def iter_ohlcv_files(volume_path: str) -> List[Path]:
    """Landed OHLCV snapshots in the Volume (never raises: a missing Volume just means none)."""
    try:
        vol = Path(volume_path)
        if not vol.is_dir():
            return []
        return sorted(p for p in vol.rglob("*") if p.is_file() and is_ohlcv_file(p))
    except OSError as exc:
        print(f"[ohlcv_medallion] Cannot list Volume '{volume_path}': {exc}")
        return []


def read_bronze_ohlcv(paths: Iterable[Path], ingested_at: str) -> pd.DataFrame:
    """Concatenate OHLCV files into the Bronze schema; later files win on duplicate (date, ticker)."""
    frames: List[pd.DataFrame] = []
    for order, p in enumerate(paths):
        df = pd.read_csv(p)
        missing = set(OHLCV_COLUMNS) - set(df.columns) - {"source", "value_vnd"}
        if missing:
            print(f"[ohlcv_medallion] skip {p}: missing columns {sorted(missing)}")
            continue
        for col in ("source", "value_vnd"):
            if col not in df.columns:
                df[col] = "unknown" if col == "source" else np.nan
        df = df[OHLCV_COLUMNS].copy()
        df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
        df["ticker"] = df["ticker"].astype(str).str.strip().str.upper()
        df["_ingested_at"] = ingested_at
        df["_source_file"] = str(p)
        df["_source_priority"] = order
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=OHLCV_COLUMNS + ["_ingested_at", "_source_file", "_source_priority"])
    return pd.concat(frames, ignore_index=True)


def silver_ohlcv(
    bronze: pd.DataFrame, price_bands: Dict[str, float], band_buffer: float = 0.005, run_date: Optional[str] = None
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Deduplicate + validate Bronze OHLCV. Returns (fact_ohlcv_daily, dq_quarantine)."""
    df = bronze.copy()
    df = df.loc[df["date"].notna() & df["ticker"].ne("") & df["ticker"].ne("NAN")]
    if "_source_priority" in df.columns:
        df = df.sort_values(["ticker", "date", "_source_priority"])
    df = df.drop_duplicates(subset=["date", "ticker"], keep="last")
    for c in ("open", "high", "low", "close", "adj_close", "volume", "value_vnd"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    run_date = run_date or (str(df["date"].max()) if len(df) else "")

    reasons = pd.Series("", index=df.index, dtype=object)

    def flag(mask: pd.Series, reason: str) -> None:
        reasons.loc[mask.fillna(True) & (reasons == "")] = reason

    flag(~np.isfinite(df[["open", "high", "low", "close", "adj_close"]]).all(axis=1), "non_finite_price")
    flag((df["close"] <= 0) | (df["adj_close"] <= 0), "non_positive_close")
    flag(df["volume"] < 0, "negative_volume")
    lo_oc = df[["open", "close"]].min(axis=1)
    hi_oc = df[["open", "close"]].max(axis=1)
    flag((df["low"] > lo_oc + ENVELOPE_TOL) | (hi_oc > df["high"] + ENVELOPE_TOL) | (df["low"] <= 0), "ohlc_envelope_violation")

    bad = reasons != ""
    quarantine_rows = [
        {
            "source_table": "silver.fact_ohlcv_daily",
            "key": f"{r.ticker}|{r.date}",
            "check_name": reason,
            "observed_value": f"O={r.open} H={r.high} L={r.low} C={r.close}",
            "run_date": run_date,
        }
        for r, reason in zip(df.loc[bad].itertuples(index=False), reasons[bad])
    ]
    fact = df.loc[~bad, OHLCV_COLUMNS].sort_values(["ticker", "date"]).reset_index(drop=True)

    # Exchange-band audit on RAW closes, ignoring corporate-action ex-dates (adj/raw basis jumps).
    s = fact.copy()
    prev_close = s.groupby("ticker")["close"].shift(1)
    k = s["adj_close"] / s["close"]
    same_basis = (k / s.assign(k=k).groupby("ticker")["k"].shift(1) - 1.0).abs() <= BASIS_TOL
    band = s["exchange"].map(lambda ex: price_bands.get(str(ex).upper())).astype(float)
    raw_ret = s["close"] / prev_close - 1.0
    is_equity = band.notna()
    breach = is_equity & same_basis & (raw_ret.abs() > band + band_buffer)
    for r, ret in zip(s.loc[breach].itertuples(index=False), raw_ret[breach]):
        quarantine_rows.append(
            {
                "source_table": "silver.fact_ohlcv_daily",
                "key": f"{r.ticker}|{r.date}",
                "check_name": f"{str(r.exchange).lower()}_band_breach_flagged",
                "observed_value": f"{ret * 100:.2f}%",
                "run_date": run_date,
            }
        )
    return fact, pd.DataFrame(quarantine_rows, columns=DQ_COLUMNS)


def dim_stock_rows(universe_cfg: Dict[str, Any], as_of: Any = None) -> pd.DataFrame:
    """One row per equity of the expanded universe (VN30 + HOSE midcaps + HNX30), on its venue at `as_of`."""
    from risk.venues import venue_on

    groups = universe_cfg.get("expanded_universe", {}).get("groups") or ["hnx30", "vn30"]
    rows: List[Dict[str, Any]] = []
    seen = set()
    for g in groups:
        for r in universe_cfg.get(g, []) or []:
            tk = str(r.get("ticker", "")).upper()
            if tk and tk not in seen:
                seen.add(tk)
                row = {**r, "ticker": tk, "index_group": r.get("index_group", g.upper())}
                if as_of is not None and row.get("exchange"):
                    row["exchange"] = venue_on(str(row["exchange"]), as_of)
                rows.append(row)
    return pd.DataFrame(rows)


def gold_from_fact(
    fact: pd.DataFrame, risk_cfg: Dict[str, Any], universe_cfg: Dict[str, Any], alerts_cfg: Dict[str, Any]
) -> Tuple[pd.DataFrame, List[Dict[str, Any]], str, pd.Timestamp]:
    """Point-in-time metrics + risk scores + alerts on the Silver OHLCV fact (identical to the web bundle)."""
    from risk.metrics import compute_point_in_time_metrics
    from risk.scoring import compute_risk_scores, generate_alerts

    long_df = fact.copy()
    long_df["date"] = pd.to_datetime(long_df["date"])
    long_df = long_df.sort_values(["ticker", "date"]).reset_index(drop=True)
    metrics_df, data_mode = compute_point_in_time_metrics(long_df, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
    scored = compute_risk_scores(metrics_df, risk_cfg=risk_cfg)
    as_of = pd.Timestamp(scored["date"].max())
    alerts = generate_alerts(scored, as_of_date=as_of, alerts_cfg=alerts_cfg, risk_cfg=risk_cfg)
    return scored, alerts, data_mode, as_of
