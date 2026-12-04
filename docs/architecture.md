# System Architecture — `vn-market-risk-platform`

## 1. End-to-End Medallion & Serving Architecture

```mermaid
flowchart LR
    subgraph Sources["Vietnam EOD Market Feeds"]
        CF["CafeF AJAX API\n(Primary)"]
        VD["VNDirect dchart API\n(Fallback + Cross-Check)"]
        CSV["hnx30_daily_prices.csv\n(Real History 2020 + guarded live merge)"]
    end

    subgraph Ingest["Ingestion & Orchestration"]
        CLI["ingestion/client.py\nRetry + Cross-Source Audit"]
        BF["ingestion/backfill.py\nChunked by Year"]
        UP["ingestion/upload_to_volume.py\nUnity Catalog Volume"]
    end

    subgraph Medallion["Databricks Serverless Medallion (or Local Runner)"]
        BR["Bronze\nbronze.raw_eod_prices"]
        SI["Silver\nfact_price_daily\ndim_stock / calendar\nindex_membership"]
        DQ["Silver DQ\nsilver.dq_quarantine"]
        GO["Gold Analytics\nmargin_risk_daily\nrisk_alerts / stress_test"]
    end

    subgraph Serving["Serving & Delivery"]
        JSON["web/public/data/\ndashboard_bundle.json"]
        API["FastAPI (api/main.py)\n/api/bundle\n/api/stress-test (2,000 accts)"]
        WEB["Koyfin-Style React Workspace\n(web/src/)"]
        BRF["Morning Brief (brief/)\nJinja2 HTML + Numeric Guard"]
        SB["Supabase PostgREST\n(Optional Sync)"]
    end

    CF --> CLI
    VD --> CLI
    CLI --> BF --> UP --> BR
    CSV --> BR
    BR --> SI
    BR --> DQ
    SI --> GO
    GO --> JSON --> WEB
    GO --> API --> WEB
    GO --> BRF
    GO --> SB
```

## 2. Key Architectural Decisions
1. **Strict Separation of Configuration and Code**:
   - `config/risk_weights.yml`, `config/universe.yml`, and `config/alerts.yml` govern all quantitative parameters, exchange price bands (`HOSE 7% / HNX 10% / UPCoM 15%`), margin tier cutoffs, and alert thresholds.
2. **Dual-Mode Execution (Databricks Free Edition + Zero-Cost Offline Local Build)**:
   - `databricks/*.py` supports both `--mode spark` (Unity Catalog Delta tables via `databricks/job.yml`) and `--mode local` (pandas).
   - `scripts/build_dashboard_data.py` compiles a single deterministic `web/public/data/dashboard_bundle.json` (~2.3 MB) matching `docs/data_contract.md`, enabling instant static deployment of the React workspace alongside optional live FastAPI `/api/stress-test`.
3. **Causal Point-in-Time Computation**:
   - All rolling windows (`20D`, `60D`, `120D`, `250D`), cross-sectional percentile ranks (`PctRank_t`), and monthly walk-forward portfolio selections strictly filter to observations `<= t`.
   - In `eod_close_proxy` mode, causal daily turnover proxies depend exclusively on ticker baseline tier and trailing `<= t` price/return dynamics—preserving 100% look-ahead invariance.
4. **LLM Anti-Hallucination Numeric Guard**:
   - `brief/llm_summary.py` extracts every numeric token from generated prose and verifies membership against computed summary tables before accepting any summary; ungrounded numbers trigger deterministic template fallback.
