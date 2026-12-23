import { useEffect, useMemo, useState } from 'react';
import { DashboardBundle, PricePoint, TickerData } from '../types/market';

/**
 * Lazy per-ticker data (Koyfin-style): the first-paint bundle carries only the index series;
 * each ticker's full adjusted-close history, recent OHLCV candles and risk history are fetched
 * from `data/tickers/<TICKER>.json` the first time a view needs them, then cached for the session.
 *
 * Legacy close-only bundles (`eod_close_proxy`) still ship every series inline, so they resolve
 * synchronously from the bundle without any network request.
 */

const cache = new Map<string, Promise<TickerData | null>>();
const resolved = new Map<string, TickerData | null>();

function tickerUrl(bundle: DashboardBundle, ticker: string): string | null {
  const tpl = bundle.meta.ticker_data?.path_template;
  if (!tpl) return null;
  return `${import.meta.env.BASE_URL}${tpl.replace('{ticker}', encodeURIComponent(ticker))}`;
}

/** Synchronous view of a ticker when the bundle is a legacy inline one. */
function inlineTickerData(bundle: DashboardBundle, ticker: string): TickerData | null {
  const series = bundle.price_series[ticker];
  if (!series?.length) return null;
  return {
    ticker,
    price_series: series,
    ohlcv_recent: [],
    risk_history: bundle.ticker_risk_history?.[ticker] ?? [],
  };
}

export function isIndexCode(bundle: DashboardBundle, code: string): boolean {
  return Boolean(bundle.price_series[code]?.length) && !bundle.scorecard.some((r) => r.ticker === code);
}

/** True when the symbol can be charted (index series inline, or a ticker in the universe). */
export function isChartableSymbol(bundle: DashboardBundle, code: string): boolean {
  return Boolean(bundle.price_series[code]?.length) || bundle.scorecard.some((r) => r.ticker === code);
}

export function fetchTickerData(bundle: DashboardBundle, ticker: string): Promise<TickerData | null> {
  const inline = inlineTickerData(bundle, ticker);
  if (inline) return Promise.resolve(inline);
  const url = tickerUrl(bundle, ticker);
  if (!url) return Promise.resolve(null);

  const hit = cache.get(url);
  if (hit) return hit;
  const p = fetch(url)
    .then((res) => (res.ok ? (res.json() as Promise<TickerData>) : null))
    .catch(() => null)
    .then((data) => {
      if (data) resolved.set(url, data);
      else cache.delete(url); // allow a retry on the next request
      return data;
    });
  cache.set(url, p);
  return p;
}

function peekTickerData(bundle: DashboardBundle, ticker: string): TickerData | null | undefined {
  const inline = inlineTickerData(bundle, ticker);
  if (inline) return inline;
  const url = tickerUrl(bundle, ticker);
  return url ? resolved.get(url) : null;
}

/** Loads one ticker's data; `loading` stays true until the file arrives (or fails). */
export function useTickerData(
  bundle: DashboardBundle,
  ticker: string | null | undefined,
  /** Raise to try again after a failed load. */
  attempt = 0
): { data: TickerData | null; loading: boolean } {
  const [state, setState] = useState<{ key: string; data: TickerData | null; loading: boolean }>(() => {
    const peek = ticker ? peekTickerData(bundle, ticker) : null;
    return { key: ticker ?? '', data: peek ?? null, loading: Boolean(ticker) && peek === undefined };
  });

  useEffect(() => {
    if (!ticker) {
      setState({ key: '', data: null, loading: false });
      return;
    }
    const peek = peekTickerData(bundle, ticker);
    if (peek !== undefined) {
      setState({ key: ticker, data: peek, loading: false });
      return;
    }
    let cancelled = false;
    setState({ key: ticker, data: null, loading: true });
    fetchTickerData(bundle, ticker).then((data) => {
      if (!cancelled) setState({ key: ticker, data, loading: false });
    });
    return () => {
      cancelled = true;
    };
  }, [bundle, ticker, attempt]);

  // Never hand back the previous ticker's data while the next one is loading.
  if (state.key !== (ticker ?? '')) return { data: null, loading: Boolean(ticker) };
  return { data: state.data, loading: state.loading };
}

/**
 * Price series for a set of symbols: index codes come straight from the bundle, tickers are
 * fetched lazily. Symbols still loading are simply absent from the returned map.
 */
export function useSeriesMap(bundle: DashboardBundle, symbols: string[]): Record<string, PricePoint[]> {
  const [loaded, setLoaded] = useState<Record<string, PricePoint[]>>({});
  const key = symbols.join('|');

  useEffect(() => {
    let cancelled = false;
    symbols.forEach((sym) => {
      if (bundle.price_series[sym]?.length || loaded[sym]) return;
      fetchTickerData(bundle, sym).then((data) => {
        if (cancelled || !data?.price_series.length) return;
        setLoaded((prev) => (prev[sym] ? prev : { ...prev, [sym]: data.price_series }));
      });
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bundle, key]);

  return useMemo(() => {
    const out: Record<string, PricePoint[]> = {};
    symbols.forEach((sym) => {
      const s = bundle.price_series[sym] ?? loaded[sym];
      if (s?.length) out[sym] = s;
    });
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bundle, key, loaded]);
}
