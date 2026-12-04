"""Anti-Look-Ahead & Transaction Cost Tests for Legacy Portfolio Walk-Forward Engine."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from portfolio_manager import run_walkforward_beta, run_walkforward_momentum

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = PROJECT_ROOT / "hnx30_daily_prices.csv"


@pytest.fixture(scope="module")
def price_history() -> pd.DataFrame:
    return pd.read_csv(CSV_PATH, index_col="date", parse_dates=True).sort_index()


def test_walkforward_momentum_zero_lookahead(price_history: pd.DataFrame) -> None:
    """Mutating prices strictly after `cutoff` must NOT change holdings or returns up to `cutoff`."""
    cutoff = pd.Timestamp("2024-06-30")
    base = run_walkforward_momentum(price_history, lookback_months=12, top_n=5, transaction_cost_bps=25.0)

    mutated = price_history.copy()
    future_mask = mutated.index > cutoff
    rng = np.random.default_rng(99)
    mutated.loc[future_mask] = mutated.loc[future_mask].to_numpy() * rng.uniform(0.2, 5.0, size=mutated.loc[future_mask].shape)

    alt = run_walkforward_momentum(mutated, lookback_months=12, top_n=5, transaction_cost_bps=25.0)

    base_rets = base["monthly_returns"].loc[base["monthly_returns"].index <= cutoff]
    alt_rets = alt["monthly_returns"].loc[alt["monthly_returns"].index <= cutoff]
    assert len(base_rets) > 20
    np.testing.assert_allclose(base_rets.to_numpy(), alt_rets.to_numpy(), rtol=0.0, atol=1e-12)

    base_h = [h for h in base["holdings_history"] if h["date"] <= "2024-06-30"]
    alt_h = [h for h in alt["holdings_history"] if h["date"] <= "2024-06-30"]
    assert base_h == alt_h


def test_walkforward_beta_zero_lookahead(price_history: pd.DataFrame) -> None:
    """Mutating prices strictly after `cutoff` must NOT change low-beta selections/returns up to `cutoff`."""
    cutoff = pd.Timestamp("2024-06-30")
    base = run_walkforward_beta(price_history, lookback_months=12, num_assets=5, mode="low", transaction_cost_bps=25.0)

    mutated = price_history.copy()
    future_mask = mutated.index > cutoff
    rng = np.random.default_rng(77)
    mutated.loc[future_mask] = mutated.loc[future_mask].to_numpy() * rng.uniform(0.2, 5.0, size=mutated.loc[future_mask].shape)

    alt = run_walkforward_beta(mutated, lookback_months=12, num_assets=5, mode="low", transaction_cost_bps=25.0)

    base_rets = base["monthly_returns"].loc[base["monthly_returns"].index <= cutoff]
    alt_rets = alt["monthly_returns"].loc[alt["monthly_returns"].index <= cutoff]
    assert len(base_rets) > 20
    np.testing.assert_allclose(base_rets.to_numpy(), alt_rets.to_numpy(), rtol=0.0, atol=1e-12)

    base_h = [h for h in base["holdings_history"] if h["date"] <= "2024-06-30"]
    alt_h = [h for h in alt["holdings_history"] if h["date"] <= "2024-06-30"]
    assert base_h == alt_h


def test_transaction_costs_reduce_net_cagr(price_history: pd.DataFrame) -> None:
    """Positive round-trip transaction costs must reduce net CAGR relative to zero-cost execution."""
    gross = run_walkforward_momentum(price_history, lookback_months=12, top_n=5, transaction_cost_bps=0.0)
    net = run_walkforward_momentum(price_history, lookback_months=12, top_n=5, transaction_cost_bps=25.0)
    assert net["cagr_pct"] < gross["cagr_pct"]
