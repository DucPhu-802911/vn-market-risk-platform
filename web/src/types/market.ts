export type FunctionCode = 'RISK' | 'SCR' | 'ALRT' | 'STRS' | 'BRF' | 'VAL' | 'PIPE' | 'SEC' | 'AI';
export type ThemeMode = 'classic' | 'dark';
export type RiskTier = 'A' | 'B' | 'C' | 'D' | 'E';
export type AlertSeverity = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW';
export type WorkspacePreset = 'default' | 'broker' | 'compact';
export type SecuritySubTab = 'snapshot' | 'chart' | 'peers';
export type TimeframeKey = '1M' | '3M' | '6M' | 'YTD' | '1Y' | '3Y' | 'ALL';

export interface MetaWeights {
  vol_20d: number;
  adtv_20d_inv: number;
  amihud_20d: number;
  floor_streak: number;
  max_drawdown_250d: number;
  beta_120d: number;
}

export interface BundleMeta {
  as_of_date: string;
  generated_at: string;
  universe_name: string;
  total_tickers: number;
  date_range: {
    start: string;
    end: string;
    trading_days: number;
  };
  data_mode: string;
  data_mode_note: string;
  is_stale: boolean;
  weights: MetaWeights;
}

export interface MarketIndex {
  code: string;
  name: string;
  close: number;
  change_1d_pct: number;
  change_5d_pct: number;
  change_1m_pct: number;
  change_ytd_pct: number;
}

export interface MarketBreadth {
  advances: number;
  declines: number;
  unchanged: number;
  ceiling_count: number;
  floor_count: number;
  avg_risk_score: number;
  high_risk_count: number;
  tier_counts: Record<RiskTier, number>;
}

export interface MarketOverview {
  indices: MarketIndex[];
  breadth: MarketBreadth;
}

export interface SectorSummary {
  sector: string;
  ticker_count: number;
  change_1d_pct: number;
  change_5d_pct: number;
  change_1m_pct: number;
  avg_risk_score: number;
  avg_vol_20d: number;
  avg_margin_ratio: number;
  top_risk_ticker: string;
}

export interface FactorHeatmapCell {
  row: string;
  col: string;
  count: number;
  avg_change_1d_pct: number;
  avg_risk_score: number;
  tickers: string[];
}

export interface FactorHeatmap {
  rows: string[];
  cols: string[];
  cells: FactorHeatmapCell[];
}

export interface PctRanks {
  vol_20d: number;
  adtv_20d_inv: number;
  amihud_20d: number;
  floor_streak: number;
  max_drawdown_250d: number;
  beta_120d: number;
}

export interface ScorecardRow {
  ticker: string;
  company_name: string;
  exchange: string;
  sector: string;
  close: number;
  change_1d_pct: number;
  change_5d_pct: number;
  change_1m_pct: number;
  vol_20d: number;
  vol_60d: number;
  beta_120d: number;
  adtv_20d_bn_vnd: number;
  amihud_20d: number;
  days_to_liquidate: number;
  max_drawdown_250d: number;
  floor_streak: number;
  floor_days_60d: number;
  is_floor_close: boolean;
  is_ceiling_close: boolean;
  risk_score: number;
  prev_risk_score_5d: number;
  score_change_5d: number;
  risk_tier: RiskTier;
  prev_tier_5d: RiskTier;
  suggested_margin_ratio: number;
  reasons: string[];
  pct_ranks: PctRanks;
}

export interface RiskAlert {
  id: string;
  date: string;
  ticker: string;
  sector: string;
  alert_type: string;
  severity: AlertSeverity;
  title: string;
  value: number;
  threshold: number;
  metric_label: string;
}

export interface PricePoint {
  time: string;
  value: number;
}

export interface RiskHistoryPoint {
  time: string;
  risk_score: number;
  drawdown_pct: number;
  vol_20d: number;
}

export interface BookSummary {
  seed: number;
  total_accounts: number;
  total_positions: number;
  total_collateral_bn_vnd: number;
  total_loan_bn_vnd: number;
  avg_ltv_pct: number;
  call_threshold_ltv_pct: number;
  force_sell_threshold_ltv_pct: number;
  /** HNX daily price band in % (config/risk_weights.yml); absent in older bundles. */
  hnx_price_band_pct?: number;
  account_sample_size?: number;
}

export interface TopImpactedTicker {
  ticker: string;
  loan_exposure_bn_vnd: number;
  shortfall_bn_vnd: number;
  accounts_hit: number;
}

export interface StressScenario {
  id: string;
  name: string;
  description: string;
  shock_pct: number;
  floor_lock_days: number;
  target_sector: string;
  accounts_called: number;
  accounts_force_sell: number;
  shortfall_bn_vnd: number;
  locked_collateral_bn_vnd: number;
  /** Book-level loan / stressed collateral (server engine; absent in older bundles). */
  stressed_avg_ltv_pct?: number | null;
  top_impacted_tickers: TopImpactedTicker[];
  /** Per-ticker shock overrides in % (historical replays such as the 2022 crash). */
  ticker_shocks_pct?: Record<string, number> | null;
}

export interface LoanBookTicker {
  ticker: string;
  sector: string;
  risk_tier: RiskTier;
  accounts_holding: number;
  collateral_bn_vnd: number;
  loan_bn_vnd: number;
  avg_ltv_pct: number;
  adtv_20d_bn_vnd: number;
  ltv_distribution: number[];
}

export interface AccountPosition {
  ticker: string;
  sector: string;
  market_value_mn_vnd: number;
}

export interface AccountSample {
  account_id: string;
  positions: AccountPosition[];
  loan_mn_vnd: number;
  collateral_mn_vnd: number;
  ltv_pct: number;
}

export interface StressTestBundle {
  book_summary: BookSummary;
  scenarios: StressScenario[];
  loan_book_by_ticker: LoanBookTicker[];
  account_sample: AccountSample[];
}

export interface ValidationMethodology {
  horizon_days: number;
  bad_event_rule: string;
  top_k_pct: number;
  rebalance_freq: string;
  evaluation_periods: number;
  total_stock_months: number;
  total_bad_events: number;
}

export interface ValidationModelRow {
  model: string;
  precision_at_k_pct: number;
  recall_pct: number;
  lift_vs_random: number;
  bad_events_caught: number;
  flagged_count: number;
}

export interface ValidationMonthlyPoint {
  time: string;
  scorecard_precision: number;
  vol_precision: number;
  bad_event_rate: number;
}

export interface LegacyStrategyRow {
  name: string;
  cagr_pct: number;
  sharpe: number;
  max_drawdown_pct: number;
}

export interface ValidationBundle {
  methodology: ValidationMethodology;
  summary: ValidationModelRow[];
  monthly_series: ValidationMonthlyPoint[];
  legacy_walkforward: {
    transaction_cost_bps: number;
    strategies: LegacyStrategyRow[];
  };
}

export interface MorningBrief {
  date: string;
  generated_at: string;
  status: string;
  headline: string;
  indices_summary: { code: string; close: number; change_pct: number }[];
  breadth: {
    advances: number;
    declines: number;
    unchanged: number;
    ceiling: number;
    floor: number;
  };
  top_sectors: { sector: string; change_pct: number }[];
  bottom_sectors: { sector: string; change_pct: number }[];
  top_turnover: { ticker: string; value_bn_vnd: number; change_pct: number }[];
  unusual_signals: { ticker: string; signal: string; detail: string }[];
  risk_alerts: { ticker: string; alert_type: string; detail: string }[];
  guarded_summary: {
    text: string;
    guard_passed: boolean;
    checked_numbers: string[];
    rejected_numbers: string[];
  };
  html: string;
}

export interface PipelineRun {
  run_id: string;
  date: string;
  step: string;
  rows_in: number;
  rows_out: number;
  rows_quarantined: number;
  duration_s: number;
  status: string;
}

export interface QuarantineRecord {
  source_table: string;
  key: string;
  check_name: string;
  observed_value: string;
  run_date: string;
}

export interface PipelineBundle {
  runs: PipelineRun[];
  quarantine_sample: QuarantineRecord[];
  summary: {
    success_rate_pct: number;
    avg_duration_s: number;
    total_rows_processed: number;
    total_quarantined: number;
  };
}

export interface DashboardBundle {
  meta: BundleMeta;
  market_overview: MarketOverview;
  sectors: SectorSummary[];
  factor_heatmap: FactorHeatmap;
  scorecard: ScorecardRow[];
  alerts: RiskAlert[];
  price_series: Record<string, PricePoint[]>;
  ticker_risk_history: Record<string, RiskHistoryPoint[]>;
  stress_test: StressTestBundle;
  validation: ValidationBundle;
  briefs: MorningBrief[];
  pipeline: PipelineBundle;
}
