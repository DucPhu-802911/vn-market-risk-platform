# Phase 0 — Data Feasibility Report

**Date:** 2026-12-12 · **Repo:** `vn-market-risk-platform` (`main`) · **Spec:** `docs/superpowers/specs/2026-12-12-risk-desk-workflow-design.md` (§6.1, §6.2, §7, §7a)

> **DECISION: ADJUST (Conditional GO for Phases 1–2 with three concrete engineering adjustments)**
>
> **Why ADJUST (not unqualified GO, not STOP):** All four required data pillars exist free via plain HTTP with deep history exceeding the 8-quarter feasibility gate (**34/36 quarters on HNX**, **24/36 quarters on HOSE** including **20/20 consecutive official quarters 2022Q1–2026Q4**, **126/126 = 100%** Vietcap IQ financial-statement coverage back to 2018Q1, **8/8 exact matches** on corporate-action price gaps, and **711 listed HOSE+HNX common stocks**). However, three empirical constraints require explicit Phase 1–2 plan adjustments before writing production code:
> 1. **HOSE quarterly PDFs are scanned images (19/20 official 2022Q1–2026Q4 PDFs have `0` extractable text chars; only `2022Q1` has an OCR layer).** Phase 1 cannot parse HOSE history with `pdfplumber` alone — it must seed 2022Q1–2026Q4 once via OCR/vision into `data/margin_ineligible_lists.csv`, then maintain HOSE daily via the official structured JSON endpoint (`api.hsx.vn/l/api/v1/1/securities/margin-trade`, 73 live tickers) + `tin-tuc/giao-dich-ky-quy` announcements.
> 2. **HOSE issuer disclosure history (`tin-tuc/tin-to-chuc-niem-yet`) starts at `2025-05-05`** (1.6 years) and SSI iBoard `adminStatus` is today's snapshot only. Walk-forward features for 2020–2024 must therefore rely on OHLCV + Vietcap IQ point-in-time financials (`2018Q1–2026Q3`, `publicDate`) + HOSE `tin-tuc-vi-pham` (`2021-12-22+`) + prior margin-list state, while full status/audit-opinion disclosures activate point-in-time from May 2025 onward (and daily archival begins in Phase 1).
> 3. **One-off full-market OHLCV backfill (711 tickers, 2020–2026) takes `11.97 hours` (`43,084.4 s`) at `≤ 1 req/s`** — exceeding a single 6-hour GitHub Actions job (`21,600 s`). Phase 1 must run the one-off backfill sharded across 3 GHA matrix shards (~4.0 h/shard) or once locally, while the **daily incremental refresh (`35.4 min` / `2,121.3 s` at `≤ 1 req/s`) fits easily** inside one GHA job.

---

## 1. Committed Phase 0 Artifacts

| File | Rows | Key Contents |
|---|---|---|
| `docs/phase0/margin_lists_coverage.csv` | 72 | Quarter-by-quarter coverage `2018Q1–2026Q4` for HOSE & HNX (`found`, `list_type`, `n_tickers`, `format`, `source_url`, `unmatched_tickers`) |
| `docs/phase0/margin_lists_samples.csv` | 579 | All rows of HOSE `2025Q4–2026Q4` (5 full lists = 325 rows) + HOSE 2026Q4 ad-hoc (`11` additions, `3` removals) + HNX `2026Q1–2026Q4` (4 full lists = 239 rows) + HNX 2026Q4 ad-hoc (`1` addition) |
| `docs/phase0/disclosure_samples.csv` | 188 | Real events covering 8 of 9 `event_type`s (`warning`, `control`, `restriction`, `suspension`, `audit_qualified`, `audit_disclaimer`, `late_filing`, `loss_after_tax`) across HOSE & HNX |
| `docs/phase0/corporate_actions_samples.csv` | 136 | Real `ex_date` corporate actions (`2018-05-25` to `2026-12-17`) across 12 HOSE/HNX tickers (`96` cash dividends, `20` stock dividends, `13` bonuses, `7` rights) |
| `docs/phase0/full_market_universe.csv` | 711 | Full currently listed HOSE (`412`) + HNX (`299`) common stocks with official `first_trade_date` |

Raw cached responses live under `data/bronze_phase0/` (gitignored) and probe scripts under `scratch/phase0/` (gitignored). All requests were throttled to `≤ 1 req/s` per host.

---

## 2. Sources Table (Every Source Tried, Status, History Depth, Format, Licence)

| Pillar | Source / Endpoint | HTTP Status | History Depth | Format | Licence / Usage Note |
|---|---|---|---|---|---|
| **T1: HOSE Lists** | `api.hsx.vn/n/api/v1/1/news/cate?aliasCate=tin-tuc/giao-dich-ky-quy` + `api.hsx.vn/m/api/v1/1/mediafiles/1/{id}` + `staticfile.hsx.vn/Uploads/...` | **200** | `2022-01-05` to `2026-12-02` (**20/20 quarters** `2022Q1–2026Q4`, 228 notices total) | JSON index → PDF attachments (`1` `pdf_text`, `19` `pdf_scan`) | Public exchange disclosures; research/demo use only |
| **T1: HOSE Live** | `api.hsx.vn/l/api/v1/1/securities/margin-trade` | **200** | Current snapshot only (`73` active tickers on 2026-12-12, reconciles `65 + 11 - 3 = 73`) | Structured JSON | Public exchange portal; research/demo use only |
| **T1: HOSE Legacy** | `api.hsx.vn/m/api/v1/1/margin/ineligible` | **404** | None (legacy endpoint removed) | N/A | Tested from prior `DATA_REPORT.md` C(4) |
| **T1: HNX Lists** | `hnx.vn/ModuleReportStockETFs/Report_Stock_ETFs_ListStocks/SearchForTinCKKKQ_Listed` + `ArticlesFileAttach` + `owa.hnx.vn/ftp//PORTALNEW/HEADER_IMAGES/...` | **200** (session cookie required) | `2018-01-05` to `2026-10-08` (**34/36 quarters** `2018Q1–2026Q4`; missing `2023Q1`, `2024Q2`) | HTML AJAX index → `31` `.xlsx` + `3` legacy `.xls` | Public exchange disclosures; research/demo use only |
| **T1: Wayback** | `web.archive.org/cdx/search/cdx?url=hsx.vn/*` | **429** | Rate-limited / blocked on scripted CDX query | N/A | Recorded as blocked; fell back to CafeF/Vietstock |
| **T1: CafeF/VS Fallback** | `cafefcdn.com/2018/mrg20181003-...pdf`; `vietstock.vn/2018/04/...`, `2021/04/...`, `2021/10/...` | **200** | Recovered `4` pre-2022 HOSE quarters (`2018Q2`, `2018Q4`, `2021Q2`, `2021Q4`); search pages (`cafef.vn/tim-kiem.chn`, `vietstock.vn/tim-kiem.htm`) returned `0` indexable links | `1` `pdf_scan` (`2018Q4`) + `3` `image` (`2018Q2`, `2021Q2`, `2021Q4`) | Public financial portals (no open licence; research/demo only) |
| **T1: VnEconomy** | `vneconomy.vn/quy-2-2024-co-69-ma-...`, `quy-1-2023-88-ma-...` | **200** | Confirms HNX `2024Q2` (`69` tickers) and `2023Q1` (`88` tickers) existed, but prose-only (no full table/attachment) | HTML prose | Not marked `found=True` because full ticker table is absent |
| **T2: HOSE Status** | `api.hsx.vn/l/api/v1/1/securities/stock-status?statusListId={33..57}` | **200** | Active stocks only (`46` rows across 17 status IDs), each carrying original `appliedDate` | Structured JSON | Public exchange portal; survivorship-biased for recovered stocks |
| **T2: HOSE Issuer News** | `api.hsx.vn/n/api/v1/1/news/cate?aliasCate=tin-tuc/tin-to-chuc-niem-yet` (title-filtered) | **200** | `2025-05-05` to `2026-12-11` (`167` warning, `67` control, `32` restriction, `15` suspension, `19` audit_qualified, `2` audit_disclaimer, `0` audit_adverse, `11` late_filing) | Structured JSON | Public exchange disclosures; CMS history starts May 2025 |
| **T2: HOSE Violations** | `api.hsx.vn/n/api/v1/1/news/cate?aliasCate=tin-tuc/tin-tuc-vi-pham` | **200** | `2021-12-22` to `2026-12-11` (`740` total notices) | Structured JSON | Public exchange disclosures; strong 5-yr `late_filing` history |
| **T2: SSI iBoard** | `iboard-query.ssi.com.vn/stock/exchange/hose` & `.../hnx` | **200** (with browser `User-Agent`/`Origin`; **403** without) | Today's snapshot only (`2026-12-12`: `415` HOSE / `299` HNX; `80` non-normal `adminStatus`/`tradingStatus` rows) | Structured JSON | Public brokerage feed (no open licence; research/demo only) |
| **T2: HNX Status Pages** | `hnx.vn/co-phieu-etfs/tin-cong-bo-ny.html`, `chung-khoan-ny-canh-bao.html`, `chung-khoan-ny-kiem-soat.html` | **404** | Moved to `/thong-tin-cong-bo-ny-hnx.html` (**200**) | HTML AJAX | Use `/thong-tin-cong-bo-ny-hnx.html` in Phase 1 for HNX status history |
| **T2: Vietcap IQ** | `iq.vietcap.com.vn/api/iq-insight-service/v1/company/{TICKER}/financial-statement?section=INCOME_STATEMENT` | **200** (`126/126` ok) | `2018Q1–2026Q3` (35 quarters + 8 annual reports, with `publicDate`, `isa20`, `isa22`) | Structured JSON | Public brokerage portal (no open licence; research/demo only) |
| **T3: CafeF Corp Actions** | `cafef.vn/du-lieu/Ajax/Events_RelatedNews_New.aspx?configID=2&Type=2` | **200** | `2018-05-25` to `2026-12-17` (`136` parsed actions across 12 tickers) | HTML list (parseable via regex + BeautifulSoup) | Public financial portal (no open licence; research/demo only) |
| **T3: VNDirect finfo** | `finfo-api.vndirect.com.vn/v4/events` & `/v4/stocks` | **Timeout / 502** | Unavailable on 2026-12-12 | N/A | Recorded as down; CafeF used instead |
| **T3: CafeF/SSI/VC Alt** | `cafef.vn/.../ListEvent.ashx`, `iboard-api.ssi.com.vn/.../event-calendar`, `iq.vietcap.com.vn/.../events` | **404** | Endpoint not found | N/A | Recorded as unavailable |
| **T4: Universe** | `api.hsx.vn/l/api/v1/1/securities/stock` & `hnx.vn/ModuleIssuer/List/ListSearch_Datas` | **200** | Current listed common stocks (`412` HOSE + `299` HNX = `711`; exact match to SSI iBoard `stockType='s'`) | JSON (HSX) / JSON-wrapped HTML table (HNX) | Official exchange directories; both include `first_trade_date` |
| **T4: OHLCV** | `cafef.vn/.../PriceHistory.ashx` + `dchart-api.vndirect.com.vn/dchart/history` (via existing `ingestion/crawl_expanded_universe.py`) | **200** | `2020-01-02` to `2026-12-11` (`20/20` sampled tickers succeeded; `1,732` sessions for full-period stocks) | JSON | Existing repo sources; CafeF also serves delisted tickers (`BBC`, `BCG`, `BHT`, `BII`) where VNDirect returns `0` |

---

## 3. Task-by-Task Counts & Verification Findings

### Task 1 — Official Non-Marginable Lists (`HOSE + HNX`)
- **Quarters found (`2018Q1–2026Q4`, 36 possible per exchange):**
  - **HNX:** **34 / 36 quarters** found directly on `hnx.vn` (`31` `.xlsx` machine-readable spreadsheets totaling **2,567 rows**, `3` legacy binary `.xls` for `2019Q1`, `2019Q3`, `2020Q4`; missing `2023Q1` and `2024Q2`).
  - **HOSE:** **24 / 36 quarters** found (`20 / 20` consecutive official quarters `2022Q1–2026Q4` directly from `api.hsx.vn` / `staticfile.hsx.vn` + `4` pre-2022 quarters recovered from CafeF/Vietstock: `2018Q2`, `2018Q4`, `2021Q2`, `2021Q4`).
- **Point-in-time separation:** Every row in `docs/phase0/margin_lists_samples.csv` records `announce_date` separately from `effective_date`. On HNX, `.xlsx` files include an explicit `Ngày hiệu lực` column (typically `announce_date + 1 day`, e.g., `2026Q1` announced `2026-01-09`, effective `2026-01-10`). On HOSE, quarterly PDFs are dated 0–1 days prior to portal posting (`postedDate`), so `announce_date = postedDate` is the strict zero-look-ahead key.
- **Verification command output (Task 1 Step 4):**
```text
$ .\.venv\Scripts\python.exe -c "import pandas as pd; c=pd.read_csv('docs/phase0/margin_lists_coverage.csv'); print(c.groupby('exchange').found.sum())"
exchange
HNX     34
HOSE    24
Name: found, dtype: int64
```

### Task 2 — Disclosures & Trading-Status Events
- **Availability and history depth per `event_type`:**

| `event_type` | Sample Rows Saved | Primary Free Source | History Available? | Depth Observed |
|---|---|---|---|---|
| `warning` | 35 | HSX `tin-to-chuc-niem-yet` + HSX `stock-status` + SSI iBoard | Partial (HOSE news yes; SSI snapshot-only) | HOSE news `2025-05-05..2026-12-11` (`167` notices); SSI snapshot only |
| `control` | 34 | HSX `tin-to-chuc-niem-yet` + HSX `stock-status` + SSI iBoard | Partial | HOSE news `2025-05-07..2026-10-16` (`67` notices); SSI snapshot only |
| `restriction` | 25 | HSX `tin-to-chuc-niem-yet` + HSX `stock-status` + SSI iBoard | Partial | HOSE news `2025-05-21..2026-12-01` (`32` notices); SSI snapshot only |
| `suspension` | 19 | HSX `tin-to-chuc-niem-yet` + HSX `stock-status` + SSI iBoard | Partial | HOSE news `2025-10-01..2026-10-12` (`15` notices); SSI snapshot only |
| `audit_qualified` | 19 | HSX `tin-to-chuc-niem-yet` (`ý kiến ngoại trừ` / `kiểm toán ngoại trừ`) | Partial | `2025-07-16..2026-09-03` (`19` notices across both queries) |
| `audit_disclaimer` | 1 | HSX `tin-to-chuc-niem-yet` (`từ chối`) | Partial (rare event) | `2026-02-06..2026-10-16` (`2` notices; `1` audit-related) |
| `audit_adverse` | 0 | HSX `tin-to-chuc-niem-yet` (`trái ngược`) | Searchable, `0` events observed | `0` notices in `2025–2026` |
| `late_filing` | 20 | HSX `tin-tuc-vi-pham` + `tin-to-chuc-niem-yet` | **Yes (5 years)** | `2021-12-22..2026-12-11` (`740` violation notices + `11` issuer filings) |
| `loss_after_tax` | 35 | Vietcap IQ `INCOME_STATEMENT` (`isa22`/`isa20 < 0`, `publicDate`) | **Yes (8.75 years, 100% coverage)** | `2018Q1–2026Q3` (`126/126` common stocks OK, `1,357` loss rows) |

- **Signal-strength check on latest official lists (`2026Q4` HOSE `2026-10-02` + HNX `2026-10-08`, strictly prior 12 months `< announce_date`):**
  - **HOSE all 65 securities:** `51 / 65` (**78.5%**) matched strictly point-in-time (`PIT-12m`). All `13` structural non-distress securities (`10` `listing_lt_6m` IPOs/ETFs + `3` `fund_nav_below_par` funds) naturally had no distress disclosure; on the **52 HOSE distress-only stocks**, **51 / 52 (98.1%)** matched strictly point-in-time (only `VTB` was missed because its `audit_opinion` explanation title did not contain the exact phrase `ngoại trừ`).
  - **HNX all 67 stocks (all distress):** `47 / 67` (**70.1%**) matched strictly point-in-time via Vietcap IQ `loss_after_tax` alone; adding SSI iBoard `adminStatus`/`tradingStatus` raises coverage to **65 / 67 (97.0%)** (only `PGN` and `VC2` unmatched).
  - **Combined (`132` securities / `119` distress stocks):** **98 / 132 (74.2%)** PIT-12m (`116 / 132 = 87.9%` with SSI status); on **119 distress-only stocks**, **98 / 119 (82.4%)** PIT-12m and **116 / 119 (97.5%)** with SSI status.

### Task 3 — Corporate Actions & OHLCV Gap Validation
- **Source:** CafeF `Events_RelatedNews_New.aspx?configID=2&Type=2` (`136` real actions parsed across 12 liquid HOSE/HNX tickers, spanning `2018-05-25` to `2026-12-17`: `96` `cash_dividend`, `20` `stock_dividend`, `13` `bonus`, `7` `rights`; `0` traditional `split` since VN equities use stock dividends/bonuses).
- **Ex-date price-gap validation against `data/vn_market_ohlcv.csv.gz` (`8/8 MATCH`, `0 MISMATCH`):**

| Ticker | `ex_date` | Action Type | Ratio / Amount | Prev Close | Ex Close | Observed $k_{t-1}/k_t$ | Theoretical $k_{t-1}/k_t$ | Abs Err | Result |
|---|---|---|---|---:|---:|---:|---:|---:|---|
| `FPT` | `2026-11-27` | `cash_dividend` | `1000 VND/share` | 44.50 | 44.60 | 0.97753 | 0.97753 | 0.000% | **MATCH** |
| `VNM` | `2026-11-11` | `cash_dividend` | `2500 VND/share` | 57.90 | 54.50 | 0.95682 | 0.95682 | 0.000% | **MATCH** |
| `SHS` | `2026-10-08` | `cash_dividend` | `500 VND/share` | 12.60 | 11.60 | 0.96032 | 0.96032 | 0.000% | **MATCH** |
| `FPT` | `2026-09-21` | `bonus` | `10:1` | 71.70 | 66.40 | 0.90910 | 0.90909 | 0.001% | **MATCH** |
| `HPG` | `2026-05-25` | `stock_dividend` | `10%` | 26.35 | 24.10 | 0.90892 | 0.90909 | 0.019% | **MATCH** |
| `PVS` | `2025-11-27` | `stock_dividend` | `100:7` | 33.80 | 31.80 | 0.93444 | 0.93458 | 0.015% | **MATCH** |
| `FPT` | `2025-07-21` | `bonus` | `20:3` | 126.00 | 110.30 | 0.86963 | 0.86957 | 0.008% | **MATCH** |
| `HPG` | `2025-06-26` | `stock_dividend` | `100:20` | 27.20 | 22.80 | 0.83329 | 0.83333 | 0.005% | **MATCH** |

*(Note: During development, `MBB` `2026-08-11` initially showed a 4.21% mismatch when parsed as `stock_dividend (100:15)` alone; inspecting the CafeF title revealed a simultaneous rights issue (`bán ưu đãi tỷ lệ 10:1`), confirming why multi-action ex-date parsing is essential in Phase 1.)*

### Task 4 — Full HOSE + HNX OHLCV Feasibility
- **Full listed common-stock universe (`docs/phase0/full_market_universe.csv`):** **711 stocks** (`412` HOSE from `api.hsx.vn` + `299` HNX from `hnx.vn`), matching SSI iBoard (`stockType='s'`) `412 + 299 = 711` exactly.
- **20-ticker random sample (`seed=42`, `['CAP','CET','CJC','HOM','IDJ','KKC','LAS','NFC','SRA','SZB','TIG','TTL','VIT','GEG','MSN','PLX','SRC','SZC','TSA','VPB']`) using existing `ingestion/crawl_expanded_universe.py` + `ingestion/update_ohlcv_incremental.py` at `RateLimiter(1.0)` (`2020-01-01` to `2026-12-11`):**
  - **Success rate:** `20 / 20` tickers returned valid OHLCV (`19` full-period stocks with `1,732` clean sessions each + `1` 2026 IPO `TSA` with `231` sessions; mean **`1,657.0` rows/ticker**, median **`1,732.0` rows/ticker**).
  - **Full history timing:** `1,211.94 s` total → **`60.60 s/ticker`** (`60.60` HTTP requests/ticker: 62 CafeF pages + 1 VNDirect bar call for full-period stocks; 15 requests for `TSA`).
  - **Daily incremental (45-day lookback) timing:** `59.67 s` total → **`2.98 s/ticker`** (`3.0` HTTP requests/ticker, `33` clean sessions/ticker).
- **Extrapolation for all 711 tickers at `≤ 1 req/s` vs GitHub Actions 6-hour (`21,600 s`) limit:**
  - **One-off backfill (2020–2026):** `711 × 60.60 s = 43,084.4 s = 11.97 hours` → **DOES NOT FIT** in a single 6 h GHA job at `≤ 1 req/s` (requires 3-way GHA matrix sharding at ~4.0 h/shard, or a one-off local run).
  - **Daily incremental refresh (45-day window):** `711 × 2.98 s = 2,121.3 s = 35.4 minutes` → **FITS EASILY** inside a single 6 h GHA job at `≤ 1 req/s`.

---

## 4. Review Focus Findings (1–5)

1. **Scanned PDFs vs Machine-Readable Formats:**
   - **HNX (`34` quarters found):** `31` quarters are machine-readable `.xlsx` (`91.2%` of found) and `3` (`2019Q1`, `2019Q3`, `2020Q4`) are legacy binary `.xls` (machine-readable with `xlrd`, not scanned). **0 scanned PDFs.**
   - **HOSE (`24` quarters found):** `1` quarter (`2022Q1`) is `pdf_text` (a scanned PDF with a noisy embedded OCR text layer, `7,607` chars); `20` quarters (`2018Q4` + `2022Q2–2026Q4`) are raw `pdf_scan` (`0` extractable text chars — need OCR/vision); `3` pre-2022 Vietstock fallbacks (`2018Q2`, `2021Q2`, `2021Q4`) are `image`. Samples of all machine-readable and scanned sources are cached in `data/bronze_phase0/margin_lists/` (`2022Q1_1623820.pdf` `pdf_text`, `2026Q4_2501944.pdf` `pdf_scan`, `2026Q4_60023577.xlsx` `xlsx`) and parsed into `docs/phase0/margin_lists_samples.csv`.
2. **Mixed Announcement Feeds (`full_list | addition | removal`):**
   - **HOSE (`api.hsx.vn` `tin-tuc/giao-dich-ky-quy`, `228` notices across `2022Q1–2026Q4`):** Every quarter mixes `1` `full_list` with `3–12` ad-hoc `addition` notices (`158` total) and `0–8` ad-hoc `removal` notices (`50` total). Crucially, three full quarterly notices (`2023Q1`, `2023Q3`, `2025Q2`, `2026Q2`) had titles mistakenly containing `"danh sách bổ sung"` even though the attached PDF is the full quarterly list (verified directly on the PDFs).
   - **HNX (`SearchForTinCKKKQ_Listed`, 2026 counts):** `2026Q1`: `1` full_list / `1` addition / `0` removal; `2026Q2`: `1` / `28` / `0`; `2026Q3`: `1` / `37` / `0`; `2026Q4`: `1` / `1` / `0`. All rows in `docs/phase0/margin_lists_samples.csv` are explicitly tagged `full_list | addition | removal`.
3. **Ticker Renames, Mergers, Delistings & Exchange Transfers (`HOSE/HNX → UPCoM`):**
   - `docs/phase0/margin_lists_coverage.csv` includes an `unmatched_tickers` column flagging every parsed ticker absent from the current `711`-stock listed universe (`full_market_universe.csv`).
   - Across `docs/phase0/margin_lists_samples.csv` (`208` unique tickers), `19` are not in the current common-stock universe (`10` ETFs/funds `FU*`, plus `9` delisted/transferred stocks: `AAV, BBC, BCG, DDG, HVX, SDA, TCD, VAF, VNE`). Across all 31 HNX `.xlsx` quarters (`2018Q1–2026Q4`, `332` unique tickers), `115` (`34.6%`) have since delisted, transferred to UPCoM, or merged.
   - Probing `16` unmatched tickers via CafeF + VNDirect confirmed: **UPCoM transfers** (`AAV, DDG, ACM, ALV, APP, ART`) remain recoverable on both CafeF and VNDirect; **delisted stocks** (`BBC, BCG, BHT, BII`) return `0` rows on VNDirect (survivorship bias) but **remain recoverable on CafeF** (`18–743` rows); only `2` pre-2020 delisted/renamed tickers (`ASA, B82`) had `0` rows in 2020–2026 on both sources (`14/16 = 87.5%` OHLCV-recoverable). Phase 1 must therefore include historical delisted/transferred tickers from the margin lists in `data/full_market_ohlcv.csv.gz` via CafeF to avoid survivorship bias.
4. **Blocking / Rate-Limiting / Dead Endpoints:**
   - Wayback Machine CDX (`web.archive.org/cdx/search/cdx`) returned **HTTP 429**; VNDirect `finfo-api.vndirect.com.vn/v4/*` timed out / returned **HTTP 502**; SSI iBoard returned **HTTP 403** without browser `User-Agent`/`Origin` headers (**200** with them); legacy `api.hsx.vn/m/api/v1/1/margin/ineligible` returned **HTTP 404** (replaced by `api.hsx.vn/l/api/v1/1/securities/margin-trade` and `api.hsx.vn/n/api/v1/1/news/cate?aliasCate=tin-tuc/giao-dich-ky-quy`). All primary official sources (`api.hsx.vn`, `staticfile.hsx.vn`, `hnx.vn`, `owa.hnx.vn`, `cafef.vn`, `dchart-api.vndirect.com.vn`, `iq.vietcap.com.vn`, `iboard-query.ssi.com.vn`) returned **HTTP 200** reliably at `≤ 1 req/s`.
5. **History Length vs 8-Quarter Feasibility Gate (§6.1):**
   - **Gate PASSED:** Both exchanges exceed 8 quarters (**34 quarters** HNX `2018Q1–2026Q4`; **20 consecutive official quarters** HOSE `2022Q1–2026Q4` + 4 pre-2022 fallbacks). No shrinkage to `<8` quarters is required, **provided** Phase 1 completes the one-off OCR seed of the 15 earlier HOSE `2022Q1–2025Q3` PDFs (already cached locally in `data/bronze_phase0/margin_lists/hsx_pdfs/`) and aligns walk-forward evaluation to `2020Q1–2026Q4` (matching OHLCV history).

---

## 5. Task 5 — Quarterly Transitions, Candidate Labels & Recommendation

### Per-Quarter Transitions (Directly Parsed from Task 1 Data)

**HOSE (`2025Q4–2026Q4`, 5 consecutive parsed PDFs = 4 strictly adjacent transitions):**

| Transition | Prev Size | Next Size (`Label b`) | Newly Added (`Label a`) | Distress Newly Added | Removed (`Label c`) | Distress Removed |
|---|---:|---:|---:|---:|---:|---:|
| `2025Q4 → 2026Q1` | 63 | 70 | 12 | 3 | 5 | 2 |
| `2026Q1 → 2026Q2` | 70 | 68 | 14 | 8 | 16 | 13 |
| `2026Q2 → 2026Q3` | 68 | 59 | 7 | 3 | 16 | 7 |
| `2026Q3 → 2026Q4` | 59 | 65 | 24 | 16 | 18 | 13 |
| **HOSE 4-qtr Total** | — | **262** (`212` distress) | **57** | **30** | **55** | **35** |

**HNX (recent 8 transitions from the 31 parsed `.xlsx` quarters `2018Q1–2026Q4`; full 30 transitions in `scratch/phase0/compute_task5_labels.py`):**

| Transition | Prev Size | Next Size (`Label b`) | Newly Added (`Label a`) | Distress Newly Added | Removed (`Label c`) |
|---|---:|---:|---:|---:|---:|
| `2024Q4 → 2025Q1` | 85 | 85 | 3 | 1 | 3 |
| `2025Q1 → 2025Q2` | 85 | 67 | 8 | 6 | 26 |
| `2025Q2 → 2025Q3` | 67 | 57 | 3 | 2 | 13 |
| `2025Q3 → 2025Q4` | 57 | 62 | 14 | 14 | 9 |
| `2025Q4 → 2026Q1` | 62 | 61 | 1 | 1 | 2 |
| `2026Q1 → 2026Q2` | 61 | 53 | 2 | 2 | 10 |
| `2026Q2 → 2026Q3` | 53 | 58 | 8 | 8 | 3 |
| `2026Q3 → 2026Q4` | 58 | 67 | 15 | 15 | 6 |

### Candidate Label Positive Counts (Strictly Adjacent Quarter Transitions)

| Candidate Label | HNX `2018Q1–2026Q4` (25 adj. trans.) | HNX `2020Q1–2026Q4` OHLCV-aligned (21 adj. trans.) | HOSE `2025Q4–2026Q4` (4 adj. trans.) | **Combined Directly Parsed (`2020+`, 25 adj. trans.)** | **Combined Distress-Only (`2020+`, excl. `<6m` IPO & ETF)** |
|---|---:|---:|---:|---:|---:|
| **(a) Newly added on next list** *(at-risk = currently eligible)* | 299 (11.96/qtr) | 233 (11.10/qtr) | 57 (14.25/qtr) | **290** | **238** (`208` HNX + `30` HOSE) |
| **(b) On next list (any)** *(at-risk = all listed)* | 1,973 (78.92/qtr) | 1,573 (74.90/qtr) | 262 (65.50/qtr) | **1,835** | **1,728** (`1,516` HNX + `212` HOSE) |
| **(c) Removed on next list** *(at-risk = currently ineligible)* | 350 (14.00/qtr) | 280 (13.33/qtr) | 55 (13.75/qtr) | **335** | **287** (`252` HNX + `35` HOSE) |

*(Note: Including the 5 non-adjacent transitions across `.xls`/missing HNX gaps brings HNX `2018Q1–2026Q4` totals to `432` newly added / `2,453` on-next-any / `479` removed. Estimate only: OCRing the remaining 15 HOSE `2022Q1–2025Q3` PDFs at the observed HOSE mean of `7.50` distress additions/qtr would add roughly ~113 more HOSE distress positives, for ~350 combined 2020–2026 distress newly-added positives.)*

### Recommended Label Definition

- **Primary Model Label: Candidate (a) — `newly_added_distress_next_q` ("newly added on next quarterly official list for a non-structural distress reason")**, defined over currently eligible common stocks (`~575–600` stocks/quarter across HOSE+HNX), **excluding** deterministic structural rules (`listing_lt_6m` IPOs handled by `first_trade_date` rule, and ETFs/closed-end funds `fund_nav_below_par`).
  - **Measured positive count already parsed (`2020+` strictly adjacent):** **`238` distress newly-added positives** (`208` HNX across 21 transitions + `30` HOSE across 4 transitions; `290` including `<6m`/ETF additions), rising to ~350+ once Phase 1 OCRs HOSE `2022Q1–2025Q3`.
  - **Why (a) beats (b):** Spec §7a.2 already enforces a hard 0% regulatory rule on every ticker on the *current* official list. Because list persistence is ~80–85%, predicting (b) ("on next list, any") is trivially dominated by copying `on_current_list_t` and hides real predictive skill. Candidate (a) measures the exact risk-desk decision: *which currently-marginable stock is about to be cut?*
  - **Seasonality note:** Distress additions cluster sharply in **Q2** (post-audited FY reports) and **Q4** (post-reviewed H1 reports), so walk-forward folds must report per-quarter and Q2/Q4-stratified PR-AUC and Precision@20.
- **Secondary Model Label: Candidate (c) — `removed_from_list_next_q` ("removed on next list" among currently ineligible common stocks)** — viable as a secondary task with **`335` measured positives** (`287` distress-only: `252` HNX + `35` HOSE in `2020+`).

---

## 6. Quoted Script Verification Outputs (Audit Trail for §Task 5 Step 3)

```text
# Task 1: scratch/phase0/probe_margin_lists.py
Parsed 2567 total HNX rows across 31 xlsx quarters.
Wrote 579 rows to docs/phase0/margin_lists_samples.csv (HOSE adhoc=14, HNX adhoc=1)
Coverage found by exchange: HNX=34, HOSE=24
Format breakdown: HNX={xls:3, xlsx:31}, HOSE={image:3, pdf_scan:20, pdf_text:1}

# Task 2: scratch/phase0/probe_disclosures.py
Vietcap IQ stats: {'ok': 126, 'no_data': 0, 'error': 0, 'min_quarter': '2018Q1', 'max_quarter': '2026Q3'}, total loss rows=1357
Wrote 188 rows to docs/phase0/disclosure_samples.csv
Signal check HOSE_all_2026Q4               : PIT-12m=51/65 (78.5%), PIT+SSI=51/65 (78.5%)
Signal check HOSE_distress_only_2026Q4     : PIT-12m=51/52 (98.1%), PIT+SSI=51/52 (98.1%)
Signal check HNX_all_2026Q4                : PIT-12m=47/67 (70.1%), PIT+SSI=65/67 (97.0%)
Signal check COMBINED_all_2026Q4           : PIT-12m=98/132 (74.2%), PIT+SSI=116/132 (87.9%)
Signal check COMBINED_distress_only_2026Q4 : PIT-12m=98/119 (82.4%), PIT+SSI=116/119 (97.5%)

# Task 3: scratch/phase0/probe_corporate_actions.py
Wrote 136 rows to docs/phase0/corporate_actions_samples.csv (cash_dividend=96, stock_dividend=20, bonus=13, rights=7)
Date range: 2018-05-25 to 2026-12-17
OHLCV ex_date gap checks (8 checked): 8 MATCH, 0 MISMATCH (max abs_err_pct=0.019%)

# Task 4: scratch/phase0/probe_full_market.py
Built docs/phase0/full_market_universe.csv: total=711 (HOSE=412, HNX=299)
Full backfill (711 tickers @ <=1 req/s): 11.97 hours (43084.4 s) -> fits 6h GHA? False
Daily incremental (711 tickers @ <=1 req/s): 35.4 min (2121.3 s) -> fits 6h GHA? True

# Task 5: scratch/phase0/compute_task5_labels.py
HOSE (2025Q4->2026Q4, 4 adj): label_a=57 (distress=30), label_b=262 (distress=212), label_c=55 (distress=35)
HNX (2018Q1->2026Q4, 25 adj): label_a=299 (distress=266), label_b=1973 (distress=1894), label_c=350 (distress=304)
HNX (2020Q1->2026Q4, 21 adj): label_a=233 (distress=208), label_b=1573 (distress=1516), label_c=280 (distress=252)
```
