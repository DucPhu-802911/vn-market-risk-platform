# VN Market Risk Platform (`vn-market-risk-platform`)

An institutional-grade **Vietnam Equity Margin Risk Monitor, Collateral Stress Test Engine, Medallion Data Platform, and Guarded Morning Market Brief** evolved from the legacy *HNX30 Financial Analytics Engine*.

Built with strict quantitative engineering guardrails:
- **Zero Look-Ahead Bias**: Every risk metric, cross-sectional percentile rank, and walk-forward portfolio rebalance at date `t` uses strictly data `<= t`, verified by automated mutation tests (`tests/test_lookahead.py`, `tests/test_legacy_walkforward.py`).
- **Zero Hardcoded Risk Weights**: All factor weights, margin tier policies, exchange price bands (`HOSE 7% / HNX 10% / UPCoM 15%`), and alert thresholds live in `config/*.yml`.
- **Zero Fabricated Numbers**: Every metric in the dashboard bundle, validation report, and morning brief is computed deterministically from real historical HNX30 EOD data (`hnx30_daily_prices.csv`, **2020-01-02** to **2025-11-21**, **1,467** trading days).
- **Anti-Hallucination Numeric Guard**: Automated prose validation (`brief/llm_summary.py`) extracts every numeric token and rejects any LLM summary containing numbers absent from the computed data tables.

---

## Core Modules

| Module | Directory / Entrypoint | Capabilities |
|---|---|---|
| **Quantitative Margin Risk Engine** | `risk/metrics.py`, `risk/scoring.py` | 6-factor point-in-time scorecard (`vol_20d`, `adtv_20d_inv`, `amihud_20d`, `floor_streak`, `max_drawdown_250d`, `beta_120d`), Margin Tiers `A–E` (`50% -> 0%`), 5 alert rules |
| **Collateral Stress Test Engine** | `risk/loan_book.py`, `risk/stress_test.py` | Deterministic 2,000-account synthetic margin loan book (`seed=42`, 1,574.11 bn VND collateral, 722.29 bn VND loans, 45.89% avg LTV), 3 canonical crash scenarios + custom live shocks |
| **Walk-Forward Validation** | `risk/validation.py`, `portfolio_manager.py` | Monthly point-in-time tail-risk evaluation vs Volatility-Only & Random baselines + zero-look-ahead Momentum/Low-Beta strategies net of 25 bps costs |
| **Morning Market Brief** | `brief/build_brief.py`, `brief/llm_summary.py` | 7-section institutional Jinja2 HTML email brief (`output_reports/briefs/latest_brief.html`), stale-data banner, numeric grounding guard |
| **Medallion Pipeline & Ingestion** | `ingestion/`, `databricks/`, `.github/workflows/` | Multi-source CafeF + VNDirect fallback fetchers, cross-source reconciliation, Bronze -> Silver + `dq_quarantine` -> Gold Delta tables (`databricks/job.yml`), Supabase sync, CI/CD |
| **Koyfin-Style Financial Workspace** | `web/` (React + Vite + TypeScript) | Dense institutional multi-panel terminal (`react-grid-layout`, `cmdk` `/` palette, `lightweight-charts`, Perspective-style `@tanstack/react-table` scorecard) with Bloomberg/Koyfin function codes (`RISK`, `SCR`, `ALRT`, `STRS`, `BRF`, `VAL`, `PIPE`, `SEC`) |
| **Power BI Analyst Kit** | `powerbi/` (`measures.dax`, `power_query_supabase.m`) | Ready-to-import Supabase Postgres M queries & point-in-time DAX measures (Risk Score, Tier Distribution, Expected Shortfall, Floor-Lock Alert Rate, Walk-Forward Precision@K) |
| **Serving & Deployment** | `scripts/build_dashboard_data.py`, `api/main.py`, `render.yaml` | Hybrid 0 VND serving: static `dashboard_bundle.json` (~2.29 MB) + FastAPI (`/api/bundle`, `/api/stress-test`, `/api/health`) + 1-click Render.com Blueprint |

---

## Measured Quantitative Results (Real HNX30 Data: 2020-01-02 to 2025-11-21)

### 1. Monthly Walk-Forward Tail-Risk Validation (`docs/validation_report.md`)
- **Bad Event Rule**: Forward 20-trading-day drawdown `<= -30%` OR `>= 3` consecutive HNX floor-limit closes (`daily return <= -9.5%`).
- **Evaluation Sample**: **65** monthly rebalances | **1,950** stock-months | **77** observed bad events (base rate **3.95%**).

| Model (Top 10% Flagged Strictly `<= t`) | Precision@Top-10% | Recall | Lift vs Random | Events Caught |
|---|---:|---:|---:|---:|
| **Margin Risk Scorecard (6-Factor)** | **7.69%** | **19.48%** | **1.95x** | 15 / 77 |
| Baseline 1: Volatility-Only (20D) | 8.72% | 22.08% | 2.21x | 17 / 77 |
| Baseline 2: Random Selection (Top 10%) | 3.95% | 10.00% | 1.00x | 8 / 77 |

> **Honest Interpretation**: Both quantitative models nearly doubled random tail-event detection (`1.95x` and `2.21x` lift). On this offline close-only dataset (`eod_close_proxy`), the Volatility-Only baseline edged out the 6-factor composite on pure price-drawdown capture because 40% of the 6-factor weight (`adtv_20d_inv` + `amihud_20d`) explicitly penalizes structural illiquidity risk (currently tier-proxied offline) rather than short-term price variance alone.

### 2. Canonical Margin Stress Test Summary (`seed=42`, 2,000 Accounts)

| Scenario | Shock | Floor Lock | Margin Calls | Force-Sell | Shortfall (Bn VND) | Locked Collateral (Bn VND) |
|---|---:|---:|---:|---:|---:|---:|
| Broad Market -10% (3 Sessions) | -10.0% | 0D | 293 | 0 | 0.00 | 0.00 |
| Real Estate & Financials Floor Lock | -27.1% | 3D | 332 | 61 | 7.85 | 34.39 |
| 2022 VN Market Crash Historical Replay | Real 2022 20D Drop | 2D | 1,146 | 773 | 134.51 | 338.73 |

### 3. Legacy Portfolio Strategies — Zero-Look-Ahead Walk-Forward Audit (Net of 25 bps)
| Strategy (Strict Walk-Forward `<= t-1`) | Net CAGR | Annualized Sharpe | Max Drawdown |
|---|---:|---:|---:|
| Walk-Forward Momentum (12M, net) | 50.00% | 1.04 | -64.95% |
| Walk-Forward Low-Beta (net) | 48.40% | 1.27 | -19.42% |
| HNX-Index Benchmark | 4.44% | 0.11 | -57.30% |

---

## Quickstart

### 1. Build Dashboard Data Bundle, Validation Report & Morning Brief
```powershell
.\.venv\Scripts\python.exe scripts/build_dashboard_data.py
```
Generates:
- `web/public/data/dashboard_bundle.json`
- `docs/validation_report.md`
- `output_reports/briefs/latest_brief.html`

### 2. Run Automated Guardrail & Unit Test Suite
```powershell
.\.venv\Scripts\pytest.exe -v
```

### 3. Launch Live FastAPI Stress-Test Server
```powershell
.\.venv\Scripts\uvicorn.exe api.main:app --reload --port 8000
```
Endpoints: `GET /api/health`, `GET /api/bundle`, `POST /api/stress-test`.

### 4. Launch Koyfin-Style React Workspace
```powershell
cd web
npm install
npm run dev
```

### 5. Deploy to Render.com (1-Click Free Blueprint)
This repository ships with [`render.yaml`](render.yaml) configured for Render Free Tier ($0/month):
1. In [Render Dashboard](https://dashboard.render.com), click **New + → Blueprint** and connect `DucPhu-802911/HNX30-Financial-Analytics-Engine`.
2. Render automatically provisions two free services:
   - **`vn-market-risk-workspace`** *(Static Site — 0 ms cold start)*: serves the built Koyfin React workspace (`web/dist`) with embedded `dashboard_bundle.json` and client-side live stress testing so CV links load instantaneously 24/7.
   - **`vn-market-risk-api`** *(Python FastAPI Web Service)*: serves live `/api/health`, `/api/bundle`, and `/api/stress-test` across all 2,000 synthetic accounts.

### 6. Databricks Free Edition Deployment
Target Workspace: `https://<your-workspace>.cloud.databricks.com/?o=<your-workspace-id>` (Workspace ID `<your-workspace-id>`, Open Sharing ID `<your-opensharing-id>`).
1. Run [`databricks/setup_unity_catalog.sql`](databricks/setup_unity_catalog.sql) once in Databricks SQL Editor to create catalog `vnmarket`, schemas `bronze/silver/gold`, and volume `/Volumes/vnmarket/bronze/raw`.
2. Add `DATABRICKS_TOKEN` (Personal Access Token) to GitHub Repository Secrets (see [`.env.example`](.env.example)).
3. Backfill EOD OHLCV and upload to Unity Catalog Volume:
   ```powershell
   .\.venv\Scripts\python.exe ingestion/backfill.py --start-year 2020 --end-year 2025 --universe hnx30 --cross-check
   .\.venv\Scripts\python.exe ingestion/upload_to_volume.py --local-dir data/bronze_ohlcv --volume-path /Volumes/vnmarket/bronze/raw
   ```
   The uploader uses `databricks-sdk` when installed, otherwise a pure-`requests` call to the Files API (`PUT /api/2.0/fs/files/Volumes/...`) — no extra dependency needed in GitHub Actions.
4. Deploy the Asset Bundle ([`databricks.yml`](databricks.yml) → [`databricks/job.yml`](databricks/job.yml)) to run the daily Serverless Medallion DAG (`bronze_ingest -> silver_transform -> gold_build -> sync_to_supabase`):
   ```powershell
   databricks bundle validate; databricks bundle deploy -t free_edition
   ```
   Bronze always unions the repo history (`hnx30_daily_prices.csv`) with every EOD CSV in the Volume (newer rows win) and bootstraps from history alone when the Volume is empty. Supabase sync reads `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` from env or secret scope `vnmarket` and logs `SKIPPED` when absent.
5. Optional GitHub → Databricks trigger: set Actions variable `DATABRICKS_JOB_ID`; `daily_ingest.yml` then calls `POST /api/2.1/jobs/run-now` after uploading (set bundle variable `schedule_pause_status=PAUSED` to avoid a duplicate 16:30 run).

### Daily Auto-Refresh Loop (GitHub → Render)
`daily_ingest.yml` rebuilds `dashboard_bundle.json`, `docs/validation_report.md` and the latest brief, runs [`scripts/detect_artifact_changes.py`](scripts/detect_artifact_changes.py) (ignores `generated_at` and timing-only diffs) and commits **only meaningful changes** back to `main`. Render auto-deploys on that push (Static Site `buildFilter: web/**`; the API rebuilds its bundle at build time). Disable with Actions variable `PUBLISH_ARTIFACTS=false`; if `main` is branch-protected, allow `github-actions[bot]` to push.

### 7. Power BI Desktop (Data Analyst Pack)
See [`powerbi/README.md`](powerbi/README.md) for Supabase Postgres connection queries ([`power_query_supabase.m`](powerbi/power_query_supabase.m)) and point-in-time DAX measures ([`measures.dax`](powerbi/measures.dax)).

---

## Transparent Limitations
1. **Offline Liquidity Proxy (`eod_close_proxy`)**: The committed `hnx30_daily_prices.csv` contains adjusted closing prices only. ADTV and Amihud illiquidity use strictly causal tier-based proxies until `ingestion/backfill.py` populates real OHLCV turnover (`data_mode="ohlcv_live"`).
2. **Survivorship Bias**: `hnx30_daily_prices.csv` covers the 30 current HNX30 constituents backfilled to 2020-01-02 (which explains why equal-weighted walk-forward strategies materially outperformed `HNXINDEX` over 2021–2025). The Silver layer includes `silver.index_membership` (`effective_from`, `effective_to`) for survivorship-free point-in-time backtesting once full exchange history is loaded.
3. **Live EOD feed not yet merged into the canonical CSV**: `daily_ingest.yml` lands fresh OHLCV partitions in `data/bronze_ohlcv/` → Databricks Bronze, but the static bundle is computed from the committed `hnx30_daily_prices.csv`; until those partitions are reconciled into that file (units/adjustment check), the hosted bundle's `as_of_date` only advances when the CSV is updated.
4. **Synthetic Margin Loan Book**: Real retail brokerage client balances are confidential; stress test metrics operate on a deterministic synthetic 2,000-account book (`seed=42`).

## Documentation Index
- [Business Requirements (BRD)](docs/brd.md)
- [System Architecture](docs/architecture.md)
- [Data Sources & DQ Governance](docs/data_sources.md)
- [Data Dictionary](docs/data_dictionary.md)
- [Shared JSON Data Contract](docs/data_contract.md)
- [Walk-Forward Validation Report](docs/validation_report.md)
