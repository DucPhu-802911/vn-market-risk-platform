import type { PricePoint, RiskTier, TimeframeKey } from '../types/market';

export function fmtPct(val: number | null | undefined, digits = 2, showSign = true): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  const sign = showSign && val > 0 ? '+' : '';
  return `${sign}${val.toFixed(digits)}%`;
}

export function fmtNum(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return val.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function fmtInt(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return Math.round(val).toLocaleString('en-US');
}

export function fmtPrice(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  if (val >= 100) return val.toFixed(2);
  return val.toFixed(2);
}

export function fmtBn(val: number | null | undefined, digits = 1): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return `${val.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}B`;
}

/** Risk score with one decimal. Half rounds up (22.45 is 22.5); `toFixed` alone gives 22.4. */
export function fmtScore(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return (Math.round(val * 10 + 1e-6) / 10).toFixed(1);
}

export function signClass(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val) || val === 0) return 'num-flat';
  return val > 0 ? 'num-pos' : 'num-neg';
}

/** CSS value; only for `style`, a canvas needs `token()` from utils/chartTheme.ts. */
export function tierColor(tier: RiskTier | string): string {
  return /^[A-E]$/.test(tier) ? `var(--tier-${tier.toLowerCase()})` : 'var(--ink-3)';
}

export function filterSeriesByTimeframe<T extends { time: string }>(
  points: T[],
  timeframe: TimeframeKey
): T[] {
  if (!points || points.length === 0 || timeframe === 'ALL') return points || [];
  const lastDateStr = points[points.length - 1].time;
  const lastDate = new Date(`${lastDateStr}T00:00:00Z`);
  if (Number.isNaN(lastDate.getTime())) return points;

  const cutoff = new Date(lastDate);
  switch (timeframe) {
    case '1M':
      cutoff.setUTCMonth(cutoff.getUTCMonth() - 1);
      break;
    case '3M':
      cutoff.setUTCMonth(cutoff.getUTCMonth() - 3);
      break;
    case '6M':
      cutoff.setUTCMonth(cutoff.getUTCMonth() - 6);
      break;
    case 'YTD': {
      // The base of a year-to-date change is the last close of the year before.
      const first = points.findIndex((p) => p.time >= `${lastDateStr.slice(0, 4)}-01-01`);
      return points.slice(Math.max(0, first - 1));
    }
    case '1Y':
      cutoff.setUTCFullYear(cutoff.getUTCFullYear() - 1);
      break;
    case '3Y':
      cutoff.setUTCFullYear(cutoff.getUTCFullYear() - 3);
      break;
  }

  const cutoffStr = cutoff.toISOString().slice(0, 10);
  const filtered = points.filter((p) => p.time >= cutoffStr);
  return filtered.length >= 2 ? filtered : points.slice(-Math.min(points.length, 20));
}

export function normalizeSeriesToPct(points: PricePoint[]): PricePoint[] {
  if (!points || points.length === 0) return [];
  const base = points[0].value;
  if (!base || base === 0) return [];
  return points.map((p) => ({
    time: p.time,
    value: Number((((p.value / base) - 1) * 100).toFixed(2)),
  }));
}

export function exportToCsv(filename: string, headers: string[], rows: (string | number | boolean | null | undefined)[][]) {
  const escape = (v: string | number | boolean | null | undefined): string => {
    const s = v === null || v === undefined ? '' : String(v);
    if (s.includes(',') || s.includes('"') || s.includes('\n')) {
      return `"${s.replace(/"/g, '""')}"`;
    }
    return s;
  };
  const csv = [headers.map(escape).join(','), ...rows.map((r) => r.map(escape).join(','))].join('\n');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
