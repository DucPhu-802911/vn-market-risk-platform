# System Architecture — `vn-market-risk-platform`

## 1. End-to-End Medallion & Serving Architecture

```mermaid
flowchart LR
    subgraph Sources["Vietnam EOD Market Feeds & Regulatory Sources"]
        CF["CafeF PriceHistory & Events API
(OHLCV + Corporate Actions)"]
        VD["VNDirect dchart API
(Cross-check, gap fill, OHLC repair)"]
        EX["HOSE (api.hsx.vn) & HNX (hnx.vn)
(Margin Lists, Disclosures, Universe)"]
        BRK["SSI iBoard & Vietcap IQ
(Trading Status + PIT Financials)"]
    end

    subgraph Ingest["Ingestion & Orchestration (GitHub Actions)"]
        CRAWL["crawl_expanded_universe.py
full backfill, 103 symbols"]
        INC["daily_ingest.yml (16:23 & 19:37 ICT)
update_ohlcv_incremental.py (103) +
non-fatal Phase 1 fast daily steps:
margin_lists, disclosures, corp_actions"]
        HEAVY["daily_phase1_heavy.yml (20:17 ICT)
full_market --daily (711 tickers, ~35m) +
weekly sweeps (universe, Vietcap, CA)"]
        GZ["data/vn_market_ohlcv.csv.gz
(+ audit JSON, quarantine CSV)"]
        P1["Phase 1 PIT Datasets (data/)
margin_ineligible_lists.csv
full_market/year=YYYY/month=MM.parquet
disclosure_events.csv · financials_pit.csv
status_snapshots/ · corporate_actions.csv"]
        TRIG["trigger_databricks_job.py
POST jobs/run-now (after commit)"]
    end

    subgraph Medallion["Databricks Serverless Medallion (Git source) or local runner"]
        BR["Bronze
bronze.raw_ohlcv"]
        SI["Silver
fact_ohlcv_daily
dim_stock / calendar
index_membership"]
        DQ["Silver DQ
silver.dq_quarantine
(envelope, band audit)"]
        GO["Gold
margin_risk_daily
risk_alerts / pipeline_runs"]
    end

    subgraph Serving["Serving & Delivery"]
        JSON["dashboard_bundle.json (0.65 MiB)
+ data/tickers/*.json (lazy)"]
        API["FastAPI (api/main.py)
/api/stress-test (5,000 accts)
/api/ai/chat · /agent · /committee"]
        WEB["Koyfin-Style React Workspace
(web/src/)"]
        BRF["Morning Brief (brief/)
Jinja2 HTML + Numeric Guard"]
        SB["Supabase Postgres
(daily upsert, RLS on)
-> Power BI"]
    end

    CF --> CRAWL
    VD --> CRAWL
    CF --> INC
    VD --> INC
    EX --> INC
    BRK --> INC
    CF --> HEAVY
    VD --> HEAVY
    EX --> HEAVY
    BRK --> HEAVY
    CRAWL --> GZ
    INC --> GZ
    INC --> P1
    HEAVY --> P1
    GZ -->|"Git checkout"| BR
    TRIG --> Medallion
    BR --> SI
    BR --> DQ
    SI --> GO
    GZ -->|"build_dashboard_data.py"| JSON --> WEB
    JSON --> API --> WEB
    JSON --> BRF
    GO --> SB
```

Gold and the web bundle are produced by the same pandas core (`databricks/ohlcv_medallion.py` → `risk.metrics` / `risk.scoring`), and `tests/test_ohlcv_medallion.py` asserts that the Gold scorecard equals the bundle scorecard row for row.

## 2. Key Architectural Decisions
1. **Strict Separation of Configuration and Code**:
   - `config/risk_weights.yml`, `config/universe.yml`, `config/alerts.yml`, and `config/data_sources.yml` govern all quantitative parameters, exchange price bands (`HOSE 7% / HNX 10% / UPCoM 15%`), margin tier cutoffs, alert thresholds, margin-list classification overlap (`0.60`), and corporate-action adjustment tolerances (`0.75%`).
2. **Dual-Mode Execution (Databricks Free Edition + Zero-Cost Offline Local Build)**:
   - `databricks/*.py` supports both `--mode spark` (Unity Catalog Delta tables via `databricks/job.yml`) and `--mode local` (pandas).
   - `scripts/build_dashboard_data.py` compiles a deterministic `web/public/data/dashboard_bundle.json` (0.65 MiB; 0.09 MiB gzip, 2026-12-22 build) plus one lazily loaded `web/public/data/tickers/{TICKER}.json` per stock (price history, 250 OHLCV bars, risk history), matching `docs/data_contract.md`, enabling instant static deployment of the React workspace alongside optional live FastAPI `/api/stress-test`.
3. **Causal Point-in-Time Computation**:
   - All rolling windows (`20D`, `60D`, `120D`, `250D`), cross-sectional percentile ranks (`PctRank_t`), and monthly walk-forward portfolio selections strictly filter to observations `<= t`.
   - In `ohlcv_live` mode, ADTV and Amihud use real order-matched traded value; floor/ceiling detection uses the raw close against each stock's exchange band; beta is measured against VN-Index (HOSE) or HNX-Index (HNX).
   - In the legacy `eod_close_proxy` fallback, causal turnover proxies depend only on the ticker's baseline tier and trailing `<= t` price dynamics.
4. **LLM Anti-Hallucination Numeric Guard**:
   - `brief/llm_summary.py` extracts every numeric token from generated prose and verifies membership against computed summary tables before accepting any summary; ungrounded numbers trigger deterministic template fallback.

## 3. AI Agent & Regulation RAG (`rag/`)

```mermaid
flowchart LR
    RAW["Regulation PDFs / HTML<br/>(sources.json: URL + access date)"] --> PARSE["corpus.py<br/>pypdf / BeautifulSoup"]
    PARSE --> CHUNK["chunking.py<br/>Điều / khoản + citations"]
    CHUNK --> EMB["embeddings.py<br/>gemini-embedding-001 768d"]
    EMB --> IDX[("data/rag/index<br/>chunks.jsonl + vectors.npy")]
    IDX --> QD[("Qdrant<br/>:memory: or QDRANT_URL")]
    IDX --> BM["bm25.py<br/>uni+bigram, diacritic folding"]
    QD & BM --> RET["retriever.py<br/>vector | bm25 | RRF hybrid"]
    RET --> TOOLS["tools.py<br/>5 tools"]
    TOOLS --> AGENT["agent.py (Custom ReAct)<br/>langchain_agent.py (LangGraph)<br/>autogen_committee.py (3-Agent)"]
    AGENT --> API["/api/ai/agent · /api/ai/committee · /api/rag/search"]
    TOOLS --> MCP["mcp_server.py"]
```

- **Agent Runtimes:** All three runtimes share the same 5 `ToolBox` tools, Qdrant retriever, and value-level `verify_numeric_grounding` guard (with 1 repair turn + deterministic fallback). LangChain/LangGraph wraps the tools as Pydantic `StructuredTool`s in an explicit `StateGraph` ReAct loop (`ToolNode` + `tools_condition`; `create_react_agent` is deprecated since LangGraph 1.0); AutoGen orchestrates `Quant_Risk_Analyst` → `Compliance_Officer` → `Risk_Committee_Chair` in `RoundRobinGroupChat` against Gemini's OpenAI-compatible endpoint (`reflect_on_tool_use=False`).
- **Evaluation:** `scripts/eval_rag.py` runs offline with cached query vectors, inside CI through `tests/test_rag.py`. `scripts/eval_agent_live.py` measures the live agent. Results are in `docs/rag_eval_report.md`.
- **Budgets & Memory:** Custom ReAct is capped at 6 steps, 38 s and 12k estimated context tokens; the LangGraph loop at 6 steps and 32 s; the AutoGen committee at 9 messages and 45 s (past the budget, each falls back to a deterministic summary of the tool calls already made). Each search packs passages into 2,500 tokens. LangChain/AutoGen modules are imported lazily; full-process RSS with all libraries loaded is ~160 MB.
- **Logs:** one JSON object per line (`event`, `request_id`, tool, latency, tokens). API keys and raw prompts are never logged.

## 4. Risk Desk & Daily Memo Architecture (Phases 1–4)

```mermaid
flowchart TD
    subgraph EOD["GitHub Actions EOD & Maintenance"]
        WF1["daily_ingest.yml & daily_phase1_heavy.yml<br/>(Mon–Fri EOD ingestion + desk publish)"]
        WFR["desk_refresh.yml<br/>(approval-triggered & hourly call worker)"]
        WFS["desk_sandbox_reset.yml<br/>(00:17 ICT nightly demo rotation)"]
    end

    subgraph DATA["Phase 1 PIT Datasets (data/)"]
        FM["Full-market OHLCV<br/>711 HOSE+HNX tickers, 1,136,609 rows<br/>(data/full_market/, ohlcv_live_full_market)"]
        ML["Official Non-Marginable Lists<br/>4,643 rows, announce_date ≤ as_of<br/>(data/margin_ineligible_lists.csv)"]
        DISC["Disclosures & PIT Financials<br/>4,070 events / 607 tickers<br/>(data/disclosure_events.csv, financials_pit.csv)"]
    end

    subgraph COMPUTE["Batch Scoring, Proposals & Early Warning"]
        SCORE["Marginability Scoring (risk/marginability/score.py)<br/>models/marginability.joblib (HGB, cutoff 2026-10-08)<br/>withheld when label_cutoff > as_of"]
        PROP["Daily Proposals (risk/desk/proposals.py)<br/>official list = hard 0% rule; remove/cut/restore"]
        CALLS["Account Early Warning (risk/desk/calls.py)<br/>current policy (bootstrap v1, then latest approved) + 1D band stress<br/>synthetic 5,000-account book (seed=42)"]
        BUILD["scripts/build_desk_state.py<br/>atomic publish + prebuilt SHA-256 export artifacts"]
        RECOMP["Call-recompute job (build_desk_state.py, queued job)<br/>recomputes calls under the approved policy<br/>no proposal refresh, no memo"]
    end

    subgraph MEMOBR["Phase 4 Memo, Guard & RAG Branch"]
        RAG["Regulation RAG (rag/retriever.py)<br/>597 chunks (Qdrant / BM25 fallback)"]
        MEMO["Daily Risk Memo (risk/desk/memo.py)<br/>5-section VI deterministic template default<br/>(memo.llm_enabled: false; zero account_id PII)"]
        GUARD{"Numeric & Citation Guard<br/>verify_numeric_grounding + [n] refs"}
    end

    subgraph DB["Supabase Postgres (19 desk tables, RLS on; 32 desk_* functions)"]
        SYS[("system workspace<br/>pipeline-owned; public API 403")]
        DEMO[("active demo sandbox<br/>rotated nightly; 7-day retired retention<br/>append-only audit_log & memo_revisions")]
    end

    subgraph APP["FastAPI Desk Routes & React Workspace"]
        API["FastAPI /api/desk/* (api/desk_routes.py, api/desk_auth.py)<br/>Supabase Auth + workspace_members roles<br/>maker/checker RPCs, Idempotency-Key, CSV+JSON+SHA-256"]
        UI["React Desk Panels (DeskWorkspaceView.tsx)<br/>DESK · CALL · AUDIT · MEMO via /api/desk/*"]
        MLSTP["MLST panel<br/>reads the dashboard bundle, not the desk API"]
    end

    WF1 --> FM & ML & DISC
    FM & ML & DISC --> SCORE
    FM & ML & DISC --> PROP
    SCORE --> PROP
    FM --> CALLS
    PROP & CALLS --> BUILD
    PROP & CALLS & DISC & ML --> MEMO
    RAG --> MEMO
    MEMO --> GUARD
    BUILD -->|"1. desk_publish_run per workspace (system first, then active demo): proposals, calls; returns call_snapshot_id"| SYS & DEMO
    BUILD -->|"daily EOD run only: that workspace's call_snapshot_id"| MEMO
    GUARD -->|"2. guarded memo only: desk_publish_memo_checked(p_expected_snapshot_id); written only while that snapshot is still current (a failed or stale memo never rolls back step 1)"| SYS & DEMO
    WFS -->|"desk_rotate_demo / desk_purge_retired_demo"| DEMO
    SYS -.->|"nightly clone"| DEMO
    DEMO <-->|"service_role RPCs + bounded pages"| API
    API -.->|"dispatch job_id on batch approval"| WFR
    WFR -->|"claim queued recompute_calls job"| RECOMP
    RECOMP -->|"desk_publish_run with job_id in the approved batch's workspace: calls + export artifacts only"| DEMO
    API <-->|"no-store JSON + Bearer + Idempotency-Key"| UI
    SCORE -.->|"scripts/build_dashboard_data.py: marginability block in web/public/data/dashboard_bundle.json"| MLSTP
```

Artifact sources for figures in this section: `data/full_market_audit.json`, `data/margin_ineligible_lists.csv`, `data/disclosures_audit.json`, `data/marginability_eval.json`, `docs/rag_eval_report.md`, `config/desk_workflow.yml`, and `supabase/migrations/20261213_desk_workflow.sql` through `20261221_desk_rotate_session_scope.sql`.

### Key Architectural Decisions (Risk Desk & Memo)

1. **Full HOSE + HNX model universe (`711` tickers):** official non-marginable lists consist largely of smaller, warned, or loss-making names; restricting to the 100-ticker dashboard universe would leave too few positives. Full-market OHLCV is stored separately under `data/full_market/` (`data_mode: ohlcv_live_full_market`) while the main 100-ticker dashboard universe and its headline figures stay unchanged. Heavy scoring and call computation run in GitHub Actions, never inside Render HTTP routes.
2. **Official exchange list as a hard 0% rule:** for any ticker on the latest official non-marginable list the proposal is 0% (`remove`, or `no_change` if the policy already has 0%) and a positive ratio cannot be approved; until the batch is approved, the call list keeps the current policy's ratio. The marginability model forecasts the next quarterly list to support discretionary early cuts (and scores are withheld whenever the committed artifact's `trained_max_next_announce_date > as_of`). Bootstrap Policy v1 uses tier-rule ratios with every official-list ticker set to 0%.
3. **Carry-over proposals & last-approved-policy call list:** open proposals without decisions carry over and refresh while preserving revision history. The daily call list is evaluated against the **current policy**: the bootstrap v1 at first, then the latest checker-approved version (never a pending draft) on the synthetic 5,000-account loan book (`risk/loan_book.py`, `seed=42`, not client data) and is operationally exportable without checker approval; only policy changes require maker + checker approval before export.
4. **Isolated `system` workspace & nightly `demo` sandbox:** EOD runs write to `system` (inaccessible from the public API, `403`). Visitors and demo maker/checker accounts operate in an active `demo` workspace recreated nightly from `system` state (`desk_rotate_demo`); append-only `audit_log` and `memo_revisions` hold within each workspace, and retired demo workspaces are purged after 7 days (`desk_purge_retired_demo`).
5. **Documented export schema & grounded memo edits:** exports use our own contract in `docs/data_contract.md` (CSV + JSON + manifest + SHA-256 checksum verified on download), claiming no vendor brokerage core-system format. Daily memos default to the deterministic 5-section Vietnamese template (`memo.llm_enabled: false`) with `[n]` regulation citations and numeric grounding; maker edits are limited to verbatim generated items from revision 1 (removable or reorderable, never rewritten) plus top-level figure-free commentary notes (`Ghi chú: ...`), re-validated before checker approval.
