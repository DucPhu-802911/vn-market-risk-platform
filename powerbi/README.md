# Power BI Analyst Kit — Phase 5.3

Connect **Power BI Desktop** to the platform's **Supabase Postgres Gold tables** and rebuild the
Margin Risk Monitor's core KPIs (Risk Score, Tier Distribution, Suggested Margin Ratio,
Expected Shortfall, Floor-Lock Alert Rate, Walk-Forward Precision@K) as governed DAX measures.

| File | Purpose |
|---|---|
| `power_query_supabase.m` | Power Query (M) section document: parameters, Supabase connection, star-schema queries |
| `measures.dax` | DAX query-view script: all measures (`DEFINE MEASURE`) + smoke-test `EVALUATE` blocks |
| `README.md` | This guide |

> **Same invariants as the rest of the platform** (see `CLAUDE.md`):
> zero look-ahead (every point-in-time measure reads only rows dated `<= t`), zero hardcoded
> weights (factor weights, tier cut-offs and margin ratios stay in `config/risk_weights.yml`
> and are applied upstream), and honest numbers (everything is computed from synced Gold rows;
> the `data_mode` flag is shown on every page). This kit contains **no example metric values**:
> read the numbers from your own refreshed model.

---

## 1. Data sources

| Power BI table | Source | Grain | Refreshed by |
|---|---|---|---|
| `FactRiskScorecard` | Supabase `public.margin_risk_scorecard` | `as_of_date × ticker` | `databricks/sync_to_supabase.py` (daily job) |
| `FactRiskAlerts` | Supabase `public.margin_risk_alerts` | alert `id` | same |
| `ValidationSummary`, `ValidationMonthly`, `ValidationMethodology` | `web/public/data/dashboard_bundle.json` → `validation` | model / rebalance month | `scripts/build_dashboard_data.py` |
| `StressScenarios`, `StressBook` | bundle → `stress_test` | scenario / book | same |
| `BundleMeta` | bundle → `meta` (`data_mode`, as-of) | 1 row | same |
| `DimDate`, `DimTicker`, `DimTier`, `_Measures` | derived in Power Query | — | — |

The sync job currently pushes **only the scorecard and alerts** to Supabase, so validation and
stress results come from the bundle JSON. Each query reads exactly **one** source, so Power BI's
*Formula.Firewall* never has to combine Postgres and file data.

**History builds up over time.** `margin_risk_scorecard` is upserted once per `as_of_date`.
Trend visuals, Expected Shortfall (needs ≥ 30 observations) and trailing floor-lock rates only
become meaningful after enough daily syncs, or after you backfill historical `as_of_date`s.

### Expected Supabase DDL

The sync uses PostgREST `Prefer: resolution=merge-duplicates`, which needs a primary key
on each table. If you have not created the tables yet:

```sql
create table if not exists public.margin_risk_scorecard (
  as_of_date             date        not null,
  ticker                 text        not null,
  company_name           text,
  exchange               text,
  sector                 text,
  close                  numeric,
  change_1d_pct          numeric,
  change_5d_pct          numeric,
  change_1m_pct          numeric,
  vol_20d                numeric,
  vol_60d                numeric,
  beta_120d              numeric,
  adtv_20d_bn_vnd        numeric,
  amihud_20d             numeric,
  days_to_liquidate      numeric,
  max_drawdown_250d      numeric,
  floor_streak           integer,
  floor_days_60d         integer,
  is_floor_close         boolean,
  is_ceiling_close       boolean,
  risk_score             numeric,
  prev_risk_score_5d     numeric,
  score_change_5d        numeric,
  risk_tier              text,
  prev_tier_5d           text,
  suggested_margin_ratio numeric,
  primary key (as_of_date, ticker)
);

create table if not exists public.margin_risk_alerts (
  id           text primary key,
  date         date not null,
  ticker       text not null,
  sector       text,
  alert_type   text not null,   -- TIER_DOWNGRADE | FLOOR_STREAK | SCORE_SPIKE_5D | ...
  severity     text not null,   -- CRITICAL | HIGH | MEDIUM | LOW
  title        text,
  value        numeric,
  threshold    numeric,
  metric_label text
);

create index if not exists ix_scorecard_ticker on public.margin_risk_scorecard (ticker, as_of_date);
create index if not exists ix_alerts_date      on public.margin_risk_alerts (date, alert_type);
```

### Read-only role for Power BI (recommended)

Never put the `service_role` key or the `postgres` password into a report. Create a role
that can only read the Gold tables:

```sql
create role powerbi_reader with login password '<generate-a-strong-password>';
grant usage on schema public to powerbi_reader;
grant select on public.margin_risk_scorecard, public.margin_risk_alerts to powerbi_reader;
-- If Row Level Security is enabled on these tables, also add a SELECT policy for this role:
-- create policy powerbi_read on public.margin_risk_scorecard for select to powerbi_reader using (true);
-- create policy powerbi_read on public.margin_risk_alerts    for select to powerbi_reader using (true);
```

---

## 2. Connect Power BI Desktop to Supabase

1. In Supabase, open **Project Settings → Database → Connection pooling** and copy the
   **Session pooler** host (`aws-0-<region>.pooler.supabase.com`, port **5432**).
   * Use the **pooler**, not `db.<project-ref>.supabase.co`: the direct host is IPv6-only
     unless your project has the IPv4 add-on.
   * Use **Session** mode (5432). Avoid the Transaction pooler (6543): it does not support
     the prepared statements Power BI's Npgsql driver issues.
   * Pooler user names carry the project ref: `powerbi_reader.<project-ref>`.
2. Power BI Desktop → **Transform data**. For each `shared` member in
   `power_query_supabase.m`: **New Source → Blank Query → Advanced Editor**, paste the
   member's `let … in …` body, and rename the query to the member name
   (`SupabaseHost`, …, `FactRiskScorecard`, …).
   Create the six parameters first (or paste them as blank queries; the `meta` record
   turns them into parameters automatically).
3. Set the parameters: `SupabaseHost`, `SupabasePort` = 5432, `SupabaseDatabase` = `postgres`,
   `SupabaseSchema` = `public`, `BundleJsonPath` = absolute path to
   `web/public/data/dashboard_bundle.json`, `CalendarStartDate`.
4. When prompted for credentials choose **Database**, enter
   `powerbi_reader.<project-ref>` and its password, and keep **Encrypt connection** on.
5. Right-click `SupabaseGold` and `BundleJson` → untick **Enable load** (helper queries).
6. **Close & Apply**.

> **Scheduled refresh in the Power BI Service:** depending on your tenant and connector
> version, PostgreSQL sources may need an on-premises data gateway. Check Microsoft's current
> PostgreSQL connector documentation before you publish. The bundle JSON is a local file, so
> host it somewhere the Service can reach (SharePoint/OneDrive or a URL via `Web.Contents`)
> or refresh through a gateway.

---

## 3. Model setup

Model view → create these relationships (single direction, one-to-many):

| From (1) | To (*) |
|---|---|
| `DimDate[Date]` | `FactRiskScorecard[as_of_date]` |
| `DimDate[Date]` | `FactRiskAlerts[alert_date]` |
| `DimTicker[ticker]` | `FactRiskScorecard[ticker]` |
| `DimTicker[ticker]` | `FactRiskAlerts[ticker]` |
| `DimTier[risk_tier]` | `FactRiskScorecard[risk_tier]` |

Then:

* `DimDate` → **Mark as date table** on `[Date]`.
* `DimTier[risk_tier]` → **Sort by column** `tier_sort`.
* Leave `Validation*`, `Stress*` and `BundleMeta` **disconnected** (they are not daily facts).
* Hide `ticker_day_key`, `tier_sort` and `_Measures[MeasureHost]`.

---

## 4. Add the measures

1. Open **DAX query view**, paste all of `measures.dax`, press **Run**. The three `EVALUATE`
   blocks are smoke tests: check them against the web workspace (`RISK`, `SCR`, `VAL` panels)
   for the same as-of date.
2. Click **Update model with changes** (or the per-measure CodeLens) to add every measure to
   `_Measures`.
3. Suggested format strings (Properties pane):

| Measure(s) | Format |
|---|---|
| Risk Score, Risk Score 5D Change, Max Risk Score | `0.0` |
| Tier Distribution %, High-Risk Share, Floor-Lock rates, Floor Close Rate, Force-Sell / Margin Call Rate, Stress Shortfall % of Loan Book, Months Scorecard Beat Vol % | `0.0%` |
| Suggested / Min Suggested Margin Ratio | `0"%"` |
| Expected Shortfall / VaR (inputs are already % units) | `0.00"%"` |
| Precision@K %, Recall %, Bad-Event Base Rate %, Rolling 12M | `0.00"%"` |
| Lift vs Base Rate | `0.00"x"` |
| Stress Shortfall (bn VND) | `#,0.00" bn"` |

---

## 5. Measure catalog

| KPI | Measure | Definition |
|---|---|---|
| **Anchor** | `As-Of Date` | Latest scored session `<= MAX(DimDate[Date])`. All point-in-time measures use it, so a date slicer or a date axis replays exactly what was known on that day. |
| **Risk Score** | `Risk Score` | Mean 0–100 composite score at t (per ticker: its own score). Also `Risk Score 5D Change` and `Max Risk Score`. |
| **Tier Distribution** | `Tier Count`, `Tier Distribution %` | Tickers per tier A–E at t and share of the filtered universe. `High-Risk Share (Tier D+E) %`, `Tier Downgrades 5D`. |
| **Suggested Margin Ratio** | `Suggested Margin Ratio` | Mean suggested margin at t (0%–50%, set upstream by the tier rules in `config/risk_weights.yml`). Also `Min Suggested Margin Ratio` and `Zero-Margin Tickers`. |
| **Expected Shortfall** | `Expected Shortfall 95% 1D` | Historical CVaR: mean of 1D returns at or below the 5th percentile over a 365-calendar-day window ending at t (≥ 30 obs). `… (EW Basket)` first builds an equal-weight daily basket of the tickers in context. `Value at Risk 95% 1D` is the cut-off. Stress-book tail: `Worst-Case Stress Shortfall (bn VND)`, `Stress Shortfall % of Loan Book`. |
| **Floor-Lock Alert Rate** | `Floor-Lock Alert Rate` | Distinct ticker-days with a `FLOOR_STREAK` alert ÷ monitored ticker-days in the period. `(Trailing 60D)` is the point-in-time version. `Floor Close Rate` is the raw floor-close frequency behind it. |
| **Walk-Forward Precision@K** | `Precision@K %` | Bad events caught ÷ names flagged in the top K% (out-of-sample, monthly, strictly `<= t`). It defaults to the scorecard model unless a model is in context. Compare against baselines with `Precision@K % (Vol-Only Baseline)`, `(Random Baseline)` and `Precision@K Edge vs Vol Baseline (pp)`. Also `Recall %`, `Lift vs Base Rate`, `Precision@K Rolling 12M %` and `Months Scorecard Beat Vol %`. |
| **Honesty** | `Data Mode Banner` | Text card: `data_mode`, the Gold as-of date and the mode note. |

`Precision@K %`, `Recall %` and `Lift vs Base Rate` are **recomputed from counts**
(`bad_events_caught`, `flagged_count`, `total_bad_events`, `total_stock_months`). They reconcile
exactly with `precision_at_k_pct`, `recall_pct` and `lift_vs_random` in the bundle and
`docs/validation_report.md`. The one exception is the *random* baseline's recall, which the
pipeline reports as its theoretical expectation.

**Report the baseline comparison honestly.** If `Precision@K Edge vs Vol Baseline (pp)` is
negative, the scorecard is not beating the volatility-only baseline on that sample. Show that
result as computed; do not hide or reframe it.

---

## 6. Suggested report pages

1. **RISK — Today's Risk:** `Data Mode Banner` card · KPI cards (`Risk Score`, `High-Risk Share`,
   `Suggested Margin Ratio`, `Tier Downgrades 5D`) · stacked bar `Tier Count` by `DimTier` ·
   table by `DimTicker` (`Risk Score`, tier, `Suggested Margin Ratio`, `Expected Shortfall 95% 1D`)
   · date slicer (single date = point-in-time replay).
2. **ALRT / Floor Lock:** line `Floor-Lock Alert Rate (Trailing 60D)` over `DimDate[Date]`,
   alerts table sorted by `severity_rank`.
3. **STRS — Stress:** clustered bar `Stress Shortfall (bn VND)` by `StressScenarios[name]`,
   cards `Force-Sell Rate %` and `Stress Shortfall % of Loan Book`.
4. **VAL — Walk-Forward:** clustered bar `Precision@K %` by `ValidationSummary[model]`, line
   `ValidationMonthly[scorecard_precision]` vs `[vol_precision]` over `rebalance_date`, cards
   `Lift vs Base Rate` and `Precision@K Edge vs Vol Baseline (pp)`.

Theme: match the web workspace. Use a neutral canvas `#eef0f4`, white visuals with a 1px
`#d8dde6` border, and keep color for numbers only (positive `#0d9452`, negative `#d9383a`)
and the tier colors A–E.
