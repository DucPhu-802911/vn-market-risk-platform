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
    .map((part, i) => (i % 2 ? part : part.replace(/\b\d{4}-\d{2}-\d{2}\b/g, (d) => fmtDate(d)).replace(/(?<![\p{L}\d])-(?=\d)/gu, '\u2212')
      // "declined −0.86%" says it twice.
      .replace(/\b(declined|fell|lost) \u2212(?=\d)/g, '$1 ')))
    .join('');
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`;
}

/** `2026-12-23T23:47+07:00` -> `written 23 Dec at 23:47 ICT`. */
export function writtenAt(iso: string): string {
  return `written ${fmtDay(iso)} at ${iso.slice(11, 16)} ICT`;
}

/** For searching: lower case without Vietnamese accents, so `hòa phát` finds `Hoa Phat`. */
export function foldText(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').replace(/đ/g, 'd').replace(/Đ/g, 'D').toLowerCase();
}

/** `EIB, BVS and TNG`. */
export function listText(items: string[]): string {
  return items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}
