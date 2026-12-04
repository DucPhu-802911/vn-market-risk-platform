"""Portfolio construction & strict zero-look-ahead walk-forward backtesting."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from utils import MARKET_INDEX, PORTFOLIO_OUTPUT_PATH, RISK_FREE_RATE_MONTHLY


def _summarize_monthly_returns(
    monthly_simple_returns: pd.Series,
    portfolio_name: str,
    df_monthly_returns: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """Compute CAGR, annualized volatility, Sharpe ratio, and max drawdown from monthly returns."""
    rets = monthly_simple_returns.dropna()
    if rets.empty:
        return {
            "name": portfolio_name,
            "Tên Danh mục": portfolio_name,
            "cagr_pct": 0.0,
            "sharpe": 0.0,
            "max_drawdown_pct": 0.0,
            "Lợi suất TB Tháng": 0.0,
            "Std Dev Tháng": 0.0,
            "Sharpe Ratio": 0.0,
            "Max Drawdown": 0.0,
            "Lợi suất Năm": 0.0,
            "Rủi ro Năm": 0.0,
            "monthly_returns": rets,
            "Cumulative Returns": pd.Series(dtype=float),
            "df_monthly_returns": df_monthly_returns,
        }

    cum = (1.0 + rets).cumprod()
    n_months = len(rets)
    cagr = float(cum.iloc[-1] ** (12.0 / n_months) - 1.0) if cum.iloc[-1] > 0 else -1.0
    mean_m = float(rets.mean())
    std_m = float(rets.std(ddof=1)) if n_months > 1 else 0.0
    annual_std = std_m * np.sqrt(12.0)
    annual_rf = RISK_FREE_RATE_MONTHLY * 12.0
    sharpe_annual = ((mean_m * 12.0) - annual_rf) / annual_std if annual_std > 1e-12 else 0.0
    sharpe_monthly = (mean_m - RISK_FREE_RATE_MONTHLY) / std_m if std_m > 1e-12 else 0.0

    peak = cum.expanding(min_periods=1).max()
    drawdown = (cum - peak) / peak
    max_dd = float(drawdown.min())

    return {
        "name": portfolio_name,
        "Tên Danh mục": portfolio_name,
        "cagr_pct": round(cagr * 100.0, 2),
        "sharpe": round(float(sharpe_annual), 2),
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "Lợi suất TB Tháng": mean_m,
        "Std Dev Tháng": std_m,
        "Sharpe Ratio": sharpe_monthly,
        "Max Drawdown": max_dd,
        "Lợi suất Năm": cagr,
        "Rủi ro Năm": annual_std,
        "monthly_returns": rets,
        "Cumulative Returns": cum,
        "df_monthly_returns": df_monthly_returns,
    }


def run_walkforward_momentum(
    df_prices: pd.DataFrame,
    lookback_months: int = 12,
    top_n: int = 5,
    transaction_cost_bps: float = 25.0,
    market_index: str = MARKET_INDEX,
) -> Dict[str, Any]:
    """Strict zero-look-ahead monthly walk-forward 12M Momentum portfolio.

    At each rebalance date `t-1` (end of month `m-1`):
    - Ranks stocks strictly using trailing `lookback_months` returns ending at `t-1` (<= t-1).
    - Holds equal-weight top `top_n` stocks over month `m` (`t-1 -> t`).
    - Deducts round-trip transaction costs proportional to one-way portfolio turnover
      (`turnover * (transaction_cost_bps / 10000)` per side, i.e. 25 bps round-trip on full swap).
    """
    monthly_prices = df_prices.resample("ME").last().sort_index()
    monthly_simple = monthly_prices.pct_change()
    stock_cols = [c for c in monthly_prices.columns if c != market_index]

    records: List[Tuple[pd.Timestamp, float, List[str], float]] = []
    prev_holdings: set[str] = set()
    cost_rate = transaction_cost_bps / 10_000.0  # round-trip cost for 100% turnover

    for idx in range(lookback_months, len(monthly_prices) - 1):
        # Selection strictly uses prices up to index `idx` (t-1); realization is `idx + 1` (t)
        past_window = monthly_prices.iloc[idx - lookback_months : idx + 1][stock_cols]
        trailing_ret = (past_window.iloc[-1] / past_window.iloc[0]) - 1.0
        trailing_ret = trailing_ret.replace([np.inf, -np.inf], np.nan).dropna()
        if len(trailing_ret) < top_n:
            continue

        selected = trailing_ret.sort_values(ascending=False).head(top_n).index.tolist()
        selected_set = set(selected)

        # Realized return over next month (idx -> idx + 1)
        next_date = monthly_prices.index[idx + 1]
        next_rets = monthly_simple.iloc[idx + 1][selected].dropna()
        if next_rets.empty:
            continue

        gross_ret = float(next_rets.mean())
        if not prev_holdings:
            turnover = 0.5  # initial entry (one-way)
        else:
            changed = len(selected_set.symmetric_difference(prev_holdings)) / (2.0 * top_n)
            turnover = float(changed)

        net_ret = gross_ret - turnover * cost_rate
        records.append((next_date, net_ret, selected, turnover))
        prev_holdings = selected_set

    ret_series = pd.Series(
        [r[1] for r in records],
        index=pd.DatetimeIndex([r[0] for r in records]),
        name="wf_momentum",
    )
    summary = _summarize_monthly_returns(
        ret_series,
        portfolio_name=f"Walk-Forward Momentum ({lookback_months}M, net)",
    )
    summary["holdings_history"] = [
        {"date": r[0].strftime("%Y-%m-%d"), "tickers": r[2], "turnover": round(r[3], 4)}
        for r in records
    ]
    summary["transaction_cost_bps"] = transaction_cost_bps
    return summary


def run_walkforward_beta(
    df_prices: pd.DataFrame,
    lookback_months: int = 12,
    num_assets: int = 5,
    mode: str = "low",
    transaction_cost_bps: float = 25.0,
    market_index: str = MARKET_INDEX,
) -> Dict[str, Any]:
    """Strict zero-look-ahead monthly walk-forward Beta portfolio (Low-Beta or High-Beta).

    At each rebalance date `t-1`:
    - Computes rolling CAPM beta for each stock strictly from daily returns <= `t-1`
      over the trailing `lookback_months` (~252 trading days or `lookback_months` months).
    - Selects `num_assets` lowest (or highest) beta stocks and holds equal-weight over month `t`.
    - Deducts transaction costs based on realized turnover.
    """
    daily_ret = df_prices.pct_change().dropna(how="all")
    monthly_prices = df_prices.resample("ME").last().sort_index()
    monthly_simple = monthly_prices.pct_change()
    stock_cols = [c for c in monthly_prices.columns if c != market_index]

    records: List[Tuple[pd.Timestamp, float, List[str], float]] = []
    prev_holdings: set[str] = set()
    cost_rate = transaction_cost_bps / 10_000.0
    lookback_days = lookback_months * 21

    for idx in range(lookback_months, len(monthly_prices) - 1):
        rebal_date = monthly_prices.index[idx]
        # Strictly <= rebal_date (zero look-ahead)
        hist_daily = daily_ret.loc[:rebal_date].tail(lookback_days)
        if market_index not in hist_daily.columns or len(hist_daily) < 60:
            continue

        mkt = hist_daily[market_index]
        mkt_var = float(mkt.var(ddof=1))
        if mkt_var <= 1e-12:
            continue

        betas: Dict[str, float] = {}
        for ticker in stock_cols:
            s = hist_daily[ticker].dropna()
            aligned = pd.concat([s, mkt], axis=1).dropna()
            if len(aligned) < 40:
                continue
            cov = float(aligned.iloc[:, 0].cov(aligned.iloc[:, 1]))
            betas[ticker] = cov / mkt_var

        if len(betas) < num_assets:
            continue

        beta_series = pd.Series(betas).sort_values(ascending=(mode == "low"))
        selected = beta_series.head(num_assets).index.tolist()
        selected_set = set(selected)

        next_date = monthly_prices.index[idx + 1]
        next_rets = monthly_simple.iloc[idx + 1][selected].dropna()
        if next_rets.empty:
            continue

        gross_ret = float(next_rets.mean())
        if not prev_holdings:
            turnover = 0.5
        else:
            changed = len(selected_set.symmetric_difference(prev_holdings)) / (2.0 * num_assets)
            turnover = float(changed)

        net_ret = gross_ret - turnover * cost_rate
        records.append((next_date, net_ret, selected, turnover))
        prev_holdings = selected_set

    ret_series = pd.Series(
        [r[1] for r in records],
        index=pd.DatetimeIndex([r[0] for r in records]),
        name=f"wf_{mode}_beta",
    )
    label = "Walk-Forward Low-Beta (net)" if mode == "low" else "Walk-Forward High-Beta (net)"
    summary = _summarize_monthly_returns(ret_series, portfolio_name=label)
    summary["holdings_history"] = [
        {"date": r[0].strftime("%Y-%m-%d"), "tickers": r[2], "turnover": round(r[3], 4)}
        for r in records
    ]
    summary["transaction_cost_bps"] = transaction_cost_bps
    return summary


# --- Backward-compatible legacy helpers (preserved for existing app.py imports) ---

def create_portfolios(df_betas: pd.Series, num_assets: int = 5):
    """Build Low Beta and High Beta static lists (legacy helper)."""
    low_beta_assets = df_betas.head(num_assets).index.tolist()
    high_beta_assets = df_betas.tail(num_assets).index.tolist()
    weights = np.array([1.0 / num_assets] * num_assets)
    return low_beta_assets, weights, high_beta_assets, weights


def create_momentum_portfolio(df_monthly_returns: pd.DataFrame, period: int = 12, top_n: int = 5):
    """Select top trailing momentum tickers as of the latest month (legacy helper)."""
    rolling_returns = df_monthly_returns.rolling(window=period).sum().iloc[-1]
    rolling_returns = rolling_returns.drop(MARKET_INDEX, errors="ignore")
    top_momentum = rolling_returns.sort_values(ascending=False).head(top_n)
    assets = top_momentum.index.tolist()
    weights = np.array([1.0 / top_n] * top_n)
    return assets, weights


def calculate_portfolio_performance(
    df_monthly_returns: pd.DataFrame,
    assets: List[str],
    weights: np.ndarray,
    portfolio_name: str,
) -> Dict[str, Any]:
    """Compute portfolio statistics from monthly log returns (legacy signature)."""
    df_port_returns = df_monthly_returns[assets].dot(weights)
    simple_returns = np.exp(df_port_returns) - 1.0
    return _summarize_monthly_returns(simple_returns, portfolio_name, df_monthly_returns)


def visualize_growth(df_performance_list: List[Dict[str, Any]]) -> None:
    """Plot cumulative portfolio growth vs benchmark."""
    import matplotlib.pyplot as plt

    plt.figure(figsize=(14, 8))
    for perf in df_performance_list:
        perf["Cumulative Returns"].plot(label=perf["Tên Danh mục"])

    if df_performance_list and df_performance_list[0].get("df_monthly_returns") is not None:
        market_returns = df_performance_list[0]["df_monthly_returns"][MARKET_INDEX]
        market_cumulative = np.exp(market_returns.cumsum())
        market_cumulative.plot(label=f"{MARKET_INDEX} (Thị trường)", linestyle="--", color="gray")

    plt.title("Biểu đồ Tăng trưởng Giá trị Tích lũy Danh mục", fontsize=16)
    plt.xlabel("Thời gian")
    plt.ylabel("Giá trị Tích lũy")
    plt.grid(True)
    plt.legend()
    plt.tight_layout()
    plt.savefig(f"{PORTFOLIO_OUTPUT_PATH}/portfolio_cumulative_growth.png")
    plt.close()
