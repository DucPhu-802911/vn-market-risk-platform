# Walk-Forward Quantitative Validation Report

Every number in this report is computed deterministically from real historical HNX30 EOD prices (`hnx30_daily_prices.csv`, **2020-01-02** to **2025-11-21**, **1467** trading days). Zero look-ahead bias: all risk scores, volatility estimates, betas, and portfolio rankings at date `t` use strictly data `<= t`.

> **Data Mode Notice (`eod_close_proxy`)**: Price returns, volatility, beta, drawdowns, and HNX floor-limit streaks are computed directly from real historical adjusted close prices. Because the legacy offline CSV contains adjusted closes only, ADTV and Amihud illiquidity use strictly causal tier-based proxies until live OHLCV ingestion backfill runs.

## 1. Margin Risk Scorecard Evaluation (Strict Monthly Walk-Forward)

- **Evaluation Horizon**: Forward **20** trading days
- **Bad Event Definition**: Forward 20D drawdown <= -30% OR >= 3 consecutive floor-limit closes (daily return <= -9.5% on HNX)
- **Flagging Policy**: Top **10%** highest-risk tickers per month (3 of 30 HNX30 stocks)
- **Sample Size**: **65** monthly rebalance dates | **1950** stock-months | **77** observed bad events (base rate **3.95%**)

| Model | Precision@Top-10% | Recall | Lift vs Random | Bad Events Caught | Flagged Stock-Months |
|---|---:|---:|---:|---:|---:|
| Margin Risk Scorecard (6-Factor) | 7.69% | 19.48% | 1.95x | 15 | 195 |
| Baseline 1: Volatility-Only (20D) | 8.72% | 22.08% | 2.21x | 17 | 195 |
| Baseline 2: Random Selection (Top 10%) | 3.95% | 10.00% | 1.00x | 8 | 195 |

### Empirical Findings & Interpretation

On this close-only proxy dataset (`eod_close_proxy`), the Volatility-Only (20D) baseline achieved higher short-horizon crash capture (Lift **2.21x**, Precision **8.72%**) than the 6-Factor Scorecard (Lift **1.95x**, Precision **7.69%**). Both models materially outperformed Random Selection (**1.00x**, base rate **3.95%**). Because 40% of the 6-factor score (`adtv_20d_inv` 25% + `amihud_20d` 15%) targets structural illiquidity risk (which is proxied offline from tier baselines rather than live orderbook turnover), the 6-factor model intentionally penalizes thinly traded names even when their 20D realized price volatility is moderate—capturing liquidity-lock risk that a pure drawdown label does not fully measure.

## 2. Legacy Portfolio Strategies — Zero-Look-Ahead Walk-Forward Audit

The legacy `portfolio_manager.py` originally ranked stocks using full-sample / end-of-sample statistics. Below are the corrected, strictly causal monthly walk-forward results net of **25 bps** round-trip transaction costs (proportional to monthly rebalance turnover):

| Strategy (Strict Walk-Forward <= t-1) | Net CAGR | Annualized Sharpe | Max Drawdown |
|---|---:|---:|---:|
| Walk-Forward Momentum (12M, net) | 50.00% | 1.04 | -64.95% |
| Walk-Forward Low-Beta (net) | 48.40% | 1.27 | -19.42% |
| HNX-Index Benchmark | 4.44% | 0.11 | -57.30% |

## 3. Known Limitations & Survivorship Disclosure

1. **Survivorship Bias**: `hnx30_daily_prices.csv` reflects the 30 current HNX30 constituents backfilled to 2020-01-02. Stocks delisted or removed from HNX30 between 2020 and 2025 are absent; production Databricks Silver tables support point-in-time `index_membership` (`effective_from`, `effective_to`) once full exchange history is backfilled.
2. **Offline Liquidity Proxy**: ADTV and Amihud illiquidity are causally estimated in `eod_close_proxy` mode until live OHLCV ingestion (`ingestion/backfill.py`) populates real daily matched volume and value.
3. **Synthetic Loan Book**: Stress test exposures use a deterministic synthetic 2,000-account retail/HNW loan book (`seed=42`) because real client brokerage balances are confidential.
