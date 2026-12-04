"""Automated Anti-Look-Ahead Guardrail Tests for the Margin Risk Engine.

Proves that mutating any prices strictly after date `t` cannot change ANY
risk metric, percentile rank, composite risk score, or margin tier at dates `<= t`.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from risk.config import load_risk_config, load_universe_config
from risk.metrics import compute_point_in_time_metrics
from risk.scoring import compute_risk_scores

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = PROJECT_ROOT / "hnx30_daily_prices.csv"


@pytest.fixture(scope="module")
def real_price_slice() -> pd.DataFrame:
    df = pd.read_csv(CSV_PATH, index_col="date", parse_dates=True).sort_index()
    # Use a 400-trading-day slice (~1.6 years) for fast, exact real-data verification
    return df.iloc[-400:].copy()


def test_metrics_and_scores_zero_lookahead_bias(real_price_slice: pd.DataFrame) -> None:
    """Mutating prices strictly after `t` must leave all metrics and scores at `<= t` identical."""
    risk_cfg = load_risk_config()
    universe_cfg = load_universe_config()

    cutoff_idx = 300
    cutoff_date = real_price_slice.index[cutoff_idx]

    # Run 1: Unmodified historical prices
    m_base, mode_base = compute_point_in_time_metrics(real_price_slice, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
    s_base = compute_risk_scores(m_base, risk_cfg=risk_cfg)
    assert mode_base == "eod_close_proxy"

    # Run 2: Aggressively mutate ALL prices strictly after cutoff_date (future shock + crashes + spikes)
    mutated = real_price_slice.copy()
    future_mask = mutated.index > cutoff_date
    rng = np.random.default_rng(12345)
    shock_matrix = rng.uniform(0.15, 8.5, size=mutated.loc[future_mask].shape)
    mutated.loc[future_mask] = mutated.loc[future_mask].to_numpy() * shock_matrix

    m_mut, _ = compute_point_in_time_metrics(mutated, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
    s_mut = compute_risk_scores(m_mut, risk_cfg=risk_cfg)

    # Filter strictly to <= cutoff_date and assert exact identity
    base_le = s_base.loc[s_base["date"] <= cutoff_date].reset_index(drop=True)
    mut_le = s_mut.loc[s_mut["date"] <= cutoff_date].reset_index(drop=True)

    assert len(base_le) == len(mut_le)
    numeric_cols = [
        "close",
        "vol_20d",
        "vol_60d",
        "beta_120d",
        "adtv_20d_bn_vnd",
        "amihud_20d",
        "days_to_liquidate",
        "drawdown_pct",
        "max_drawdown_250d",
        "floor_streak",
        "floor_days_60d",
        "pct_vol_20d",
        "pct_adtv_20d_inv",
        "pct_amihud_20d",
        "pct_floor_streak",
        "pct_max_drawdown_250d",
        "pct_beta_120d",
        "risk_score",
        "prev_risk_score_5d",
        "score_change_5d",
        "suggested_margin_ratio",
    ]
    for col in numeric_cols:
        np.testing.assert_allclose(
            base_le[col].to_numpy(dtype=float),
            mut_le[col].to_numpy(dtype=float),
            rtol=0.0,
            atol=1e-12,
            equal_nan=True,
            err_msg=f"Look-ahead leakage detected in column '{col}' at date <= {cutoff_date.date()}",
        )

    assert (base_le["risk_tier"] == mut_le["risk_tier"]).all()
    assert (base_le["prev_tier_5d"] == mut_le["prev_tier_5d"]).all()
    assert (base_le["is_floor_close"] == mut_le["is_floor_close"]).all()
    assert (base_le["is_ceiling_close"] == mut_le["is_ceiling_close"]).all()


def test_ohlcv_live_mode_zero_lookahead(real_price_slice: pd.DataFrame) -> None:
    """When real OHLCV long data is supplied, future volume/price mutations must not leak to `<= t`."""
    risk_cfg = load_risk_config()
    universe_cfg = load_universe_config()
    sub = real_price_slice.iloc[:200].copy()
    cutoff_date = sub.index[140]
    tickers = [c for c in sub.columns if c != "HNXINDEX"]

    # Construct synthetic OHLCV long frame
    rows = []
    for dt in sub.index:
        for tk in tickers:
            rows.append(
                {
                    "date": dt,
                    "ticker": tk,
                    "close": float(sub.loc[dt, tk]),
                    "volume": 500_000.0,
                    "value_bn_vnd": 25.0,
                }
            )
    ohlcv_base = pd.DataFrame(rows)
    ohlcv_mut = ohlcv_base.copy()
    ohlcv_mut.loc[ohlcv_mut["date"] > cutoff_date, "value_bn_vnd"] = 9999.0

    m1, mode1 = compute_point_in_time_metrics(sub, risk_cfg=risk_cfg, universe_cfg=universe_cfg, ohlcv_long=ohlcv_base)
    m2, mode2 = compute_point_in_time_metrics(sub, risk_cfg=risk_cfg, universe_cfg=universe_cfg, ohlcv_long=ohlcv_mut)

    assert mode1 == "ohlcv_live"
    assert mode2 == "ohlcv_live"

    s1 = compute_risk_scores(m1, risk_cfg=risk_cfg)
    s2 = compute_risk_scores(m2, risk_cfg=risk_cfg)

    a = s1.loc[s1["date"] <= cutoff_date].reset_index(drop=True)
    b = s2.loc[s2["date"] <= cutoff_date].reset_index(drop=True)
    np.testing.assert_allclose(a["risk_score"].to_numpy(), b["risk_score"].to_numpy(), rtol=0.0, atol=1e-12)
    np.testing.assert_allclose(a["adtv_20d_bn_vnd"].to_numpy(), b["adtv_20d_bn_vnd"].to_numpy(), rtol=0.0, atol=1e-12)
