import React, { createContext, useContext, useEffect, useMemo, useState } from 'react';
import type { BundleMeta } from '../types/market';
import { fmtDate } from '../utils/display';
import { isAsOfStale, lastCompletedSessionDate } from '../utils/freshness';
import { Term } from './ui/Tooltip';

export interface TopBarStatus {
  label: string;
  state: 'live' | 'proxy' | 'stale';
  /** Added to the tooltip. */
  note?: string;
}

interface ShellState {
  meta: BundleMeta;
  override: TopBarStatus | null;
  setOverride: (status: TopBarStatus | null) => void;
}

const ShellContext = createContext<ShellState | null>(null);

export const ShellProvider: React.FC<{ meta: BundleMeta; children: React.ReactNode }> = ({ meta, children }) => {
  const [override, setOverride] = useState<TopBarStatus | null>(null);
  const value = useMemo(() => ({ meta, override, setOverride }), [meta, override]);
  return <ShellContext.Provider value={value}>{children}</ShellContext.Provider>;
};

/** Lets a screen name its own source in the top bar ("Live API") while it is open. Stale market data still wins. */
export function useTopBarStatus(label: string | null, state: TopBarStatus['state'] = 'live', note?: string): void {
  const set = useContext(ShellContext)?.setOverride;
  useEffect(() => {
    set?.(label ? { label, state, note } : null);
    return () => set?.(null);
  }, [set, label, state, note]);
}

/** Whether the bundle is older than the last finished session, checked again every minute. */
export function useFreshness(meta: BundleMeta): { stale: boolean; expected: string } {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(id);
  }, []);
  return {
    stale: isAsOfStale(meta.as_of_date, now, meta.market_close_cutoff, meta.market_timezone, meta.exchange_holidays),
    expected: lastCompletedSessionDate(now, meta.market_close_cutoff, meta.market_timezone, meta.exchange_holidays),
  };
}

const Status: React.FC<{ shell: ShellState }> = ({ shell: { meta, override } }) => {
  const { stale, expected } = useFreshness(meta);
  const own: TopBarStatus =
    meta.data_mode === 'ohlcv_live'
      ? { label: 'Live OHLCV', state: 'live' }
      : meta.data_mode === 'eod_close_proxy'
        ? { label: 'Proxy liquidity', state: 'proxy' }
        : { label: meta.data_mode, state: 'proxy' };
  const shown: TopBarStatus = stale ? { label: 'Stale data', state: 'stale' } : (override ?? own);
  return (
    <div className="data-status" data-state={shown.state}>
      <Term
        plain
        className="status-mode"
        tip={
          <>
            <p>
              End-of-day data for {fmtDate(meta.as_of_date)}.{' '}
              {stale ? `The last finished session is ${fmtDate(expected)}.` : 'This is the last finished session.'}
            </p>
            {override?.note && <p>{override.note}</p>}
            <p>
              Source mode: {meta.data_mode}. {meta.total_tickers} tickers, {fmtDate(meta.date_range.start)} to{' '}
              {fmtDate(meta.date_range.end)} ({meta.date_range.trading_days.toLocaleString('en-US')} sessions).
            </p>
          </>
        }
      >
        <span className="status-dot" />
        {shown.label}
      </Term>
      <time dateTime={meta.as_of_date}>{fmtDate(meta.as_of_date)}</time>
    </div>
  );
};

export const DataStatus: React.FC = () => {
  const shell = useContext(ShellContext);
  return shell ? <Status shell={shell} /> : null;
};
