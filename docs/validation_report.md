# Walk-Forward Quantitative Validation Report

Every number in this report is computed deterministically from real historical multi-exchange OHLCV (`data/vn_market_ohlcv.csv.gz`, **VN100 (HOSE + HNX)**: **100** equities (70 HOSE + 30 HNX) + VNINDEX / VN30 / HNXINDEX, **2020-01-02** to **2026-12-11**, **1732** trading sessions). Zero look-ahead bias: every risk score, volatility, beta, liquidity metric and portfolio ranking at date `t` uses strictly data `<= t` (verified by `tests/test_lookahead.py`).

> **Data Mode (`ohlcv_live`)**: returns, volatility, `beta_120d` (HOSE vs VNINDEX, HNX vs HNXINDEX), drawdowns and 52-week levels use split/dividend-adjusted `adj_close`. Liquidity is REAL: ADTV = 20D mean of order-matched traded value (`value_vnd / 1e9`), Amihud = 20D mean of `|r| / max(value_bn, 0.01)`, volume spikes = volume / trailing 20D mean volume. Floor/ceiling closes use the RAW traded close against each stock's exchange band (HOSE +/-7% -> <= -6.5%, HNX +/-10% -> <= -9.5%).

## 1. Margin Risk Scorecard Evaluation (Strict Monthly Walk-Forward)

- **Evaluation Horizon**: Forward **20** trading days
- **Bad Event Definition**: Forward 20D adj_close drawdown <= -30% OR >= 3 consecutive exchange floor-limit closes (raw close <= -9.5% on HNX, raw close <= -6.5% on HOSE)
- **Flagging Policy**: Top **10%** highest-risk tickers per month (~10 of ~99 seasoned stocks)
- **Sample Size**: **78** monthly rebalance dates (2020-06-30 to 2026-11-12) | **7731** stock-months | **225** observed bad events (base rate **2.91%**)
- **Seasoning**: a stock enters the monthly ranking only after **120** printed sessions (causal per-ticker count)

| Model | Precision@Top-10% | Recall | Lift vs Random | Bad Events Caught | Flagged Stock-Months |
|---|---:|---:|---:|---:|---:|
| Margin Risk Scorecard (6-Factor) | 6.15% | 21.33% | 2.11x | 48 | 780 |
| Baseline 1: Volatility-Only (20D) | 6.79% | 23.56% | 2.33x | 53 | 780 |
| Baseline 2: Random Selection (Top 10%) | 2.91% | 10.09% | 1.00x | 23 | 780 |

### Breakdown by Exchange (Scorecard Top-10% flags)

| Exchange | Stock-Months | Bad Events | Base Rate | Flagged | Caught | Precision of Flags |
|---|---:|---:|---:|---:|---:|---:|
| HNX | 2308 | 80 | 3.47% | 515 | 34 | 6.60% |
| HOSE | 5423 | 145 | 2.67% | 265 | 14 | 5.28% |

### Empirical Findings & Interpretation

On `ohlcv_live` data the Volatility-Only (20D) baseline achieved higher short-horizon crash capture (Lift **2.33x**, Precision **6.79%**) than the 6-Factor Scorecard (Lift **2.11x**, Precision **6.15%**). Both models outperformed Random Selection (**1.00x**, base rate **2.91%**). 40% of the 6-factor score (`adtv_20d_inv` 25% + `amihud_20d` 15%) targets structural illiquidity: it deliberately penalizes thinly traded names (which drive margin haircuts and forced-sale slippage) even when their 20D realized volatility is moderate. A pure 20-day price-drawdown label does not reward that liquidity-lock risk, so this gap is an honest trade-off of the margin-policy objective, not a tuning artefact.

## 2. Synthetic Margin Loan Book Stress Test

Deterministic synthetic book (`seed=42`): **5000** accounts, **15217** positions, collateral **3908.11** bn VND, loans **1835.87** bn VND (avg LTV **46.98%**; call at **70.0%**, force-sell at **85.0%**). Positions carry their listing exchange so floor-lock depth follows each exchange band.

| Scenario | Avg Shock | Accounts Called | Force-Sell | Shortfall (bn VND) | Locked Collateral (bn VND) | Stressed Avg LTV |
|---|---:|---:|---:|---:|---:|---:|
| Broad Market -10% (3 Sessions) | -10.00% | 763 | 0 | 0.00 | 0.00 | 52.20% |
| Real Estate & Financials Floor Lock (3 Sessions) | -19.56% | 938 | 67 | 8.86 | 41.58 | 53.37% |
| 2022-2023 VN Market Crash Historical Replay | -36.55% | 2561 | 1548 | 257.77 | 739.81 | 72.57% |

- **Broad Market -10% (3 Sessions)**: Uniform -10% equity drop across all VN100 (HOSE + HNX) collateral over 3 liquid sessions.
- **Real Estate & Financials Floor Lock (3 Sessions)**: 3 consecutive floor-limit sessions with buyer evaporation on Real Estate & Financials collateral: HOSE -7%/day (-19.6%), HNX -10%/day (-27.1%).
- **2022-2023 VN Market Crash Historical Replay**: Historical replay applying each of 100 VN100 (HOSE + HNX) tickers' actual worst 20-session adj_close drawdown between 2022-01-01 and 2023-12-31 (universe avg -36.5%; worst: PDR -72.5%, NVL -71.8%, L14 -63.0%, DIG -61.4%, L18 -59.0%) with 2-day exchange floor-lock liquidity haircut.

## 3. Legacy Portfolio Strategies — Zero-Look-Ahead Walk-Forward Audit

The legacy `portfolio_manager.py` originally ranked stocks using full-sample / end-of-sample statistics. Below are the corrected, strictly causal monthly walk-forward results net of **25 bps** round-trip transaction costs (proportional to monthly rebalance turnover):

| Strategy (Strict Walk-Forward <= t-1) | Net CAGR | Annualized Sharpe | Max Drawdown |
|---|---:|---:|---:|
| Walk-Forward Momentum (12M, net) | 19.01% | 0.53 | -64.74% |
| Walk-Forward Low-Beta (net) | 30.55% | 1.16 | -15.28% |
| VN-Index Benchmark | 7.94% | 0.23 | -32.78% |

> **Liquidity caveat (Low-Beta)**: the audit is unconstrained by liquidity, and its most frequent holdings are: HGM (57/71 months, median 0.00 bn VND/day, zero-volume sessions 53.7%), KDC (57/71 months, median 44.58 bn VND/day, zero-volume sessions 0.0%), DP3 (48/71 months, median 0.25 bn VND/day, zero-volume sessions 6.2%), DHT (48/71 months, median 0.78 bn VND/day, zero-volume sessions 0.1%), CAP (32/71 months, median 0.67 bn VND/day, zero-volume sessions 0.4%). Stale prices of thinly traded names mechanically depress measured beta, so this Low-Beta result is NOT investable at margin-book scale; it is reported unfiltered for transparency. The Margin Risk Scorecard penalizes exactly these names through `adtv_20d_inv` / `amihud_20d` and the minimum-ADTV Tier E rule.

## 4. Data Quality: Corporate Actions, Exchange Transfers & OHLC Repairs

- **OHLC quarantine**: **127** CafeF rows failed the OHLC envelope / sanity checks and were repaired from the VNDirect fallback source (126 repaired); see `pipeline.quarantine_sample` in the dashboard bundle.
- **Raw moves beyond the stock's exchange band**: **418** sessions. These are never counted as floor/ceiling closes and never crash the pipeline:
  - `corporate_action` (**271**): raw close diverges from adj_close (ex-rights / stock-dividend dates); the band test uses the adjusted move instead.
  - `venue_band_or_transfer` (**142**): raw ~= adjusted move but wider than the CURRENT exchange band — the stock traded on UPCoM (+/-15%) or HNX (+/-10%) before transferring to HOSE. Most affected: SHB (39), VIX (27), BSI (13), LPB (13), VND (12), BCM (12), ACB (6), VCG (5).
  - `unadjusted_outlier` (**5**): single-session adjusted move beyond +/-15.5% (impossible under any VN band, i.e. a corporate action missing from adj_close): SHB 2020-02-04 (adj +25.9% vs raw -13.9%), MBS 2021-05-17 (adj +49.3% vs raw -19.4%), MWG 2021-08-30 (adj -32.8% vs raw -32.8%), DP3 2023-07-12 (adj +170.4% vs raw +8.2%), GMD 2026-10-07 (adj -30.5% vs raw -30.5%). The return is excluded (NaN) from volatility/beta/Amihud and the level index is carried flat, so it creates neither a fake crash nor a fake bad-event label.
- **Moves > 15% (raw close)**: **139** sessions, all classified above.

## 5. Survivorship Bias Study: Current Universe vs Current + Delisted (PIT)

To quantify survivorship bias without modifying the main dashboard universe, we ran the exact same point-in-time walk-forward pipeline (`data_mode=ohlcv_live`) on (a) the current **100**-ticker universe and (b) the combined **115**-ticker PIT universe adding **15** verified delisted/suspended HOSE/HNX/UPCoM tickers from `data/delisted_ohlcv.csv.gz` (AMD, ATG, BII, CDO, CLG, GAB, LCM, PVV, PVX, PXT, ROS, SDH, SGO, TGG, VIS). Strict point-in-time: each delisted ticker enters the cross-section on its first trading day and exits after its last active trading day (<= delisting_date); zero look-ahead.

### Side-by-Side Walk-Forward Headline Metrics

- **Current (Survivors Only)**: **7731** stock-months | **225** bad events (base rate **2.91%**)
- **Current + Delisted (PIT Combined)**: **8057** stock-months (+326) | **269** bad events (+44, base rate **3.34%**, +0.43 pp)

| Model | Current Prec@10% | Combined Prec@10% | Delta (pp) | Current Lift | Combined Lift | Current Caught | Combined Caught |
|---|---:|---:|---:|---:|---:|---:|---:|
| Margin Risk Scorecard (6-Factor) | 6.15% | 8.60% | +2.45 | 2.11x | 2.58x | 48 | 69 |
| Baseline 1: Volatility-Only (20D) | 6.79% | 7.73% | +0.94 | 2.33x | 2.32x | 53 | 62 |
| Baseline 2: Random Selection (Top 10%) | 2.91% | 3.34% | +0.43 | 1.00x | 1.00x | 23 | 27 |

### Delisted Cohort Capture & Pre-Delisting 60D / 120D Risk-Tier Ranking

- **Delisted cohort walk-forward stock-months**: **326** stock-months | **44** bad events (base rate **13.50%** vs current survivors **2.91%**)
- **Delisted bad-event capture**: Scorecard Top-10% caught **34/44** (77.3% recall); Vol-Only Top-10% caught **24/44** (54.5% recall); Risk Tiers D/E covered **40/44** (90.9% recall; Tier E 0%-margin alone covered **26/44**, **59.1%**).
- **Pre-delisting 60D / 120D tier averages across 15 delisted names**: avg peak-to-final drawdown **-58.75%** (median **-64.71%**); in the final **60D**, avg risk score **69.89**, rated Tier D/E on **92.4%** of sessions (Tier E **85.3%**), with **89.4%** of down-day return magnitude occurring while already rated Tier D/E on day `t-1` (strictly causal). Over the final **120D**, avg risk score **70.70**, rated Tier D/E on **93.4%** of sessions (causal drawdown capture **91.5%**). **93.3%** were in Tier D/E on their final trading day (**93.3%** in Tier E 0% margin; **93.3%** already in Tier D/E at T-60D).

| Ticker | Exch | PIT Window | Delist Date | Peak->Final DD | 60D Avg Score | 60D % D/E | 120D % D/E | 60D Causal DD Cap (D/E) | Final Tier |
|---|---|---|---|---:|---:|---:|---:|---:|---:|
| AMD | HOSE | 2020-01-02..2023-03-08 | 2023-05-31 | -89.2% | 74.8 | 100.0% | 100.0% | 100.0% | E |
| ATG | HOSE | 2020-01-02..2021-06-11 | 2021-06-11 | 0.0% | 45.4 | 100.0% | 100.0% | n/a | E |
| BII | HNX | 2020-01-02..2023-12-22 | 2023-12-22 | -98.3% | 81.6 | 100.0% | 100.0% | 100.0% | E |
| CDO | HOSE | 2020-01-02..2021-05-14 | 2021-05-14 | -43.9% | 83.9 | 100.0% | 100.0% | 100.0% | E |
| CLG | HOSE | 2020-01-02..2021-06-11 | 2021-06-11 | -70.1% | 51.8 | 100.0% | 100.0% | 100.0% | E |
| GAB | HOSE | 2020-01-02..2022-03-25 | 2023-07-11 | -0.2% | 44.9 | 100.0% | 100.0% | 100.0% | E |
| LCM | HOSE | 2020-01-02..2022-06-10 | 2022-06-10 | -70.9% | 87.0 | 100.0% | 100.0% | 100.0% | E |
| PVV | HNX | 2020-01-02..2021-05-14 | 2021-05-14 | -30.0% | 79.6 | 86.7% | 93.3% | 51.2% | E |
| PVX | HNX | 2020-01-02..2021-05-14 | 2021-05-14 | -32.3% | 58.1 | 0.0% | 37.5% | 0.0% | C |
| PXT | HOSE | 2020-01-02..2022-06-24 | 2022-06-24 | -60.4% | 75.3 | 100.0% | 94.2% | 100.0% | E |
| ROS | HOSE | 2020-01-02..2022-08-11 | 2022-09-05 | -84.4% | 82.9 | 100.0% | 75.8% | 100.0% | E |
| SDH | UPCoM | 2020-01-02..2022-07-22 | 2022-07-22 | -64.7% | 61.3 | 100.0% | 100.0% | 100.0% | E |
| SGO | UPCoM | 2020-01-02..2023-02-24 | 2023-02-24 | -80.8% | 70.3 | 100.0% | 100.0% | 100.0% | E |
| TGG | HOSE | 2020-01-02..2023-09-15 | 2023-12-18 | -96.8% | 88.5 | 100.0% | 100.0% | 100.0% | E |
| VIS | HOSE | 2020-01-02..2022-04-21 | 2022-05-23 | -59.2% | 63.0 | 100.0% | 100.0% | 100.0% | E |

> **Honest CafeF Coverage Caveat**: additional curated delisted/suspended names (`ART`, `FLC`, `HAI`, `KLF`) were queried from CafeF but excluded from the quantitative study because CafeF wiped their pre-delisting HOSE/HNX history after UPCoM migration and only serves frozen zero-volume post-suspension placeholder ticks (see `data/delisted_ohlcv_audit.json`). No prices are ever fabricated.

## 6. Known Limitations & Survivorship Disclosure

1. **Survivorship Bias (Quantified in Section 5)**: the main dashboard universe remains today's 100 VN30 / HOSE mid-cap / HNX30 constituents backfilled to 2020-01-02. Section 5 quantifies the impact of adding 15 verified delisted/suspended tickers in a strict PIT study, and daily VN30/HNX30 constituents archiving (`data/constituents/YYYY-MM-DD.json`) tracks future rebalances going forward.
2. **Static Listing Venue**: `exchange` is the CURRENT venue. Sessions a stock spent on UPCoM/HNX before moving to HOSE are evaluated against the HOSE band, so genuine UPCoM/HNX-era floor closes are classified `venue_band_or_transfer` and excluded from floor streaks (conservative: fewer floors, never invented ones).
3. **Adjusted Price Precision**: adj_close is published with 2 decimals; for heavily adjusted early history this adds rounding noise to daily returns (raw close is unaffected and drives floor detection).
4. **Synthetic Loan Book**: stress exposures use a deterministic synthetic 5,000-account retail/HNW book (`seed=42`) because real client balances are confidential.
