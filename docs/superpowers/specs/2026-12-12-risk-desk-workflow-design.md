# Risk Desk Decision Workflow — Design

Date: 2026-12-12 · Project: `vn-market-risk-platform` · Status: draft for owner approval

## 1. Intent and why

The platform already scores collateral tickers daily (risk score 0–100, tiers A–E, suggested margin
ratio), stress-tests a synthetic loan book, writes a 07:30 brief and answers regulation questions with
a RAG agent. What it does not yet do is support the actual decision a securities firm's **margin risk
department** makes:

1. **Quarterly / ad-hoc:** which tickers stay on the firm's marginable list and at what ratio.
2. **Daily:** which customer accounts are about to breach the call or force-sell level, so the desk
   can call clients before the open.

Today that work is done in spreadsheets and by judgement. The goal is a product a risk desk could run
every morning: the system **proposes**, a human **decides** (approve / override with reason), every
decision is **audited**, and the result is **exported** in a form a core brokerage system can load.

The owner wants this to read as a real business project on a CV for Data Engineer, Data Scientist and
AI Engineer roles. Each role must have something substantial and measurable:

- **DE:** new real data sources, scheduled ingestion, data contracts and quality gates, serving DB.
- **DS:** a model whose quality is measured against **real exchange decisions** (ground truth not
  produced by us), with baselines and walk-forward validation.
- **AI:** an assistant that drafts the daily risk memo from data + disclosures + regulations, with
  citations and the existing numeric anti-hallucination guard, plus an evaluation harness.

## 2. Users

| Persona | What they do in the product |
|---|---|
| Risk analyst (maker) | Reviews today's proposals, approves or overrides with a reason, drafts the memo |
| Head of risk / CRO (checker) | Approves the analyst's batch; only approved batches can be exported |
| Margin operations | Downloads the approved list / call list for the core system and call desk |

Roles are demo roles (see 6.4); no real firm uses this yet.

## 3. Goals, non-goals, anti-goals

**Goals**
- G1. Ingest the exchanges' official **non-marginable securities lists** (HOSE/HNX publish them;
  usually quarterly plus ad-hoc additions) as a historical, point-in-time label table.
- G2. Ingest **corporate disclosures** relevant to marginability (audit qualification, warning /
  control / suspension status, losses, late filings) and **corporate actions** (dividends, rights,
  splits) for price adjustment.
- G3. A **marginability model**: probability that a ticker appears on the next official
  non-marginable list, validated walk-forward against the real lists, compared to the current
  rule-based tier and simple baselines. It feeds the daily proposals; weights and thresholds in config.
- G4. **Daily account early-warning**: for an uploaded loan book (existing BOOK upload) or the
  synthetic book, list accounts projected to hit call / force-sell under today's prices and a
  1-day stress; prioritised for the call desk.
- G5. **Decision workflow**: proposals → approve / override (reason required) → checker approval →
  immutable audit log → export (CSV + JSON) of the approved marginable list and today's call list.
- G6. **AI daily risk memo**: draft in Vietnamese summarising proposals, changes vs yesterday, key
  disclosures and the regulatory basis, every number grounded, every claim cited; human edits and
  approves; measured with an eval set.
- G7. Everything free-tier and running unattended (GitHub Actions, Databricks Free, Render, Supabase,
  existing keep-alive).

**Non-goals**
- Real customer data, real brokerage integration, real-time intraday risk.
- Replacing the existing scorecard, stress test, brief or RAG agent (they are reused).
- Mobile UI.

**Anti-goals (a failure even if it works)**
- Model metrics computed on labels we generated ourselves, or any look-ahead (CLAUDE.md invariants).
- Numbers in the memo or docs that are not computed from data.
- An AI that "decides": the AI only drafts; a human approves every export.
- A workflow that only works while the owner's laptop is on.

## 4. Constraints

- CLAUDE.md invariants: zero look-ahead (`tests/test_lookahead.py` pattern extends to new features),
  no hard-coded weights (`config/*.yml`), honest numbers, `data_mode` flags, Koyfin visual discipline.
- Free only. Render free = 512 MB RAM, sleeps without traffic (kept warm by existing pg_cron).
  Supabase free (VN project in the owner's second Supabase account). Databricks Free Edition can
  lock job triggers; the pipeline must keep working without it (soft-skip already exists).
- Data sources are public pages without open licences: research / demo use only, polite crawling
  (≤1 req/s, cached raw responses, source + fetch time recorded).
- Work is executed by Antigravity CLI (Gemini) under Claude's review; quota is limited, so work is
  split into phases that each end green and shippable.

## 5. Approaches considered

| | Focus | Trade-off |
|---|---|---|
| **A. Decision workflow (chosen)** | Proposals → human decision → audit → export, with B's model as the scoring core and a scoped version of C | Largest scope, but the only option that tells a complete business story and covers all three roles |
| B. Non-marginable-list forecasting only | Pure model validated on exchange lists | Strongest DS, but no workflow and little AI |
| C. AI committee assistant only | LLM memo with citations | Strong AI story, thin data/model substance |

The owner picked **A** on 2026-12-12.

## 6. Design

### 6.1 Data (DE)

New sources, each with an ingestion module under `ingestion/`, raw cache under `data/bronze_*`
(gitignored), a cleaned committed dataset, an audit JSON and a quarantine file, mirroring
`crawl_delisted.py`:

1. **Non-marginable lists** (`ingestion/crawl_margin_lists.py`): HOSE and HNX announcements of
   "danh sách chứng khoán không đủ điều kiện giao dịch ký quỹ". Output
   `data/margin_ineligible_lists.csv` with `effective_date, announce_date, exchange, ticker,
   reason_code, reason_text, source_url`. `announce_date` is the point-in-time key: a list is known
   only from its announce date.
   **Feasibility gate (Phase 0):** confirm how far back the lists are retrievable free (exchange
   sites, Wayback Machine, broker reposts such as CafeF/Vietstock news). If fewer than ~8 quarters of
   history can be recovered, the model in 6.2 is evaluated on what exists and the report says so.
2. **Disclosures / status** (`ingestion/crawl_disclosures.py`): warning / control / suspension
   status changes, audit opinion type, late filing, consecutive losses — from exchange disclosure
   pages or free aggregators found in Phase 0. Output `data/disclosure_events.csv` with
   `event_date, ticker, event_type, detail, source_url`.
3. **Corporate actions** (`ingestion/crawl_corporate_actions.py`): ex-dates and ratios to validate
   `adj_close` and to explain price gaps. Output `data/corporate_actions.csv`.

Pipeline: new steps run in the existing daily workflow (`.github/workflows/daily_ingest.yml`), each
non-fatal (warning only) like the constituents archive; quarterly-list crawl also runs weekly.
Data contracts for the three new tables go into `docs/data_contract.md` with schema tests.
Serving: new Supabase tables (6.4) written by the existing sync path.

### 6.2 Marginability model (DS)

- **Label:** for ticker *i* and decision date *t* (each official list announce date), `y = 1` if *i*
  appears on the next official non-marginable list after *t* and was not on the previous one
  (new additions), and a second task for removals. Exact definition fixed in Phase 0 once the data
  shape is known; both tasks reported if data allows.
- **Features at *t* (all ≤ *t*):** existing six risk factors, tier and score history, disclosure
  events in look-back windows, exchange status, free-float/liquidity, delisted cohort included
  (survivorship study already exists).
- **Models:** baselines first — current rule tier (E or D ⇒ predicted ineligible), exchange
  eligibility rules as written in the regulation (where computable from public data), a logistic
  regression; then gradient boosting. Weights / thresholds / hyper-parameters in `config/`.
- **Validation:** walk-forward by list date (train on lists before *t*, test on the list at *t*),
  report PR-AUC, precision/recall at the desk's review budget (e.g. top 20 names), calibration,
  and per-quarter results. Written to `docs/validation_report.md` (new section) and the bundle.
- **Output used daily:** `p_ineligible_next` per ticker plus the top contributing reasons.

### 6.3 Daily proposals and account early-warning

Each trading day after the EOD build:

- **Ticker proposals:** compare today's suggested ratio (existing tier rules) and
  `p_ineligible_next` with the currently **approved** policy. Propose `lower ratio`, `remove`,
  `restore`, or `no change`, with reasons (factor contributions, disclosures). Proposal rules
  (thresholds) live in config.
- **Account early-warning:** for the active loan book (uploaded via existing BOOK flow and stored,
  or the synthetic book by default), compute LTV now and under a 1-day exchange-band stress using
  approved ratios; list accounts crossing call / force-sell, sorted by shortfall. Reuses
  `risk/stress_test.py` / `risk/book_analyzer.py`.

### 6.4 Workflow, persistence, auth

- **Storage:** Supabase (VN project). Tables: `policy_versions` (approved marginable list + ratios,
  versioned), `proposals` (per day, per ticker), `decisions` (approve / override / reason / user /
  time), `batches` (maker submit, checker approve/reject), `audit_log` (append-only, enforced by
  trigger like NeoViet's ledger), `memos` (draft, edits, final), `loan_books` (uploaded books, demo).
  RLS on; the API uses the server key; the browser never talks to tables directly.
- **Auth:** Supabase Auth email login with two demo accounts (analyst, head of risk) plus a
  read-only "visitor" mode so recruiters can browse without logging in. Credentials for demo
  accounts are shown on the login page (they are demo data).
- **State machine:** `proposed → decided (approve|override) → submitted (batch) → approved|rejected
  by checker → exported`. Exports only from approved batches. Every transition writes `audit_log`.
- **Export:** CSV and JSON of the approved policy version and the day's call list, with a checksum.
- **API:** new FastAPI routes under `/api/desk/*` on the existing Render service; must stay within
  512 MB (heavy work happens in the batch pipeline, not in requests).

### 6.5 AI daily risk memo (AI)

- Inputs: today's proposals and decisions, deltas vs yesterday, top early-warning accounts
  (aggregated, no account IDs in the prompt), disclosure events, retrieved regulation passages
  (existing RAG index; add the margin-lending regulation documents if missing).
- Output: Vietnamese memo with fixed sections; every number must pass the existing
  `verify_numeric_grounding` guard; every regulatory claim cites a retrieved passage; on failure,
  fall back to the deterministic template (same pattern as the brief).
- Gemini free tier as today (optional); the deterministic template must make the feature usable
  with no LLM key.
- Evaluation: a fixed set of past days with expected facts; measure numeric grounding pass-rate,
  citation precision, and section completeness; report in `docs/rag_eval_report.md`.

### 6.6 UI (Koyfin workspace)

New function codes in the `/` command bar, following existing panel conventions:

- `DESK` — today's proposals table (ticker, current vs proposed ratio, p_ineligible, reasons, action
  buttons), batch submit / approve.
- `CALL` — account early-warning list.
- `MEMO` — draft memo editor with citations, approve.
- `AUDIT` — audit log and policy version history, export buttons.
- `MLST` — model validation vs official lists.

Colour only on numbers / tier pills, tabular numerals, maximise button, layout persistence.

## 7. Phases (each ends green, reviewed, pushed)

0. **Data feasibility spike:** find and sample all three sources, decide label definition, report
   coverage. Go / adjust before building the model.
1. **DE:** three crawlers, datasets, contracts, daily workflow steps, Supabase tables.
2. **DS:** marginability model + walk-forward validation + report section.
3. **Workflow:** proposals, early-warning, Supabase persistence, auth, state machine, audit, export,
   API, `DESK` / `CALL` / `AUDIT` panels.
4. **AI memo:** memo generation, guard, citations, eval harness, `MEMO` panel.
5. **Docs & CV:** README, architecture diagram, BRD update, CV bullets with measured numbers only.

Each phase: Antigravity implements with tests first → Claude verifies → independent Antigravity
review → fixes → push → CI and live check.

## 7a. Decisions settled after builder review (Claude's calls, owner may override)

1. **Model universe = all HOSE + HNX listed common stocks**, not only the 100-ticker dashboard
   universe. Official lists consist mostly of small, warned or loss-making names; restricting to 100
   would leave too few positives. Phase 1 therefore also ingests daily OHLCV for the full HOSE/HNX
   list (same free sources as `crawl_expanded_universe.py`) into a separate dataset
   (`data/full_market_ohlcv.csv.gz`) used by the model and proposals. The main dashboard universe and
   its headline numbers stay as they are. Heavy computation runs in GitHub Actions, never on Render.
2. **The official list is a hard rule.** Under Vietnamese regulation a securities firm may not lend
   margin on securities the exchange has declared ineligible. A ticker on the latest official list
   is automatically proposed as `remove (regulatory)`, cannot be overridden to a positive ratio, and
   the reason cites the list. The model's value is **forecasting the next list** and flagging
   names the firm should cut earlier, at its own discretion.
   **Policy v1** = today's tier-rule ratios with every name on the latest official list set to 0%.
3. **Days without decisions:** pending proposals carry over and are refreshed (one open proposal per
   ticker, superseded by newer evidence, history kept). The daily **call list always uses the last
   approved policy version** and is operational information, so it is exportable without checker
   approval; only **policy changes** need maker + checker approval before export.
4. **Public demo writes go to a sandbox.** Visitors and demo accounts act inside a `workspace`;
   the public demo workspace is recreated nightly from the system's own state (append-only audit log
   holds within a workspace; old demo workspaces are deleted after 7 days). A separate `system`
   workspace holds the pipeline's proposals and is never writable from the browser.
5. **Export format is our own documented schema** (CSV + JSON + SHA-256 checksum, contract in
   `docs/data_contract.md`). No vendor core-system format is claimed anywhere.

## 8. Left to the builder

- Exact crawler endpoints and parsing; which free aggregator to use where exchange pages fail.
- Feature engineering details and model hyper-parameters (in config).
- Table column details beyond those listed, index choices.
- Panel layout details within the Koyfin conventions.
