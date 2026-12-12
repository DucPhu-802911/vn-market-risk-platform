# Phase 0 — Data Feasibility Spike Implementation Plan

> **For agentic workers:** Executed by Antigravity CLI under Claude's review (owner's standing
> arrangement). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Find out, with real samples and counts, whether the free sources needed by the risk desk
(official non-marginable lists, disclosures/status, corporate actions, full-market OHLCV) exist with
enough history, and fix the model label definition — before any production code is written.

**Architecture:** Throwaway probe scripts in `scratch/phase0/` (gitignored); committed outputs are a
feasibility report, small samples and a coverage table under `docs/phase0/`. No production modules,
no workflow changes, no Supabase changes in this phase.

**Tech Stack:** Python 3 (project `.venv`), `requests`, `pandas`, `pdfplumber` only if lists are PDFs
(install into `.venv` only, do not add to `requirements.txt` yet).

**Spec:** `docs/superpowers/specs/2026-12-12-risk-desk-workflow-design.md` (sections 6.1, 6.2, 7, 7a)

## Global Constraints

- Free sources only; public pages are research/demo use; ≤ 1 request/second per host; cache raw
  responses under `data/bronze_phase0/` (gitignored); record `source_url` and fetch time for every
  sample row.
- Honest numbers only: every count in the report comes from a script that was run; unknowns are
  written as unknown, never estimated without saying so.
- No look-ahead: for every list, record `announce_date` (when the market learned it) separately from
  `effective_date`.
- Model universe is all HOSE + HNX listed common stocks (spec 7a.1).
- Do not commit, push or touch `.env`; Claude commits after review.

## Review Focus

1. Lists published only as scanned PDFs or images → report says so and measures how many quarters
   are machine-readable vs need OCR; a sample of each kind is saved.
2. Announcement pages that mix additions, removals and the full list → the sample classifies each
   row as `full_list | addition | removal` and the report counts each type per quarter.
3. Ticker renames, mergers and exchange transfers (HOSE→UPCoM) inside the history → the coverage
   table flags tickers that cannot be matched to an OHLCV series.
4. Exchange sites blocking or rate-limiting scripted access → the report records HTTP status per
   source and which fallback (Wayback Machine, broker/news reposts) was used.
5. History shorter than 8 quarters → report states the exact quarters found and recommends the
   adjusted evaluation (spec 6.1 feasibility gate).

---

### Task 1: Official non-marginable lists (HOSE + HNX)

**Files:**
- Create: `docs/phase0/margin_lists_samples.csv`
- Create: `docs/phase0/margin_lists_coverage.csv`
- Create (gitignored): `scratch/phase0/probe_margin_lists.py`

**Interfaces:**
- Produces: sample columns `announce_date, effective_date, exchange, ticker, list_type
  (full_list|addition|removal), reason_code, reason_text, source_url, fetched_at`;
  coverage columns `exchange, quarter (YYYYQn), found (bool), list_type, n_tickers, format
  (html|pdf_text|pdf_scan|image), source_url`.

- [ ] **Step 1:** Locate the lists on hsx.vn and hnx.vn (search terms: "không đủ điều kiện giao dịch
  ký quỹ", "danh sách chứng khoán không được giao dịch ký quỹ"), then the Wayback Machine, then
  reposts on CafeF / Vietstock / broker sites. Record every source tried and its HTTP status.
- [ ] **Step 2:** Parse at least the 4 most recent quarters per exchange into the sample file (all
  rows, not a subset).
- [ ] **Step 3:** Fill the coverage table back to 2018Q1 for both exchanges.
- [ ] **Step 4:** Verify: `python -c "import pandas as pd; c=pd.read_csv('docs/phase0/margin_lists_coverage.csv'); print(c.groupby('exchange').found.sum())"` prints per-exchange counts that match the report.

### Task 2: Disclosures and trading-status events

**Files:**
- Create: `docs/phase0/disclosure_samples.csv`
- Create (gitignored): `scratch/phase0/probe_disclosures.py`

**Interfaces:**
- Produces: columns `event_date, ticker, exchange, event_type (warning|control|suspension|
  restriction|audit_qualified|audit_adverse|audit_disclaimer|late_filing|loss_after_tax), detail,
  source_url, fetched_at`.

- [ ] **Step 1:** Find free sources for each `event_type` (exchange disclosure pages, SSI iBoard
  `adminStatus` already noted in `scratchpad/research/DATA_REPORT.md`, CafeF/Vietstock news); for
  each type record whether history (not just today's snapshot) is available and how far back.
- [ ] **Step 2:** Save ≥ 50 real rows covering every type that was found.
- [ ] **Step 3:** For the tickers on the latest official list from Task 1, check what fraction have
  at least one matching event in the prior 12 months (this is the signal-strength check for 6.2).

### Task 3: Corporate actions

**Files:**
- Create: `docs/phase0/corporate_actions_samples.csv`
- Create (gitignored): `scratch/phase0/probe_corporate_actions.py`

**Interfaces:**
- Produces: columns `ex_date, ticker, action_type (cash_dividend|stock_dividend|bonus|rights|split),
  ratio_or_amount, source_url, fetched_at`.

- [ ] **Step 1:** Find a free source with history (VNDirect / CafeF / SSI public endpoints).
- [ ] **Step 2:** Save ≥ 30 real rows; for 5 of them, check that the price gap on `ex_date` in
  `data/vn_market_ohlcv.csv.gz` (`close` vs `adj_close`) is consistent with the action, and record
  match / mismatch.

### Task 4: Full HOSE + HNX OHLCV feasibility

**Files:**
- Create: `docs/phase0/full_market_universe.csv`
- Create (gitignored): `scratch/phase0/probe_full_market.py`

**Interfaces:**
- Consumes: existing fetch logic in `ingestion/crawl_expanded_universe.py` and
  `ingestion/update_ohlcv_incremental.py` (reuse, do not fork).
- Produces: columns `ticker, exchange, listed (bool), first_trade_date, source`.

- [ ] **Step 1:** Get the current full list of HOSE + HNX common stocks from a free source; count
  them.
- [ ] **Step 2:** Fetch full history for 20 randomly chosen tickers (seed 42) with the existing
  fetch code; measure seconds per ticker and rows per ticker.
- [ ] **Step 3:** Extrapolate the one-off backfill time and the daily incremental time for the full
  list, and state whether both fit a single GitHub Actions job (6 h limit) at ≤ 1 req/s.

### Task 5: Label definition and go / adjust recommendation

**Files:**
- Create: `docs/phase0/FEASIBILITY_REPORT.md`

**Interfaces:**
- Consumes: outputs of Tasks 1–4.
- Produces: the report sections listed below; Phase 1 and 2 plans are written from it.

- [ ] **Step 1:** Using Task 1 data, count per quarter: tickers newly added, tickers removed, list
  size; and the number of positives available for each candidate label:
  (a) "newly added on next list", (b) "on next list (any)", (c) "removed on next list".
- [ ] **Step 2:** Write the report: sources table (source, status, history depth, format, licence
  note), counts from Steps 1 of every task, Review Focus findings 1–5, recommended label with its
  positive count, and a clear **GO / ADJUST** line with the reason.
- [ ] **Step 3:** Verify every number in the report appears in a committed CSV or in a script output
  quoted in the report.
