<div align="center">

# VN Market Risk Platform

### Vietnam equity margin-risk monitor for HOSE + HNX: point-in-time risk tiers, a 5,000-account stress engine and a guarded morning broker brief

*Built on real order-matched OHLCV for 100 HOSE and HNX stocks plus VN-Index, VN30 and HNX-Index, from 2020-01-02 to 2026-12-22. The core dashboard figures are computed from that data. Exceptions, each with its own source: the survivorship study adds delisted-ticker OHLCV (`data/delisted_ohlcv.csv.gz`), the broker margin-loan panel uses quarterly broker balance sheets (`data/broker_margin_debt.csv`), and MLST and the Risk Desk & AI Memo section use the full-market dataset (711 stocks, to 2026-12-22), the official exchange lists and the evaluation runs named next to each figure.*

[![Live App on Render](https://img.shields.io/badge/Live_App-Render-46E3B7?style=for-the-badge&logo=render&logoColor=white)](https://vn-market-risk-workspace.onrender.com/)
[![Brief Archive on GitHub Pages](https://img.shields.io/badge/Brief_Archive-GitHub_Pages-222222?style=for-the-badge&logo=githubpages&logoColor=white)](https://ducphu-802911.github.io/vn-market-risk-platform/)
[![Tests](https://img.shields.io/badge/tests-996_pytest_%2B_31_playwright-0d9452?style=for-the-badge&logo=pytest&logoColor=white)](tests/)
[![Cost](https://img.shields.io/badge/cost-%240%2Fmonth-0d9452?style=for-the-badge)](render.yaml)

![React](https://img.shields.io/badge/React-TypeScript-3178C6?logo=typescript&logoColor=white)
![PySpark](https://img.shields.io/badge/PySpark-Databricks-FF3621?logo=databricks&logoColor=white)
![Unity Catalog](https://img.shields.io/badge/Unity_Catalog-Medallion-FF3621?logo=databricks&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Python_3.12-009688?logo=fastapi&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-Vector_Search-DC244C)
![LangChain](https://img.shields.io/badge/LangChain-LangGraph-1C3C3C)
![AutoGen](https://img.shields.io/badge/AutoGen-Multi--Agent-0078D4)
![Power BI](https://img.shields.io/badge/Power_BI-DAX-F2C811?logo=powerbi&logoColor=black)
![GitHub Actions](https://img.shields.io/badge/CI%2FCD-GitHub_Actions-2088FF?logo=githubactions&logoColor=white)

</div>

> ### 🚀 Live Demo & Quick Access
> | What | Link | Notes |
> |---|---|---|
> | **Koyfin-style risk workspace** | **[vn-market-risk-workspace.onrender.com](https://vn-market-risk-workspace.onrender.com/)** | Static site with no cold start. Press **`/`** for the command bar, then try `STRS`, `HPG` or `SHS`. |
> | Morning Brief archive | [ducphu-802911.github.io/vn-market-risk-platform](https://ducphu-802911.github.io/vn-market-risk-platform/) | Published by `morning_brief.yml` at 07:30 ICT on weekdays. |
> | Walk-forward validation report | [`docs/validation_report.md`](docs/validation_report.md) | Out-of-sample results, including where the model **loses** to a simpler baseline. |
> | Visual tour | [jump ↓](#-visual-product-tour) | 11 screenshots from the verified production build. |

**The business problem.** Vietnamese brokers lend on margin against HOSE and HNX collateral. That collateral can hit **floor-limit locks**: sessions at the exchange's daily price limit (HOSE −7%, HNX −10%) with no buyers, when the broker cannot sell at any price. Before the 09:00 open, a risk desk needs three answers:

- Which tickers deserve a lower margin ratio today?
- What happens to the loan book if the market crashes the way it did in 2022–2023?
- What should brokers tell clients this morning?

This platform answers all three every trading day, at **$0/month** infrastructure cost.

**What this repository contains:**
- **Daily market data pipeline:** GitHub Actions incremental OHLCV refresh (CafeF primary, VNDirect cross-check and gap fill, overlap-verified splicing, corporate-action rescaling) feeding a Databricks Unity Catalog Bronze/Silver/Gold Medallion job with DQ quarantine and exchange price-band auditing, plus daily upsert to Supabase Postgres.
- **Quantitative margin risk & stress engine:** 6-factor point-in-time risk scorecard (`A–E` tiers, 0–50% suggested margin ratios), real ADTV/Amihud liquidity metrics, exchange-aware floor-limit detection (`HOSE ±7%`, `HNX ±10%`), a 5,000-account synthetic loan-book stress test (including a 2022–2023 crash replay), and zero-look-ahead monthly walk-forward validation.
- **Analytics workspace & reporting:** Koyfin-style React/TypeScript workspace (OHLC candles, HOSE/HNX filters, index comparison, drag-and-drop grid, `/` command bar), a 7-section morning broker brief with GitHub Pages archive, and a Power BI kit (M queries + DAX).
- **Regulation RAG & multi-framework AI agents:** Qdrant vector search over 597 chunks (574 from 10 regulation documents, 23 from internal methodology docs) of Vietnamese securities regulations (`gemini-embedding-001`, BM25 fallback), three agent runtimes sharing the same 5 tools (custom ReAct, LangChain/LangGraph ReAct, and an AutoGen 3-agent Margin Risk Committee), a value-level numeric anti-hallucination guard, and an MCP server (`mcp_server.py`).

---

Built with strict quantitative engineering guardrails:
- **Zero look-ahead bias.** Every risk metric, cross-sectional percentile rank and walk-forward rebalance at date `t` uses only data `<= t`. Mutation tests verify this (`tests/test_lookahead.py`, `tests/test_legacy_walkforward.py`).
- **Zero hardcoded risk weights.** Factor weights, margin tier policy, exchange price bands (`HOSE 7% / HNX 10% / UPCoM 15%`) and alert thresholds live in `config/*.yml`.
- **Zero fabricated numbers.** The core dashboard metrics, the validation report and the morning brief are computed deterministically from `data/vn_market_ohlcv.csv.gz` (panels with other sources are listed after this block):
  - **177,833** rows, **1,739** sessions (2020-01-02 to 2026-12-22)
  - **100** equities (70 HOSE + 30 HNX) and **3** indices
  - units: prices in thousand VND, volume in order-matched shares
  - `data_mode: "ohlcv_live"`
  - other sources: the survivorship study also uses `data/delisted_ohlcv.csv.gz`; the broker margin-loan panel uses `data/broker_margin_debt.csv` (quarterly broker balance sheets); MLST uses the full-market OHLCV (`data/full_market/`) and the official non-marginable lists (`data/margin_ineligible_lists.csv`)
- **Anti-hallucination numeric guard.** `brief/llm_summary.py` extracts every numeric token from the summary and rejects any LLM output that contains a number absent from the computed tables. Latest brief (2026-12-22): **11 / 11** tokens verified, **0** rejected.

---

## 📸 Visual Product Tour

*All screenshots: production build (`web/dist`) at 1440×860, captured with headless Chrome after a QA pass with **0 console errors** on every tab. Screenshots capture data as of **2026-12-04** (see Measured Quantitative Results below for the latest **2026-12-22** figures).*

| | |
|---|---|
| **1 · Today's Risk (`RISK`): Koyfin-style 3-column desk**<br>VN-Index / VN30 / HNX-Index / VN100 equal-weight with breadth, the risk-alert feed, the riskiest tickers with margin cuts, a normalized performance chart (indices + any ticker, loaded on demand), ICB sectors, a 3×3 volatility × liquidity matrix and the morning brief. Every panel is draggable, maximizable (`↗`) and persisted. | **2 · Risk Scorecard (`SCR`): Perspective-style grid**<br>All 100 names × 17 columns, with an **All / HOSE (70) / HNX (30)** exchange filter. Columns include the 6 risk factors, volume vs its 20-day average, a composite 0–100 score with 5-day change, tier A–E and the suggested margin ratio. Group by sector, tier or exchange; export CSV. |
| [![Today's Risk](docs/screenshots/01_todays_risk_koyfin.png)](docs/screenshots/01_todays_risk_koyfin.png) | [![Risk Scorecard](docs/screenshots/02_scorecard_perspective.png)](docs/screenshots/02_scorecard_perspective.png) |
| **3 · Margin Stress Test (`STRS`): exchange-aware floor locks**<br>5,000-account synthetic book (**15,056** positions, **3,939 bn VND** collateral). A 3-session floor lock costs −19.6% on HOSE but −27.1% on HNX. Replaying each ticker's real worst 20-session drop from 2022–2023 gives **2,547** margin calls, **1,586** forced sales and **264.77 bn VND** of unrecoverable shortfall. | **4 · Morning Brief (`BRF`): numeric guard**<br>The 07:30 ICT broker brief in 7 sections: indices, breadth with ceiling/floor hits, sector leaders, top traded value, unusual price/volume signals and margin alerts. The executive summary passes the **Numeric Guard**. |
| [![Stress Test](docs/screenshots/03_stress_test_workbench.png)](docs/screenshots/03_stress_test_workbench.png) | [![Morning Brief](docs/screenshots/04_morning_brief_guard.png)](docs/screenshots/04_morning_brief_guard.png) |
| **5 · Walk-Forward Validation (`VAL`)**<br>78 monthly out-of-sample rebalances (**7,731** stock-months). The 6-factor score reaches **2.12×** lift over random, but the volatility-only baseline does better (**2.35×**). That result is reported on screen, not hidden, together with precision by exchange. | **6 · Security Deep-Dive (`SEC`): HPG**<br>Real OHLC candles with a 20-day SMA and colored volume bars (crosshair legend: O/H/L/C, % change, volume vs 20-day average). Also shows the 6-factor score decomposition (raw metric → percentile → weight → contribution), sector peers and the ticker's loan-book exposure. Beta is measured against VN-Index for HOSE names and HNX-Index for HNX names. |
| [![Validation](docs/screenshots/05_walkforward_validation.png)](docs/screenshots/05_walkforward_validation.png) | [![Security Analysis](docs/screenshots/06_security_deepdive.png)](docs/screenshots/06_security_deepdive.png) |
| **7 · Dark Terminal theme**<br>One-click dark mode for the trading floor. Colour is reserved for numbers, tier pills and chart lines. | **8 · `/` command bar (`cmdk`)**<br>Bloomberg/Koyfin-style function codes (`RISK`, `SCR`, `ALRT`, `STRS`, `BOOK`, `DESK`, `CALL`, `AUDIT`, `MEMO`, `MLST`, `BRF`, `VAL`, `PIPE`, `SEC`, `AI`) and ticker or sector search. An exact ticker ranks first: `PDR` + Enter opens its `SEC` page. (Screenshot captured before `BOOK` and Phases 3–4 desk panels were added.) |
| [![Dark Terminal](docs/screenshots/07_dark_terminal.png)](docs/screenshots/07_dark_terminal.png) | [![Command Palette](docs/screenshots/08_command_palette.png)](docs/screenshots/08_command_palette.png) |
| **9 · Risk Alerts (`ALRT`)**<br>Tier downgrades, entries into the high-risk zone, 5-day score spikes and **volume spikes** (≥3× the 20-day average, from real volume), filterable by exchange and severity. Each alert links to `SEC`. | **10 · Pipeline Health & DQ (`PIPE`)**<br>Medallion run log and a DQ quarantine inspector: OHLC-envelope failures repaired from VNDirect. An **exchange price-band audit** separates corporate actions, HNX/UPCoM→HOSE venue transfers and unadjusted outliers from genuine limit moves. |
| [![Risk Alerts](docs/screenshots/09_risk_alerts.png)](docs/screenshots/09_risk_alerts.png) | [![Pipeline Health](docs/screenshots/10_pipeline_dq.png)](docs/screenshots/10_pipeline_dq.png) |
| **11 · AI Risk Agent (`AI`): ReAct + regulation RAG**<br>For "Compare HOSE vs HNX price bands, then stress a 15% drop with 3 floor-lock days", the agent called `search_regulations` and `run_stress_test`. It answered with figures that passed the numeric guard and cited [1]–[4], each with document, Điều/Mục, source link and status note. The trace shows every tool call with its latency and tokens. Captured with the custom ReAct engine before the LangChain and AutoGen modes were added, so the mode switch shows two options; it now has four (ReAct, LangChain, AutoGen · Committee, Q&A). | **What the agent can call**<br>`get_scorecard`, `top_risk`, `run_stress_test` (full 5,000-account book), `get_alerts` and `search_regulations` (Qdrant vector search over 597 chunks (574 from 10 regulation documents, 23 from internal methodology docs), BM25 fallback). The same tools are served over MCP (`mcp_server.py`). |
| [![AI Agent](docs/screenshots/11_ai_agent_rag.png)](docs/screenshots/11_ai_agent_rag.png) | |

---

## 🏗️ System Architecture

```mermaid
flowchart LR
    subgraph SRC["Sources"]
        CAFEF["CafeF OHLCV<br/>(primary)"]
        VND["VNDirect<br/>(cross-check + gap fill)"]
        GZ["data/vn_market_ohlcv.csv.gz<br/>100 equities + 3 indices<br/>2020-01-02 to 2026-12-22"]
    end

    subgraph GHA["GitHub Actions (cron, ICT)"]
        INGEST["daily_ingest.yml 16:23 + 19:37 ICT<br/>incremental refresh<br/>overlap-verified splice"]
        BRIEFWF["morning_brief.yml 07:30<br/>7-section brief + numeric guard"]
        CI["ci.yml<br/>pytest + npm build + secret scan"]
    end

    subgraph DBX["Databricks Unity Catalog: vnmarket (Serverless, Git source)"]
        BRONZE[("bronze.raw_ohlcv")]
        SILVER[("silver.fact_ohlcv_daily<br/>+ dq_quarantine")]
        GOLD[("gold.margin_risk_daily<br/>scores, tiers, alerts")]
        BRONZE --> SILVER --> GOLD
    end

    subgraph SERVE["Serving layer"]
        BUNDLE["dashboard_bundle.json 0.65 MiB<br/>+ 100 lazy ticker files"]
        API["FastAPI<br/>/api/stress-test (5,000 accts)<br/>/api/ai/chat · /agent · /committee"]
        SUPA[("Supabase Postgres<br/>daily sync (RLS on)")]
    end

    subgraph USERS["Consumers"]
        RENDER["Render.com<br/>Koyfin React workspace"]
        PAGES["GitHub Pages<br/>brief archive"]
        PBI["Power BI<br/>DAX measures"]
    end

    CAFEF --> INGEST
    VND --> INGEST
    INGEST -->|"commit if changed"| GZ
    GZ -->|"build_dashboard_data.py"| BUNDLE
    INGEST -->|"jobs/run-now after commit"| DBX
    GZ -->|"Git checkout"| BRONZE
    GOLD -->|"sync_to_supabase"| SUPA
    BUNDLE --> RENDER
    API --> RENDER
    BRIEFWF --> PAGES
    SUPA --> PBI
```

Details: [`docs/architecture.md`](docs/architecture.md) · [`docs/data_contract.md`](docs/data_contract.md) · [`docs/data_sources.md`](docs/data_sources.md) · [`databricks/job.yml`](databricks/job.yml)

---

## Core Modules

| Module | Directory / Entrypoint | Capabilities |
|---|---|---|
| **OHLCV ingestion** | `ingestion/crawl_expanded_universe.py`, `ingestion/update_ohlcv_incremental.py` | Full backfill for 103 symbols. Each daily run re-fetches a 45-day window and splices it onto stored history only when raw closes agree on ≥3 overlapping sessions (±0.5%). A constant adjustment-factor change (dividend, bonus issue, split) rescales the stored `adj_close`, so returns stay exact. A ticker that fails the checks is not advanced that day; nothing is fabricated. |
| **Quantitative margin risk engine** | `risk/metrics.py`, `risk/scoring.py` | 6-factor point-in-time scorecard: `vol_20d`, `adtv_20d_inv`, `amihud_20d`, floor pressure, `max_drawdown_250d`, `beta_120d`. Margin tiers `A–E` (50% → 0%), a minimum-ADTV eligibility rule and 5 alert rules, including volume spikes. |
| **Collateral stress test engine** | `risk/loan_book.py`, `risk/stress_test.py` | Deterministic 5,000-account synthetic book (`seed=42`, as of 2026-12-22): 15,169 positions, 3,912.70 bn VND collateral, 1,847.96 bn VND loans, 47.23% average LTV. Floor-lock depth follows each position's exchange band. Ships 3 canonical scenarios plus custom live shocks. |
| **Walk-forward validation** | `risk/validation.py`, `portfolio_manager.py` | Monthly point-in-time tail-risk evaluation against Volatility-Only and Random baselines, broken down by exchange. Also runs zero-look-ahead Momentum and Low-Beta strategies net of 25 bps costs, with a liquidity caveat. |
| **Morning market brief** | `brief/build_brief.py`, `brief/llm_summary.py` | 7-section Jinja2 HTML email brief (`output_reports/briefs/latest_brief.html`), stale-data banner, numeric grounding guard, optional Gemini summary. |
| **Medallion pipeline** | `databricks/`, `.github/workflows/` | `bronze.raw_ohlcv` → `silver.fact_ohlcv_daily` + `silver.dq_quarantine` (OHLC envelope, non-positive prices, band breaches flagged and kept) → `gold.margin_risk_daily`. The pandas core in `databricks/ohlcv_medallion.py` is shared by Spark, local runs and the tests, so Gold matches the web bundle exactly. |
| **Koyfin-style financial workspace** | `web/` (React + Vite + TypeScript) | `react-grid-layout`, a `cmdk` `/` palette, `lightweight-charts` candlesticks and volume, and a `@tanstack/react-table` scorecard. Per-ticker history loads lazily from `data/tickers/{TICKER}.json`. The `AI` tab supports four modes: **ReAct**, **LangChain**, **AutoGen · Committee** (3-agent deliberation transcript), and **Q&A**, displaying tool traces, citations and the Guard Ledger. |
| **Serving & deployment** | `scripts/build_dashboard_data.py`, `api/main.py`, `render.yaml` | Static `dashboard_bundle.json` (0.65 MiB, 0.09 MiB gzip, 2026-12-22 build) and 100 per-ticker files, served from a Render static site. FastAPI exposes `/api/bundle`, `/api/stress-test`, `/api/health`, `/api/ai/chat`, `/api/ai/agent` (`engine=custom\|langchain`), `/api/ai/committee` and `/api/rag/search`. A `Dockerfile` and `docker-compose.yml` (API + Qdrant) run the same service locally. |
| **Regulation RAG + AI agents** | `rag/`, `scripts/build_rag_*.py`, `scripts/eval_*.py`, `mcp_server.py` | Legal-structure chunking (597 chunks), `gemini-embedding-001` vectors in Qdrant, BM25 fallback, token budgeting, three agent runtimes over 5 shared tools (`rag/agent.py` custom ReAct, `rag/langchain_agent.py` LangChain/LangGraph ReAct, `rag/autogen_committee.py` AutoGen 3-agent committee), numeric grounding guard, offline retrieval evaluation in CI and an MCP server. |
| **Supabase + Power BI kit** | `supabase/schema.sql`, `databricks/sync_to_supabase.py`, `powerbi/` | The last Databricks task upserts the daily Gold scorecard and alerts into Supabase Postgres. Row Level Security keeps the public key out, and the secret key is stored in a Databricks secret scope. Power BI M queries and point-in-time DAX measures read those tables. |

---

## Risk Desk & AI Memo (Phases 1–4)

Phases 1–4 extend the platform from read-only market risk monitoring into a daily margin-risk decision workflow for HOSE and HNX securities:

1. **Review full-market ticker proposals (`DESK`):** after each EOD run, the system proposes `remove`, `cut_ratio`, `restore`, or `no_change` across listed HOSE + HNX common stocks, combining official exchange non-marginable lists (hard 0% rule), risk tiers, corporate disclosures, and marginability model scores.
2. **Decide with maker/checker controls (`DESK`, `AUDIT`):** a risk analyst (maker) accepts a proposal as is or overrides it with a mandatory reason, groups decisions into a batch, and submits it; a different head of risk (checker) approves or rejects. Approved batches publish a new immutable policy version and queue call-list recomputation.
3. **Monitor early-warning accounts & export (`CALL`, `AUDIT`):** operations inspects the daily call list computed under the **current policy** (bootstrap v1, then the latest checker-approved version) and a 1-session exchange-band drop, and downloads CSV + JSON + SHA-256 export bundles.
4. **Draft and approve the daily risk memo (`MEMO`) & inspect validation (`MLST`):** the desk reviews a 5-section Vietnamese daily risk memo with grounded figures and regulation citations, edits commentary notes within grounding rules, approves it under maker/checker controls, and inspects out-of-sample model validation against official exchange lists.

### 1. Phase 1 — Full-Market Data, Official Lists & Disclosures

- **Full-market OHLCV** (`data/full_market_audit.json`, `data_mode: "ohlcv_live_full_market"`): **711** HOSE + HNX tickers with history (**412** HOSE, **299** HNX; 2020-01-02 to 2026-12-18), **1,136,609** rows (**1,129,626** CafeF + **6,983** VNDirect gap-fill) stored across 84 monthly Parquet partitions (`data/full_market/`), and **647** quarantine rows (**640** `ohlc_envelope_violation`, **7** `weekend_session`; **607** repaired from fallback).
- **Official non-marginable lists** (`data/margin_ineligible_lists.csv`, verified with pandas): **4,643** rows across announce dates **2018-01-05** to **2026-12-02** — HNX **34** `full_list` dates; HOSE **20** `full_list` dates plus **149** `addition` and **68** `removal` notice dates. `announce_date` is the strict point-in-time visibility key.
- **Disclosures & PIT financials** (`data/disclosures_audit.json`): **4,070** disclosure events covering **607** unique tickers (warning, control, restriction, suspension, audit opinions, late filings, after-tax losses), backed by Vietcap IQ point-in-time financial statements covering **711** tickers (**29,463** rows, `2018Q1–2026Q3`).

### 2. Phase 2 — Marginability Model (`docs/validation_report.md` §6, `data/marginability_eval.json`)

The marginability model forecasts `newly_added_next` — which currently-marginable HOSE + HNX common stocks will appear on the next adjacent quarterly official non-marginable list — using strict walk-forward folds with label maturity (`row.as_of < t AND row.next_list_announce_date <= t`) and nested family/hyper-parameter selection (`logistic_regression` vs `hist_gradient_boosting`) inside each fold's matured training window.

- **Test-fold coverage:** **38** test folds evaluated (**31** included in macro averages, **7** excluded `< 3` positives; **4** warmup folds skipped), **10,645** stock-quarters, **328** positives (base rate **3.08%**, included-fold base rate **3.54%**). Review budget: top **20** names per exchange per quarter.

| Model / Baseline | Macro PR-AUC | Pooled PR-AUC | Macro ROC-AUC | Pooled ROC-AUC | Macro P@20 | Lift@20 | Macro R@20 | Pooled Brier |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Selected Procedure (Nested LR/HGB)** | 0.3134 | 0.1588 | 0.7981 | 0.7807 | 21.29% | 6.02x | 43.19% | 0.0291 |
| Baseline (a): Current Tier Rule (D/E) | 0.0428 | 0.0364 | 0.5672 | 0.5758 | 4.35% | 1.23x | 8.62% | 0.6076 |
| Baseline (b): Published-Rule Proxy | 0.0665 | 0.0347 | 0.5392 | 0.5165 | 5.30% | 1.50x | 14.36% | 0.0389 |
| Baseline (c): Logistic Regression (Fixed) | 0.3136 | 0.1733 | 0.8074 | 0.7757 | 21.77% | 6.15x | 43.58% | 0.0293 |
| Model: HistGradientBoosting (Fixed) | 0.2840 | 0.1708 | 0.8062 | 0.8011 | 21.45% | 6.06x | 41.93% | 0.0279 |

- **Production artifact** (`models/marginability.joblib`, 84.9 KB, `model_version=0.1.0`): **HistGradientBoosting** (`hist_gradient_boosting`), selected on the latest matured training window's nested inner split (`2020-01-07..2026-07-09`, inner cutoff `2026-07-09`, inner Macro PR-AUC **0.5611** vs Logistic Regression **0.5139**), trained on **11,510** rows / **367** positives with label cutoff `2026-10-08`. Outer test folds are never used for selection.
- **Secondary task `removed_next`** (`docs/validation_report.md` §6): **38** test folds (**29** included), **1,879** stock-quarters, **299** removals (base rate **15.91%**). Selected Procedure Macro PR-AUC **0.4446** vs Current Tier Rule **0.2065** and Published-Rule Proxy **0.2340** (Fixed Logistic Regression **0.4443**, Fixed HistGradientBoosting **0.4690**).

> **Honest finding (marginability).** The headline Selected Procedure (Nested LR/HGB) achieves Macro PR-AUC **0.3134**, which is about equal to the fixed Logistic Regression baseline (**0.3136**), not better. It beats only the rule baselines: Current Tier Rule (**0.0428**) and Published-Rule Proxy (**0.0665**). Lift@20 is measured against the **3.54%** base rate of the 31 included folds.
>
> **Survivorship.** The model universe is the **711** currently listed stocks plus **15** verified delisted tickers; older delisted or UPCoM-migrated names are missing, and **10** stocks that left before the next list are excluded rather than labelled 0. HOSE list history starts in 2022Q1 (`docs/validation_report.md` §6).

### 3. Phase 3 — Maker/Checker Risk Desk on Supabase (`docs/desk_workflow.md`, `supabase/migrations/`, `api/desk_routes.py`, `api/desk_auth.py`)

- **Daily proposals (`risk/desk/proposals.py`):** generates `remove`, `cut_ratio`, `restore`, or `no_change` proposals for all HOSE + HNX common stocks using config-driven thresholds (`config/desk_workflow.yml`). For any ticker on the latest official non-marginable list the proposal is **0%** (`remove`, or `no_change` if the policy already has 0%) and a positive ratio cannot be approved; until the batch is approved, the call list keeps the current policy's ratio. Unacted proposals carry over and refresh while preserving revision history.
- **Account early warning & call list (`risk/desk/calls.py`):** computes stressed account LTV under the **current policy** (the bootstrap v1 at first, then the latest checker-approved version, never a pending draft) and a 1-session exchange-band drop (`HOSE 7%`, `HNX 10%`). Call rows are precomputed in GitHub Actions (`scripts/build_desk_state.py`) and paginated inside Postgres (`desk_read_calls`) so HTTP routes stay within Render's 512 MB limit. The desk loan book is synthetic, from the same generator (`risk/loan_book.py`, `seed=42`); it is not client data.
- **State machine, auth & audit:** proposals move `proposed -> decided (approve | override with reason)`; decisions are grouped into a batch that moves `draft -> submitted -> approved | rejected` (a different checker, no self-check), and only an `approved` batch can become `exported`. Postgres serializes transitions per workspace, enforces UUID `Idempotency-Key` deduplication (exact replay returns `200`, payload mismatch returns `409`), and writes every state change to an append-only `audit_log` protected by immutable triggers. `api/desk_auth.py` validates bearer tokens via Supabase Auth `/auth/v1/user` and resolves roles strictly from `workspace_members` (never JWT metadata). Visitors are read-only with one exception: a visitor may register and download a `call_only` export (current-policy call list), which writes an `exports` row and an `audit_log` row under a server-assigned visitor actor, rate-limited per minute (`docs/data_contract.md`).
- **Supabase Postgres & nightly demo sandbox:** across `supabase/migrations/20261213_desk_workflow.sql` through `20261221_desk_rotate_session_scope.sql`, the desk schema defines **19** desk tables — all **19** with Row Level Security enabled and zero `anon`/`authenticated` privileges — and **32** `desk_*` SQL functions. Pipeline runs write to the `system` workspace (unreachable from the public API, `403`); public demo writes act inside an active `demo` workspace recreated nightly at 00:17 ICT (`desk_sandbox_reset.yml` / `desk_rotate_demo`) from `system` state, with retired demo workspaces kept read-only for 7 days before `desk_purge_retired_demo` drops expired audit partitions and workspace rows.
- **Exports:** documented CSV + JSON + manifest + **SHA-256** checksum (`export_artifacts`, `exports`), verified on download (`X-Export-Sha256`). Operational call lists under the current policy are exportable without checker approval; policy changes require maker + checker approval before export.

### 4. Phase 4 — Grounded Daily Risk Memo & `MEMO` / `MLST` Panels (`risk/desk/memo.py`, `docs/rag_eval_report.md`, `web/src/components/desk/`)

- **5-section Vietnamese memo:** covers `market_overview`, `proposals_and_decisions`, `early_warning_calls`, `disclosures_and_watch`, and `regulatory_basis` from causal session state (`<= as_of`). Early-warning inputs are strictly aggregated (account IDs are stripped and blocked from prompts and prose).
- **Deterministic template by default & grounding guard:** `memo.llm_enabled: false` in `config/desk_workflow.yml`, so the desk runs deterministically with no `GEMINI_API_KEY` (BM25 retrieval fallback). Every figure passes `verify_numeric_grounding` (including directional sign), and regulatory statements must carry valid `[n]` citations to the regulation RAG corpus (expanded in Phase 4 to **597** chunks and **35** eval questions with `1205/QĐ-UBCK`, `96/2020/TT-BTC`, and `68/2024/TT-BTC`; `docs/rag_eval_report.md`).
- **Memo API (`api/desk_routes.py`):** `GET /api/desk/workspaces/{workspace_id}/memos` (cursor-paged list) and `GET .../memos/{memo_id}` (memo + revisions) for every role; `POST .../memos/draft` (maker or checker), `POST .../memos/{memo_id}/edit` and `.../submit` (maker), `POST .../memos/{memo_id}/review` (a checker who is not the memo's maker, its human revision-1 publisher or an editing maker). Every mutation needs a UUID `Idempotency-Key`; edit, submit and review also carry the expected revision.
- **Maker edits & checker approval:** maker edits (`POST /api/desk/workspaces/{workspace_id}/memos/{memo_id}/edit`) are limited to verbatim generated items from revision 1 (which may be removed or reordered, never rewritten, split, or nested) plus top-level figure-free commentary notes (`Ghi chú: ...`) placed after generated items, re-validated for grounding, citations, and account-ID redaction. Revisions are stored in immutable `memo_revisions` + `audit_log` and approved or rejected by a different checker.
- **New workspace panels (`web/src/components/CommandPalette.tsx`):** adds `DESK`, `CALL`, `AUDIT`, `MEMO`, and `MLST` (plus `BOOK`) to the `/` command bar alongside `RISK`, `SCR`, `ALRT`, `STRS`, `BRF`, `VAL`, `PIPE`, `SEC`, and `AI`. `MEMO` displays the 5-section Vietnamese draft, clickable `[n]` citation details, revision history, and maker/checker controls; `MLST` surfaces Phase 2 validation metrics vs baselines, HOSE/HNX breakdown, secondary `removed_next` results, and the top-50 watchlist.

**Daily Risk Memo Evaluation** (`docs/rag_eval_report.md`, `scripts/eval_memo.py` — 6 real trading days in `data/rag/eval/memo_eval_days.jsonl`, mode **offline**):

| Metric | Value |
|---|---:|
| Numeric grounding pass rate | 100% |
| Citation precision (cited refs that are regulations) | 100% |
| Expected regulation recall | 100% |
| Section completeness | 100% |
| Fact recall (fact in memo facts and stated in text) | 100% |
| Fallback rate | 0% |
| PII leaks | 0 |
| Memo build latency median / max | 141.0 ms / 234.0 ms |

> **Honest caveats (memo eval & loan book).** Evaluation covers 6 trading days using the **offline** deterministic template only; the Gemini drafting path is off by default (`memo.llm_enabled: false`), so no live LLM memo numbers exist. The committed marginability model's scores are withheld on every evaluated day because its label cutoff is `2026-10-08`. Expected regulation recall is **100%** on these 6 days (it was 60% before retrieval took one passage per distinct regulation first and queried TT 121 margin lending separately); it measures 5 fixed expected documents with offline BM25 only. The desk loan book is synthetic (same generator as `STRS`, not client data) and stressed, so call figures test grounding rather than client realism.

### 5. Verification, Tests & CI Process

- **Python tests (`pytest --collect-only -q`):** **996** tests collected (**486** under `tests/desk/`); Postgres-backed desk persistence tests require `DESK_TEST_DATABASE_URL` and skip cleanly when unset.
- **Web tests (`web/tests/`):** **31** Playwright E2E tests in `web/tests/desk-workflow.spec.ts` (`npx playwright test --list`) and **28** Node unit/client tests (`web/tests/desk-client.test.cjs`, `web/tests/web_utils.test.mjs`).
- **CI & review (`.github/workflows/ci.yml`):** pull requests into `main` run 4 CI jobs (`secret-scan`, `test-python`, `test-desk-postgres`, `build-web`); the Phase 1–4 pull requests were also reviewed by a second model family (Gemini and ChatGPT) before merge.

---

## 🤖 AI Risk Agents & Regulation RAG (`rag/`)

The `AI` tab answers questions that combine live market-risk data with Vietnamese securities regulations, using five shared tools (`get_scorecard`, `top_risk`, `run_stress_test`, `get_alerts`, `search_regulations`) and a value-level numeric guard. Three orchestration runtimes are available in the API and UI:

| Runtime | Implementation | Endpoint | How it works |
|---|---|---|---|
| **Custom ReAct** | `rag/agent.py` | `POST /api/ai/agent` (`engine="custom"`) | Native Gemini function-calling loop (max 6 steps, 38 s / 12k-token budget, pinned model per run, 1 repair turn). |
| **LangChain / LangGraph ReAct** | `rag/langchain_agent.py` | `POST /api/ai/agent` (`engine="langchain"`) | Wraps the 5 `ToolBox` functions as Pydantic-validated LangChain `StructuredTool`s in a LangGraph `StateGraph` ReAct loop (`ToolNode` + `tools_condition`) with `ChatGoogleGenerativeAI`, model fallback chain, 32 s run budget and 1 guard repair turn. |
| **AutoGen 3-Agent Committee** | `rag/autogen_committee.py` | `POST /api/ai/committee` | `autogen-agentchat` `RoundRobinGroupChat` with three roles: `Quant_Risk_Analyst` (4 risk/stress tools) → `Compliance_Officer` (`search_regulations`) → `Risk_Committee_Chair` (synthesizes committee memo, verified by the numeric guard), via Gemini's OpenAI-compatible endpoint, 45 s run budget. |

```mermaid
flowchart TD
    Q["Question (VI / EN)"] --> ORCH["Agent Runtime<br/>Custom ReAct · LangGraph ReAct · AutoGen Committee"]
    ORCH --> T1["get_scorecard / top_risk"]
    ORCH --> T2["run_stress_test<br/>(5,000 accounts)"]
    ORCH --> T3["get_alerts"]
    ORCH --> T4["search_regulations"]
    T4 --> R["Qdrant vectors (768d) + BM25<br/>597 chunks with Điều/khoản citations"]
    T1 & T2 & T3 & R --> G{"Numeric guard<br/>numbers grounded in tool outputs"}
    G -->|pass| OUT["Answer + [n] citations + trace / turns"]
    G -->|fail| FIX["1 repair turn → deterministic summary"]
```

**Corpus.** The search covers 10 regulation documents (574 chunks) plus snapshots of 4 internal methodology documents (23 chunks). Source URLs, access dates and status notes are in `data/rag/sources.json`, and the extracted text is in `data/rag/text/`. The regulations are:
- Luật Chứng khoán 54/2019/QH14
- Thông tư 120/2020/TT-BTC and 121/2020/TT-BTC
- Quy chế giao dịch ký quỹ 87/QĐ-UBCK and its amendment 1205/QĐ-UBCK
- Thông tư 96/2020/TT-BTC (information disclosure) and 68/2024/TT-BTC (amendments to the trading circulars)
- HOSE quy chế 352/QĐ-SGDHCM
- HOSE and HNX trading-rule summaries (2025)

The texts are the original promulgated versions, not consolidated with later amendments. Each citation carries that status note, and the agent repeats it.

**Pipeline.**
1. **Parsing.** PDF uses `pypdf`. For HTML, BeautifulSoup picks the DOM block that holds the most `Điều N.` lines.
2. **Chunking.** Chunks follow the legal structure: one chunk per Điều, with long articles split on khoản. Every chunk keeps its article header. A line counts as an article heading only if its number continues the sequence, so a reference such as "theo Điều 9" cannot open a fake article. When a promulgating decision is followed by a regulation that restarts at Điều 1, the two become separate parts, cited as "87/QĐ-UBCK, Quy chế, Điều 9".
3. **Embedding.** Chunks are embedded with `gemini-embedding-001` (768 dimensions, L2-normalised). The index is precomputed and committed: 0.87 MiB of float16 vectors.
4. **Vector store.** At API start-up the index loads into an in-process Qdrant (`:memory:`). With `docker compose` the API uses a Qdrant server instead.
5. **Lexical search.** BM25 indexes syllable unigrams and bigrams with diacritic folding, so "ky quy" matches "ký quỹ".
6. **Token budget.** Passages are packed into a 2,500-token budget per search; the estimate is calibrated on Gemini `countTokens` at about 3.75 characters per token for Vietnamese. Above 12,000 estimated context tokens, tool use is switched off and the model must answer. Each response reports the token count.

**Measured results.** The full report is [`docs/rag_eval_report.md`](docs/rag_eval_report.md). The retrieval evaluation runs offline in CI with cached query vectors, on 35 labelled VI/EN questions with relevance set at article level (index built 2026-12-19):

| Retriever | Hit@1 | Hit@3 | Hit@5 | MRR@10 |
|---|---:|---:|---:|---:|
| BM25 | 62.9% | 71.4% | 74.3% | 0.681 |
| **Dense vector (Qdrant)** | **88.6%** | **100%** | **100%** | **0.938** |
| Hybrid (equal-weight RRF) | 68.6% | 80.0% | 88.6% | 0.767 |

> **Honest finding.** On paraphrased and English questions, lexical matching misses ("tăng giảm tối đa" vs "biên độ", "short selling" vs "bán khống"). Equal-weight RRF lets that weak ranker pull the fused ranking down. The agent therefore uses dense retrieval, with BM25 as an automatic fallback when no embedding is available (no key, quota, network). The fusion weights were deliberately **not** tuned on this 35-question set, because that would overfit the evaluation.

The live agent evaluation used 10 mixed data and regulation questions on the Gemini free tier (`scripts/eval_agent_live.py`):
- numeric-guard pass rate: **100%**
- tool-selection accuracy: **100%** (every required tool was called)
- citation rate when a regulation was needed: **100%**
- end-to-end latency: **2.9 s** median, **3.4 s** max
- about 3.9k tokens per answer

**Engineering details.**
- Gemini thinking models reject a conversation history that switches model mid-run, so the custom ReAct client pins the first model that answers and retries a per-minute 429 on that same model.
- In the AutoGen committee, `Quant_Risk_Analyst` and `Compliance_Officer` run with `reflect_on_tool_use=False` because Gemini's OpenAI-compatible endpoint rejects AutoGen's internal tool-reflection turn with HTTP 400 when `thought_signature` is absent; passing tool outputs directly into `RoundRobinGroupChat` also cuts LLM calls per committee run from 5 to 3.
- LangChain, LangGraph and AutoGen modules are imported lazily on request so `/api/health` and cold starts stay lightweight; full-stack process RSS with FastAPI + Qdrant + LangGraph + AutoGen loaded is ~160 MB (within Render's 512 MB free tier).
- The numeric guard reads tool outputs value by value. Scanning a JSON dump once hid a "200%" behind an escaped newline; a regression test now covers that case.
- Logs are structured JSON with `request_id`, tool, latency and token counts.
- The same five tools are exposed to Claude Desktop or Cursor through an **MCP server** (`mcp_server.py`).

## Measured Quantitative Results (real HOSE + HNX OHLCV, 2020-01-02 to 2026-12-22)

### 1. Monthly walk-forward tail-risk validation ([`docs/validation_report.md`](docs/validation_report.md))
- **Bad-event rule**: forward 20-session `adj_close` drawdown `<= -30%`, OR `>= 3` consecutive floor-limit closes on the stock's own exchange (raw close `<= -6.5%` on HOSE, `<= -9.5%` on HNX, or the tick-rounded floor price).
- **Sample**: **78** monthly rebalances from 2020-06 to 2026-11, **7,731** stock-months and **225** bad events (base rate **2.91%**). A stock enters the ranking only after 120 printed sessions.

| Model (top 10% flagged, strictly `<= t`) | Precision@Top-10% | Recall | Lift vs Random | Events Caught |
|---|---:|---:|---:|---:|
| **Margin Risk Scorecard (6-Factor)** | **6.15%** | **21.33%** | **2.11x** | 48 / 225 |
| Baseline 1: Volatility-Only (20D) | 6.79% | 23.56% | 2.33x | 53 / 225 |
| Baseline 2: Random Selection | 2.91% | 10.09% | 1.00x | ≈23 expected / 225 |

> **Honest interpretation.** Both models more than double random tail-event detection, but the simpler volatility-only baseline beats the 6-factor composite on this price-drawdown label (lift **2.33x** vs **2.11x**). 40% of the composite weight (`adtv_20d_inv` + `amihud_20d`) deliberately penalizes illiquidity, which drives margin haircuts and forced-sale slippage, and a 20-day drawdown label does not reward that. By exchange, flag precision is **6.56%** on HNX (base rate 3.47%) and **5.34%** on HOSE (base rate 2.67%).

### 2. Canonical margin stress test (`seed=42`, 5,000 accounts, 15,169 positions, call at 70% LTV, force-sell at 85%)

| Scenario | Shock | Floor Lock | Margin Calls | Force-Sell | Shortfall (bn VND) | Locked Collateral (bn VND) |
|---|---:|---:|---:|---:|---:|---:|
| Broad Market −10% (3 sessions) | −10.0% | 0D | 790 | 0 | 0.00 | 0.00 |
| Real Estate & Financials Floor Lock | HOSE −19.6% / HNX −27.1% | 3D | 963 | 47 | 6.01 | 27.56 |
| 2022–2023 VN Crash Historical Replay | each ticker's real worst 20D drop (avg −36.5%) | 2D | 2,547 | 1,566 | 253.56 | 737.86 |

### 3. Legacy portfolio strategies: zero-look-ahead walk-forward audit (net of 25 bps)
| Strategy (strict walk-forward `<= t-1`) | Net CAGR | Annualized Sharpe | Max Drawdown |
|---|---:|---:|---:|
| Walk-Forward Momentum (12M, net) | 20.03% | 0.55 | −64.18% |
| Walk-Forward Low-Beta (net) | 26.61% | 1.00 | −18.59% |
| VN-Index Benchmark | 7.49% | 0.21 | −32.78% |

> **Low-Beta is not investable at scale.** Its most-held names include illiquid stocks such as HGM (median traded value about 0 bn VND/day, 53.5% zero-volume sessions). Stale prices mechanically depress measured beta. The result is shown unfiltered for transparency, and the risk scorecard penalizes exactly these names.

### 4. Data quality
- **169** CafeF rows failed OHLC or index cross-checks, with **167** repaired from VNDirect (`data/vn_market_ohlcv_audit.json` records **901** VNDirect gap-fill rows from the initial backfill, out of **177,833** total rows as of 2026-12-22).
- **416** sessions moved beyond the stock's exchange band on the raw or adjusted price. A raw move alone is never counted as a floor or ceiling close; corporate-action sessions are judged on the adjusted move instead (`docs/validation_report.md` §4):
  - **280** corporate-action ex-dates
  - **136** sessions traded under a wider venue band (UPCoM or HNX) before the stock transferred to HOSE
  - **0** unadjusted outliers (they would be excluded from returns)
- **113** wrong CafeF closes, **40** wrong index sessions and **29** missing or wrong price adjustments in this dataset are corrected through `data/ohlcv_corrections.csv`. Each line is backed by at least two of VNDirect, SSI and Entrade.

---

## Quickstart

### 0. Set up Python (once per clone, Python 3.12)
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 1. Build the dashboard bundle, validation report and morning brief
```powershell
.\.venv\Scripts\python.exe scripts/build_dashboard_data.py
```
This generates:
- `web/public/data/dashboard_bundle.json`
- `web/public/data/tickers/*.json`
- `docs/validation_report.md`
- `output_reports/briefs/latest_brief.html`

### 2. Refresh the dataset (incremental, a few minutes)
```powershell
.\.venv\Scripts\python.exe ingestion/update_ohlcv_incremental.py --lookback-days 45
```
For the initial seven-year backfill (about 20 minutes), run `ingestion/crawl_expanded_universe.py` instead.

### 3. Run the test suite
```powershell
# Python suite: 996 collected tests (486 under tests/desk/; Postgres tests require DESK_TEST_DATABASE_URL)
.\.venv\Scripts\pytest.exe -v

# Web suite: 28 Node tests (web_utils + desk-client) and 31 Playwright E2E tests (web/tests/desk-workflow.spec.ts)
Set-Location web; npm ci; npx playwright install chromium; node --test tests/web_utils.test.mjs; npm run test:desk; Set-Location ..
```

### 4. Launch the FastAPI server
```powershell
.\.venv\Scripts\uvicorn.exe api.main:app --reload --port 8000
```
Endpoints: `GET /api/health`, `GET /api/bundle`, `POST /api/stress-test`, `POST /api/ai/chat`, `POST /api/ai/agent`, `POST /api/ai/committee`, `GET /api/rag/search`. The AI endpoints read `GEMINI_API_KEY` from the environment and return HTTP 503 when it is absent; the web `AI` tab then answers with its offline grounded synthesis.

### 4b. Regulation RAG, AI Agents (ReAct / LangChain / AutoGen), MCP and Docker
```powershell
# Re-extract the corpus from downloaded PDFs/HTML (URLs in data/rag/sources.json), then re-embed (free tier)
.\.venv\Scripts\pip.exe install -r requirements-rag-build.txt
.\.venv\Scripts\python.exe scripts/build_rag_corpus.py --raw-dir <download folder>
.\.venv\Scripts\python.exe scripts/build_rag_index.py          # --check verifies the committed index
.\.venv\Scripts\python.exe scripts/eval_rag.py                 # offline hit@k / MRR -> docs/rag_eval_report.md
.\.venv\Scripts\python.exe scripts/eval_agent_live.py          # live agent eval (needs GEMINI_API_KEY)

# Ask the agents (custom ReAct, LangChain/LangGraph, AutoGen 3-agent committee) or inspect retrieval
curl -X POST localhost:8000/api/ai/agent -H "Content-Type: application/json" -d '{"question":"Hạn mức cho vay ký quỹ?","engine":"custom"}'
curl -X POST localhost:8000/api/ai/agent -H "Content-Type: application/json" -d '{"question":"Hạn mức cho vay ký quỹ?","engine":"langchain"}'
curl -X POST localhost:8000/api/ai/committee -H "Content-Type: application/json" -d '{"question":"Thẩm định hạn mức margin mã GVR và quy định UBCK","ticker":"GVR"}'
curl "localhost:8000/api/rag/search?q=biên độ dao động giá HNX&mode=hybrid"

# MCP server for Claude Desktop / Cursor
.\.venv\Scripts\pip.exe install -r requirements-mcp.txt; .\.venv\Scripts\python.exe mcp_server.py

# API + Qdrant server in Docker (structured JSON logs: docker compose logs -f api)
docker compose up --build
```

### 5. Launch the React workspace
```powershell
cd web
npm install
npm run dev
```

### 6. Deploy to Render.com (free Blueprint)
[`render.yaml`](render.yaml) provisions two free services from `DucPhu-802911/vn-market-risk-platform`:
- **`vn-market-risk-workspace`** (static site, no cold start): the built workspace, the bundle, the per-ticker files and the client-side stress engine.
- **`vn-market-risk-api`** (FastAPI): live `/api/stress-test` over all 5,000 accounts, plus `/api/ai/chat`, `/api/ai/agent` and `/api/ai/committee`.

### 7. Databricks Free Edition
The workspace host is never committed. It is read from `DATABRICKS_HOST` (local `.env`, a GitHub secret or a CLI profile); see [SECURITY.md](SECURITY.md).
1. Run [`databricks/setup_unity_catalog.sql`](databricks/setup_unity_catalog.sql) once. It creates catalog `vnmarket`, schemas `bronze/silver/gold` and the volume `/Volumes/vnmarket/bronze/raw`.
2. Deploy the Asset Bundle ([`databricks.yml`](databricks.yml) → [`databricks/job.yml`](databricks/job.yml)). The Serverless job checks out `main` and runs `bronze_ingest → silver_transform → gold_build → sync_to_supabase`:
   ```powershell
   databricks bundle validate; databricks bundle deploy -t free_edition
   ```
3. Optional Supabase sync: run [`supabase/schema.sql`](supabase/schema.sql) in the Supabase SQL Editor. Then store the project URL and **secret** key in the Databricks secret scope `vnmarket`, under the keys `supabase_url` and `supabase_service_role_key`. Without them the sync task logs `SKIPPED`.
4. Set the GitHub secrets `DATABRICKS_HOST` and `DATABRICKS_TOKEN` and the variable `DATABRICKS_JOB_ID`. `daily_ingest.yml` then triggers the job **after** it commits the refreshed dataset, so Databricks reads exactly the data the website shows.

### Daily auto-refresh loop (GitHub → Render → Databricks)
`daily_ingest.yml` runs Mon–Fri at 16:23 ICT, with a 19:37 ICT catch-up run:
1. Incremental OHLCV refresh.
2. Rebuild the bundle, the per-ticker files, the validation report and the brief.
3. [`scripts/detect_artifact_changes.py`](scripts/detect_artifact_changes.py) checks for real changes, ignoring wall-clock fields. Only meaningful changes are committed back to `main`.
4. That push triggers the Render auto-deploy.
5. The workflow triggers the Databricks job.

On holidays, or when a source is down, nothing is appended and `as_of_date` simply does not advance. Set the Actions variable `PUBLISH_ARTIFACTS=false` to disable the commit step.

### Keeping the live API warm, still at $0
Render free web services sleep after about 15 idle minutes, and the next request then waits 30–60 s for a cold start. A Supabase `pg_cron` job (`keep-vn-api-awake`, documented in [`ops/KEEPALIVE.md`](ops/KEEPALIVE.md)) sends `GET https://vn-market-risk-api.onrender.com/api/health` every 10 minutes from 06:00 to 23:59 ICT. The web app also wakes the API on demand and retries once, which covers the remaining overnight hours.

| Platform | What runs | Free-tier usage |
|---|---|---|
| GitHub Actions | `daily_ingest` (Mon–Fri 16:23 & 19:37 ICT), `morning_brief` (07:30), CI. Started on time by Supabase `pg_cron` ([`ops/SCHEDULES.md`](ops/SCHEDULES.md)) | Unlimited minutes for public repositories |
| Render | Static workspace (never sleeps) + FastAPI | ≈566 of the 750 free instance-hours per month. Free services are never billed; past the limit they are only suspended until the next month. |
| Databricks Free Edition | One Serverless medallion run per trading day (bronze → silver → gold → Supabase sync), triggered after the data commit | Keep-alive never touches Databricks |
| Supabase Free | Daily upsert of 100 scorecard rows + alerts (~30k rows/year, far below 500 MB) + `pg_cron` `keep-vn-api-awake` | Daily write + `pg_cron` keep the free project active |
| Gemini API | Only when someone asks the `AI` copilot, or once for the morning brief | Health pings never call Gemini |

`tests/test_keepalive_budget.py` enforces these limits:
- the documented `pg_cron` schedule stays at or under 80% of Render's free hours;
- the job only calls `/api/health`;
- the health endpoint makes no external calls.

### 8. Power BI Desktop
See [`powerbi/README.md`](powerbi/README.md).

---

## Transparent Limitations
1. **Survivorship bias.** The universe is today's 100 VN30, HOSE mid-cap and HNX30 constituents, backfilled to 2020. Stocks delisted or dropped since then are absent.
2. **Static listing venue.** `exchange` is each stock's current venue. Sessions a stock spent on UPCoM or HNX before moving to HOSE are judged against the HOSE band. Those moves are classified `venue_band_or_transfer` and never counted as floor closes, which can only undercount floors, never invent them.
3. **Synthetic margin loan book.** Real client balances are confidential, so both the `STRS` stress metrics and the Phase 3–4 risk desk call list run on a deterministic synthetic 5,000-account book from the same generator (`risk/loan_book.py`, `seed=42`); it is not client data.
4. **The client-side stress engine is sampled.** The static workspace re-runs custom shocks on a fixed 400-account sample (every 12th account) scaled ×12.5. It uses the same exchange-aware formula as `risk/stress_test.py`, and on that sample the two agree to rounding. Untouched presets show the exact full-book result, and the Live API engine always runs all 5,000 accounts. Sampling error can still be material on custom shocks and thresholds; use the API engine when you need precise figures.
5. **Adjusted-price precision.** `adj_close` is published with 2 decimals, which adds rounding noise to early-history returns. Floor detection uses the raw close and is unaffected.

---

## Documentation Index
- [Business Requirements (BRD)](docs/brd.md)
- [System Architecture](docs/architecture.md)
- [Risk Desk Workflow API — Phase 3 Task 4 transitions only](docs/desk_workflow.md); exports, dispatch, sandbox and UI came later: [export contract](docs/data_contract.md#phase-3-risk-desk-export-contract-desk-export1), [lifecycle & demo sandbox](docs/data_contract.md#desk-workflow-lifecycle-unattended-publishing--demo-sandbox-contract-phase-3-task-6), [memo API](#4-phase-4--grounded-daily-risk-memo--memo--mlst-panels-riskdeskmemopy-docsrag_eval_reportmd-websrccomponentsdesk)
- [Data Sources & DQ Governance](docs/data_sources.md)
- [Data Dictionary](docs/data_dictionary.md)
- [Shared JSON Data Contract](docs/data_contract.md)
- [Walk-Forward Validation Report](docs/validation_report.md)
- [RAG & Daily Risk Memo Evaluation Report](docs/rag_eval_report.md)
- [Security Policy](SECURITY.md)

## License

The code is released under the [MIT License](LICENSE). Market data, regulations and third-party packages keep their own terms.
