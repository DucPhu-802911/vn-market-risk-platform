/** Wording helpers for the redesigned screens. They change how a value reads, never the value or its rounding. */

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** `2026-12-22` -> `22 Dec 2026`. Anything else comes back unchanged. */
export function fmtDate(iso: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? '');
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]} ${m[1]}` : iso || '—';
}

/** `2026-12-22` -> `22 Dec`. */
export function fmtDay(iso: string | null | undefined): string {
  return fmtDate(iso).replace(/ \d{4}$/, '');
}

/** Hyphen before a digit becomes a true minus sign. */
export function minus(text: string): string {
  return text.replace(/-(?=\d)/g, '\u2212');
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`;
}

/** Weekday sessions after `from` up to and including `to` (exchange holidays are not known here). */
export function weekdaysBetween(from: string, to: string): number {
  const d = new Date(`${from.slice(0, 10)}T00:00:00Z`);
  const end = new Date(`${to.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(d.getTime()) || Number.isNaN(end.getTime())) return 0;
  let n = 0;
  while (d < end) {
    d.setUTCDate(d.getUTCDate() + 1);
    if (d.getUTCDay() % 6 !== 0) n += 1;
  }
  return n;
}
