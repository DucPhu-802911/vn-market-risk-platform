# Data Dictionary — `vn-market-risk-platform`

## 1. Silver Layer Tables (`databricks/silver_transform.py`)

### `silver.fact_price_daily`
| Column | Type | Description |
|---|---|---|
| `date` | `DATE` | Vietnam equity trading session date (`YYYY-MM-DD`) |
| `ticker` | `STRING` | Exchange ticker symbol (e.g., `SHS`, `PVS`, `HNXINDEX`) |
| `close` | `DOUBLE` | Split/dividend-adjusted closing price (thousand VND; points for index) |

### `silver.dq_quarantine`
| Column | Type | Description |
|---|---|---|
| `source_table` | `STRING` | Originating layer/table name (e.g., `silver.fact_price_daily`) |
| `key` | `STRING` | Composite record key (`TICKER|YYYY-MM-DD`) |
| `check_name` | `STRING` | Violated rule (`non_positive_price`, `missing_close_price`, `price_band_breach`, `cross_source_price_discrepancy`) |
| `observed_value` | `STRING` | Observed anomalous value or percentage move |
| `run_date` | `DATE` | Pipeline execution date |

### `silver.dim_stock` / `silver.index_membership`
| Column | Type | Description |
|---|---|---|
| `ticker` | `STRING` | Stock symbol |
| `company_name` | `STRING` | Official English corporate name |
| `exchange` | `STRING` | Listing venue (`HNX`, `HOSE`, `UPCoM`) |
| `sector` | `STRING` | Standardized ICB sector (`Financials`, `Real Estate`, `Energy`, `Industrials`, `Materials`, `Healthcare`, `Consumer`) |
| `effective_from` / `effective_to` | `DATE` | Point-in-time index inclusion window (`NULL` = currently active) |

## 2. Gold Margin Risk Scorecard (`risk/metrics.py`, `risk/scoring.py`)
| Metric | Formula / Definition (Strictly `<= t`) | Weight (`risk_weights.yml`) |
|---|---|---:|
| `vol_20d` | 20-day rolling std of daily returns × $\sqrt{252} \times 100$ (%) | `0.20` |
| `adtv_20d_inv` | Inverted cross-sectional rank of 20-day average daily traded value (`adtv_20d_bn_vnd`) | `0.25` |
| `amihud_20d` | 20-day rolling mean of $\frac{|r_t| \times 100}{\max(\text{Value}_t^{\text{bn VND}}, 0.05)}$ | `0.15` |
| `floor_streak` | Consecutive HNX floor closes (`r_t <= -9.5%`) combined with 60D floor count (`floor_days_60d`) | `0.20` |
| `max_drawdown_250d` | Worst peak-to-trough drawdown (%) strictly inside trailing 250 trading days | `0.10` |
| `beta_120d` | 120-day rolling CAPM beta $\frac{\text{Cov}(r_i, r_{\text{HNXINDEX}})}{\text{Var}(r_{\text{HNXINDEX}})}$ | `0.10` |
| `days_to_liquidate` | $\frac{5.0\text{ bn VND}}{0.20 \times \text{ADTV}_{20D}}$ (estimated sessions to liquidate a 5B VND block at 20% ADV) | Display |
| `risk_score` | Weighted sum of daily cross-sectional percentile ranks (`0.0 – 100.0`) | Composite |
| `risk_tier` / `suggested_margin_ratio` | `A (<40 -> 50%)`, `B (40–60 -> 40%)`, `C (60–75 -> 30%)`, `D (75–85 -> 20%)`, `E (>=85 or ADTV < 2.5B -> 0%)` | Policy |

## 3. Stress Test & Morning Brief Contract
Full JSON schema for `web/public/data/dashboard_bundle.json` is specified in [data_contract.md](../hnx30_daily_prices.csv).
