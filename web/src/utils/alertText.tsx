import React from 'react';
import { ArrowRight, ChartNoAxesColumn, ChevronsDown, TrendingUp, TriangleAlert } from 'lucide-react';
import type { RiskAlert } from '../types/market';

const WORDS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'];

export interface AlertView {
  text: React.ReactNode;
  icon: React.ReactNode;
  tone: 'danger' | 'warn' | 'neutral';
}

/** Short wording and icon for an alert. All figures come from the alert's own title. */
export function describeAlert(a: RiskAlert): AlertView {
  const icon = { size: 23, strokeWidth: 1.8 } as const;
  const ratio = /Margin cut ([\d.]+%) -> ([\d.]+%)/.exec(a.title);
  if (a.alert_type === 'TIER_DOWNGRADE' && ratio) {
    return {
      text: <>Margin cut {ratio[1]} <ArrowRight size={18} className="inline-arrow" aria-label="to" /> {ratio[2]}</>,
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
