import type { DashboardBundle, RiskAlert, ScorecardRow } from '../../types/market';
import { plural } from '../../utils/display';

/**
 * Answers written from the dashboard bundle without a language model. `facts` holds every number the
 * text uses, so the browser can check the text against it (utils/numericGuard).
 */
export type Intent = 'top5' | 'factor' | 'shock' | 'alerts' | 'overview';

export const FACTOR_LABELS: Record<keyof ScorecardRow['pct_ranks'], string> = {
  vol_20d: 'Volatility (20D)',
  adtv_20d_inv: 'Inverse turnover (20D)',
  amihud_20d: 'Amihud illiquidity',
  floor_streak: 'Floor pressure',
  max_drawdown_250d: 'Max drawdown (250D)',
  beta_120d: 'Beta (120D)',
};

export interface Synthesis {
  answer: string;
  facts: Record<string, unknown>;
  ticker: string | null;
}

/** Trim to at most `d` decimals, no grouping changes beyond en-US thousands separators. */
const n = (v: number | null | undefined, d = 2): string =>
  v === null || v === undefined || Number.isNaN(v)
    ? 'n/a'
    : v.toLocaleString('en-US', { maximumFractionDigits: d });

const signed = (v: number, d = 2): string => `${v > 0 ? '+' : ''}${n(v, d)}`;

export function classifyQuestion(q: string): Intent {
  const s = q.toLowerCase();
  if (/alert/.test(s)) return 'alerts';
  if (/shock|stress|loan book|account book|force.?sell|margin call/.test(s)) return 'shock';
  if (/factor|breakdown|analy[sz]e|driver|why/.test(s)) return 'factor';
  if (/top|riskiest|highest|rank|margin cut|downgrade/.test(s)) return 'top5';
  return 'overview';
}

/** Tickers that are also everyday words count only in capitals; "5 bn VND" is money. Same rule as the API. */
const WORD_TICKERS = new Set(['BID', 'CAP', 'CEO', 'GAS']);
const MONEY = /(\d|(?<![\p{L}\d])(bn|billion|million|m|k|in|tỷ|tỉ|triệu|nghìn|ngàn|bằng))\s*VND(?![\p{L}\d])/giu;

/** The stock a question names, when it names exactly one. */
export function namedTicker(question: string, scorecard: ScorecardRow[]): string | null {
  const words = question.replace(MONEY, ' ').match(/[\p{L}\d_]+/gu) ?? [];
  const named = new Set(words.filter((w) => w === w.toUpperCase() || !WORD_TICKERS.has(w.toUpperCase())).map((w) => w.toUpperCase()));
  const hits = scorecard.filter((r) => named.has(r.ticker));
  return hits.length === 1 ? hits[0].ticker : null;
}

export function rankByRisk(scorecard: ScorecardRow[]): ScorecardRow[] {
  return [...scorecard].sort((a, b) => b.risk_score - a.risk_score);
}

const KINDS: Record<string, string> = {
  TIER_DOWNGRADE: 'downgrade',
  SCORE_SPIKE_5D: 'score rise',
  VOLUME_SPIKE: 'volume spike',
  FLOOR_STREAK: 'floor streak',
};

const title = (a: RiskAlert): string => a.title.replace(/ -> /g, ' to ');

const SEVERITY_ORDER = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'];

/** The alert log is a rolling window; keep the most recent alert per ticker (severity, then newest first). */
function latestPerTicker(alerts: RiskAlert[]): RiskAlert[] {
  const byTicker = new Map<string, RiskAlert>();
  alerts.forEach((a) => {
    const prev = byTicker.get(a.ticker);
    if (!prev || a.date > prev.date) byTicker.set(a.ticker, a);
  });
  return [...byTicker.values()].sort(
    (a, b) =>
      SEVERITY_ORDER.indexOf(a.severity) - SEVERITY_ORDER.indexOf(b.severity) ||
      b.date.localeCompare(a.date) ||
      b.value - a.value
  );
}

/** Margin wording. A stock on an exchange's official list gets none, whatever its score. */
const margin = (r: ScorecardRow): string =>
  r.regulatory_ineligible ? 'no margin allowed (official non-marginable list)' : `suggested margin ${n(r.suggested_margin_ratio)}%`;

const officialNotice = (r: ScorecardRow): string =>
  `${r.ticker} is on the official non-marginable list${r.regulatory ? ` of ${r.regulatory.exchange}, announced ${r.regulatory.announce_date}` : ''}. ` +
  'No margin may be lent against it, whatever its score.';

/** The price fall and floor sessions named in a question ("giảm 15% với 3 phiên khóa sàn"), if any. */
export function askedStress(question: string): { pct: number | null; floorSessions: number | null } {
  const pct = question.match(/(\d+(?:[.,]\d+)?)\s*%/);
  const days = /floor|sàn/i.test(question) ? question.match(/(\d+)\s*(?:-\s*)?(?:floor|phiên|sessions?|days?|ngày)/i) : null;
  return { pct: pct ? Number(pct[1].replace(',', '.')) : null, floorSessions: days ? Number(days[1]) : null };
}

/** Answers about one stock on the official list start by saying so. */
export function synthesize(bundle: DashboardBundle, intent: Intent, scopeTicker: string | null, question = ''): Synthesis {
  const result = write(bundle, intent, scopeTicker, question);
  const row = bundle.scorecard.find((r) => r.ticker === result.ticker);
  if (!row?.regulatory_ineligible) return result;
  return { ...result, answer: `${officialNotice(row)}\n${result.answer}`, facts: { ...result.facts, official_list: row.regulatory ?? null } };
}

function write(bundle: DashboardBundle, intent: Intent, scopeTicker: string | null, question: string): Synthesis {
  const asOf = bundle.meta.as_of_date;
  const ranked = rankByRisk(bundle.scorecard);
  const allDowngrades = bundle.alerts.filter((a) => a.alert_type === 'TIER_DOWNGRADE');
  const downgrades = latestPerTicker(allDowngrades);

  if (intent === 'top5') {
    const top = ranked.slice(0, 5);
    const topSet = new Set(top.map((r) => r.ticker));
    const topCuts = downgrades.filter((a) => topSet.has(a.ticker));
    const otherCuts = downgrades.filter((a) => !topSet.has(a.ticker)).slice(0, 3);
    const scoped = scopeTicker ? bundle.scorecard.find((r) => r.ticker === scopeTicker) ?? null : null;
    const scopedRank = scoped ? ranked.findIndex((r) => r.ticker === scoped.ticker) + 1 : null;
    const facts = {
      as_of_date: asOf,
      top_n: top.length,
      universe_size: bundle.scorecard.length,
      top_risky: top.map((r) => ({
        ticker: r.ticker,
        sector: r.sector,
        risk_score: r.risk_score,
        risk_tier: r.risk_tier,
        prev_tier_5d: r.prev_tier_5d,
        suggested_margin_ratio: r.suggested_margin_ratio,
        score_change_5d: r.score_change_5d,
      })),
      total_tier_downgrades: allDowngrades.length,
      downgraded_tickers: downgrades.length,
      downgrades: [...topCuts, ...otherCuts].map((a) => ({ date: a.date, title: a.title })),
      scoped: scoped
        ? { ticker: scoped.ticker, rank: scopedRank, risk_score: scoped.risk_score, tier: scoped.risk_tier,
            margin: scoped.suggested_margin_ratio }
        : null,
    };
    const lines = [
      `The ${top.length} riskiest of ${bundle.scorecard.length} stocks in ${bundle.meta.universe_name} on ${asOf}:`,
      ...top.map(
        (r) =>
          `- ${r.ticker} (${r.sector}): score ${n(r.risk_score)}, level ${r.risk_tier} (${r.prev_tier_5d} five sessions ago), ` +
          `${margin(r)}, score change over five sessions ${signed(r.score_change_5d)}`
      ),
      `Margin cuts: ${plural(allDowngrades.length, 'downgrade')} across ${plural(downgrades.length, 'stock')} in the recent alerts. The latest for each:`,
      ...(topCuts.length
        ? topCuts.map((a) => `- ${a.date} ${title(a)} (one of the riskiest)`)
        : ['- None of the riskiest stocks was downgraded recently.']),
      ...otherCuts.map((a) => `- ${a.date} ${title(a)}`),
    ];
    if (scoped && scopedRank) {
      lines.push(
        `${scoped.ticker}: rank ${scopedRank} of ${bundle.scorecard.length}, score ${n(scoped.risk_score)}, ` +
          `level ${scoped.risk_tier}, ${margin(scoped)}.`
      );
    }
    return { answer: lines.join('\n'), facts, ticker: scopeTicker };
  }

  if (intent === 'factor') {
    const row = (scopeTicker && bundle.scorecard.find((r) => r.ticker === scopeTicker)) || ranked[0];
    const w = bundle.meta.weights;
    const keys = Object.keys(FACTOR_LABELS) as (keyof ScorecardRow['pct_ranks'])[];
    const raw: Record<string, string> = {
      vol_20d: `${n(row.vol_20d)}% a year`,
      adtv_20d_inv: `${n(row.adtv_20d_bn_vnd)} bn VND a day`,
      amihud_20d: n(row.amihud_20d, 4),
      floor_streak: `${n(row.floor_streak, 0)} now, ${n(row.floor_days_60d, 0)} floor closes in 60 sessions`,
      max_drawdown_250d: `${n(row.max_drawdown_250d)}%`,
      beta_120d: n(row.beta_120d),
    };
    const driver = keys.reduce((best, k) =>
      w[k] * row.pct_ranks[k] > w[best] * row.pct_ranks[best] ? k : best
    );
    const facts = {
      as_of_date: asOf,
      factor_count: keys.length,
      riskiest_rank: 100,
      floor_window_sessions: 60,
      row: {
        ticker: row.ticker, sector: row.sector, risk_score: row.risk_score, risk_tier: row.risk_tier,
        suggested_margin_ratio: row.suggested_margin_ratio, vol_20d: row.vol_20d,
        adtv_20d_bn_vnd: row.adtv_20d_bn_vnd, amihud_20d: row.amihud_20d, floor_streak: row.floor_streak,
        floor_days_60d: row.floor_days_60d, max_drawdown_250d: row.max_drawdown_250d, beta_120d: row.beta_120d,
        pct_ranks: row.pct_ranks, reasons: row.reasons,
      },
      weights: w,
    };
    const lines = [
      `${row.ticker} (${row.sector})${scopeTicker ? '' : ', the riskiest stock because none was chosen'}: ` +
        `risk score ${n(row.risk_score)}, level ${row.risk_tier}, ${margin(row)} as of ${asOf}.`,
      `The ${keys.length} factors, with how risky the stock ranks on each (100 is riskiest) and the weight in the score:`,
      ...keys.map((k) => `- ${FACTOR_LABELS[k]}: ${raw[k]}, rank ${n(row.pct_ranks[k], 1)}, weight ${n(w[k])}`),
      `${FACTOR_LABELS[driver]} adds the most to the score.`,
      ...(row.reasons.length ? [`Reasons given: ${row.reasons.join('; ')}.`] : []),
    ];
    return { answer: lines.join('\n'), facts, ticker: row.ticker };
  }

  if (intent === 'shock') {
    const st = bundle.stress_test;
    const bs = st.book_summary;
    const asked = askedStress(question);
    const far = (s: { shock_pct: number; target_sector: string }) =>
      Math.abs(Math.abs(s.shock_pct) - (asked.pct ?? 10)) + (s.target_sector === 'ALL' ? 0 : 1000);
    const scen = [...st.scenarios].sort((a, b) => far(a) - far(b))[0];
    const top = scen.top_impacted_tickers.slice(0, 3);
    const lb = scopeTicker ? st.loan_book_by_ticker.find((r) => r.ticker === scopeTicker) ?? null : null;
    const scopedHit = scopeTicker ? scen.top_impacted_tickers.find((t) => t.ticker === scopeTicker) ?? null : null;
    const facts = {
      as_of_date: asOf,
      asked,
      scenario: {
        name: scen.name, shock_pct: scen.shock_pct, accounts_called: scen.accounts_called,
        accounts_force_sell: scen.accounts_force_sell, shortfall_bn_vnd: scen.shortfall_bn_vnd,
        stressed_avg_ltv_pct: scen.stressed_avg_ltv_pct ?? null,
      },
      book: {
        seed: bs.seed, total_accounts: bs.total_accounts, total_loan_bn_vnd: bs.total_loan_bn_vnd,
        total_collateral_bn_vnd: bs.total_collateral_bn_vnd, avg_ltv_pct: bs.avg_ltv_pct,
        call: bs.call_threshold_ltv_pct, force_sell: bs.force_sell_threshold_ltv_pct,
      },
      top_impacted: top,
      scoped_loan_book: lb ? { ...lb, ltv_distribution: undefined } : null,
      scoped_hit: scopedHit,
    };
    // Only published scenarios are available here, so say when the question asked for another one.
    const other =
      (asked.pct !== null && asked.pct !== Math.abs(scen.shock_pct)) ||
      (asked.floorSessions !== null && asked.floorSessions !== (scen.floor_lock_days ?? 0));
    const wanted = [
      asked.pct !== null ? `${n(asked.pct)}% fall` : '',
      asked.floorSessions !== null ? `${n(asked.floorSessions, 0)} floor sessions` : '',
    ].filter(Boolean).join(' with ');
    const lines = [
      ...(other ? [`This is not the case you asked about (${wanted}). It is the closest result already published; run yours on the Stress Test screen.`] : []),
      `"${scen.name}", a ${n(scen.shock_pct)}% move, on the simulated book of ${n(bs.total_accounts, 0)} accounts ` +
        `(seed ${bs.seed}) with data from ${asOf}:`,
      `- Margin calls, at a loan-to-value of ${n(bs.call_threshold_ltv_pct)}% or more: ${n(scen.accounts_called, 0)} accounts. ` +
        `Forced sales, at ${n(bs.force_sell_threshold_ltv_pct)}% or more: ${n(scen.accounts_force_sell, 0)} accounts.`,
      `- Average loan-to-value ${n(bs.avg_ltv_pct)}%` +
        (scen.stressed_avg_ltv_pct != null ? `, rising to ${n(scen.stressed_avg_ltv_pct)}%` : '') +
        `. Collateral falls short by ${n(scen.shortfall_bn_vnd)} bn VND.`,
      `- Loans of ${n(bs.total_loan_bn_vnd)} bn VND against ${n(bs.total_collateral_bn_vnd)} bn VND of collateral.`,
      `- Largest loans affected: ` +
        top.map((t) => `${t.ticker} ${n(t.loan_exposure_bn_vnd)} bn VND (${n(t.accounts_hit, 0)} accounts)`).join(', ') +
        '.',
    ];
    if (lb) {
      lines.push(
        `- ${lb.ticker}: held by ${n(lb.accounts_holding, 0)} accounts, loans of ${n(lb.loan_bn_vnd)} bn VND, ` +
          `average loan-to-value ${n(lb.avg_ltv_pct)}%` +
          (scopedHit
            ? `; ${n(scopedHit.accounts_hit, 0)} accounts affected in this scenario.`
            : '; not among the most affected stocks in this scenario.')
      );
    }
    if (!other) lines.push('Try other price falls on the Stress Test screen.');
    return { answer: lines.join('\n'), facts, ticker: scopeTicker };
  }

  if (intent === 'alerts') {
    const pool = scopeTicker ? bundle.alerts.filter((a) => a.ticker === scopeTicker) : bundle.alerts;
    const bySev: Record<string, number> = {};
    const byType: Record<string, number> = {};
    pool.forEach((a) => {
      bySev[a.severity] = (bySev[a.severity] ?? 0) + 1;
      byType[a.alert_type] = (byType[a.alert_type] ?? 0) + 1;
    });
    const latest = latestPerTicker(pool);
    const shown = scopeTicker
      ? [...pool].sort((a, b) => b.date.localeCompare(a.date)).slice(0, 6)
      : latest.slice(0, 6);
    const facts = {
      as_of_date: asOf,
      scope: scopeTicker ?? 'ALL',
      total_alerts: pool.length,
      tickers_alerted: latest.length,
      universe_total_alerts: bundle.alerts.length,
      severity_counts: bySev,
      type_counts: byType,
      shown_count: shown.length,
      shown: shown.map((a) => ({ date: a.date, ticker: a.ticker, title: a.title, value: a.value,
        threshold: a.threshold, metric_label: a.metric_label })),
    };
    if (!pool.length) {
      return {
        answer: `No recent alerts for ${scopeTicker} as of ${asOf}. All stocks together have ${bundle.alerts.length}.`,
        facts,
        ticker: scopeTicker,
      };
    }
    const lines = [
      `${plural(pool.length, 'recent alert')}${scopeTicker ? ` for ${scopeTicker}` : ` across ${plural(latest.length, 'stock')}`} as of ${asOf}: ` +
        SEVERITY_ORDER.filter((s) => bySev[s]).map((s) => `${bySev[s]} ${s.toLowerCase()}`).join(', ') +
        '. By kind: ' +
        Object.entries(byType).map(([t, c]) => plural(c, KINDS[t] ?? t.replace(/_/g, ' ').toLowerCase())).join(', ') +
        '.',
      scopeTicker ? `The latest ${shown.length}:` : `The latest for each stock, most severe first (${shown.length} shown):`,
      ...shown.map(
        (a) => `- ${a.date} ${title(a)}` + (a.alert_type === 'TIER_DOWNGRADE' ? '' : `. ${a.metric_label} ${n(a.value)}, limit ${n(a.threshold)}`)
      ),
    ];
    return { answer: lines.join('\n'), facts, ticker: scopeTicker };
  }

  // overview: free-form question that the offline engine cannot interpret
  const b = bundle.market_overview.breadth;
  const tiers = (['A', 'B', 'C', 'D', 'E'] as const).map((t) => `${t} ${b.tier_counts[t] ?? 0}`).join(', ');
  const facts = { as_of_date: asOf, breadth: b, total_alerts: bundle.alerts.length, top: ranked[0].ticker,
    top_score: ranked[0].risk_score };
  return {
    answer:
      `Without the live AI only the suggested questions can be answered. ` +
      `The market on ${asOf}: average risk score ${n(b.avg_risk_score)}, ${b.high_risk_count} high-risk ` +
      `stocks, levels ${tiers}, ${bundle.alerts.length} recent alerts. The riskiest stock is ${ranked[0].ticker} ` +
      `(${n(ranked[0].risk_score)}).`,
    facts,
    ticker: scopeTicker,
  };
}
