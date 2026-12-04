"""Data loading, DQ quarantine reporting, and return calculation (zero look-ahead)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from utils import DATA_FILE, DATE_COLUMN, EDA_OUTPUT_PATH, MARKET_INDEX


def validate_price_frame(
    df: pd.DataFrame,
    price_band: float = 0.10,
    band_buffer: float = 0.005,
    source_table: str = "silver.fact_price_daily",
    run_date: Optional[str] = None,
) -> Tuple[pd.DataFrame, List[Dict[str, object]]]:
    """Validate daily close prices strictly causally (NO bfill) and emit dq_quarantine rows.

    Checks:
    1. Non-positive (<= 0) prices are quarantined and converted to NaN before causal ffill.
    2. Missing values before a ticker's first valid observation remain NaN (no bfill look-ahead).
    3. Daily returns breaching `price_band + band_buffer` are logged to `dq_quarantine`
       for analyst review (corporate action / adjustment audit) without mutating history.
    """
    quarantine: List[Dict[str, object]] = []
    run_date_str = run_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    clean = df.copy().sort_index()
    clean = clean.loc[:, ~clean.columns.str.contains("^Unnamed")]
    clean = clean.apply(pd.to_numeric, errors="coerce")

    # 1. Quarantine non-positive prices
    for col in clean.columns:
        non_pos = clean[col] <= 0
        if non_pos.any():
            for dt, val in clean.loc[non_pos, col].items():
                quarantine.append(
                    {
                        "source_table": source_table,
                        "key": f"{col}|{pd.Timestamp(dt).strftime('%Y-%m-%d')}",
                        "check_name": "non_positive_price",
                        "observed_value": f"{val}",
                        "run_date": run_date_str,
                    }
                )
            clean.loc[non_pos, col] = np.nan

    # 2. Quarantine missing values before applying strictly causal ffill (NO bfill!)
    for col in clean.columns:
        missing_mask = clean[col].isna()
        if missing_mask.any():
            for dt in clean.index[missing_mask]:
                quarantine.append(
                    {
                        "source_table": source_table,
                        "key": f"{col}|{pd.Timestamp(dt).strftime('%Y-%m-%d')}",
                        "check_name": "missing_close_price",
                        "observed_value": "NaN",
                        "run_date": run_date_str,
                    }
                )

    # Strictly causal forward fill only — never backward fill from future dates
    clean = clean.ffill()

    # 3. Exchange price-band audit (flag returns exceeding band + buffer on non-index tickers)
    threshold = price_band + band_buffer
    pct_ret = clean.pct_change()
    for col in clean.columns:
        if col == MARKET_INDEX:
            continue
        breach = pct_ret[col].abs() > threshold
        if breach.any():
            for dt, r in pct_ret.loc[breach, col].items():
                quarantine.append(
                    {
                        "source_table": source_table,
                        "key": f"{col}|{pd.Timestamp(dt).strftime('%Y-%m-%d')}",
                        "check_name": "price_band_breach",
                        "observed_value": f"{r * 100:+.2f}%",
                        "run_date": run_date_str,
                    }
                )

    return clean, quarantine


def load_data(
    file_path: str = DATA_FILE,
    return_quarantine: bool = False,
) -> Optional[pd.DataFrame] | Tuple[Optional[pd.DataFrame], List[Dict[str, object]]]:
    """Load daily EOD prices from CSV with strictly causal cleaning (zero bfill leakage)."""
    try:
        raw_df = pd.read_csv(file_path, index_col=DATE_COLUMN, parse_dates=True)
        raw_df = raw_df.loc[:, ~raw_df.columns.str.contains("^Unnamed")]
        clean_df, dq_quarantine = validate_price_frame(raw_df)

        if MARKET_INDEX not in clean_df.columns:
            return (None, dq_quarantine) if return_quarantine else None

        return (clean_df, dq_quarantine) if return_quarantine else clean_df
    except FileNotFoundError:
        return (None, []) if return_quarantine else None


def calculate_returns(df_prices: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Compute daily and month-end log returns (pandas 2.x/3.x compatible)."""
    df_daily_returns = np.log(df_prices / df_prices.shift(1)).dropna(how="all")
    df_monthly_prices = df_prices.resample("ME").last()
    df_monthly_returns = np.log(df_monthly_prices / df_monthly_prices.shift(1)).dropna(how="all")
    return df_daily_returns, df_monthly_returns


def run_eda(df_monthly_returns: pd.DataFrame) -> Optional[str]:
    """Perform descriptive EDA and save monthly return correlation heatmap."""
    import matplotlib.pyplot as plt
    import seaborn as sns

    df_desc = df_monthly_returns.describe().T[["count", "mean", "std", "min", "max"]]
    df_desc["mean"] = df_desc["mean"] * 100
    df_desc["std"] = df_desc["std"] * 100
    df_top_returns = df_desc.drop(MARKET_INDEX, errors="ignore").sort_values(by="mean", ascending=False)

    plt.figure(figsize=(16, 12))
    df_corr_data = df_monthly_returns.drop(columns=[MARKET_INDEX], errors="ignore")
    sns.heatmap(df_corr_data.corr(), annot=False, cmap="coolwarm", fmt=".2f")
    plt.title("Heatmap Ma trận Tương quan Lợi suất hàng tháng (HNX30)", fontsize=16)
    plt.tight_layout()
    plt.savefig(f"{EDA_OUTPUT_PATH}/heatmap_correlation.png")
    plt.close()

    if not df_top_returns.empty:
        return str(df_top_returns.index[0])
    return None


def plot_market_trend(df_prices: pd.DataFrame) -> None:
    """Plot benchmark index trend."""
    import matplotlib.pyplot as plt

    plt.figure(figsize=(14, 7))
    ax1 = plt.gca()
    ax1.plot(df_prices.index, df_prices[MARKET_INDEX], label=MARKET_INDEX, color="black", linewidth=2)
    ax1.set_ylabel(f"Điểm số {MARKET_INDEX}", fontsize=12)
    plt.title(f"Diễn biến Chỉ số {MARKET_INDEX} (2020 - Nay)", fontsize=16)
    plt.grid(True, alpha=0.3)
    plt.legend(loc="upper left")
    plt.tight_layout()
    plt.savefig(f"{EDA_OUTPUT_PATH}/market_trend.png")
    plt.close()
