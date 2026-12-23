import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown } from 'lucide-react';
import type { DashboardBundle, SecuritySubTab, ThemeMode, TimeframeKey } from '../types/market';
import { Notice, PageHeader, Panel, Segmented, StatStrip, StateBlock, Tabs, Term } from '../components/ui';
import { useFreshness } from '../components/DataStatus';
import { SuspendedLabel } from '../components/VenueChangeNotice';
import { TimeframeControl } from '../components/NormalizedPerfChart';
import { Signed } from './security/Signed';
import { filterSeriesByTimeframe, fmtNum, fmtPct } from '../utils/format';
import { fmtDate, minus } from '../utils/display';
import { useTickerData } from '../utils/tickerData';
import { PHONE, useMediaQuery } from '../utils/useMediaQuery';
import { HistoryChart, HistoryData } from './security/HistoryChart';
import { AlertsList, FiguresPanel, ScorePanel, Verdict } from './security/SnapshotPanels';
import { PeersPanel } from './security/PeersPanel';
import { scoreFactors } from './security/explain';

interface SecurityViewProps {
  bundle: DashboardBundle;
  ticker: string;
  subTab: SecuritySubTab;
  theme: ThemeMode;
  onSelectTicker: (ticker: string, tab?: SecuritySubTab) => void;
  onChangeSubTab: (tab: SecuritySubTab) => void;
  onOpenScorecard: () => void;
}

const TABS: { value: SecuritySubTab; label: string }[] = [
  { value: 'snapshot', label: 'Risk snapshot' },
  { value: 'chart', label: 'Price & drawdown' },
  { value: 'peers', label: 'Peers' },
];

/** Native select over the chevron beside the title, so phones get their own picker. */
const TickerPicker: React.FC<{ bundle: DashboardBundle; ticker: string; onPick: (ticker: string) => void }> = ({ bundle, ticker, onPick }) => {
  const groups = useMemo(() => {
    const by = new Map<string, string[]>();
    bundle.scorecard.forEach((r) => by.set(r.exchange, [...(by.get(r.exchange) ?? []), r.ticker]));
    return [...by].map(([exchange, list]) => ({ exchange, list: list.sort() }));
  }, [bundle.scorecard]);
  return (
    <span className="sec-picker" title="Choose another ticker">
      <ChevronDown size={22} aria-hidden="true" />
      <select aria-label="Ticker" value={ticker} onChange={(e) => onPick(e.target.value)}>
        {groups.map((g) => (
          <optgroup key={g.exchange} label={g.exchange}>
            {g.list.map((t) => <option key={t} value={t}>{t}</option>)}
          </optgroup>
        ))}
      </select>
    </span>
  );
};

export const SecurityView: React.FC<SecurityViewProps> = ({ bundle, ticker, subTab, theme, onSelectTicker, onChangeSubTab, onOpenScorecard }) => {
  const phone = useMediaQuery(PHONE);
  const freshness = useFreshness(bundle.meta);
  const [priceMode, setPriceMode] = useState<'candles' | 'close'>('candles');
  const [timeframe, setTimeframe] = useState<TimeframeKey>('1Y');
  const [attempt, setAttempt] = useState(0);

  const row = useMemo(() => bundle.scorecard.find((r) => r.ticker === ticker) ?? bundle.scorecard[0], [bundle.scorecard, ticker]);
  const symbol = row?.ticker;
  const factors = useMemo(() => (row ? scoreFactors(row, bundle) : []), [row, bundle]);
  const peers = useMemo(
    () => bundle.scorecard.filter((r) => r.sector === row?.sector).sort((a, b) => b.risk_score - a.risk_score),
    [bundle.scorecard, row]
  );
  const loan = useMemo(() => bundle.stress_test.loan_book_by_ticker.find((l) => l.ticker === symbol) ?? null, [bundle, symbol]);
  const alerts = useMemo(() => bundle.alerts.filter((a) => a.ticker === symbol), [bundle.alerts, symbol]);

  const { data, loading } = useTickerData(bundle, symbol, attempt);
  const hasCandles = Boolean(data?.ohlcv_recent?.length);
  const mode = hasCandles ? priceMode : 'close'; // close-only bundles have no candles

  const candles = useMemo<HistoryData | null>(() => (data?.ohlcv_recent?.length ? { kind: 'candles', bars: data.ohlcv_recent } : null), [data]);
  const close = useMemo<HistoryData | null>(
    () => (data?.price_series?.length ? { kind: 'close', points: filterSeriesByTimeframe(data.price_series, timeframe) } : null),
    [data, timeframe]
  );
  const risk = useMemo<HistoryData | null>(() => {
    if (!data?.risk_history?.length) return null;
    // The file keeps one decimal; the latest session uses the table's own score, so both round alike.
    const points = data.risk_history.map((p) => (p.time === bundle.meta.as_of_date && row?.risk_score != null ? { ...p, risk_score: row.risk_score } : p));
    return { kind: 'risk', points };
  }, [data, bundle.meta.as_of_date, row]);

  // Another ticker starts at the top; picked from a long peer list, its name would be out of view.
  const rootRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    rootRef.current?.closest('main')?.scrollTo(0, 0);
  }, [symbol]);

  if (!row) {
    return (
      <div className="screen">
        <PageHeader title="Security analysis" crumbs={[{ label: 'Scorecard', onClick: onOpenScorecard }, { label: 'Ticker' }]} />
        <section className="panel"><StateBlock kind="empty" title="No stocks in this data file">The scorecard is empty for {fmtDate(bundle.meta.as_of_date)}.</StateBlock></section>
      </div>
    );
  }

  const chart = (shown: HistoryData | null, label: string, note: string, compact = false) => {
    if (loading) return <StateBlock kind="waiting" title={`Loading ${row.ticker} history`} />;
    if (!data) {
      return (
        <StateBlock kind="error" title={`${row.ticker} history did not load`} onRetry={() => setAttempt((n) => n + 1)}>
          The score above is not affected.
        </StateBlock>
      );
    }
    if (!shown) return <StateBlock kind="empty" title={`No history for ${row.ticker}`} />;
    return <HistoryChart data={shown} label={label} note={note} theme={theme} compact={compact} />;
  };
  const price = (compact: boolean) =>
    mode === 'candles'
      ? chart(candles, `${row.ticker} daily candles and volume, ${data?.ohlcv_recent.length ?? 0} sessions, last close ${fmtNum(row.close, 2)}`, 'Traded price, thousand VND', compact)
      : chart(close, `${row.ticker} adjusted close`, 'Adjusted close, thousand VND');

  return (
    <div ref={rootRef} className="screen sec">
      <PageHeader
        title={row.ticker}
        crumbs={[{ label: 'Scorecard', onClick: onOpenScorecard }, { label: row.ticker }]}
        actions={
          <>
            <Term plain className="sec-price" tip="Last close, thousand VND, and its change from the session before.">{fmtNum(row.close, 2)}</Term>
            <Signed value={row.change_1d_pct} className="sec-change" />
            <time dateTime={bundle.meta.as_of_date}>{fmtDate(bundle.meta.as_of_date)}</time>
          </>
        }
      >
        <TickerPicker bundle={bundle} ticker={row.ticker} onPick={(t) => onSelectTicker(t, subTab)} />
        <div className="sec-id"><span>{row.company_name}</span><span>{row.exchange}</span><span>{row.sector}</span><SuspendedLabel row={row} /></div>
      </PageHeader>

      <Tabs id="sec" label={`${row.ticker} views`} tabs={TABS} value={subTab} onChange={onChangeSubTab} />

      {freshness.stale && (
        <div className="sec-notice">
          <Notice tone="warn" title="Market data is not up to date.">
            Prices, scores and alerts are from {fmtDate(bundle.meta.as_of_date)}. The last finished session is {fmtDate(freshness.expected)}.
          </Notice>
        </div>
      )}

      <div role="tabpanel" id="sec-panel" aria-labelledby={`sec-${subTab}`} className="sec-body">
        {subTab === 'snapshot' && (
          <>
            <Verdict row={row} factors={factors} bundle={bundle} />
            <div data-panel-id="score"><ScorePanel row={row} factors={factors} bundle={bundle} phone={phone} /></div>
            <div className="sec-pair">
              <div data-panel-id="price">
                <Panel id="price" title={mode === 'candles' || loading ? 'Price & volume' : 'Price'} level="supporting" maximizable={!phone}>{price(true)}</Panel>
              </div>
              <div data-panel-id="ticker_alerts"><AlertsList alerts={alerts} row={row} bundle={bundle} phone={phone} /></div>
            </div>
            <div data-panel-id="figures"><FiguresPanel row={row} loan={loan} bundle={bundle} phone={phone} /></div>
          </>
        )}

        {subTab === 'chart' && (
          <>
            <StatStrip label="Returns">
              <div><b>5 days</b> <Signed value={row.change_5d_pct} /></div>
              <div><b>1 month</b> <Signed value={row.change_1m_pct} digits={1} /></div>
              <div><b>Max drawdown (250D)</b> {minus(fmtPct(row.max_drawdown_250d, 1, false))}</div>
              <div><b>From 52-week high</b> {minus(fmtPct(row.high_52w_pct, 1))}</div>
            </StatStrip>
            <div data-panel-id="price" className="sec-tall">
              <Panel
                id="price"
                title={mode === 'candles' ? 'Price & volume' : 'Adjusted close'}
                level="supporting"
                maximizable={!phone}
                actions={
                  <>
                    {mode === 'close' && <TimeframeControl value={timeframe} onChange={setTimeframe} compact={phone} />}
                    {(hasCandles || loading) && (
                      <Segmented
                        label="Price shown"
                        value={priceMode}
                        onChange={setPriceMode}
                        options={[{ value: 'candles', label: 'Candles' }, { value: 'close', label: 'Adjusted' }]}
                      />
                    )}
                  </>
                }
              >
                {price(false)}
              </Panel>
            </div>
            <div data-panel-id="risk_history" className="sec-tall">
              <Panel
                id="risk_history"
                title="Risk score & drawdown"
                level="supporting"
                maximizable={!phone}
                info="The score on each past session, using only data up to that session. Drawdown is the fall from the highest price of the 250 sessions before."
              >
                {chart(risk, `${row.ticker} risk score and drawdown, ${data?.risk_history?.length ?? 0} sessions`, `${data?.risk_history?.length ?? 0} sessions`)}
              </Panel>
            </div>
          </>
        )}

        {subTab === 'peers' && (
          <div data-panel-id="peers"><PeersPanel row={row} peers={peers} phone={phone} onSelect={(t) => onSelectTicker(t, subTab)} /></div>
        )}
      </div>
    </div>
  );
};
