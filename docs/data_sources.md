# Data Sources & Ingestion Governance

## 1. Primary Dataset: HOSE + HNX OHLCV (`data_mode: "ohlcv_live"`)
This is the dataset behind every number on the web workspace, in `docs/validation_report.md`, in the morning brief and in the Databricks Gold layer.

- **File**: `data/vn_market_ohlcv.csv.gz` (3.15 MB, deterministic gzip) — built by `ingestion/crawl_expanded_universe.py`
- **Coverage**: `2020-01-02` to `2026-12-04`, **1,727** sessions, **176,597** ticker-sessions
- **Universe** (`config/universe.yml` → `expanded_universe`): 100 equities — VN30 (30 HOSE) + HOSE_MID (40 HOSE) + HNX30 (30 HNX) — plus `VNINDEX`, `VN30`, `HNXINDEX`. All 103 symbols passed the `>= 250` valid-session floor (shortest: DVM, HNX-listed from 2022-07-19; SSB from 2021-03-24; OCB from 2021-01-28).
- **Schema**: `date, ticker, exchange, open, high, low, close, adj_close, volume, value_vnd, source`
  - `open/high/low/close` are **raw traded** prices in thousand VND (the price band applies to these); `adj_close` is the corporate-action adjusted close (use it for returns; adjusted OHL = raw × `adj_close/close`).
  - `volume` / `value_vnd` are order-matched (put-through excluded); CafeF matched value agrees with `close × volume × 1000` to within 0.3% (median) on every equity.
- **Provenance**: 175,696 rows CafeF; 901 rows `vndirect_gapfill` (sessions CafeF omitted, rebased onto CafeF's basis only when the adj/raw factor on both sides of the gap agrees). 126 CafeF rows failed the OHLC envelope check (e.g. `HNXINDEX` opens outside the day's range, `VN30` 2026-05-12 `high = 127.39`) and were all re-sourced from VNDirect; every rejected row is kept in `data/vn_market_ohlcv_quarantine.csv`.
- **Units**: both sources quote thousand VND; no 1000x mismatch on any symbol. 22 symbols (e.g. DP3, LPB, MWG, VND) show an **adjustment-basis** difference between sources (they disagree on historical corporate-action factors); raw prices agree, and the dataset uses CafeF's adjustment consistently.
- **Exchange label caveat**: `exchange` is the *current* listing venue. `data/vn_market_ohlcv_audit.json → per_ticker.*.band_breaches_by_year` counts raw moves beyond the configured band (ex-dates excluded); breaches cluster in years when a name traded on UPCoM/HNX before moving to HOSE (e.g. SHB 2020–21, VIX 2020, LPB 2020, BCM 2020).
- Full rebuild: `.\.venv\Scripts\python.exe ingestion/crawl_expanded_universe.py` (~21 min at 5 req/s; `--use-cache` re-normalizes from `data/bronze_ohlcv/expanded/` in seconds).


### 1a. Daily incremental refresh (`ingestion/update_ohlcv_incremental.py`)
Run by `.github/workflows/daily_ingest.yml` on weekdays at 16:15 ICT. Each run:
1. Re-fetches a trailing window (default 45 calendar days) per symbol through the same normalize, validate and repair rules as the full crawl (`crawl_expanded_universe.process_symbol`).
2. Splices the window onto the stored history ticker by ticker, only if:
   - the window shares at least **3** sessions with the stored history;
   - raw traded closes on the overlap agree to within **0.5%**;
   - the adjustment basis (`adj_close / close`) differs by one constant factor across the overlap.

   A factor other than 1.0 means the source re-adjusted its history after a dividend, bonus issue or split. In that case the stored `adj_close` history is rescaled by that factor, so returns across the splice stay exact.
3. Leaves a ticker that fails any check un-advanced for the day and reports it (`rejected_*` status). Nothing is fabricated.
4. Rewrites the gzip (deterministic, mtime 0) only when something changed, appends new quarantine rows, and records the run in `data/vn_market_ohlcv_audit.json → last_incremental_update`.

## 2. Source Adapters (`ingestion/`)
| Priority | Adapter | Endpoint | Data Retrieved | Reliability Controls |
|---|---|---|---|---|
| Primary | `ingestion/sources/cafef.py` | CafeF `PriceHistory.ashx` | Adjusted & raw OHLC, matched volume, matched value (VND) | Paginated fetch, exponential backoff retry (3x), zero-price quarantine |
| Secondary | `ingestion/sources/fallback_api.py` | VNDirect `dchart/history` | Daily OHLCV bars | Automatic failover when primary is empty, exponential backoff retry (3x) |
| Reconciliation | `ingestion/client.py` | Cross-source check | Close price divergence audit | Flags `>1.0%` relative close price divergence to `dq_quarantine` |

## 3. Data Quality Rules (`data_loader.py`, `databricks/silver_transform.py`)
1. **No Synthetic `0 -> 1` Coercion**: Legacy bug `GiaDongCua == 0 -> 1` permanently removed; non-positive prices are quarantined as `non_positive_price`.
2. **No Backward-Fill (`bfill`) Leakage**: Only causal forward-fill (`ffill`) is permitted after a ticker's first valid listing date; leading missing values stay `NaN` and are logged to `dq_quarantine`.
3. **Exchange Price-Band Validation**: Daily returns exceeding official exchange limits (`HOSE ±7%`, `HNX ±10%`, `UPCoM ±15%`) plus `0.5%` tick-rounding buffer are audited in `dq_quarantine`.
4. **OHLC envelope**: `low <= min(open, close)`, `max(open, close) <= high`, `low > 0`; failures are quarantined (`ohlc_envelope_violation`) and re-sourced from VNDirect.
5. **Corporate actions are never floor closes**: a raw move beyond the band on a date where `adj_close / close` changes is an ex-date; the band test then uses the adjusted move. Moves wider than the current band on the same basis are labelled `venue_band_or_transfer` (stock was on UPCoM/HNX before HOSE) and are flagged, kept, and excluded from floor streaks.
6. **Point-in-Time Membership Readiness**: `silver.index_membership` tracks `(index_code, ticker, effective_from, effective_to)` to eliminate survivorship bias once full historical exchange feeds are backfilled.

## 4. Legacy Fallback Dataset (`data_mode: "eod_close_proxy"`)
Used only when `data/vn_market_ohlcv.csv.gz` is absent; kept for the legacy HNX30 notebooks and regression tests.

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
