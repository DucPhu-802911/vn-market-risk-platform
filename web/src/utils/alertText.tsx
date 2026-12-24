import React from 'react';
import { ArrowRight, ChartNoAxesColumn, ChevronsDown, TrendingUp, TriangleAlert } from 'lucide-react';
import type { DashboardBundle, RiskAlert } from '../types/market';
import { fmtNum, fmtScore } from './format';
import { plural } from './display';

const WORDS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'];

export interface AlertView {
  text: React.ReactNode;
  icon: React.ReactNode;
  tone: 'danger' | 'warn' | 'neutral';
}

/** Short wording and icon for an alert. All figures come from the alert's own title. */
export function describeAlert(a: Pick<RiskAlert, 'ticker' | 'alert_type' | 'title' | 'severity'>): AlertView {
  const icon = { size: 23, strokeWidth: 1.8 } as const;
  const ratio = /Margin cut ([\d.]+%) -> ([\d.]+%)/.exec(a.title);
  if (a.alert_type === 'TIER_DOWNGRADE' && ratio) {
    return {
      text: <>Suggested margin {ratio[1]} <ArrowRight size={18} className="inline-arrow" aria-label="to" /> {ratio[2]}</>,
      icon: <TriangleAlert {...icon} />,
      tone: ratio[2] === '0%' ? 'danger' : 'warn',
    };
  }
  const jump = /([+-][\d.]+) pts/.exec(a.title);
  if (a.alert_type === 'SCORE_SPIKE_5D' && jump) {
    // More risk is never good news: no green arrow here.
    return { text: `Risk score ${jump[1]} pts`, icon: <TrendingUp {...icon} />, tone: 'warn' };
  }
  const floor = /(\d+) consecutive floor/.exec(a.title);
  if (a.alert_type === 'FLOOR_STREAK' && floor) {
    const n = Number(floor[1]);
    const word = WORDS[n] ?? String(n);
    return { text: `${word[0].toUpperCase()}${word.slice(1)} floor sessions`, icon: <ChevronsDown {...icon} />, tone: 'danger' };
  }
  const volume = /([\d.]+)x vs/.exec(a.title);
  if (a.alert_type === 'VOLUME_SPIKE' && volume) {
    return { text: `Volume ${volume[1]}× its 20-day average`, icon: <ChartNoAxesColumn {...icon} />, tone: 'neutral' };
  }
  return {
    text: a.title.replace(new RegExp(`^${a.ticker}\\s+`), ''),
    icon: <TriangleAlert {...icon} />,
    tone: a.severity === 'CRITICAL' ? 'danger' : 'warn',
  };
}

/** `40`, or `40 of 87` when the bundle says how many there were before its list was cut. */
export function alertCount(bundle: DashboardBundle): string {
  const { alerts, alerts_total: total } = bundle;
  return total !== undefined && total > alerts.length ? `${alerts.length} of ${total}` : String(alerts.length);
}

const trim = (v: number) => fmtNum(v, Number.isInteger(v) ? 0 : 1);

/** What was measured and the limit it crossed, in the units of the rule that raised the alert. */
export function alertRule(a: RiskAlert, bundle: DashboardBundle): { observed: string; limit: string; level?: string } {
  switch (a.alert_type) {
    case 'TIER_DOWNGRADE': {
      const [, from, to] = /([A-E]) -> ([A-E])/.exec(a.title) ?? [];
      const level = from && to ? `level ${from} to ${to}` : undefined;
      // E is also given for low turnover, whatever the score. That is the cause when a higher score holds a better level.
      const byTurnover = to === 'E' && (a.value <= a.threshold || bundle.scorecard.some((r) => r.risk_tier !== 'E' && r.risk_score > a.value));
      if (!byTurnover) return { observed: a.value <= a.threshold ? `Risk score just above ${trim(a.threshold)}` : `Risk score ${fmtScore(a.value)}`, limit: `Above ${trim(a.threshold)}`, level };
      const row = a.date === bundle.meta.as_of_date ? bundle.scorecard.find((r) => r.ticker === a.ticker) : undefined;
      return { observed: row ? `Turnover ${fmtNum(row.adtv_20d_bn_vnd, 2)} bn VND a day` : 'Low turnover', limit: 'Lending minimum', level };
    }
    case 'FLOOR_STREAK':
      return { observed: plural(a.value, 'floor close'), limit: `${trim(a.threshold)} or more` };
    case 'SCORE_SPIKE_5D':
      return { observed: `${a.value > 0 ? '+' : ''}${fmtScore(a.value)} points`, limit: `${trim(a.threshold)} or more` };
    case 'VOLUME_SPIKE':
      return { observed: `${fmtNum(a.value, 1)}\u00d7 average volume`, limit: `${trim(a.threshold)}\u00d7 or more` };
    case 'HIGH_RISK_ENTRY':
      return { observed: `Risk score ${fmtScore(a.value)}`, limit: `${trim(a.threshold)} or more` };
    default:
      return { observed: `${a.metric_label} ${fmtNum(a.value, 1)}`, limit: fmtNum(a.threshold, 1) };
  }
}
