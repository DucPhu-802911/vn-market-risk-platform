"""Legacy CafeF EOD price downloader — upgraded with zero look-ahead and DQ quarantine.

Fixes from legacy version:
- Removed `GiaDongCua == 0 -> 1` fabrication bug.
- Removed `bfill()` backward-fill look-ahead leakage.
- Added explicit `dq_quarantine` collection for invalid/missing/zero-price rows.
"""
from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests


def clean_cafef_records(
    raw_df: pd.DataFrame,
    symbol: str,
) -> Tuple[pd.DataFrame, List[Dict[str, object]]]:
    """Validate and adjust raw CafeF EOD records without backward-fill leakage.

    Rows with non-positive or missing closing/adjusted prices are quarantined
    instead of being silently overwritten with `1` or back-filled from future dates.
    """
    quarantine: List[Dict[str, object]] = []
    if raw_df.empty:
        return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume"]), quarantine

    df = raw_df.copy()
    df["Ticker"] = symbol.upper()

    numeric_columns = [
        "GiaDieuChinh",
        "GiaDongCua",
        "KhoiLuongKhopLenh",
        "GiaTriKhopLenh",
        "GiaMoCua",
        "GiaCaoNhat",
        "GiaThapNhat",
    ]
    for col in numeric_columns:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = np.nan

    df["date"] = pd.to_datetime(df["Ngay"], format="%d/%m/%Y", errors="coerce")
    bad_date_mask = df["date"].isna()
    for idx in df[bad_date_mask].index:
        quarantine.append(
            {
                "source_table": "bronze.cafef_eod_raw",
                "key": f"{symbol.upper()}|row_{idx}",
                "check_name": "invalid_date",
                "observed_value": str(df.loc[idx, "Ngay"]),
                "run_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            }
        )
    df = df.loc[~bad_date_mask].sort_values("date", ascending=True).reset_index(drop=True)
    df = df.drop_duplicates(subset=["date"], keep="last").reset_index(drop=True)

    # Quarantine rows with missing or non-positive close / adjusted close (NO == 0 -> 1, NO bfill)
    invalid_close_mask = (
        df["GiaDieuChinh"].isna()
        | (df["GiaDieuChinh"] <= 0)
        | df["GiaDongCua"].isna()
        | (df["GiaDongCua"] <= 0)
    )
    for _, row in df[invalid_close_mask].iterrows():
        quarantine.append(
            {
                "source_table": "bronze.cafef_eod_raw",
                "key": f"{symbol.upper()}|{row['date'].strftime('%Y-%m-%d')}",
                "check_name": "non_positive_or_null_price",
                "observed_value": f"close={row['GiaDongCua']}, adj={row['GiaDieuChinh']}",
                "run_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            }
        )

    valid_df = df.loc[~invalid_close_mask].copy()
    if valid_df.empty:
        return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume"]), quarantine

    valid_df["adjustment_ratio"] = valid_df["GiaDieuChinh"] / valid_df["GiaDongCua"]
    valid_df["open"] = valid_df["GiaMoCua"] * valid_df["adjustment_ratio"]
    valid_df["high"] = valid_df["GiaCaoNhat"] * valid_df["adjustment_ratio"]
    valid_df["low"] = valid_df["GiaThapNhat"] * valid_df["adjustment_ratio"]
    valid_df["close"] = valid_df["GiaDieuChinh"]
    valid_df["volume"] = valid_df["KhoiLuongKhopLenh"].fillna(0.0).clip(lower=0.0)

    out = valid_df[["date", "open", "high", "low", "close", "volume"]].sort_values("date").reset_index(drop=True)
    return out, quarantine


def get_price_history_api(
    symbol: str,
    start_date: datetime,
    end_date: datetime,
    return_quarantine: bool = False,
) -> Optional[pd.DataFrame] | Tuple[Optional[pd.DataFrame], List[Dict[str, object]]]:
    """Fetch EOD adjusted price history from CafeF with exponential backoff retry."""
    all_data: List[Dict[str, object]] = []
    page = 1
    total_pages = 1

    while page <= total_pages:
        url = "https://cafef.vn/du-lieu/Ajax/PageNew/DataHistory/PriceHistory.ashx"
        params = {
            "Symbol": symbol,
            "StartDate": start_date.strftime("%Y-%m-%d"),
            "EndDate": end_date.strftime("%Y-%m-%d"),
            "PageIndex": page,
        }

        retries = 3
        data = None
        for attempt in range(retries):
            try:
                response = requests.get(url, params=params, timeout=20)
                response.raise_for_status()
                data = response.json()
                break
            except (requests.exceptions.RequestException, requests.exceptions.Timeout, ValueError):
                if attempt == retries - 1:
                    return (None, []) if return_quarantine else None
                time.sleep(2 ** attempt)

        if data is None or not data.get("Success", False):
            break

        records = data.get("Data", {}).get("Data", [])
        if not records and page == 1:
            return (None, []) if return_quarantine else None

        if page == 1:
            total_count = int(data.get("Data", {}).get("TotalCount", 0))
            if total_count == 0 or len(records) == 0:
                return (None, []) if return_quarantine else None
            total_pages = -(-total_count // len(records))

        all_data.extend(records)
        page += 1
        time.sleep(0.25)

    if not all_data:
        return (None, []) if return_quarantine else None

    clean_df, quarantine = clean_cafef_records(pd.DataFrame(all_data), symbol=symbol)
    if clean_df.empty:
        return (None, quarantine) if return_quarantine else None
    return (clean_df, quarantine) if return_quarantine else clean_df


if __name__ == "__main__":
    hnx30_tickers = [
        "BVS", "CAP", "CEO", "DHT", "DP3", "DTD", "DVM", "DXP", "HGM", "HUT",
        "PVB", "PVC", "PVI", "PVS", "SHS", "SLS", "TMB", "TNG", "VC3", "VCS",
        "IDC", "IDV", "L14", "L18", "LAS", "LHC", "MBS", "NTP", "PLC", "PSD",
    ]
    all_tickers = hnx30_tickers + ["HNX-Index"]
    start_date_dt = datetime(2020, 1, 1)
    end_date_dt = datetime.now()

    all_adjusted_prices: Dict[str, pd.Series] = {}
    dq_quarantine: List[Dict[str, object]] = []

    for ticker in all_tickers:
        result = get_price_history_api(ticker, start_date_dt, end_date_dt, return_quarantine=True)
        df_ticker, q_rows = result  # type: ignore[misc]
        dq_quarantine.extend(q_rows)
        if df_ticker is not None and not df_ticker.empty:
            data_close = df_ticker.set_index("date")["close"]
            data_close.name = "HNXINDEX" if ticker == "HNX-Index" else ticker
            all_adjusted_prices[data_close.name] = data_close
        time.sleep(0.5)

    if all_adjusted_prices:
        # Strict causal forward-fill ONLY (zero bfill look-ahead leakage)
        prices_df = pd.DataFrame(all_adjusted_prices).sort_index(ascending=True).ffill()
        prices_df.to_csv("hnx30_daily_prices.csv")
        if dq_quarantine:
            pd.DataFrame(dq_quarantine).to_csv("output_reports/dq_quarantine.csv", index=False)
