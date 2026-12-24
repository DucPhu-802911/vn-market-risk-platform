import type { DashboardBundle, PctRanks, RiskAlert, RiskTier, ScorecardRow } from '../../types/market';
import { fmtInt, fmtNum } from '../../utils/format';
import { minus, plural } from '../../utils/display';

const known = (v: number | null | undefined): v is number => typeof v === 'number' && !Number.isNaN(v);

const WORDS = ['no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'];
const word = (n: number) => WORDS[n] ?? String(n);

export interface Factor {
  key: keyof PctRanks;
  label: string;
  /** One sentence for someone new to the term. */
  meaning: string;
  observed: string;
  pct: number | null;
  /** 0-1 */
  weight: number;
  points: number | null;
}

/** The six parts of the score, most points first. Percentiles, weights and values come from the bundle. */
export function scoreFactors(row: ScorecardRow, bundle: DashboardBundle): Factor[] {
  const index = row.exchange === 'HOSE' ? 'VN-Index' : 'HNX-Index';
  const parts: Omit<Factor, 'pct' | 'weight' | 'points'>[] = [
    {
      key: 'adtv_20d_inv',
      label: 'Inverse turnover (20D)',
      meaning: 'Average value traded per day over 20 sessions. Less trading makes seized shares harder to sell, so it scores higher.',
      observed: known(row.adtv_20d_bn_vnd) ? `${fmtNum(row.adtv_20d_bn_vnd, 2)} bn VND` : '—',
    },
    {
      key: 'vol_20d',
      label: 'Volatility (20D)',
      meaning: 'How much the price has swung over 20 sessions, stated as a yearly rate.',
      observed: known(row.vol_20d) ? `${fmtNum(row.vol_20d, 2)}%` : '—',
    },
    {
      key: 'floor_streak',
      label: 'Floor pressure',
      meaning: 'Sessions that closed at the lowest price the exchange allows, when sellers find no buyers. Consecutive ones count more.',
      observed: known(row.floor_days_60d)
        ? `${plural(row.floor_days_60d, 'day')} in 60${row.floor_streak > 0 ? `, ${row.floor_streak} in a row` : ''}`
        : '—',
    },
    {
      key: 'amihud_20d',
      label: 'Amihud illiquidity',
      meaning: 'How far the price moves for each unit of money traded. Higher means a sale pushes the price down more.',
      observed: row.amihud_20d > 0 && row.amihud_20d < 0.00005 ? 'under 0.0001' : fmtNum(row.amihud_20d, 4),
    },
    {
      key: 'max_drawdown_250d',
      label: 'Max drawdown (250D)',
      meaning: 'Largest fall from a peak within the last 250 sessions.',
      observed: known(row.max_drawdown_250d) ? minus(`${fmtNum(row.max_drawdown_250d, 2)}%`) : '—',
    },
    {
      key: 'beta_120d',
      label: 'Beta (120D)',
      meaning: `How strongly the stock moves with the ${index}: 1 means one for one.`,
      observed: minus(fmtNum(row.beta_120d, 2)),
    },
  ];
  return parts
    .map((p) => {
      const pct = row.pct_ranks?.[p.key];
      const weight = bundle.meta.weights[p.key];
      return { ...p, pct: known(pct) ? pct : null, weight, points: known(pct) ? pct * weight : null };
    })
    .sort((a, b) => (b.points ?? -1) - (a.points ?? -1));
}

/** From this percentile a factor counts as high in the summary sentence. */
const HIGH = 60;

function phrase(f: Factor, row: ScorecardRow): string {
  const extreme = (f.pct ?? 0) >= 95;
  switch (f.key) {
    case 'adtv_20d_inv': return extreme ? 'very low turnover' : 'low turnover';
    case 'vol_20d': return extreme ? 'extreme volatility' : 'high volatility';
    case 'floor_streak': return `${word(row.floor_days_60d)} floor ${row.floor_days_60d === 1 ? 'close' : 'closes'}`;
    case 'amihud_20d': return 'high price impact';
    case 'max_drawdown_250d': return 'a deep drawdown';
    case 'beta_120d': return 'high market sensitivity';
  }
}

const join = (items: string[]) => (items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`);
const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** One or two sentences that answer "why this level", built from the same figures as the table. */
export function explainTier(row: ScorecardRow, factors: Factor[], bundle: DashboardBundle): string {
  if (!known(row.risk_score)) return 'There is not enough data to score this stock.';
  const high = factors.filter((f) => f.pct !== null && f.pct >= HIGH && !(f.key === 'floor_streak' && !row.floor_days_60d));
  const said = high.slice(0, 3).map((f) => phrase(f, row));
  const calm = row.risk_tier === 'A' || row.risk_tier === 'B';
  const out: string[] = [];
  if (!said.length) out.push('No factor ranks high against other stocks.');
  else if (calm && high.length <= 3) out.push(`Only ${join(said)} ${said.length === 1 ? 'ranks' : 'rank'} high against other stocks.`);
  else out.push(`${capital(join(said))} ${said.length === 1 ? 'drives' : 'drive'} the score.`);

  // Level E is also given for low turnover whatever the score. It is certain when a higher score holds a better level.
  const scoreIsEnough = !bundle.scorecard.some((r) => r.risk_tier !== 'E' && r.risk_score > row.risk_score);
  if (row.risk_tier === 'E' && !scoreIsEnough) out.push('Turnover below the lending minimum puts it in E whatever the score.');
  if (row.prev_tier_5d && row.prev_tier_5d !== row.risk_tier) out.push(`It was rated ${row.prev_tier_5d} five sessions ago.`);
  return out.join(' ');
}

/** The ratio to show. A stock on the official list cannot be lent against, whatever the model says. */
export function marginText(row: ScorecardRow): string {
  if (row.regulatory_ineligible) return '0%';
  return known(row.suggested_margin_ratio) ? `${row.suggested_margin_ratio}%` : '—';
}

/** An alert as a sentence. Figures are the ones in the alert's own title. */
export function alertSentence(a: RiskAlert): { text: string; note?: string } {
  const tier = /([A-E]) -> ([A-E]) \(Margin cut ([\d.]+%) -> ([\d.]+%)\)/.exec(a.title);
  if (tier) return { text: `Level ${tier[1]} to ${tier[2]}, suggested margin down from ${tier[3]} to ${tier[4]}`, note: `score ${fmtNum(a.value, 1)}` };
  const jump = /([+-][\d.]+) pts/.exec(a.title);
  if (a.alert_type === 'SCORE_SPIKE_5D' && jump) {
    return { text: `Risk score ${jump[1].startsWith('-') ? 'fell' : 'rose'} ${jump[1].slice(1)} points in 5 sessions` };
  }
  const floor = /(\d+) consecutive floor/.exec(a.title);
  if (floor) return { text: `${capital(word(Number(floor[1])))} consecutive floor closes` };
  const volume = /([\d.]+)x vs/.exec(a.title);
  if (volume) return { text: `Volume ${volume[1]}× its 20-day average` };
  return { text: minus(a.title.replace(new RegExp(`^${a.ticker}\\s+`), '')), note: fmtNum(a.value, 1) };
}

export const SEVERITY: Record<string, { label: string; tone: 'danger' | 'warn' | 'neutral' }> = {
  CRITICAL: { label: 'Critical', tone: 'danger' },
  HIGH: { label: 'High', tone: 'warn' },
  MEDIUM: { label: 'Medium', tone: 'neutral' },
};

export const fmtVolume = (v: number): string =>
  v >= 1e6 ? `${(v / 1e6).toFixed(2)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}K` : fmtInt(v);

export const tierText = (tier: RiskTier | null | undefined): string => (tier ? ` (${tier})` : '');
