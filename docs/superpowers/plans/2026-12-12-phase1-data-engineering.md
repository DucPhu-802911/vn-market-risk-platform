# Phase 1 — Data Engineering Implementation Plan

> **For agentic workers:** Executed by Antigravity CLI under Claude's review (owner's standing
> arrangement). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the four sources proven in Phase 0 into scheduled, tested, point-in-time datasets:
official non-marginable lists, full HOSE+HNX OHLCV, disclosures/financials, corporate actions.

**Architecture:** One ingestion module per source under `ingestion/`, mirroring
`ingestion/crawl_delisted.py` (raw cache in gitignored `data/bronze_*`, cleaned committed dataset,
audit JSON, quarantine CSV). A shared point-in-time helper answers "what was known at date t".
Daily steps are added to `.github/workflows/daily_ingest.yml` as non-fatal steps; one-off heavy
seeds (OCR, full backfill) run as `workflow_dispatch` jobs.

**Tech Stack:** Python 3 (`.venv`), `requests`, `pandas`, `pyarrow`, `openpyxl`, `xlrd` (HNX
.xlsx/.xls), `pytesseract` + system `tesseract-ocr tesseract-ocr-vie` (HOSE scanned PDFs, installed
in the GitHub Actions job only), `pdf2image` + `poppler-utils`.

**Spec:** `docs/superpowers/specs/2026-12-12-risk-desk-workflow-design.md` (6.1, 7a.1)
**Evidence:** `docs/phase0/FEASIBILITY_REPORT.md` (endpoints, counts, formats)

## Global Constraints

- CLAUDE.md invariants: zero look-ahead, no hard-coded weights/thresholds (config), honest numbers.
- ≤ 1 request/second per host; retries with backoff; every row keeps `source_url` and `fetched_at`.
- Point-in-time key for lists is `announce_date`; a list is unknown before it.
- Full-market OHLCV is stored as **monthly-partitioned parquet** under
  `data/full_market/year=YYYY/month=MM.parquet` so a daily update rewrites only the current month
  (no multi-MB daily rewrites in git). The 100-ticker dashboard dataset is not changed.
- New daily workflow steps are non-fatal (`continue-on-error: true`, `::warning::` on failure);
  existing steps and their order are unchanged.
- Data contracts for every new dataset in `docs/data_contract.md`; schema tests in `tests/`.
- No network in tests: fixtures under `tests/fixtures/phase1/`.

## Review Focus

1. OCR misreads a ticker (e.g. `0` vs `O`) → rows whose ticker is not in the universe of that date
   go to quarantine with `reason=unknown_ticker`, never into the dataset.
2. A notice titled "bổ sung" that actually attaches the full quarterly list (seen 4 times in Phase 0)
   → classification comes from the attachment's content (row count vs previous full list), not the
   title.
3. HNX endpoints need a session cookie that expires → the client refreshes it once on 401/403 and
   then fails soft with a warning.
4. A ticker changes exchange (HOSE/HNX → UPCoM) or is renamed → universe history keeps
   `valid_from/valid_to` per (ticker, exchange); OHLCV fetch uses the exchange valid at each date.
5. A daily run fails half-way → the next run resumes from the last fully written partition
   (idempotent writes; re-running the same day yields identical files).

---

### Task 1: Point-in-time list store and helper

**Files:**
- Create: `ingestion/margin_lists/store.py`
- Create: `data/margin_ineligible_lists.csv` (written by Tasks 2–3)
- Test: `tests/test_margin_lists_store.py`

**Interfaces:**
- Produces: CSV columns `announce_date, effective_date, exchange, ticker, list_type
  (full_list|addition|removal), reason_code, reason_text, source_url, fetched_at, parse_method
  (xlsx|xls|json|pdf_text|ocr)`.
- Produces: `ineligible_at(lists: pd.DataFrame, as_of: date, exchange: str | None = None) -> set[str]`
  — tickers ineligible as known on `as_of` (latest full list with `announce_date <= as_of`, then
  additions/removals after it, in order).
- Produces: `classify_notice(rows: list[str], prev_full: set[str]) -> str` returning
  `full_list | addition | removal` from content (Review Focus 2).

- [ ] **Step 1: Write failing tests**
  `test_ineligible_at_ignores_future_announcements` (a list announced on 2026-04-03 is not visible
  on 2026-04-02), `test_additions_and_removals_apply_in_order`,
  `test_classify_full_list_mislabelled_as_addition` (≥ 60% overlap with previous full list ⇒
  `full_list`; the 60% value read from `config/data_sources.yml` key
  `margin_lists.full_list_overlap_min`).
- [ ] **Step 2:** Run `.\.venv\Scripts\pytest.exe tests/test_margin_lists_store.py -q` → FAIL.
- [ ] **Step 3:** Implement; create `config/data_sources.yml` with the key above.
- [ ] **Step 4:** Re-run → PASS.

### Task 2: HNX lists crawler (2018Q1 → today)

**Files:**
- Create: `ingestion/margin_lists/hnx.py`
- Test: `tests/test_margin_lists_hnx.py` with fixtures `tests/fixtures/phase1/hnx_kkq_q4.xlsx`,
  `hnx_kkq_2019q1.xls`, `hnx_index_page.json`

**Interfaces:**
- Consumes: Task 1 schema, `classify_notice`.
- Produces: `fetch_hnx_lists(since: date) -> pd.DataFrame` (Task 1 schema) and CLI
  `python -m ingestion.margin_lists.hnx --since 2018-01-01`.

- [ ] **Step 1:** Failing tests: parses .xlsx and legacy .xls fixtures into the schema; ticker set of
  the Q4 fixture contains `HBS`; cookie refresh on first 403 (mocked session).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement using the Phase 0 endpoints
  (`SearchForTinCKKKQ_Listed`, `ArticlesFileAttach`, `owa.hnx.vn` files). **Step 4:** Run → PASS.
- [ ] **Step 5:** Run the CLI for real; expect ≥ 34 quarters with a `full_list`; write counts to
  `data/margin_lists_audit.json`.

### Task 3: HOSE lists — OCR seed + daily JSON

**Files:**
- Create: `ingestion/margin_lists/hose.py`
- Create: `.github/workflows/seed_hose_margin_lists.yml` (workflow_dispatch; installs tesseract-vie
  + poppler; runs the OCR seed; commits the dataset)
- Test: `tests/test_margin_lists_hose.py` with fixtures `hose_notice_index.json`,
  `hose_margin_trade.json`, `hose_ocr_page.txt` (OCR text of one real page)

**Interfaces:**
- Produces: `parse_ocr_text(text: str, universe: set[str]) -> tuple[list[str], list[str]]`
  (accepted tickers, rejected tokens); `fetch_hose_notices(since: date) -> pd.DataFrame`;
  `snapshot_margin_trade() -> pd.DataFrame` (daily live list from
  `api.hsx.vn/l/api/v1/1/securities/margin-trade`).
- CLI: `python -m ingestion.margin_lists.hose --seed-ocr` and `--daily`.

- [ ] **Step 1:** Failing tests: OCR text fixture yields the known tickers and rejects tokens not in
  the universe (Review Focus 1); live-snapshot fixture parses 73 tickers; the OCR'd ticker count for
  each quarter must equal the `n_tickers` recorded in `docs/phase0/margin_lists_coverage.csv`
  (test against a small fixture of that file).
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Dispatch the seed workflow (Claude dispatches and checks the run); acceptance:
  for every HOSE quarter 2022Q1–2026Q4, OCR count equals Phase 0 `n_tickers` or the quarter is
  listed in the audit JSON as `ocr_mismatch` with both counts.

### Task 4: Full-market universe history and OHLCV (711 stocks)

**Files:**
- Create: `ingestion/full_market.py`
- Create: `data/full_market/universe_history.csv`, `data/full_market/year=*/month=*.parquet`
- Create: `.github/workflows/backfill_full_market.yml` (workflow_dispatch, matrix of 3 shards,
  each ≤ 5 h; a final job merges shard outputs and commits)
- Test: `tests/test_full_market.py`

**Interfaces:**
- Consumes: fetch functions in `ingestion/crawl_expanded_universe.py` /
  `ingestion/update_ohlcv_incremental.py` (reuse; no copy), the session-cutoff logic
  `last_completed_session_date`.
- Produces: `load_full_market(start: date, end: date) -> pd.DataFrame` with the same columns as
  `data/vn_market_ohlcv.csv.gz`; `update_full_market_daily() -> dict` (status per ticker);
  universe history columns `ticker, exchange, valid_from, valid_to, source`.

- [ ] **Step 1:** Failing tests: shard assignment is deterministic and covers every ticker exactly
  once; re-running a day produces byte-identical partition (Review Focus 5); a ticker moved to UPCoM
  stops at its `valid_to` (Review Focus 4); intraday bars rejected (reuse existing check).
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Claude dispatches the backfill; acceptance: ≥ 700 tickers with history, audit JSON
  with rows per ticker and quarantine counts.

### Task 5: Disclosures, status and point-in-time financials

**Files:**
- Create: `ingestion/disclosures.py`, `data/disclosure_events.csv`, `data/financials_pit.csv`
- Test: `tests/test_disclosures.py`

**Interfaces:**
- Produces: `disclosure_events.csv` columns `event_date, ticker, exchange, event_type, detail,
  source_url, fetched_at` (event types as Phase 0); `financials_pit.csv` columns
  `ticker, period (YYYYQn|YYYY), public_date, revenue, net_income, net_income_parent,
  source_url, fetched_at` from Vietcap IQ; daily archive of SSI `adminStatus` to
  `data/status_snapshots/YYYY-MM-DD.json` only when changed.
- Produces: `events_known_at(events: pd.DataFrame, as_of: date, lookback_days: int) -> pd.DataFrame`.

- [ ] **Step 1:** Failing tests: a financial statement is invisible before `public_date`; event
  classification from titles for each event type (fixtures of real titles from
  `docs/phase0/disclosure_samples.csv`); SSI request sends browser headers (403 otherwise).
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Run for real: HOSE issuer news since 2025-05-05, violations since 2021-12-22,
  Vietcap financials 2018Q1+ for all 711 tickers; write audit JSON.

### Task 6: Corporate actions and adjusted-price check

**Files:**
- Create: `ingestion/corporate_actions.py`, `data/corporate_actions.csv`
- Test: `tests/test_corporate_actions.py`

**Interfaces:**
- Produces: columns `ex_date, ticker, action_type, ratio_or_amount, source_url, fetched_at`;
  `check_adjustment(ohlcv: pd.DataFrame, actions: pd.DataFrame, tol_pct: float) -> pd.DataFrame`
  returning mismatches (`tol_pct` from `config/data_sources.yml`).

- [ ] **Step 1:** Failing tests on fixtures: the 8 Phase 0 matched cases match; a synthetic
  unadjusted gap is reported.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Run for the 100-ticker dataset; mismatches written to the audit JSON (reported,
  not auto-fixed).

### Task 7: Wiring, contracts, docs

**Files:**
- Modify: `.github/workflows/daily_ingest.yml` (add non-fatal daily steps: HNX + HOSE list check,
  full-market incremental, disclosures/status, corporate actions; before the existing publish step)
- Modify: `scripts/detect_artifact_changes.py` (track new datasets)
- Modify: `docs/data_contract.md`, `docs/data_sources.md`, `docs/architecture.md`
- Modify: `requirements.txt` (openpyxl, xlrd, pyarrow if missing; OCR deps only in the seed
  workflow)
- Test: `tests/test_data_contracts_phase1.py`

- [ ] **Step 1:** Failing contract tests: each new dataset has the documented columns and types,
  no null `source_url`, no duplicate primary keys.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Full suite `.\.venv\Scripts\pytest.exe -q` passes; `Set-Location web; npm run build`
  passes; `scripts/secret_scan.py` 0 findings; daily workflow `workflow_dispatch` run green (Claude
  dispatches and checks).
