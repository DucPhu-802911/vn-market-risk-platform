// =============================================================================
// vn-market-risk-platform — Power BI Analyst Kit (Phase 5.3)
// Power Query (M) section document: Supabase Postgres Gold tables -> star schema
//
// HOW TO USE (see powerbi/README.md for the full walkthrough):
//   * Power BI Desktop > Transform data > New Source > Blank Query, open the
//     Advanced Editor and paste ONE `shared` member's body (the `let ... in ...`)
//     per query, naming the query exactly as the member below; OR
//   * paste this whole file into a Power Query SDK / Tabular Editor project, where
//     `section Section1;` is the native mashup format.
//
// SECURITY: no credentials live in this file. Power BI prompts once for
// Database credentials (use a read-only role, e.g. `powerbi_reader`) and stores
// them in its encrypted credential store. Encryption (SSL) is required by Supabase.
//
// SOURCES:
//   * Supabase (live, synced daily by databricks/sync_to_supabase.py):
//       public.margin_risk_scorecard   (one row per as_of_date x ticker)
//       public.margin_risk_alerts      (one row per alert id)
//   * dashboard_bundle.json (validation + stress-test sections, which the sync
//     job does not push to Supabase yet). Each query reads exactly ONE source so
//     Power BI's Formula.Firewall never has to combine Postgres + File data.
// =============================================================================
section Section1;

// ----------------------------------------------------------------------------
// Parameters (Manage Parameters in Power BI Desktop)
// ----------------------------------------------------------------------------

// Supabase > Project Settings > Database > Connection pooling > "Session" mode.
// The pooler host is IPv4-reachable; the direct db.<ref>.supabase.co host is
// IPv6-only unless the IPv4 add-on is enabled. Use the pooler user name
// `postgres.<project-ref>` (or your read-only role `powerbi_reader.<project-ref>`).
shared SupabaseHost = "aws-0-<region>.pooler.supabase.com"
    meta [IsParameterQuery = true, Type = "Text", IsParameterQueryRequired = true];

// 5432 = Session pooler (recommended for Npgsql/Power BI). Avoid 6543
// (Transaction pooler): it does not support the prepared statements Npgsql uses.
shared SupabasePort = 5432
    meta [IsParameterQuery = true, Type = "Number", IsParameterQueryRequired = true];

shared SupabaseDatabase = "postgres"
    meta [IsParameterQuery = true, Type = "Text", IsParameterQueryRequired = true];

shared SupabaseSchema = "public"
    meta [IsParameterQuery = true, Type = "Text", IsParameterQueryRequired = true];

// Absolute path to the bundle produced by scripts/build_dashboard_data.py.
shared BundleJsonPath = "C:\vn-market-risk-platform\web\public\data\dashboard_bundle.json"
    meta [IsParameterQuery = true, Type = "Text", IsParameterQueryRequired = true];

// Calendar bounds for DimDate (kept source-free so DimDate never trips the firewall).
shared CalendarStartDate = #date(2020, 1, 1)
    meta [IsParameterQuery = true, Type = "Date", IsParameterQueryRequired = true];

// ----------------------------------------------------------------------------
// Connection (helper — right-click > uncheck "Enable load")
// ----------------------------------------------------------------------------
shared SupabaseGold =
    let
        Source = PostgreSQL.Database(
            SupabaseHost & ":" & Number.ToText(SupabasePort),
            SupabaseDatabase,
            [CreateNavigationProperties = false, CommandTimeout = #duration(0, 0, 5, 0)]
        )
    in
        Source;

// ----------------------------------------------------------------------------
// FACT: daily point-in-time margin risk scorecard (grain: as_of_date x ticker)
// Each row was computed strictly from data <= as_of_date (zero look-ahead), so
// filtering on as_of_date <= t in DAX reproduces exactly what was known at t.
// ----------------------------------------------------------------------------
shared FactRiskScorecard =
    let
        Raw = SupabaseGold{[Schema = SupabaseSchema, Item = "margin_risk_scorecard"]}[Data],
        Selected = Table.SelectColumns(
            Raw,
            {
                "as_of_date", "ticker", "company_name", "exchange", "sector",
                "close", "change_1d_pct", "change_5d_pct", "change_1m_pct",
                "vol_20d", "vol_60d", "beta_120d", "adtv_20d_bn_vnd", "amihud_20d",
                "days_to_liquidate", "max_drawdown_250d",
                "floor_streak", "floor_days_60d", "is_floor_close", "is_ceiling_close",
                "risk_score", "prev_risk_score_5d", "score_change_5d",
                "risk_tier", "prev_tier_5d", "suggested_margin_ratio"
            },
            MissingField.UseNull
        ),
        Typed = Table.TransformColumnTypes(
            Selected,
            {
                {"as_of_date", type date}, {"ticker", type text}, {"company_name", type text},
                {"exchange", type text}, {"sector", type text},
                {"close", type number}, {"change_1d_pct", type number},
                {"change_5d_pct", type number}, {"change_1m_pct", type number},
                {"vol_20d", type number}, {"vol_60d", type number}, {"beta_120d", type number},
                {"adtv_20d_bn_vnd", type number}, {"amihud_20d", type number},
                {"days_to_liquidate", type number}, {"max_drawdown_250d", type number},
                {"floor_streak", Int64.Type}, {"floor_days_60d", Int64.Type},
                {"is_floor_close", type logical}, {"is_ceiling_close", type logical},
                {"risk_score", type number}, {"prev_risk_score_5d", type number},
                {"score_change_5d", type number},
                {"risk_tier", type text}, {"prev_tier_5d", type text},
                {"suggested_margin_ratio", type number}
            }
        ),
        WithKey = Table.AddColumn(
            Typed,
            "ticker_day_key",
            each [ticker] & "|" & Date.ToText([as_of_date], "yyyy-MM-dd"),
            type text
        )
    in
        WithKey;

// ----------------------------------------------------------------------------
// FACT: automated risk alerts (grain: alert id)
// ----------------------------------------------------------------------------
shared FactRiskAlerts =
    let
        Raw = SupabaseGold{[Schema = SupabaseSchema, Item = "margin_risk_alerts"]}[Data],
        Selected = Table.SelectColumns(
            Raw,
            {"id", "date", "ticker", "sector", "alert_type", "severity", "title",
             "value", "threshold", "metric_label"},
            MissingField.UseNull
        ),
        Renamed = Table.RenameColumns(Selected, {{"id", "alert_id"}, {"date", "alert_date"}}),
        Typed = Table.TransformColumnTypes(
            Renamed,
            {
                {"alert_id", type text}, {"alert_date", type date}, {"ticker", type text},
                {"sector", type text}, {"alert_type", type text}, {"severity", type text},
                {"title", type text}, {"value", type number}, {"threshold", type number},
                {"metric_label", type text}
            }
        ),
        WithKey = Table.AddColumn(
            Typed,
            "ticker_day_key",
            each [ticker] & "|" & Date.ToText([alert_date], "yyyy-MM-dd"),
            type text
        ),
        WithSevRank = Table.AddColumn(
            WithKey,
            "severity_rank",
            each
                if [severity] = "CRITICAL" then 1
                else if [severity] = "HIGH" then 2
                else if [severity] = "MEDIUM" then 3
                else 4,
            Int64.Type
        )
    in
        WithSevRank;

// ----------------------------------------------------------------------------
// DIMENSIONS
// ----------------------------------------------------------------------------

// Calendar (mark as Date Table on [Date]). Source-free by design.
shared DimDate =
    let
        EndDate = Date.EndOfYear(Date.From(DateTime.LocalNow())),
        Dates = List.Dates(
            CalendarStartDate,
            Duration.Days(EndDate - CalendarStartDate) + 1,
            #duration(1, 0, 0, 0)
        ),
        Base = Table.FromList(Dates, Splitter.SplitByNothing(), type table [Date = date]),
        AddYear = Table.AddColumn(Base, "Year", each Date.Year([Date]), Int64.Type),
        AddMonthNo = Table.AddColumn(AddYear, "MonthNo", each Date.Month([Date]), Int64.Type),
        AddMonth = Table.AddColumn(AddMonthNo, "Month", each Date.ToText([Date], "MMM"), type text),
        AddYearMonth = Table.AddColumn(
            AddMonth, "YearMonth", each Date.ToText([Date], "yyyy-MM"), type text
        ),
        AddQuarter = Table.AddColumn(
            AddYearMonth, "Quarter", each "Q" & Number.ToText(Date.QuarterOfYear([Date])), type text
        ),
        AddMonthEnd = Table.AddColumn(
            AddQuarter, "MonthEnd", each Date.EndOfMonth([Date]), type date
        ),
        AddWeekday = Table.AddColumn(
            AddMonthEnd, "IsWeekday", each Date.DayOfWeek([Date], Day.Monday) < 5, type logical
        )
    in
        AddWeekday;

// Security master (SCD-1: latest known attributes per ticker).
shared DimTicker =
    let
        Sorted = Table.Buffer(Table.Sort(FactRiskScorecard, {{"as_of_date", Order.Descending}})),
        Latest = Table.Distinct(Sorted, {"ticker"}),
        Selected = Table.SelectColumns(Latest, {"ticker", "company_name", "exchange", "sector"})
    in
        Selected;

// Tier dimension derived from data (no tier thresholds or margin ratios are
// hardcoded here — those live only in config/risk_weights.yml).
shared DimTier =
    let
        Tiers = List.Sort(List.RemoveNulls(List.Distinct(FactRiskScorecard[risk_tier]))),
        Base = Table.FromList(Tiers, Splitter.SplitByNothing(), type table [risk_tier = text]),
        AddSort = Table.AddColumn(
            Base, "tier_sort", each Character.ToNumber([risk_tier]) - 64, Int64.Type
        )
    in
        AddSort;

// ----------------------------------------------------------------------------
// BUNDLE (validation & stress-test sections) — single-source JSON queries
// ----------------------------------------------------------------------------

// Helper — uncheck "Enable load".
shared BundleJson =
    let
        Source = Json.Document(File.Contents(BundleJsonPath), 65001)
    in
        Source;

// Data-mode flag (e.g. "eod_close_proxy") — surface it on every report page.
shared BundleMeta =
    let
        m = BundleJson[meta],
        T = #table(
            type table [
                as_of_date = date, generated_at = text, data_mode = text,
                data_mode_note = text, is_stale = logical, universe_name = text
            ],
            {{
                Date.FromText(m[as_of_date]), m[generated_at]?, m[data_mode],
                m[data_mode_note]?, m[is_stale]?, m[universe_name]?
            }}
        )
    in
        T;

shared ValidationMethodology =
    let
        m = BundleJson[validation][methodology],
        T = Table.FromRecords(
            {m},
            {"horizon_days", "top_k_pct", "evaluation_periods", "total_stock_months",
             "total_bad_events", "bad_event_rule", "rebalance_freq"},
            MissingField.UseNull
        ),
        Typed = Table.TransformColumnTypes(
            T,
            {
                {"horizon_days", Int64.Type}, {"top_k_pct", type number},
                {"evaluation_periods", Int64.Type}, {"total_stock_months", Int64.Type},
                {"total_bad_events", Int64.Type}, {"bad_event_rule", type text},
                {"rebalance_freq", type text}
            }
        )
    in
        Typed;

// Walk-forward out-of-sample summary: one row per model (scorecard + baselines).
shared ValidationSummary =
    let
        T = Table.FromRecords(
            BundleJson[validation][summary],
            {"model", "precision_at_k_pct", "recall_pct", "lift_vs_random",
             "bad_events_caught", "flagged_count"},
            MissingField.UseNull
        ),
        Typed = Table.TransformColumnTypes(
            T,
            {
                {"model", type text}, {"precision_at_k_pct", type number},
                {"recall_pct", type number}, {"lift_vs_random", type number},
                {"bad_events_caught", Int64.Type}, {"flagged_count", Int64.Type}
            }
        ),
        // Stable keys so DAX never depends on display names.
        Keyed = Table.AddColumn(
            Typed,
            "model_key",
            each
                if Text.Contains([model], "Scorecard") then "SCORECARD"
                else if Text.Contains([model], "Volatility") then "VOL_BASELINE"
                else if Text.Contains([model], "Random") then "RANDOM"
                else "OTHER",
            type text
        )
    in
        Keyed;

// Monthly walk-forward rebalance points (precision values are percentages).
shared ValidationMonthly =
    let
        T = Table.FromRecords(
            BundleJson[validation][monthly_series],
            {"time", "scorecard_precision", "vol_precision", "bad_event_rate"},
            MissingField.UseNull
        ),
        Renamed = Table.RenameColumns(T, {{"time", "rebalance_date"}}),
        Typed = Table.TransformColumnTypes(
            Renamed,
            {
                {"rebalance_date", type date}, {"scorecard_precision", type number},
                {"vol_precision", type number}, {"bad_event_rate", type number}
            }
        )
    in
        Typed;

// Synthetic 2,000-account margin book stress scenarios.
shared StressScenarios =
    let
        T = Table.FromRecords(
            BundleJson[stress_test][scenarios],
            {"id", "name", "description", "shock_pct", "floor_lock_days", "target_sector",
             "accounts_called", "accounts_force_sell", "shortfall_bn_vnd",
             "locked_collateral_bn_vnd"},
            MissingField.UseNull
        ),
        Typed = Table.TransformColumnTypes(
            T,
            {
                {"id", type text}, {"name", type text}, {"description", type text},
                {"shock_pct", type number}, {"floor_lock_days", Int64.Type},
                {"target_sector", type text}, {"accounts_called", Int64.Type},
                {"accounts_force_sell", Int64.Type}, {"shortfall_bn_vnd", type number},
                {"locked_collateral_bn_vnd", type number}
            }
        )
    in
        Typed;

shared StressBook =
    let
        b = BundleJson[stress_test][book_summary],
        T = Table.FromRecords(
            {b},
            {"seed", "total_accounts", "total_positions", "total_collateral_bn_vnd",
             "total_loan_bn_vnd", "avg_ltv_pct", "call_threshold_ltv_pct",
             "force_sell_threshold_ltv_pct"},
            MissingField.UseNull
        ),
        Typed = Table.TransformColumnTypes(
            T,
            {
                {"seed", Int64.Type}, {"total_accounts", Int64.Type},
                {"total_positions", Int64.Type}, {"total_collateral_bn_vnd", type number},
                {"total_loan_bn_vnd", type number}, {"avg_ltv_pct", type number},
                {"call_threshold_ltv_pct", type number},
                {"force_sell_threshold_ltv_pct", type number}
            }
        )
    in
        Typed;

// Empty host table for measures (DAX query view: DEFINE MEASURE '_Measures'[...]).
shared _Measures =
    let
        T = #table(type table [MeasureHost = text], {})
    in
        T;
