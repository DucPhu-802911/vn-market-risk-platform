# Walk-Forward Quantitative Validation Report

Every number in this report is computed deterministically from real historical multi-exchange OHLCV (`data/vn_market_ohlcv.csv.gz`, **VN100 (HOSE + HNX)**: **100** equities (70 HOSE + 30 HNX) + VNINDEX / VN30 / HNXINDEX, **2020-01-02** to **2026-12-09**, **1730** trading sessions). Zero look-ahead bias: every risk score, volatility, beta, liquidity metric and portfolio ranking at date `t` uses strictly data `<= t` (verified by `tests/test_lookahead.py`).

> **Data Mode (`ohlcv_live`)**: returns, volatility, `beta_120d` (HOSE vs VNINDEX, HNX vs HNXINDEX), drawdowns and 52-week levels use split/dividend-adjusted `adj_close`. Liquidity is REAL: ADTV = 20D mean of order-matched traded value (`value_vnd / 1e9`), Amihud = 20D mean of `|r| / max(value_bn, 0.01)`, volume spikes = volume / trailing 20D mean volume. Floor/ceiling closes use the RAW traded close against each stock's exchange band (HOSE +/-7% -> <= -6.5%, HNX +/-10% -> <= -9.5%).

## 1. Margin Risk Scorecard Evaluation (Strict Monthly Walk-Forward)

- **Evaluation Horizon**: Forward **20** trading days
- **Bad Event Definition**: Forward 20D adj_close drawdown <= -30% OR >= 3 consecutive exchange floor-limit closes (raw close <= -9.5% on HNX, raw close <= -6.5% on HOSE)
- **Flagging Policy**: Top **10%** highest-risk tickers per month (~10 of ~99 seasoned stocks)
- **Sample Size**: **78** monthly rebalance dates (2020-06-30 to 2026-11-10) | **7731** stock-months | **225** observed bad events (base rate **2.91%**)
- **Seasoning**: a stock enters the monthly ranking only after **120** printed sessions (causal per-ticker count)

| Model | Precision@Top-10% | Recall | Lift vs Random | Bad Events Caught | Flagged Stock-Months |
|---|---:|---:|---:|---:|---:|
| Margin Risk Scorecard (6-Factor) | 6.15% | 21.33% | 2.11x | 48 | 780 |
| Baseline 1: Volatility-Only (20D) | 6.79% | 23.56% | 2.33x | 53 | 780 |
| Baseline 2: Random Selection (Top 10%) | 2.91% | 10.09% | 1.00x | 23 | 780 |

### Breakdown by Exchange (Scorecard Top-10% flags)

| Exchange | Stock-Months | Bad Events | Base Rate | Flagged | Caught | Precision of Flags |
|---|---:|---:|---:|---:|---:|---:|
| HNX | 2308 | 80 | 3.47% | 516 | 34 | 6.59% |
| HOSE | 5423 | 145 | 2.67% | 264 | 14 | 5.30% |

### Empirical Findings & Interpretation

On `ohlcv_live` data the Volatility-Only (20D) baseline achieved higher short-horizon crash capture (Lift **2.33x**, Precision **6.79%**) than the 6-Factor Scorecard (Lift **2.11x**, Precision **6.15%**). Both models outperformed Random Selection (**1.00x**, base rate **2.91%**). 40% of the 6-factor score (`adtv_20d_inv` 25% + `amihud_20d` 15%) targets structural illiquidity: it deliberately penalizes thinly traded names (which drive margin haircuts and forced-sale slippage) even when their 20D realized volatility is moderate. A pure 20-day price-drawdown label does not reward that liquidity-lock risk, so this gap is an honest trade-off of the margin-policy objective, not a tuning artefact.

## 2. Synthetic Margin Loan Book Stress Test

Deterministic synthetic book (`seed=42`): **5000** accounts, **15071** positions, collateral **3949.17** bn VND, loans **1847.31** bn VND (avg LTV **46.78%**; call at **70.0%**, force-sell at **85.0%**). Positions carry their listing exchange so floor-lock depth follows each exchange band.

| Scenario | Avg Shock | Accounts Called | Force-Sell | Shortfall (bn VND) | Locked Collateral (bn VND) | Stressed Avg LTV |
|---|---:|---:|---:|---:|---:|---:|
| Broad Market -10% (3 Sessions) | -10.00% | 773 | 0 | 0.00 | 0.00 | 51.97% |
| Real Estate & Financials Floor Lock (3 Sessions) | -19.56% | 962 | 57 | 7.28 | 33.51 | 53.07% |
| 2022-2023 VN Market Crash Historical Replay | -36.55% | 2560 | 1616 | 269.86 | 759.16 | 72.47% |

- **Broad Market -10% (3 Sessions)**: Uniform -10% equity drop across all VN100 (HOSE + HNX) collateral over 3 liquid sessions.
- **Real Estate & Financials Floor Lock (3 Sessions)**: 3 consecutive floor-limit sessions with buyer evaporation on Real Estate & Financials collateral: HOSE -7%/day (-19.6%), HNX -10%/day (-27.1%).
- **2022-2023 VN Market Crash Historical Replay**: Historical replay applying each of 100 VN100 (HOSE + HNX) tickers' actual worst 20-session adj_close drawdown between 2022-01-01 and 2023-12-31 (universe avg -36.5%; worst: PDR -72.5%, NVL -71.8%, L14 -63.0%, DIG -61.4%, L18 -59.0%) with 2-day exchange floor-lock liquidity haircut.

## 3. Legacy Portfolio Strategies — Zero-Look-Ahead Walk-Forward Audit

The legacy `portfolio_manager.py` originally ranked stocks using full-sample / end-of-sample statistics. Below are the corrected, strictly causal monthly walk-forward results net of **25 bps** round-trip transaction costs (proportional to monthly rebalance turnover):

| Strategy (Strict Walk-Forward <= t-1) | Net CAGR | Annualized Sharpe | Max Drawdown |
|---|---:|---:|---:|
| Walk-Forward Momentum (12M, net) | 19.07% | 0.53 | -64.74% |
| Walk-Forward Low-Beta (net) | 30.32% | 1.15 | -15.28% |
| VN-Index Benchmark | 8.07% | 0.24 | -32.78% |

> **Liquidity caveat (Low-Beta)**: the audit is unconstrained by liquidity, and its most frequent holdings are: HGM (57/71 months, median 0.00 bn VND/day, zero-volume sessions 53.8%), KDC (57/71 months, median 44.61 bn VND/day, zero-volume sessions 0.0%), DP3 (48/71 months, median 0.26 bn VND/day, zero-volume sessions 6.2%), DHT (48/71 months, median 0.78 bn VND/day, zero-volume sessions 0.1%), CAP (32/71 months, median 0.67 bn VND/day, zero-volume sessions 0.4%). Stale prices of thinly traded names mechanically depress measured beta, so this Low-Beta result is NOT investable at margin-book scale; it is reported unfiltered for transparency. The Margin Risk Scorecard penalizes exactly these names through `adtv_20d_inv` / `amihud_20d` and the minimum-ADTV Tier E rule.

## 4. Data Quality: Corporate Actions, Exchange Transfers & OHLC Repairs

- **OHLC quarantine**: **126** CafeF rows failed the OHLC envelope / sanity checks and were repaired from the VNDirect fallback source (125 repaired); see `pipeline.quarantine_sample` in the dashboard bundle.
- **Raw moves beyond the stock's exchange band**: **418** sessions. These are never counted as floor/ceiling closes and never crash the pipeline:
  - `corporate_action` (**271**): raw close diverges from adj_close (ex-rights / stock-dividend dates); the band test uses the adjusted move instead.
  - `venue_band_or_transfer` (**142**): raw ~= adjusted move but wider than the CURRENT exchange band — the stock traded on UPCoM (+/-15%) or HNX (+/-10%) before transferring to HOSE. Most affected: SHB (39), VIX (27), BSI (13), LPB (13), VND (12), BCM (12), ACB (6), VCG (5).
  - `unadjusted_outlier` (**5**): single-session adjusted move beyond +/-15.5% (impossible under any VN band, i.e. a corporate action missing from adj_close): SHB 2020-02-04 (adj +25.9% vs raw -13.9%), MBS 2021-05-17 (adj +49.3% vs raw -19.4%), MWG 2021-08-30 (adj -32.8% vs raw -32.8%), DP3 2023-07-12 (adj +170.4% vs raw +8.2%), GMD 2026-10-07 (adj -30.5% vs raw -30.5%). The return is excluded (NaN) from volatility/beta/Amihud and the level index is carried flat, so it creates neither a fake crash nor a fake bad-event label.
- **Moves > 15% (raw close)**: **139** sessions, all classified above.

## 5. Known Limitations & Survivorship Disclosure

1. **Survivorship Bias**: the universe is today's 100 VN30 / HOSE mid-cap / HNX30 constituents backfilled to 2020-01-02. Names delisted or dropped from these baskets since 2020 are absent; Databricks Silver supports point-in-time `index_membership` (`effective_from`, `effective_to`) once full exchange history is backfilled.
2. **Static Listing Venue**: `exchange` is the CURRENT venue. Sessions a stock spent on UPCoM/HNX before moving to HOSE are evaluated against the HOSE band, so genuine UPCoM/HNX-era floor closes are classified `venue_band_or_transfer` and excluded from floor streaks (conservative: fewer floors, never invented ones).
3. **Adjusted Price Precision**: adj_close is published with 2 decimals; for heavily adjusted early history this adds rounding noise to daily returns (raw close is unaffected and drives floor detection).
4. **Synthetic Loan Book**: stress exposures use a deterministic synthetic 5,000-account retail/HNW book (`seed=42`) because real client balances are confidential.
