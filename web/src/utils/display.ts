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

/** Generated text for reading: ISO dates in words, true minus signs. Links and names such as `TT-96` stay as they are. */
export function readable(text: string): string {
  return text
    .split(/(https?:\/\/\S+)/)
    .map((part, i) => (i % 2 ? part : part.replace(/\b\d{4}-\d{2}-\d{2}\b/g, (d) => fmtDate(d)).replace(/(?<![\p{L}\d])-(?=\d)/gu, '\u2212')))
    .join('');
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`;
}
