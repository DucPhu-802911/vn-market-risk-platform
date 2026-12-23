/** Plain names for the inputs of the eligibility model (risk/marginability/features.py). */
const NAMES: Record<string, string> = {
  exchange_is_hose: 'listed on HOSE',
  risk_tier_ord: 'risk tier',
  risk_score: 'risk score',
  vol_20d: '20-day volatility',
  vol_60d: '60-day volatility',
  adtv_20d_bn_vnd: '20-day average traded value',
  amihud_20d: '20-day price impact',
  floor_streak: 'sessions in a row at the floor price',
  floor_days_60d: 'floor-price days in 60 sessions',
  max_drawdown_250d: 'largest one-year fall',
  drawdown_pct: 'fall from the recent high',
  beta_120d: '120-day beta',
  close: 'share price',
  adj_close: 'adjusted share price',
  days_to_liquidate: 'days to liquidate',
  pct_nonzero_vol_20d: 'share of the last 20 sessions with trades',
  days_since_last_trade: 'days since the last trade',
  days_since_listing: 'time since listing',
  on_other_exchange_list: "on the other exchange's list",
  times_on_list_8q: 'times on the list in 8 quarters',
  status_warning: 'under warning',
  status_control: 'under control status',
  status_restriction: 'trading restricted',
  status_suspension: 'trading suspended',
  status_any_distress: 'any exchange warning status',
  fin_net_income_1q_bn: 'net income, last quarter',
  fin_net_income_2q_bn: 'net income, last 2 quarters',
  fin_net_income_4q_bn: 'net income, last 4 quarters',
  fin_latest_annual_net_income_bn: 'net income, last full year',
  fin_consecutive_loss_quarters: 'loss-making quarters in a row',
  fin_revenue_yoy: 'revenue growth on a year ago',
  fin_quarters_available: 'quarters of results available',
};

const EVENTS: Record<string, string> = {
  warning: 'warning notices',
  control: 'control notices',
  restriction: 'trading restriction notices',
  suspension: 'suspension notices',
  audit_qualified: 'qualified audit opinions',
  audit_disclaimer: 'audit disclaimers',
  audit_adverse: 'adverse audit opinions',
  late_filing: 'late filing notices',
  loss_after_tax: 'after-tax loss notices',
  total: 'exchange notices',
};

export function featureName(feature: string): string {
  const key = feature.trim();
  if (Object.prototype.hasOwnProperty.call(NAMES, key)) return NAMES[key];
  const ev = /^ev_(.+)_(\d+)d$/.exec(key);
  if (ev && Object.prototype.hasOwnProperty.call(EVENTS, ev[1])) return `${EVENTS[ev[1]]} in ${ev[2]} days`;
  return key.replace(/_/g, ' ');
}
