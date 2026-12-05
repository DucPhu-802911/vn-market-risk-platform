-- =============================================================================
-- vn-market-risk-platform — Supabase serving layer for the Power BI kit
-- Run ONCE in Supabase Dashboard -> SQL Editor -> New query -> paste -> Run.
-- Idempotent: safe to re-run (adds missing columns, never drops data).
--
-- Written daily by databricks/sync_to_supabase.py (task `sync_to_supabase` of the Databricks job)
-- with the project's SECRET key, which bypasses Row Level Security. RLS is enabled with NO policies
-- for anon/authenticated, so the publishable (public) key can neither read nor write these tables.
-- Power BI reads through the optional `powerbi_reader` role at the bottom.
-- =============================================================================

create table if not exists public.margin_risk_scorecard (
  as_of_date             date        not null,
  ticker                 text        not null,
  company_name           text,
  exchange               text,
  index_group            text,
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
  vol_ratio_20d          numeric,
  high_52w_pct           numeric,
  is_52w_high            boolean,
  is_52w_low             boolean,
  risk_score             numeric,
  prev_risk_score_5d     numeric,
  score_change_5d        numeric,
  risk_tier              text,
  prev_tier_5d           text,
  suggested_margin_ratio numeric,
  synced_at              timestamptz not null default now(),
  primary key (as_of_date, ticker)
);

-- Upgrades for tables created from the older powerbi/README.md DDL.
alter table public.margin_risk_scorecard add column if not exists index_group   text;
alter table public.margin_risk_scorecard add column if not exists vol_ratio_20d numeric;
alter table public.margin_risk_scorecard add column if not exists high_52w_pct  numeric;
alter table public.margin_risk_scorecard add column if not exists is_52w_high   boolean;
alter table public.margin_risk_scorecard add column if not exists is_52w_low    boolean;
alter table public.margin_risk_scorecard add column if not exists synced_at     timestamptz not null default now();

create table if not exists public.margin_risk_alerts (
  id           text primary key,
  date         date not null,
  ticker       text not null,
  sector       text,
  alert_type   text not null,   -- TIER_DOWNGRADE | HIGH_RISK_ENTRY | SCORE_SPIKE_5D | VOLUME_SPIKE | FLOOR_STREAK
  severity     text not null,   -- CRITICAL | HIGH | MEDIUM | LOW
  title        text,
  value        numeric,
  threshold    numeric,
  metric_label text,
  synced_at    timestamptz not null default now()
);
alter table public.margin_risk_alerts add column if not exists synced_at timestamptz not null default now();

create index if not exists ix_scorecard_ticker on public.margin_risk_scorecard (ticker, as_of_date);
create index if not exists ix_alerts_date      on public.margin_risk_alerts (date, alert_type);

-- Security: lock both tables away from the public Data API keys.
alter table public.margin_risk_scorecard enable row level security;
alter table public.margin_risk_alerts    enable row level security;
revoke all on public.margin_risk_scorecard from anon, authenticated;
revoke all on public.margin_risk_alerts    from anon, authenticated;
-- Newer Supabase projects no longer auto-grant table privileges to the Data API roles, so the secret key
-- (role service_role) needs explicit rights for the daily upsert. No DELETE: the sync never removes rows.
grant usage on schema public to service_role;
grant select, insert, update on public.margin_risk_scorecard to service_role;
grant select, insert, update on public.margin_risk_alerts    to service_role;

-- -----------------------------------------------------------------------------
-- OPTIONAL (only when you connect Power BI): read-only login for the report.
-- Replace the password, run these lines separately, and never reuse the postgres password.
-- -----------------------------------------------------------------------------
-- create role powerbi_reader with login password '<generate-a-strong-password>';
-- grant usage on schema public to powerbi_reader;
-- grant select on public.margin_risk_scorecard, public.margin_risk_alerts to powerbi_reader;
-- create policy powerbi_read on public.margin_risk_scorecard for select to powerbi_reader using (true);
-- create policy powerbi_read on public.margin_risk_alerts    for select to powerbi_reader using (true);
