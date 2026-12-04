"""Strictly point-in-time (zero look-ahead) market risk & liquidity feature calculation.

Every metric at date `t` uses strictly observations at timestamps `<= t`.
Supports both full OHLCV long DataFrames (`data_mode="ohlcv_live"`) and legacy
close-only wide DataFrames (`data_mode="eod_close_proxy"`).
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd

from risk.config import get_ticker_metadata_map, load_risk_config, load_universe_config


def _deterministic_ticker_multiplier(ticker: str) -> float:
    """Stable deterministic multiplier in [0.85, 1.15] based solely on ticker symbol."""
    digest = hashlib.sha256(ticker.encode("utf-8")).hexdigest()
    frac = int(digest[:8], 16) / float(0xFFFFFFFF)
    return 0.85 + 0.30 * frac


def _rolling_max_drawdown_pct(prices: np.ndarray, window: int = 250) -> np.ndarray:
    """Compute strictly causal trailing `window`-day worst peak-to-trough drawdown (%)."""
    n = len(prices)
    out = np.full(n, np.nan, dtype=float)
    for i in range(n):
        start = max(0, i - window + 1)
        seg = prices[start : i + 1]
        valid = seg[~np.isnan(seg)]
        if len(valid) < 2:
            out[i] = 0.0
            continue
        running_peak = np.maximum.accumulate(valid)
        dd = (valid / running_peak) - 1.0
        out[i] = float(np.min(dd)) * 100.0
    return out


def _consecutive_streak(flags: np.ndarray) -> np.ndarray:
    """Compute strictly causal consecutive True streak ending at each index."""
    out = np.zeros(len(flags), dtype=int)
    streak = 0
    for i, flag in enumerate(flags):
        if bool(flag):
            streak += 1
        else:
            streak = 0
        out[i] = streak
    return out


def _compute_rolling_beta(
    stock_ret: pd.Series,
    market_ret: pd.Series,
    window: int = 120,
    min_periods: int = 30,
) -> pd.Series:
    """Strictly causal rolling CAPM beta over trailing `window` trading days."""
    cov = stock_ret.rolling(window=window, min_periods=min_periods).cov(market_ret)
    var = market_ret.rolling(window=window, min_periods=min_periods).var()
    beta = cov / var.replace(0.0, np.nan)
    return beta.replace([np.inf, -np.inf], np.nan)


def compute_point_in_time_metrics(
    price_data: pd.DataFrame,
    risk_cfg: Optional[Dict[str, Any]] = None,
    universe_cfg: Optional[Dict[str, Any]] = None,
    benchmark_col: str = "HNXINDEX",
    ohlcv_long: Optional[pd.DataFrame] = None,
) -> Tuple[pd.DataFrame, str]:
    """Compute daily point-in-time risk metrics for all tickers.

    Parameters
    ----------
    price_data:
        Wide DataFrame indexed by trading `date` with stock close columns and `benchmark_col`.
    risk_cfg:
        Loaded `config/risk_weights.yml`.
    universe_cfg:
        Loaded `config/universe.yml`.
    benchmark_col:
        Column name for market benchmark index (default `HNXINDEX`).
    ohlcv_long:
        Optional long DataFrame with columns `['date', 'ticker', 'close', 'volume', 'value_vnd']`
        (or `value_bn_vnd`). When provided with real volume/value, `data_mode` is `"ohlcv_live"`.
        Otherwise, daily turnover is estimated causally from `universe.yml` liquidity tiers
        and `data_mode` is explicitly flagged as `"eod_close_proxy"`.

    Returns
    -------
    (metrics_df, data_mode)
        Long DataFrame sorted by `['date', 'ticker']` with all point-in-time risk metrics.
    """
    risk_cfg = risk_cfg or load_risk_config()
    universe_cfg = universe_cfg or load_universe_config()
    meta_map = get_ticker_metadata_map(universe_cfg)

    price_bands: Dict[str, float] = risk_cfg["price_bands"]
    band_tol = float(risk_cfg.get("band_detection_tolerance", 0.005))
    liq_cfg = risk_cfg.get("liquidation", {})
    bench_pos_bn = float(liq_cfg.get("benchmark_position_bn_vnd", 5.0))
    max_part = float(liq_cfg.get("max_daily_volume_participation", 0.20))
    tier_baselines: Dict[str, float] = universe_cfg.get(
        "liquidity_tier_baselines_bn_vnd",
        {"HIGH": 95.0, "MID_HIGH": 42.0, "MID": 18.0, "MID_LOW": 7.5, "LOW": 2.2},
    )

    prices = price_data.copy().sort_index()
    prices.index = pd.to_datetime(prices.index)
    tickers = [c for c in prices.columns if c != benchmark_col]

    # Market returns (strictly causal)
    if benchmark_col in prices.columns:
        mkt_ret = prices[benchmark_col].pct_change()
    else:
        mkt_ret = prices[tickers].pct_change().mean(axis=1)

    # Optional real OHLCV value map
    real_value_pivot: Optional[pd.DataFrame] = None
    data_mode = "eod_close_proxy"
    if ohlcv_long is not None and not ohlcv_long.empty:
        o = ohlcv_long.copy()
        o["date"] = pd.to_datetime(o["date"])
        if "value_bn_vnd" in o.columns:
            val_col = "value_bn_vnd"
        elif "value_vnd" in o.columns:
            o["value_bn_vnd"] = pd.to_numeric(o["value_vnd"], errors="coerce") / 1e9
            val_col = "value_bn_vnd"
        elif "volume" in o.columns and "close" in o.columns:
            # Vietnam price conventions: close in thousand VND -> close * 1000 * volume / 1e9
            o["value_bn_vnd"] = (
                pd.to_numeric(o["close"], errors="coerce")
                * pd.to_numeric(o["volume"], errors="coerce")
                * 1000.0
                / 1e9
            )
            val_col = "value_bn_vnd"
        else:
            val_col = ""
        if val_col:
            real_value_pivot = o.pivot_table(index="date", columns="ticker", values=val_col, aggfunc="last")
            real_value_pivot = real_value_pivot.reindex(prices.index)
            data_mode = "ohlcv_live"

    frames = []
    for ticker in tickers:
        close = pd.to_numeric(prices[ticker], errors="coerce")
        ret_1d = close.pct_change()
        ret_5d = close.pct_change(5)
        ret_1m = close.pct_change(21)

        t_meta = meta_map.get(ticker, {})
        exchange = str(t_meta.get("exchange", "HNX"))
        sector = str(t_meta.get("sector", "Industrials"))
        company_name = str(t_meta.get("company_name", ticker))
        liq_tier = str(t_meta.get("liquidity_tier", "MID"))

        band = float(price_bands.get(exchange, 0.10))
        floor_thresh = -(band - band_tol)
        ceil_thresh = band - band_tol

        is_floor = (ret_1d <= floor_thresh).fillna(False)
        is_ceil = (ret_1d >= ceil_thresh).fillna(False)
        floor_streak = pd.Series(
            _consecutive_streak(is_floor.to_numpy(dtype=bool)),
            index=prices.index,
            dtype=int,
        )
        floor_days_60d = is_floor.astype(int).rolling(window=60, min_periods=1).sum().astype(int)

        vol_20d = ret_1d.rolling(window=20, min_periods=5).std(ddof=1) * np.sqrt(252.0) * 100.0
        vol_60d = ret_1d.rolling(window=60, min_periods=10).std(ddof=1) * np.sqrt(252.0) * 100.0
        beta_120d = _compute_rolling_beta(ret_1d, mkt_ret, window=120, min_periods=30)

        # Current drawdown from trailing 250-day peak & worst 250-day peak-to-trough drawdown
        trailing_250_max = close.rolling(window=250, min_periods=1).max()
        drawdown_pct = ((close / trailing_250_max) - 1.0) * 100.0
        max_drawdown_250d = pd.Series(
            _rolling_max_drawdown_pct(close.to_numpy(dtype=float), window=250),
            index=prices.index,
            dtype=float,
        )

        # Daily traded value (bn VND) — real OHLCV if provided, else strictly causal proxy
        if real_value_pivot is not None and ticker in real_value_pivot.columns:
            daily_value_bn = real_value_pivot[ticker].fillna(0.0).clip(lower=0.0)
        else:
            base_bn = float(tier_baselines.get(liq_tier, 18.0)) * _deterministic_ticker_multiplier(ticker)
            trailing_median = close.rolling(window=250, min_periods=1).median().replace(0.0, np.nan)
            price_scale = (close / trailing_median).clip(lower=0.55, upper=1.85).fillna(1.0)
            move_boost = 1.0 + 4.5 * ret_1d.abs().clip(upper=0.10).fillna(0.0)
            # Floor-lock sessions experience liquidity evaporation (sellers locked at floor)
            floor_liq_damp = np.where(is_floor, 0.35, 1.0)
            daily_value_bn = (base_bn * price_scale * move_boost * floor_liq_damp).clip(lower=0.25)

        adtv_20d_bn = daily_value_bn.rolling(window=20, min_periods=1).mean()
        # Amihud illiquidity: rolling 20-day mean of (|ret_t| * 100) / value_bn_vnd_t
        amihud_daily = (ret_1d.abs().fillna(0.0) * 100.0) / daily_value_bn.clip(lower=0.05)
        amihud_20d = amihud_daily.rolling(window=20, min_periods=5).mean()
        days_to_liq = bench_pos_bn / (max_part * adtv_20d_bn.clip(lower=0.05))
        vol_spike_ratio = daily_value_bn / adtv_20d_bn.shift(1).clip(lower=0.05)

        t_df = pd.DataFrame(
            {
                "date": prices.index,
                "ticker": ticker,
                "company_name": company_name,
                "exchange": exchange,
                "sector": sector,
                "close": close.to_numpy(dtype=float),
                "change_1d_pct": (ret_1d * 100.0).to_numpy(dtype=float),
                "change_5d_pct": (ret_5d * 100.0).to_numpy(dtype=float),
                "change_1m_pct": (ret_1m * 100.0).to_numpy(dtype=float),
                "daily_value_bn_vnd": daily_value_bn.to_numpy(dtype=float),
                "vol_20d": vol_20d.to_numpy(dtype=float),
                "vol_60d": vol_60d.to_numpy(dtype=float),
                "beta_120d": beta_120d.to_numpy(dtype=float),
                "adtv_20d_bn_vnd": adtv_20d_bn.to_numpy(dtype=float),
                "amihud_20d": amihud_20d.to_numpy(dtype=float),
                "days_to_liquidate": days_to_liq.to_numpy(dtype=float),
                "drawdown_pct": drawdown_pct.to_numpy(dtype=float),
                "max_drawdown_250d": max_drawdown_250d.to_numpy(dtype=float),
                "floor_streak": floor_streak.to_numpy(dtype=int),
                "floor_days_60d": floor_days_60d.to_numpy(dtype=int),
                "is_floor_close": is_floor.to_numpy(dtype=bool),
                "is_ceiling_close": is_ceil.to_numpy(dtype=bool),
                "volume_spike_ratio": vol_spike_ratio.to_numpy(dtype=float),
            }
        )
        frames.append(t_df)

    metrics_df = pd.concat(frames, ignore_index=True)
    metrics_df = metrics_df.sort_values(["date", "ticker"]).reset_index(drop=True)
    return metrics_df, data_mode
