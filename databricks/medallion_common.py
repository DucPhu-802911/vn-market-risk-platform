"""Shared helpers for the Medallion scripts (local pandas mode + Databricks Serverless Spark mode).

Everything here is pure pandas/stdlib so it is unit-testable without pyspark; the Spark-only
pieces (``to_spark_df``) import pyspark lazily.

NOTE: do NOT add ``databricks/__init__.py`` — a regular package named ``databricks`` would shadow
``databricks.sdk`` / ``databricks.sdk.runtime`` on Databricks and in GitHub Actions.
"""
from __future__ import annotations

from datetime import datetime
import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

CANONICAL_EOD_COLUMNS = ["date", "ticker", "open", "high", "low", "close", "volume"]
NUMERIC_EOD_COLUMNS = ["open", "high", "low", "close", "volume"]
NON_TICKER_WIDE_COLUMNS = {"date", "_ingested_at", "_source_file", "_source_priority"}


def find_repo_root(start: Optional[Path] = None) -> Path:
    """Locate the repository root (directory containing ``config/risk_weights.yml``).

    Works for ``python databricks/x.py`` locally, Databricks ``spark_python_task`` (Git folder or
    bundle-synced ``/Workspace/...`` files), and notebook contexts where ``__file__`` is undefined.
    """
    candidates: List[Path] = []
    if start is not None:
        candidates.append(Path(start).resolve())
    env_root = os.getenv("VNMARKET_REPO_ROOT", "").strip()
    if env_root:
        candidates.append(Path(env_root))
    candidates.append(Path.cwd())
    for cand in candidates:
        for p in [cand, *cand.parents]:
            if (p / "config" / "risk_weights.yml").exists():
                return p
    return Path(start).resolve().parent if start is not None else Path.cwd()


def bootstrap_sys_path(script_file: Optional[str]) -> Path:
    """Put the repo root on ``sys.path`` and disable ``__pycache__`` writes (read-only workspace mounts)."""
    sys.dont_write_bytecode = True
    root = find_repo_root(Path(script_file).resolve().parent if script_file else None)
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return root


def is_eod_price_frame(df: pd.DataFrame) -> bool:
    """True when ``df`` looks like an EOD price file (long ``date,ticker,close`` or wide ``date,<tickers>``).

    Rejects DQ / reconciliation side-files (``source_table, key, check_name, ...``) that the backfill
    job writes next to the price partitions and that also land in the Volume.
    """
    cols = {str(c).strip().lower() for c in df.columns}
    if "date" not in cols:
        return False
    if {"ticker", "close"} <= cols:
        return True
    if {"source_table", "check_name"} & cols:
        return False
    value_cols = [c for c in df.columns if str(c).strip().lower() not in NON_TICKER_WIDE_COLUMNS]
    value_cols = [c for c in value_cols if not str(c).startswith(("_", "Unnamed"))]
    if not value_cols:
        return False
    numeric_share = df[value_cols].apply(pd.to_numeric, errors="coerce").notna().to_numpy().mean() if len(df) else 0.0
    return bool(numeric_share >= 0.5)


def normalize_to_long_eod(df: pd.DataFrame, source_label: str, ingested_at: str) -> pd.DataFrame:
    """Convert wide (``date, BVS, CAP, ...``) or long (``date, ticker, close, ...``) EOD CSV to canonical long rows.

    Output columns: ``date (YYYY-MM-DD str), ticker, open, high, low, close, volume (float64), _ingested_at, _source_file``.
    Rows with unparseable dates or empty tickers are dropped.
    """
    cols_lower = {str(c).strip().lower(): c for c in df.columns}
    if "ticker" in cols_lower and "close" in cols_lower:
        out = pd.DataFrame({"date": df[cols_lower["date"]], "ticker": df[cols_lower["ticker"]]})
        for col in NUMERIC_EOD_COLUMNS:
            out[col] = pd.to_numeric(df[cols_lower[col]], errors="coerce") if col in cols_lower else np.nan
    else:
        date_col = cols_lower.get("date", df.columns[0])
        value_cols = [
            c
            for c in df.columns
            if c != date_col
            and str(c).strip().lower() not in NON_TICKER_WIDE_COLUMNS
            and not str(c).startswith(("_", "Unnamed"))
        ]
        melted = df.melt(id_vars=[date_col], value_vars=value_cols, var_name="ticker", value_name="close")
        out = pd.DataFrame({"date": melted[date_col], "ticker": melted["ticker"]})
        for col in NUMERIC_EOD_COLUMNS:
            out[col] = pd.to_numeric(melted["close"], errors="coerce") if col == "close" else np.nan

    parsed = pd.to_datetime(out["date"], errors="coerce")
    out["date"] = parsed.dt.strftime("%Y-%m-%d")
    out["ticker"] = out["ticker"].astype(str).str.strip().str.upper()
    out = out.loc[parsed.notna() & out["ticker"].ne("") & out["ticker"].ne("NAN")].copy()
    for col in NUMERIC_EOD_COLUMNS:
        out[col] = out[col].astype("float64")
    out["_ingested_at"] = ingested_at
    out["_source_file"] = source_label
    return out.reset_index(drop=True)[CANONICAL_EOD_COLUMNS + ["_ingested_at", "_source_file"]]


def combine_bronze_frames(frames: Sequence[pd.DataFrame]) -> pd.DataFrame:
    """Concatenate canonical frames; later frames win on duplicate ``(date, ticker)`` keys.

    The historical base file goes first and Volume partitions after it, so freshly landed EOD
    rows supersede the bundled history without ties for the Silver dedup window.
    """
    non_empty = [f for f in frames if f is not None and not f.empty]
    if not non_empty:
        return pd.DataFrame(columns=CANONICAL_EOD_COLUMNS + ["_ingested_at", "_source_file"])
    combined = pd.concat(non_empty, ignore_index=True)
    combined = combined.drop_duplicates(subset=["date", "ticker"], keep="last")
    return combined.sort_values(["date", "ticker"]).reset_index(drop=True)


def long_to_wide_close(df: pd.DataFrame) -> pd.DataFrame:
    """Pivot canonical long EOD rows to a wide close-price matrix indexed by ``DatetimeIndex`` named ``date``."""
    tmp = df[["date", "ticker", "close"]].copy()
    tmp["date"] = pd.to_datetime(tmp["date"])
    wide = tmp.pivot_table(index="date", columns="ticker", values="close", aggfunc="last").sort_index()
    wide.columns.name = None
    wide.index.name = "date"
    return wide


def read_price_matrix(path: Path | str) -> pd.DataFrame:
    """Read either a wide price CSV or a canonical long EOD CSV and return a wide close matrix."""
    raw = pd.read_csv(path)
    cols_lower = {str(c).strip().lower() for c in raw.columns}
    if {"ticker", "close"} <= cols_lower:
        return long_to_wide_close(normalize_to_long_eod(raw, source_label=str(path), ingested_at=""))
    raw = raw.rename(columns={c: "date" for c in raw.columns if str(c).strip().lower() == "date"})
    raw["date"] = pd.to_datetime(raw["date"])
    wide = raw.set_index("date").sort_index()
    drop = [c for c in wide.columns if str(c).startswith(("_", "Unnamed"))]
    return wide.drop(columns=drop)


# ---------------------------------------------------------------------------
# pandas -> Spark conversion (explicit schema, NaN/NaT/pd.NA -> None)
# ---------------------------------------------------------------------------
def _spark_type_name(series: pd.Series) -> str:
    dtype = series.dtype
    if pd.api.types.is_bool_dtype(dtype):
        return "boolean"
    if pd.api.types.is_integer_dtype(dtype):
        return "long"
    if pd.api.types.is_float_dtype(dtype):
        return "double"
    if pd.api.types.is_datetime64_any_dtype(dtype):
        return "string"  # serialized as ISO strings below
    non_null = series.dropna()
    if not non_null.empty:
        if non_null.map(lambda v: isinstance(v, (bool, np.bool_))).all():
            return "boolean"
        if non_null.map(lambda v: isinstance(v, (int, np.integer)) and not isinstance(v, (bool, np.bool_))).all():
            return "long"
        if non_null.map(lambda v: isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, (bool, np.bool_))).all():
            return "double"
    return "string"


def _to_python(value: Any, type_name: str) -> Any:
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, np.floating) and np.isnan(value):
        return None
    if type_name == "boolean":
        return bool(value)
    if type_name == "long":
        return int(value)
    if type_name == "double":
        out = float(value)
        return None if math.isnan(out) or math.isinf(out) else out
    if isinstance(value, (pd.Timestamp, np.datetime64, datetime)):
        ts = pd.Timestamp(value)
        return ts.strftime("%Y-%m-%d") if ts == ts.normalize() else ts.isoformat()
    if isinstance(value, (list, tuple, set)):
        return "; ".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def pandas_to_spark_payload(pdf: pd.DataFrame) -> Tuple[List[Tuple[str, str]], List[Tuple[Any, ...]]]:
    """Return ``([(column, spark_type_name)], rows)`` with every NaN/NaT/pd.NA converted to ``None``.

    Avoids the classic Serverless failures of ``spark.createDataFrame(pdf)``: ``CANNOT_DETERMINE_TYPE``
    on all-null object columns, mixed int/float/str object columns, NaN stored as a real double
    (which Spark orders *above* every number, silently passing ``close > 0`` filters), and numpy scalars.
    """
    fields = [(str(c), _spark_type_name(pdf[c])) for c in pdf.columns]
    rows: List[Tuple[Any, ...]] = []
    values = pdf.astype(object).to_numpy()
    for raw_row in values:
        rows.append(tuple(_to_python(v, t) for v, (_, t) in zip(raw_row, fields)))
    return fields, rows


def to_spark_df(spark: Any, pdf: pd.DataFrame) -> Any:
    """Create a Spark DataFrame from pandas with an explicit, null-safe schema."""
    from pyspark.sql.types import (  # type: ignore[import-not-found]
        BooleanType,
        DoubleType,
        LongType,
        StringType,
        StructField,
        StructType,
    )

    type_map = {"boolean": BooleanType(), "long": LongType(), "double": DoubleType(), "string": StringType()}
    fields, rows = pandas_to_spark_payload(pdf)
    schema = StructType([StructField(name, type_map[t], True) for name, t in fields])
    return spark.createDataFrame(rows, schema=schema)


def iter_volume_csvs(volume_path: str) -> List[Path]:
    """List CSV files under a Unity Catalog Volume mount; never raises (missing/unauthorized -> [])."""
    try:
        vol_dir = Path(volume_path)
        if not vol_dir.is_dir():
            return []
        return sorted(p for p in vol_dir.rglob("*") if p.is_file() and p.suffix.lower() == ".csv")
    except OSError as exc:  # PermissionError, volume not created yet, FUSE hiccups
        print(f"[medallion] Cannot list Volume '{volume_path}': {exc}")
        return []


def first_existing(paths: Iterable[Path | str]) -> Optional[Path]:
    for p in paths:
        pp = Path(p)
        if pp.exists():
            return pp
    return None
