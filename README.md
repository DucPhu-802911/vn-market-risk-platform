<div align="center">

# VN Market Risk Platform

### Vietnam equity margin-risk monitor, 2,000-account stress-test engine & guarded morning broker brief

*From a university HNX30 analytics project to an institutional-style data & risk platform. Every number is computed from real market data.*

[![Live App on Render](https://img.shields.io/badge/Live_App-Render-46E3B7?style=for-the-badge&logo=render&logoColor=white)](https://vn-market-risk-workspace.onrender.com/)
[![Brief Archive on GitHub Pages](https://img.shields.io/badge/Brief_Archive-GitHub_Pages-222222?style=for-the-badge&logo=githubpages&logoColor=white)](https://ducphu-802911.github.io/HNX30-Financial-Analytics-Engine/)
[![Tests](https://img.shields.io/badge/tests-92_passed-0d9452?style=for-the-badge&logo=pytest&logoColor=white)](tests/)
[![Cost](https://img.shields.io/badge/cost-%240%2Fmonth-0d9452?style=for-the-badge)](render.yaml)

![React](https://img.shields.io/badge/React-TypeScript-3178C6?logo=typescript&logoColor=white)
![PySpark](https://img.shields.io/badge/PySpark-Databricks-FF3621?logo=databricks&logoColor=white)
![Unity Catalog](https://img.shields.io/badge/Unity_Catalog-Medallion-FF3621?logo=databricks&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Python_3.12-009688?logo=fastapi&logoColor=white)
![Power BI](https://img.shields.io/badge/Power_BI-DAX-F2C811?logo=powerbi&logoColor=black)
![GitHub Actions](https://img.shields.io/badge/CI%2FCD-GitHub_Actions-2088FF?logo=githubactions&logoColor=white)

</div>

> ### 🚀 Live Demo & Quick Access
> | What | Link | Notes |
> |---|---|---|
> | **Koyfin-style risk workspace** | **[vn-market-risk-workspace.onrender.com](https://vn-market-risk-workspace.onrender.com/)** | Static site, no cold start. Press **`/`** for the command bar and try `STRS` or `SHS`. |
> | Morning Brief archive | [ducphu-802911.github.io/HNX30-Financial-Analytics-Engine](https://ducphu-802911.github.io/HNX30-Financial-Analytics-Engine/) | Published by `morning_brief.yml` at 07:30 ICT on weekdays, once Pages is enabled ([setup guide](docs/github_about_setup.md)). |
> | Walk-forward validation report | [`docs/validation_report.md`](docs/validation_report.md) | Out-of-sample results, including where the model **loses** to a simpler baseline. |
> | Visual tour | [jump ↓](#-visual-product-tour) | 8 screenshots from the verified production build. |

**The business problem.** Vietnamese brokers lend on margin against HNX/HOSE collateral that can hit **floor-limit locks**: sessions with no bids, where a broker cannot sell collateral at any price. A risk desk needs three answers before the 09:00 open: *which tickers deserve a lower margin ratio today, what happens to the loan book if the market crashes like 2022, and what should brokers tell clients this morning.* This platform answers all three every trading day, at **$0/month** infrastructure cost.

| For a hiring manager | What it demonstrates |
|---|---|
| **Data Engineer** | GitHub Actions → CafeF/VNDirect ingestion with cross-source reconciliation → Databricks Unity Catalog Bronze/Silver/Gold (PySpark, Serverless, Asset Bundles) → DQ quarantine → Supabase + static JSON serving |
| **Data Analyst** | Koyfin-style React workspace, Power BI kit (Supabase M queries + DAX), 7-section broker brief with a numeric anti-hallucination guard |
| **Quantitative Risk Analyst** | 6-factor point-in-time risk score → tiers A–E → suggested margin ratio 0–50%; 2,000-account LTV stress test; walk-forward validation against baselines with zero look-ahead |

---

Built with strict quantitative engineering guardrails:
- **Zero Look-Ahead Bias**: Every risk metric, cross-sectional percentile rank, and walk-forward portfolio rebalance at date `t` uses strictly data `<= t`, verified by automated mutation tests (`tests/test_lookahead.py`, `tests/test_legacy_walkforward.py`).
- **Zero Hardcoded Risk Weights**: All factor weights, margin tier policies, exchange price bands (`HOSE 7% / HNX 10% / UPCoM 15%`), and alert thresholds live in `config/*.yml`.
- **Zero Fabricated Numbers**: Every metric in the dashboard bundle, validation report, and morning brief is computed deterministically from real historical HNX30 EOD data (`hnx30_daily_prices.csv`, **2020-01-02** to **2025-11-21**, **1,467** trading days).
- **Anti-Hallucination Numeric Guard**: Automated prose validation (`brief/llm_summary.py`) extracts every numeric token and rejects any LLM summary containing numbers absent from the computed data tables.

---

## 📸 Visual Product Tour

*All screenshots: production build (`web/dist`) at 1440×860, captured headlessly. Data as of 2025-11-21, the last session in the committed history.*

| | |
|---|---|
| **1 · Today's Risk (`RISK`): Koyfin-style 3-column desk**<br>Indices & breadth, risk-alert feed, top-riskiest tickers with margin cuts, normalized performance chart, ICB sector table, a 3×3 vol × liquidity matrix and the morning brief. Every panel is draggable, maximizable (`↗`, `Esc` restores) and persisted. Three presets: *Risk Desk Default*, *Morning Broker View*, *Compact Monitor*. | **2 · Risk Scorecard (`SCR`): Perspective-style grid**<br>All 30 HNX30 names × 16 columns: 6 risk factors, composite 0–100 score, 5-day score change, tier A–E and suggested margin ratio. Sort, group by sector or tier, filter, pick columns, export CSV. |
| [![Today's Risk](docs/screenshots/01_todays_risk_koyfin.png)](docs/screenshots/01_todays_risk_koyfin.png) | [![Risk Scorecard](docs/screenshots/02_scorecard_perspective.png)](docs/screenshots/02_scorecard_perspective.png) |
| **3 · Margin Stress Test (`STRS`): 2022 crash replay**<br>Replays each ticker's **real** worst 20-session drop of 2022 against a 2,000-account synthetic book: **1,146** margin calls, **773** forced sales, **134.51 bn VND** unrecoverable shortfall. Dual engine: instant client-side, or live FastAPI over the full book (`Engine: Live API · 2,000 accts`). | **4 · Morning Brief (`BRF`): numeric guard**<br>The 07:30 ICT broker brief in 7 sections. The executive summary passes the **Numeric Guard**: all 11 numeric tokens are verified against the computed tables, with 0 rejected, so an LLM summary cannot invent a number. |
| [![Stress Test](docs/screenshots/03_stress_test_workbench.png)](docs/screenshots/03_stress_test_workbench.png) | [![Morning Brief](docs/screenshots/04_morning_brief_guard.png)](docs/screenshots/04_morning_brief_guard.png) |
| **5 · Walk-Forward Validation (`VAL`)**<br>65 monthly out-of-sample rebalances (1,950 stock-months). The 6-factor score reaches **1.95×** lift over random, but the volatility-only baseline does better (**2.21×**). That result is reported, not hidden. | **6 · Security Deep-Dive (`SEC`): SHS**<br>Composite score 54.5 / 100 → Tier B → 40% margin, broken down into its 6 factors (raw metric → cross-sectional percentile → weight → contribution), plus price history, sector peers and the ticker's loan-book exposure. |
| [![Validation](docs/screenshots/05_walkforward_validation.png)](docs/screenshots/05_walkforward_validation.png) | [![Security Analysis](docs/screenshots/06_security_deepdive.png)](docs/screenshots/06_security_deepdive.png) |
| **7 · Dark Terminal theme**<br>One-click dark mode for the trading floor. Colour stays reserved for numbers, tier pills and chart lines. | **8 · `/` command bar (`cmdk`)**<br>Bloomberg/Koyfin-style function codes (`RISK`, `SCR`, `ALRT`, `STRS`, `BRF`, `VAL`, `PIPE`, `SEC`), ticker and sector search, theme, grid reset and a quick shock test, all from the keyboard. |
| [![Dark Terminal](docs/screenshots/07_dark_terminal.png)](docs/screenshots/07_dark_terminal.png) | [![Command Palette](docs/screenshots/08_command_palette.png)](docs/screenshots/08_command_palette.png) |

---

## 🏗️ System Architecture

```mermaid
flowchart LR
    subgraph SRC["Sources"]
        CAFEF["CafeF EOD API"]
        VND["VNDirect fallback API"]
        CSV["hnx30_daily_prices.csv<br/>2020-01-02 to 2025-11-21"]
    end

    subgraph GHA["GitHub Actions (cron, ICT)"]
        INGEST["daily_ingest.yml 16:30<br/>fetch + cross-source reconcile<br/>guarded merge_eod"]
        BRIEFWF["morning_brief.yml 07:30<br/>7-section brief + numeric guard"]
        CI["ci.yml<br/>pytest + npm build"]
    end

    subgraph DBX["Databricks Unity Catalog: vnmarket (Serverless)"]
        BRONZE[("Bronze<br/>/Volumes/vnmarket/bronze/raw")]
        SILVER[("Silver<br/>validated prices + dq_quarantine")]
        GOLD[("Gold<br/>risk scorecard, alerts, stress")]
        BRONZE --> SILVER --> GOLD
    end

    subgraph SERVE["Serving layer"]
        SUPA[("Supabase Postgres")]
        BUNDLE["dashboard_bundle.json<br/>static, about 2.3 MB"]
        API["FastAPI<br/>/api/stress-test, 2,000 accounts"]
    end

    subgraph USERS["Consumers"]
        RENDER["Render.com<br/>Koyfin React workspace"]
        PAGES["GitHub Pages<br/>brief archive"]
        PBI["Power BI<br/>DAX measures"]
    end

    CAFEF --> INGEST
    VND --> INGEST
    CSV --> INGEST
    INGEST -->|"Files API upload"| BRONZE
    INGEST -->|"jobs/run-now"| DBX
    GOLD -->|"sync_to_supabase"| SUPA
    INGEST -->|"build_dashboard_data.py"| BUNDLE
    BUNDLE --> RENDER
    API --> RENDER
    BRIEFWF --> PAGES
    SUPA --> PBI
```

Details: [`docs/architecture.md`](docs/architecture.md) · [`docs/data_contract.md`](docs/data_contract.md) · [`databricks/job.yml`](databricks/job.yml)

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
`daily_ingest.yml` fetches EOD partitions (+ HNX-Index) from the year of the CSV's last date, then runs `scripts/build_dashboard_data.py --merge-live --allow-ca-rescale`: [`ingestion/merge_eod.py`](ingestion/merge_eod.py) appends only verified new sessions to `hnx30_daily_prices.csv` (VND vs kVND unit check, 20-session overlap continuity, benchmark + 90% coverage gate, zero look-ahead/bfill/fabrication; history bytes never touched). It then rebuilds `dashboard_bundle.json`, `docs/validation_report.md` and the latest brief, runs [`scripts/detect_artifact_changes.py`](scripts/detect_artifact_changes.py) (ignores `generated_at` and timing-only diffs) and commits **only meaningful changes** back to `main`. Render auto-deploys on that push (Static Site `buildFilter: web/**`; the API rebuilds its bundle at build time). Disable with Actions variable `PUBLISH_ARTIFACTS=false`; if `main` is branch-protected, allow `github-actions[bot]` to push.

### 7. Power BI Desktop (Data Analyst Pack)
See [`powerbi/README.md`](powerbi/README.md) for Supabase Postgres connection queries ([`power_query_supabase.m`](powerbi/power_query_supabase.m)) and point-in-time DAX measures ([`measures.dax`](powerbi/measures.dax)).

---

## Transparent Limitations
1. **Offline Liquidity Proxy (`eod_close_proxy`)**: The committed `hnx30_daily_prices.csv` contains adjusted closing prices only. ADTV and Amihud illiquidity use strictly causal tier-based proxies until `ingestion/backfill.py` populates real OHLCV turnover (`data_mode="ohlcv_live"`).
2. **Survivorship Bias**: `hnx30_daily_prices.csv` covers the 30 current HNX30 constituents backfilled to 2020-01-02 (which explains why equal-weighted walk-forward strategies materially outperformed `HNXINDEX` over 2021–2025). The Silver layer includes `silver.index_membership` (`effective_from`, `effective_to`) for survivorship-free point-in-time backtesting once full exchange history is loaded.
3. **Guarded live merge (close prices only)**: `ingestion/merge_eod.py` appends verified sessions to `hnx30_daily_prices.csv`; tickers whose fetched overlap disagrees with history are quarantined and a date is held back unless the benchmark and ≥90% of tickers pass. With `--allow-ca-rescale`, a ticker whose source re-adjusted its entire history by one constant corporate-action factor (dividend/bonus/split) continues on the CSV's adjustment basis, so returns are exact but quoted price *levels* for that ticker differ from today's raw quote by that factor. Volume/value are not merged yet, so `data_mode` stays `eod_close_proxy`.
4. **Synthetic Margin Loan Book**: Real retail brokerage client balances are confidential; stress test metrics operate on a deterministic synthetic 2,000-account book (`seed=42`).
5. **Client-side stress engine is sampled**: The static workspace re-runs custom shocks on a deterministic 250-account sample (every 8th account), scaled ×8, using the same formula as the server engine. Untouched presets show the exact full-book result, and the Live API mode always runs all 2,000 accounts. Near threshold edges the sample can differ noticeably from the full book (e.g. −10% uniform: 376 vs 293 margin calls), so use the API engine for precise figures.

---

## 👋 About Me & Project Evolution

**Nguyen Hoang Duc Phu (Nguyễn Hoàng Đức Phú)**: Data Engineer · Data Analyst · Quantitative Risk Analyst
GitHub: [@DucPhu-802911](https://github.com/DucPhu-802911)

**Where it started.** The *HNX30 Financial Analytics Engine* began as a university project: a Python/Streamlit notebook-style app that loaded HNX30 closing prices, computed returns and volatility, and backtested a few portfolio ideas. It worked, but like many student backtests it quietly used future data, hardcoded its parameters, and could not say whether any of its signals were useful.

**What I turned it into.** I rebuilt it around a question a real Vietnamese brokerage risk desk faces every morning: *which collateral should get less margin today, and how much would the loan book lose in a 2022-style crash?*

| Then (university project) | Now (VN Market Risk Platform) |
|---|---|
| One-off scripts reading a CSV | Scheduled ingestion (CafeF + VNDirect fallback, cross-source reconciliation) → Databricks Unity Catalog Bronze/Silver/Gold with DQ quarantine → Supabase + static bundle |
| Backtests with silent look-ahead | Point-in-time engine: every metric at date `t` uses data `<= t`, enforced by mutation tests (`tests/test_lookahead.py`) |
| Hardcoded weights | All factor weights, tier rules and price bands in `config/risk_weights.yml` |
| "The strategy returned X%" | Walk-forward validation against **two baselines**, published even though the simpler volatility baseline wins (2.21× vs 1.95× lift) |
| Static charts | Koyfin-style React/TypeScript workspace, live FastAPI stress engine, Power BI kit, LLM brief with a numeric anti-hallucination guard |
| Manual runs | GitHub Actions CI (92 tests + production build), daily refresh loop, $0/month hosting on Render + GitHub Pages |

**Engineering principles I hold myself to.** Honest numbers over impressive numbers, tests that prove the invariants instead of just the happy path, and documenting limitations (proxy liquidity, survivorship bias, synthetic loan book) as plainly as the results.

**Roles I'm targeting:**
- **Data Engineer**: Medallion lakehouse design, PySpark on Databricks Serverless, Asset Bundles, idempotent ingestion, DQ gates, CI/CD.
- **Data Analyst**: Business-facing dashboards (React workspace, Power BI/DAX), clear KPI definitions, automated daily reporting.
- **Quantitative Risk Analyst**: Factor scoring, margin policy design, stress testing, out-of-sample validation with explicit baselines.

If this project is relevant to your team, I'd be glad to walk through it: [github.com/DucPhu-802911](https://github.com/DucPhu-802911).

---

## Documentation Index
- [Business Requirements (BRD)](docs/brd.md)
- [System Architecture](docs/architecture.md)
- [Data Sources & DQ Governance](docs/data_sources.md)
- [Data Dictionary](docs/data_dictionary.md)
- [Shared JSON Data Contract](docs/data_contract.md)
- [Walk-Forward Validation Report](docs/validation_report.md)
