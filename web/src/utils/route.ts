import { useCallback, useSyncExternalStore } from 'react';
import type { FunctionCode, SecuritySubTab } from '../types/market';

/**
<<<<<<< HEAD
 * Every screen and ticker has its own address, e.g. `/scorecard?level=E` or `/ticker/L14/price`.
=======
 * Every screen and ticker has its own address, e.g. `/scorecard?tier=E` or `/ticker/L14/price`.
>>>>>>> origin/main
 * The host answers unknown paths with index.html (render.yaml, api/main.py), so refresh works.
 */
const PATHS: Record<Exclude<FunctionCode, 'SEC'>, string> = {
  RISK: '',
  SCR: 'scorecard',
  ALRT: 'alerts',
  MLST: 'marginability',
  STRS: 'stress-test',
  BOOK: 'loan-book',
  DESK: 'risk-desk',
  CALL: 'call-list',
  MEMO: 'risk-memo',
  AUDIT: 'audit',
  BRF: 'morning-brief',
  VAL: 'validation',
  PIPE: 'pipeline',
  AI: 'ai-analyst',
};
const TAB_PATHS: Record<SecuritySubTab, string> = { snapshot: '', chart: 'price', peers: 'peers' };

const BASE = import.meta.env.BASE_URL;

export interface Route {
  fn: FunctionCode;
  ticker: string | null;
  tab: SecuritySubTab;
  query: URLSearchParams;
  /** The address names a screen that exists. */
  known: boolean;
}

export function parseRoute(url: string): Route {
  const [path, search = ''] = url.split('?');
  const query = new URLSearchParams(search);
  const [head = '', second = '', third = ''] = path.slice(BASE.length).split('/');
  if (head.toLowerCase() === 'ticker' && second) {
    const tab = (Object.keys(TAB_PATHS) as SecuritySubTab[]).find((t) => TAB_PATHS[t] === third.toLowerCase());
    return { fn: 'SEC', ticker: second.toUpperCase(), tab: tab ?? 'snapshot', query, known: true };
  }
  const fn = (Object.keys(PATHS) as (keyof typeof PATHS)[]).find((code) => PATHS[code] === head.toLowerCase());
  return { fn: fn ?? 'RISK', ticker: null, tab: 'snapshot', query, known: fn !== undefined };
}

export function screenUrl(fn: Exclude<FunctionCode, 'SEC'>, query: Record<string, string> = {}): string {
  const search = new URLSearchParams(query).toString();
  return `${BASE}${PATHS[fn]}${search ? `?${search}` : ''}`;
}

export function tickerUrl(ticker: string, tab: SecuritySubTab = 'snapshot'): string {
  return `${BASE}ticker/${ticker}${TAB_PATHS[tab] ? `/${TAB_PATHS[tab]}` : ''}`;
}

// ---------- Store ----------
const read = () => window.location.pathname + window.location.search;
let current = read();
/** Set by Back and Forward: where the page was scrolled when it was left. */
let returning: number | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

window.addEventListener('popstate', (e) => {
  current = read();
  returning = (e.state as { scroll?: number } | null)?.scroll ?? 0;
  emit();
});

/** The element that scrolls: a table that fills the screen marks itself with `data-scroll`. */
const scroller = () => document.querySelector('[data-scroll]') ?? document.getElementById('content');

export function scrollPage(top: number): void {
  scroller()?.scrollTo(0, top);
}

/** Scroll position to go back to, once; null when the last move was not Back or Forward. */
export function takeReturnScroll(): number | null {
  const top = returning;
  returning = null;
  return top;
}

export function navigate(url: string): void {
  if (url === current) return;
  window.history.replaceState({ scroll: scroller()?.scrollTop ?? 0 }, '');
  window.history.pushState(null, '', url);
  current = url;
  emit();
}

export function replaceUrl(url: string): void {
  if (url === current) return;
  current = url;
  try {
    window.history.replaceState(window.history.state, '', url);
  } catch {
    // Safari limits how often this may run (typing in a filter): the screen still follows `current`.
  }
  emit();
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export function useUrl(): string {
  return useSyncExternalStore(subscribe, () => current);
}

/** A filter kept in the address, so refresh, Back and a shared link keep it. The default is left out. */
export function useQueryParam<T extends string>(key: string, fallback: T, allowed?: readonly T[]): [T, (value: T) => void] {
  const url = useUrl();
  const raw = new URLSearchParams(url.split('?')[1] ?? '').get(key) as T | null;
  const value = raw !== null && (!allowed || allowed.includes(raw)) ? raw : fallback;
  const set = useCallback(
    (next: T) => {
      const [path, search = ''] = current.split('?');
      const query = new URLSearchParams(search);
      if (next === fallback) query.delete(key);
      else query.set(key, next);
      const rest = query.toString();
      replaceUrl(rest ? `${path}?${rest}` : path);
    },
    [key, fallback]
  );
  return [value, set];
}
