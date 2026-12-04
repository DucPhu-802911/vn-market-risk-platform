# Data Sources & Ingestion Governance

## 1. Historical Baseline Dataset (Committed Offline Real Data)
- **File**: `hnx30_daily_prices.csv`
- **Coverage**: `2020-01-02` to `2025-11-21` (**1,467** trading sessions)
- **Universe**: 30 HNX30 constituents + `HNXINDEX` benchmark (`44,010` stock-day observations)
- **Observed Market Structure**:
  - `508` HNX floor-limit closes (`daily_return <= -9.5%`)
  - `655` HNX ceiling-limit closes (`daily_return >= +9.5%`)
  - `15` daily return observations exceeding `±10.5%` (flagged in `silver.dq_quarantine` as `price_band_breach` for corporate action / adjustment audit)
- **Offline Data Mode (`eod_close_proxy`)**:
  - Because the legacy CSV contains adjusted close prices only (no matched volume/value), liquidity features (`adtv_20d_bn_vnd`, `amihud_20d`, `days_to_liquidate`) are estimated strictly causally from `config/universe.yml` liquidity tiers modulated by trailing price scale, return intensity, and floor-lock liquidity dampening.
  - All outputs explicitly surface `data_mode: "eod_close_proxy"` and `data_mode_note`.

## 2. Live Multi-Source EOD OHLCV Feeds (`ingestion/`)
| Priority | Adapter | Endpoint | Data Retrieved | Reliability Controls |
|---|---|---|---|---|
| Primary | `ingestion/sources/cafef.py` | CafeF `PriceHistory.ashx` | Adjusted & raw OHLC, matched volume, matched value (VND) | Paginated fetch, exponential backoff retry (3x), zero-price quarantine |
| Secondary | `ingestion/sources/fallback_api.py` | VNDirect `dchart/history` | Daily OHLCV bars | Automatic failover when primary is empty, exponential backoff retry (3x) |
| Reconciliation | `ingestion/client.py` | Cross-source check | Close price divergence audit | Flags `>1.0%` relative close price divergence to `dq_quarantine` |

## 3. Data Quality Rules (`data_loader.py`, `databricks/silver_transform.py`)
1. **No Synthetic `0 -> 1` Coercion**: Legacy bug `GiaDongCua == 0 -> 1` permanently removed; non-positive prices are quarantined as `non_positive_price`.
2. **No Backward-Fill (`bfill`) Leakage**: Only causal forward-fill (`ffill`) is permitted after a ticker's first valid listing date; leading missing values stay `NaN` and are logged to `dq_quarantine`.
3. **Exchange Price-Band Validation**: Daily returns exceeding official exchange limits (`HOSE ±7%`, `HNX ±10%`, `UPCoM ±15%`) plus `0.5%` tick-rounding buffer are audited in `dq_quarantine`.
4. **Point-in-Time Membership Readiness**: `silver.index_membership` tracks `(index_code, ticker, effective_from, effective_to)` to eliminate survivorship bias once full historical exchange feeds are backfilled.
