/**
 * View-time data freshness helpers matching `ingestion/update_ohlcv_incremental.py`.
 *
 * Evaluates staleness in the Vietnam market timezone (`Asia/Ho_Chi_Minh`, UTC+7)
 * using the configured EOD cutoff (default `15:30`), independent of the user's browser timezone.
 */

const DEFAULT_TZ = 'Asia/Ho_Chi_Minh';
const DEFAULT_CUTOFF = '15:30';

function parseCutoff(cutoffHHMM?: string): [number, number] {
  const raw = (cutoffHHMM || DEFAULT_CUTOFF).trim();
  const [hStr, mStr] = raw.split(':');
  const h = Number.parseInt(hStr ?? '15', 10);
  const m = Number.parseInt(mStr ?? '30', 10);
  return [Number.isFinite(h) ? h : 15, Number.isFinite(m) ? m : 30];
}

function localPartsInTz(now: Date, tz: string): { year: number; month: number; day: number; hour: number; minute: number } {
  try {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone: tz,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    }).formatToParts(now);
    const get = (type: string) => Number.parseInt(parts.find((p) => p.type === type)?.value ?? '0', 10);
    return {
      year: get('year'),
      month: get('month'),
      day: get('day'),
      hour: get('hour') % 24,
      minute: get('minute'),
    };
  } catch {
    // Fallback: Vietnam is UTC+7 year-round (no DST)
    const shifted = new Date(now.getTime() + 7 * 60 * 60 * 1000);
    return {
      year: shifted.getUTCFullYear(),
      month: shifted.getUTCMonth() + 1,
      day: shifted.getUTCDate(),
      hour: shifted.getUTCHours(),
      minute: shifted.getUTCMinutes(),
    };
  }
}

export function lastCompletedSessionDate(
  now: Date = new Date(),
  cutoffHHMM: string = DEFAULT_CUTOFF,
  tz: string = DEFAULT_TZ
): string {
  const [cutH, cutM] = parseCutoff(cutoffHHMM);
  const { year, month, day, hour, minute } = localPartsInTz(now, tz || DEFAULT_TZ);
  const d = new Date(Date.UTC(year, month - 1, day));
  if (hour < cutH || (hour === cutH && minute < cutM)) {
    d.setUTCDate(d.getUTCDate() - 1);
  }
  while (d.getUTCDay() === 0 || d.getUTCDay() === 6) {
    d.setUTCDate(d.getUTCDate() - 1);
  }
  const yyyy = String(d.getUTCFullYear()).padStart(4, '0');
  const mm = String(d.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(d.getUTCDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

export function isAsOfStale(
  asOfDate: string | null | undefined,
  now: Date = new Date(),
  cutoffHHMM: string = DEFAULT_CUTOFF,
  tz: string = DEFAULT_TZ
): boolean {
  if (!asOfDate || !/^\d{4}-\d{2}-\d{2}/.test(asOfDate.trim())) {
    return true;
  }
  const expected = lastCompletedSessionDate(now, cutoffHHMM, tz);
  return asOfDate.trim().slice(0, 10) < expected;
}
