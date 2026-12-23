# Business Requirements Document (BRD) — `vn-market-risk-platform`

## 1. Executive Summary
Vietnamese securities firms operating margin lending books on **HOSE (±7%)**, **HNX (±10%)**, and **UPCoM (±15%)** face acute tail risk during market drawdowns: price-band floor locks evaporate buy-side liquidity for consecutive sessions, preventing timely force-sell liquidation and exposing brokerage capital to unrecoverable loan shortfalls.

`vn-market-risk-platform` upgrades the legacy academic *HNX30 Financial Analytics Engine* into a production-style institutional **Quantitative Margin Risk Monitor, Collateral Stress Test Simulator, and Guarded Morning Market Brief** platform.

## 2. Target Users & Workflows
| Persona | Primary Need | Platform Module |
|---|---|---|
| **Margin Risk Committee / CRO** | Daily objective risk ranking (0–100) and margin ratio policy (`50% -> 0%`) across collateral tickers | Margin Risk Scorecard (`risk/scoring.py`) & Risk Alerts |
| **Credit / Brokerage Operations** | Quantify margin calls, force-sells, floor-locked collateral, and capital shortfall under crash scenarios | Margin Stress Test Engine (`risk/stress_test.py`) + `/api/stress-test` |
| **Quantitative Researcher** | Walk-forward empirical backtesting free of look-ahead bias and transaction-cost blindness | Walk-Forward Validation (`risk/validation.py`) & `portfolio_manager.py` |
| **Desk Analysts / Sales Traders** | Pre-open 07:30 ICT executive market summary with zero hallucinated numbers | Morning Brief (`brief/build_brief.py`, `brief/llm_summary.py`) |
| **Data Engineer** | Auditable Bronze -> Silver -> Gold pipeline with quarantine tables and CI guardrails | Medallion Pipeline (`databricks/`, `ingestion/`, `.github/workflows/`) |
| **Risk Desk Maker** (margin risk analyst) | Each evening, review the system's proposed changes to the marginable list and ratios, decide, and see which accounts need a margin call | Risk Desk (`DESK`, `CALL` panels; `risk/desk/`, `api/desk_routes.py`) |
| **Risk Desk Checker** (head of margin / risk manager) | Approve or reject the maker's decisions before any policy change is exported; read who decided what and why | Maker/checker workflow, `AUDIT` panel, export (`supabase/migrations/202612*.sql`) |
| **Compliance / Management** | A short Vietnamese daily memo whose figures and regulation citations can be trusted | Daily risk memo (`MEMO` panel; `risk/desk/memo.py`) |
| **Model Risk / Quant Reviewer** | Know how well the "next official list" forecast works, measured without look-ahead | Marginability model (`MLST` panel; `risk/marginability/`, `docs/validation_report.md` §6) |

## 3. Functional Requirements
1. **Point-in-Time Quantitative Risk Engine**:
   - Compute 6 risk/liquidity factors (`vol_20d`, `adtv_20d_inv`, `amihud_20d`, `floor_streak`, `max_drawdown_250d`, `beta_120d`) strictly from data `<= t`.
   - Externalize all weights, tier cutoffs, exchange price bands, and alert thresholds in `config/*.yml`.
   - Map composite risk scores (`0–100`) and ADTV eligibility floors (`2.5 bn VND`) into Tiers `A–E` with suggested margin ratios (`50% / 40% / 30% / 20% / 0%`).
2. **Collateral Stress Testing**:
   - Deterministic synthetic loan book (`seed=42`, `5,000` accounts, 1–5 positions/account, each position tagged with its listing exchange).
   - 3 canonical scenarios (`Broad Market -10%`, `Real Estate & Financials Floor Lock 3D`, `2022–2023 VN Market Crash Historical Replay`) plus parameterized live interactive stress testing.
3. **Walk-Forward Validation**:
   - Strictly point-in-time monthly walk-forward evaluation predicting forward 20D tail events (`drawdown <= -30%` or `>= 3` consecutive floor closes on the stock's own exchange band) against Volatility-Only and Random baselines.
   - Zero-look-ahead legacy Momentum & Low-Beta walk-forward evaluation net of 25 bps round-trip costs.
4. **Anti-Hallucination Morning Market Brief**:
   - 7-section institutional HTML email brief rendered via Jinja2 with stale-data banner support.
   - Numeric grounding guard (`verify_numeric_grounding`) rejecting any LLM summary containing unverified numbers and automatically falling back to a deterministic grounded template.

## 4. Non-Functional & Governance Requirements
- **Zero Look-Ahead Bias**: Enforced by automated pytest guardrails (`tests/test_lookahead.py`, `tests/test_legacy_walkforward.py`) on every push via GitHub Actions CI.
- **Data Quality Quarantine**: Zero-price fabrication (`GiaDongCua == 0 -> 1`) and `bfill()` leakage prohibited; invalid or band-breaching rows logged to `dq_quarantine`.
- **Transparent Data-Mode Disclosure**: every output carries `data_mode` (`ohlcv_live` on the real HOSE + HNX OHLCV dataset; `eod_close_proxy` on the legacy close-only fallback) and a `data_mode_note`; the UI shows a `LIVE OHLCV` badge only in `ohlcv_live`.

## 5. Risk Desk Requirements (Phases 1–4)
The platform also runs a daily **margin-list risk desk**. Under Vietnamese regulation a securities firm may not lend margin on securities the exchange has declared ineligible. The exchanges publish quarterly lists and ad-hoc additions and removals. The desk forecasts the next list, proposes changes to the firm's own marginable list, and routes them through maker/checker approval.

5. **Full-market data and official lists** (Phase 1):
   - Daily OHLCV for all listed HOSE + HNX common stocks: **711** tickers, **1,136,609** rows, **647** quarantined rows (`data/full_market_audit.json`). This is separate from the 100-ticker dashboard universe.
   - Official non-marginable lists parsed from exchange sources with a source URL per row: **4,643** rows announced 2018-01-05 → 2026-12-02 (HNX: 34 full-list dates; HOSE: 20 full-list dates plus addition and removal notices) (`data/margin_ineligible_lists.csv`).
   - Corporate disclosure events: **4,070** events for **607** tickers (`data/disclosures_audit.json`).
6. **Marginability forecast** (Phase 2):
   - Forecast which currently marginable stocks will be **newly added** to the next quarterly official list, with removals as a secondary task.
   - Walk-forward evaluation must enforce label maturity: a training row is usable at fold `t` only if `as_of < t` and its next list was announced by `t`.
   - The model family (logistic regression vs HistGradientBoosting) is chosen inside each fold's training window, never on test folds.
   - At scoring time the model is withheld when its training labels were announced after the scoring date, or when its training window is inconsistent.
7. **Daily proposals, early warning and call list** (Phase 3):
   - Per ticker, propose `remove`, `cut ratio` or `restore`, from model probability, tier rules and disclosures. Thresholds are in `config/desk_workflow.yml`: remove at p >= 0.80, cut the ratio to at most 20% at p >= 0.60, restore only below 0.20.
   - For a ticker on the latest official list the proposal is 0% (`remove (regulatory)`, or `no_change` if the policy already has 0%) and a positive ratio cannot be approved. Until the batch is approved, the call list keeps the current policy's ratio.
   - The account early-warning call list (synthetic book) uses the current policy: the bootstrap v1 at first, then the latest checker-approved version, never a pending draft.
8. **Maker/checker workflow, audit and export** (Phase 3):
   - Maker decides, checker approves or rejects. Only approved policy changes can be exported.
   - The export is our own documented schema (CSV + JSON + SHA-256 checksum, `docs/data_contract.md`).
   - Every transition writes an append-only audit row.
   - The public demo writes only to a sandbox workspace recreated nightly from the system workspace; the system workspace is never writable from the browser.
9. **Daily risk memo** (Phase 4):
   - A 5-section Vietnamese memo per session: market context, proposals and decisions, account early warning, disclosures and watch items, regulatory basis.
   - Every number must be grounded in the session's facts, and regulation statements must cite passages from the regulation RAG corpus.
   - The default writer is a deterministic template; the Gemini drafting path is optional and off by default (`memo.llm_enabled: false`).
   - Makers may only delete or reorder generated items and add labelled notes that carry no figures or risk claims. The checker approves the memo.

## 6. Risk Desk Non-Functional Requirements
- **Point in time**: proposals, memo facts and model scores at session `t` use only data known at `t`. The previous-session comparison uses the previous weekday unless the caller passes the previous trading session (the offline evaluation does; the EOD pipeline does not yet, so a session after a holiday compares with a non-trading weekday). List changes are reported only for exchanges whose state at both sessions rests on sourced records, with a full list in both.
- **Security**: Supabase Postgres with row-level security on every table. State changes go through `SECURITY DEFINER` functions owned by a dedicated `desk_owner` role. JWT-authenticated FastAPI routes check the caller's workspace role.
- **Idempotency and concurrency**: every mutation carries an idempotency key. Edits of existing records (decisions, batch review, memo edits) also carry an expected revision; a stale revision is rejected (409) instead of overwriting another user's change.
- **Honest gaps**: a missing source is never filled in. An exchange without a sourced full list is stated as such in the memo. A withheld model is recorded in the proposal evidence (scores left empty); the memo does not yet state it (open requirement).
- **Verification**: pull requests into `main` run four CI jobs (web build, Python tests, desk tests on PostgreSQL 16, secret scan). The Phase 1–4 pull requests were also reviewed by a second model family (Gemini and ChatGPT) before merge.
