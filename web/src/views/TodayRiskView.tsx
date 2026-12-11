import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Layouts, Responsive } from 'react-grid-layout';
import { ArrowUpRight, CheckCircle2, ShieldAlert } from 'lucide-react';
import {
  DashboardBundle,
  FunctionCode,
  RiskTier,
  ThemeMode,
  TimeframeKey,
  WorkspacePreset,
} from '../types/market';
import { GridPanel } from '../components/GridPanel';
import { BrokerMarginPanel } from '../components/BrokerMarginPanel';
import { NormalizedPerfChart } from '../components/NormalizedPerfChart';
import { RiskScoreBar, SignedPct, TierBadge } from '../components/TickerBadges';
import { fmtBn, fmtInt, fmtNum, fmtPct } from '../utils/format';
import { isChartableSymbol, useSeriesMap } from '../utils/tickerData';

const GRID_BREAKPOINTS = { lg: 960, md: 700, sm: 480, xs: 0 };
const GRID_COLS = { lg: 16, md: 10, sm: 6, xs: 4 };
const GRID_MARGIN: [number, number] = [8, 8];
const GRID_PADDING: [number, number] = [4, 4];

const STORAGE_KEY = 'vn_risk_layout_v4';
const CHART_SYMBOLS_KEY = 'vn_risk_chart_symbols_v2';

// Last preset/reset request already applied. Module-scoped so it survives view
// re-mounts (e.g. RISK -> SCR -> RISK) without re-applying a stale preset.
let lastAppliedResetSignal = 0;

export const PRESET_LAYOUTS: Record<WorkspacePreset, Layouts> = {
  default: {
    // True Koyfin 3-column rhythm on 16-col grid (5 + 6 + 5): zero horizontal clipping on side tables
    lg: [
      { i: 'indices', x: 0, y: 0, w: 5, h: 7, minW: 4, minH: 5 },
      { i: 'alerts', x: 5, y: 0, w: 6, h: 5, minW: 4, minH: 4 },
      { i: 'top_risk', x: 11, y: 0, w: 5, h: 12, minW: 4, minH: 6 },
      { i: 'perf_chart', x: 5, y: 5, w: 6, h: 11, minW: 5, minH: 8 },
      { i: 'sectors', x: 0, y: 7, w: 5, h: 9, minW: 4, minH: 6 },
      { i: 'brief', x: 11, y: 12, w: 5, h: 10, minW: 4, minH: 5 },
      { i: 'stress', x: 0, y: 16, w: 5, h: 6, minW: 4, minH: 5 },
      { i: 'factor_matrix', x: 5, y: 16, w: 6, h: 6, minW: 4, minH: 5 },
    ],
    md: [
      { i: 'indices', x: 0, y: 0, w: 5, h: 7, minW: 3, minH: 5 },
      { i: 'alerts', x: 5, y: 0, w: 5, h: 7, minW: 3, minH: 5 },
      { i: 'perf_chart', x: 0, y: 7, w: 10, h: 10, minW: 4, minH: 8 },
      { i: 'sectors', x: 0, y: 17, w: 5, h: 8, minW: 3, minH: 6 },
      { i: 'factor_matrix', x: 5, y: 17, w: 5, h: 8, minW: 3, minH: 6 },
      { i: 'top_risk', x: 0, y: 25, w: 5, h: 8, minW: 3, minH: 6 },
      { i: 'stress', x: 5, y: 25, w: 5, h: 8, minW: 3, minH: 5 },
      { i: 'brief', x: 0, y: 33, w: 10, h: 6, minW: 3, minH: 5 },
    ],
    sm: [
      { i: 'perf_chart', x: 0, y: 0, w: 6, h: 10, minW: 4, minH: 8 },
      { i: 'indices', x: 0, y: 10, w: 3, h: 7, minW: 3, minH: 5 },
      { i: 'alerts', x: 3, y: 10, w: 3, h: 7, minW: 3, minH: 5 },
      { i: 'top_risk', x: 0, y: 17, w: 6, h: 8, minW: 3, minH: 6 },
      { i: 'sectors', x: 0, y: 25, w: 3, h: 8, minW: 3, minH: 6 },
      { i: 'factor_matrix', x: 3, y: 25, w: 3, h: 8, minW: 3, minH: 6 },
      { i: 'stress', x: 0, y: 33, w: 6, h: 6, minW: 3, minH: 5 },
      { i: 'brief', x: 0, y: 39, w: 6, h: 7, minW: 3, minH: 5 },
    ],
    xs: [
      { i: 'perf_chart', x: 0, y: 0, w: 4, h: 10, minW: 4, minH: 8 },
      { i: 'indices', x: 0, y: 10, w: 4, h: 7, minW: 3, minH: 5 },
      { i: 'alerts', x: 0, y: 17, w: 4, h: 7, minW: 3, minH: 5 },
      { i: 'top_risk', x: 0, y: 24, w: 4, h: 8, minW: 3, minH: 6 },
      { i: 'sectors', x: 0, y: 32, w: 4, h: 8, minW: 3, minH: 6 },
      { i: 'factor_matrix', x: 0, y: 40, w: 4, h: 8, minW: 3, minH: 6 },
      { i: 'stress', x: 0, y: 48, w: 4, h: 6, minW: 3, minH: 5 },
      { i: 'brief', x: 0, y: 54, w: 4, h: 7, minW: 3, minH: 5 },
    ],
  },
  broker: {
    lg: [
      { i: 'brief', x: 0, y: 0, w: 8, h: 8, minW: 5, minH: 5 },
      { i: 'alerts', x: 8, y: 0, w: 8, h: 8, minW: 5, minH: 5 },
      { i: 'perf_chart', x: 0, y: 8, w: 10, h: 10, minW: 5, minH: 8 },
      { i: 'indices', x: 10, y: 8, w: 6, h: 10, minW: 4, minH: 5 },
      { i: 'top_risk', x: 0, y: 18, w: 6, h: 8, minW: 4, minH: 6 },
      { i: 'sectors', x: 6, y: 18, w: 5, h: 8, minW: 4, minH: 6 },
      { i: 'stress', x: 11, y: 18, w: 5, h: 8, minW: 4, minH: 5 },
      { i: 'factor_matrix', x: 0, y: 26, w: 16, h: 7, minW: 4, minH: 6 },
    ],
    md: [
      { i: 'brief', x: 0, y: 0, w: 5, h: 8, minW: 4, minH: 5 },
      { i: 'alerts', x: 5, y: 0, w: 5, h: 8, minW: 4, minH: 5 },
      { i: 'perf_chart', x: 0, y: 8, w: 6, h: 10, minW: 4, minH: 8 },
      { i: 'indices', x: 6, y: 8, w: 4, h: 10, minW: 3, minH: 5 },
      { i: 'top_risk', x: 0, y: 18, w: 5, h: 8, minW: 3, minH: 6 },
      { i: 'sectors', x: 5, y: 18, w: 5, h: 8, minW: 3, minH: 6 },
      { i: 'stress', x: 0, y: 26, w: 5, h: 7, minW: 3, minH: 5 },
      { i: 'factor_matrix', x: 5, y: 26, w: 5, h: 7, minW: 3, minH: 6 },
    ],
    sm: [
      { i: 'brief', x: 0, y: 0, w: 6, h: 8, minW: 3, minH: 5 },
      { i: 'alerts', x: 0, y: 8, w: 6, h: 7, minW: 3, minH: 5 },
      { i: 'perf_chart', x: 0, y: 15, w: 6, h: 10, minW: 4, minH: 8 },
      { i: 'indices', x: 0, y: 25, w: 3, h: 7, minW: 3, minH: 5 },
      { i: 'sectors', x: 3, y: 25, w: 3, h: 7, minW: 3, minH: 5 },
      { i: 'top_risk', x: 0, y: 32, w: 6, h: 8, minW: 3, minH: 6 },
      { i: 'stress', x: 0, y: 40, w: 6, h: 6, minW: 3, minH: 5 },
      { i: 'factor_matrix', x: 0, y: 46, w: 6, h: 7, minW: 3, minH: 6 },
    ],
    xs: [
      { i: 'brief', x: 0, y: 0, w: 4, h: 8, minW: 3, minH: 5 },
      { i: 'alerts', x: 0, y: 8, w: 4, h: 7, minW: 3, minH: 5 },
      { i: 'perf_chart', x: 0, y: 15, w: 4, h: 10, minW: 4, minH: 8 },
      { i: 'indices', x: 0, y: 25, w: 4, h: 7, minW: 3, minH: 5 },
      { i: 'sectors', x: 0, y: 32, w: 4, h: 7, minW: 3, minH: 5 },
      { i: 'top_risk', x: 0, y: 39, w: 4, h: 8, minW: 3, minH: 6 },
      { i: 'stress', x: 0, y: 47, w: 4, h: 6, minW: 3, minH: 5 },
      { i: 'factor_matrix', x: 0, y: 53, w: 4, h: 7, minW: 3, minH: 6 },
    ],
  },
  compact: {
    lg: [
      { i: 'perf_chart', x: 0, y: 0, w: 8, h: 9, minW: 5, minH: 7 },
      { i: 'top_risk', x: 8, y: 0, w: 8, h: 9, minW: 5, minH: 6 },
      { i: 'indices', x: 0, y: 9, w: 4, h: 7, minW: 4, minH: 5 },
      { i: 'sectors', x: 4, y: 9, w: 4, h: 7, minW: 4, minH: 5 },
      { i: 'factor_matrix', x: 8, y: 9, w: 4, h: 7, minW: 4, minH: 5 },
      { i: 'alerts', x: 12, y: 9, w: 4, h: 7, minW: 4, minH: 5 },
      { i: 'stress', x: 0, y: 16, w: 8, h: 6, minW: 4, minH: 5 },
      { i: 'brief', x: 8, y: 16, w: 8, h: 6, minW: 4, minH: 5 },
    ],
    md: [
      { i: 'perf_chart', x: 0, y: 0, w: 5, h: 9, minW: 4, minH: 7 },
      { i: 'top_risk', x: 5, y: 0, w: 5, h: 9, minW: 4, minH: 6 },
      { i: 'indices', x: 0, y: 9, w: 5, h: 7, minW: 3, minH: 5 },
      { i: 'sectors', x: 5, y: 9, w: 5, h: 7, minW: 3, minH: 5 },
      { i: 'factor_matrix', x: 0, y: 16, w: 5, h: 7, minW: 3, minH: 5 },
      { i: 'alerts', x: 5, y: 16, w: 5, h: 7, minW: 3, minH: 5 },
      { i: 'stress', x: 0, y: 23, w: 5, h: 6, minW: 3, minH: 5 },
      { i: 'brief', x: 5, y: 23, w: 5, h: 6, minW: 3, minH: 5 },
    ],
    sm: [
      { i: 'perf_chart', x: 0, y: 0, w: 6, h: 9, minW: 4, minH: 7 },
      { i: 'top_risk', x: 0, y: 9, w: 6, h: 8, minW: 4, minH: 6 },
      { i: 'indices', x: 0, y: 17, w: 3, h: 7, minW: 3, minH: 5 },
      { i: 'sectors', x: 3, y: 17, w: 3, h: 7, minW: 3, minH: 5 },
      { i: 'factor_matrix', x: 0, y: 24, w: 3, h: 7, minW: 3, minH: 5 },
      { i: 'alerts', x: 3, y: 24, w: 3, h: 7, minW: 3, minH: 5 },
      { i: 'stress', x: 0, y: 31, w: 6, h: 6, minW: 3, minH: 5 },
      { i: 'brief', x: 0, y: 37, w: 6, h: 6, minW: 3, minH: 5 },
    ],
    xs: [
      { i: 'perf_chart', x: 0, y: 0, w: 4, h: 9, minW: 4, minH: 7 },
      { i: 'top_risk', x: 0, y: 9, w: 4, h: 8, minW: 4, minH: 6 },
      { i: 'indices', x: 0, y: 17, w: 4, h: 7, minW: 3, minH: 5 },
      { i: 'sectors', x: 0, y: 24, w: 4, h: 7, minW: 3, minH: 5 },
      { i: 'factor_matrix', x: 0, y: 31, w: 4, h: 7, minW: 3, minH: 5 },
      { i: 'alerts', x: 0, y: 38, w: 4, h: 7, minW: 3, minH: 5 },
      { i: 'stress', x: 0, y: 45, w: 4, h: 6, minW: 3, minH: 5 },
      { i: 'brief', x: 0, y: 51, w: 4, h: 6, minW: 3, minH: 5 },
    ],
  },
};

interface TodayRiskViewProps {
  bundle: DashboardBundle;
  theme: ThemeMode;
  gridLocked: boolean;
  preset: WorkspacePreset;
  resetSignal: number;
  onNavigateFn: (fn: FunctionCode) => void;
  onSelectTicker: (ticker: string) => void;
  onFilterSectorInScorecard: (sector: string) => void;
}

export const TodayRiskView: React.FC<TodayRiskViewProps> = ({
  bundle,
  theme,
  gridLocked,
  preset,
  resetSignal,
  onNavigateFn,
  onSelectTicker,
  onFilterSectorInScorecard,
}) => {
  const [layouts, setLayouts] = useState<Layouts>(() => {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) return JSON.parse(saved) as Layouts;
    } catch {
      // ignore storage errors
    }
    return PRESET_LAYOUTS.default;
  });

  const gridContainerRef = useRef<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState<number>(0);

  useEffect(() => {
    const el = gridContainerRef.current;
    if (!el) return;
    const measure = () => {
      const w = Math.floor(el.getBoundingClientRect().width);
      if (w > 0) setContainerWidth((prev) => (prev === w ? prev : w));
    };
    measure();
    const ro = new ResizeObserver(() => measure());
    ro.observe(el);
    window.addEventListener('resize', measure);
    return () => {
      ro.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, []);

  const [maximizedId, setMaximizedId] = useState<string | null>(null);
  const [selectedHeatmapCell, setSelectedHeatmapCell] = useState<string | null>(null);

  const defaultChartSymbols = useMemo(() => {
    // Exchange benchmarks first (VN-Index for HOSE, HNX-Index for HNX), then the 2 riskiest names.
    const candidates = ['VNINDEX', 'HNXINDEX'];
    const topTickers = [...bundle.scorecard]
      .sort((a, b) => b.risk_score - a.risk_score)
      .slice(0, 2)
      .map((r) => r.ticker);
    const merged = [...candidates, ...topTickers].filter((s) => isChartableSymbol(bundle, s));
    if (merged.length > 0) return Array.from(new Set(merged)).slice(0, 4);
    return Object.keys(bundle.price_series).slice(0, 3);
  }, [bundle]);

  const [chartSymbols, setChartSymbolsState] = useState<string[]>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(CHART_SYMBOLS_KEY) || 'null') as unknown;
      if (Array.isArray(saved)) {
        const valid = saved.filter(
          (s): s is string => typeof s === 'string' && isChartableSymbol(bundle, s)
        );
        if (valid.length > 0) return valid.slice(0, 6);
      }
    } catch {
      // ignore storage errors
    }
    return defaultChartSymbols;
  });
  const [chartTimeframe, setChartTimeframe] = useState<TimeframeKey>('1Y');

  const setChartSymbols = useCallback((next: string[]) => {
    setChartSymbolsState(next);
    try {
      localStorage.setItem(CHART_SYMBOLS_KEY, JSON.stringify(next));
    } catch {
      // ignore
    }
  }, []);

  // Apply a preset / reset ONLY when the user asks for it — never on mount, otherwise
  // the user's persisted drag-and-drop layout is clobbered every time RISK re-mounts.
  // (App bumps `resetSignal` on every preset selection and reset, so it alone identifies a request.)
  useEffect(() => {
    if (resetSignal === lastAppliedResetSignal) return;
    lastAppliedResetSignal = resetSignal;
    const next = PRESET_LAYOUTS[preset] || PRESET_LAYOUTS.default;
    setLayouts(next);
    setMaximizedId(null);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch {
      // ignore
    }
  }, [preset, resetSignal]);

  const handleLayoutChange = (_current: unknown, allLayouts: Layouts) => {
    setLayouts(allLayouts);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(allLayouts));
    } catch {
      // ignore
    }
  };

  const toggleMaximize = (id: string) => {
    setMaximizedId((prev) => (prev === id ? null : id));
  };

  const toggleSymbolOnChart = (code: string) => {
    if (!isChartableSymbol(bundle, code)) return;
    if (chartSymbols.includes(code)) {
      if (chartSymbols.length > 1) setChartSymbols(chartSymbols.filter((s) => s !== code));
      return;
    }
    setChartSymbols([...chartSymbols.slice(0, 5), code]);
  };

  const chartSeries = useSeriesMap(bundle, chartSymbols);

  const chartOptions = useMemo(() => {
    const idxOpts = bundle.market_overview.indices.map((i) => ({
      code: i.code,
      label: i.name,
    }));
    const tickerOpts = bundle.scorecard.map((r) => ({
      code: r.ticker,
      label: `${r.exchange} · ${r.sector} (Tier ${r.risk_tier})`,
    }));
    return [...idxOpts, ...tickerOpts];
  }, [bundle]);

  const topRiskTickers = useMemo(
    () => [...bundle.scorecard].sort((a, b) => b.risk_score - a.risk_score).slice(0, 10),
    [bundle.scorecard]
  );

  const breadth = bundle.market_overview.breadth;
  const totalBreadth = Math.max(1, breadth.advances + breadth.declines + breadth.unchanged);
  const latestBrief = bundle.briefs[0];
  const tiersOrder: RiskTier[] = ['A', 'B', 'C', 'D', 'E'];

  const renderPanelContent = (id: string) => {
    switch (id) {
      case 'indices':
        return (
          <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
            <table className="k-table">
              <thead>
                <tr>
                  <th style={{ width: 24 }}></th>
                  <th>Index</th>
                  <th className="right">Last</th>
                  <th className="right">1D %</th>
                  <th className="right">YTD %</th>
                </tr>
              </thead>
              <tbody>
                {bundle.market_overview.indices.map((idx) => {
                  const hasSeries = Boolean(bundle.price_series[idx.code]?.length);
                  const checked = chartSymbols.includes(idx.code);
                  return (
                    <tr key={idx.code}>
                      <td className="center">
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={!hasSeries}
                          onChange={() => toggleSymbolOnChart(idx.code)}
                          title={hasSeries ? 'Overlay on Normalized Performance chart' : 'No series data'}
                          style={{ cursor: hasSeries ? 'pointer' : 'not-allowed' }}
                        />
                      </td>
                      <td className="cell-wrap">
                        <div style={{ fontWeight: 600 }}>{idx.name}</div>
                        <div className="mono" style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>
                          {idx.code}
                        </div>
                      </td>
                      <td className="right mono">{fmtNum(idx.close, 2)}</td>
                      <td className="right">
                        <SignedPct value={idx.change_1d_pct} />
                      </td>
                      <td className="right">
                        <SignedPct value={idx.change_ytd_pct} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>

            <div
              style={{
                padding: '8px 10px',
                borderTop: '1px solid var(--panel-border-subtle)',
                marginTop: 'auto',
                background: 'var(--panel-header-bg)',
              }}
            >
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  fontSize: 10,
                  fontWeight: 600,
                  textTransform: 'uppercase',
                  color: 'var(--text-muted)',
                  marginBottom: 3,
                }}
              >
                <span>Market Breadth</span>
                <span className="mono">
                  <span className="num-pos">{breadth.advances} Adv</span> /{' '}
                  <span className="num-neg">{breadth.declines} Dec</span> / {breadth.unchanged} Flat
                </span>
              </div>
              <div className="breadth-bar">
                <div style={{ width: `${(breadth.advances / totalBreadth) * 100}%`, background: 'var(--pos)' }} />
                <div style={{ width: `${(breadth.unchanged / totalBreadth) * 100}%`, background: '#94a3b8' }} />
                <div style={{ width: `${(breadth.declines / totalBreadth) * 100}%`, background: 'var(--neg)' }} />
              </div>
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  marginTop: 6,
                  fontSize: 10.5,
                  gap: 6,
                  flexWrap: 'wrap',
                }}
              >
                <span className="mono" style={{ color: 'var(--text-secondary)' }}>
                  Ceil: <strong className="num-pos">{breadth.ceiling_count}</strong> · Floor:{' '}
                  <strong className="num-neg">{breadth.floor_count}</strong> · Avg Risk:{' '}
                  <strong>{breadth.avg_risk_score.toFixed(1)}</strong>
                </span>
                <span style={{ display: 'inline-flex', gap: 4 }}>
                  {tiersOrder.map((t) => (
                    <span key={t} className="mono" style={{ fontSize: 10, color: 'var(--text-muted)' }}>
                      <strong className={`tier-badge tier-${t}`} style={{ minWidth: 16, height: 15, fontSize: 9 }}>
                        {t}
                      </strong>{' '}
                      {breadth.tier_counts[t] ?? 0}
                    </span>
                  ))}
                </span>
              </div>
            </div>
          </div>
        );

      case 'alerts':
        return (
          <div>
            {bundle.alerts.length === 0 ? (
              <div style={{ padding: 14, color: 'var(--text-muted)', fontSize: 11.5 }}>
                No active risk alerts for {bundle.meta.as_of_date}.
              </div>
            ) : (
              bundle.alerts.slice(0, 14).map((al) => (
                <div
                  key={al.id}
                  className="alert-feed-item"
                  onClick={() => onSelectTicker(al.ticker)}
                  title={`Click to analyze ${al.ticker} in [SEC]`}
                >
                  <div style={{ display: 'flex', gap: 7, minWidth: 0 }}>
                    <span className={`sev-dot ${al.severity}`} />
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: 11.5, fontWeight: 500, color: 'var(--text-primary)' }}>
                        {al.title}
                      </div>
                      <div style={{ fontSize: 10, color: 'var(--text-muted)', marginTop: 1 }}>
                        <span className="mono" style={{ fontWeight: 600 }}>{al.ticker}</span> · {al.sector} ·{' '}
                        {al.metric_label}: <span className="mono">{fmtNum(al.value, 1)}</span>
                      </div>
                    </div>
                  </div>
                  <div style={{ textAlign: 'right', flexShrink: 0 }}>
                    <div className="mono" style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>
                      {al.date.slice(5)}
                    </div>
                    <div
                      className="mono"
                      style={{ fontSize: 9, color: 'var(--text-faint)', marginTop: 1 }}
                    >
                      {al.alert_type.replace(/_/g, ' ')}
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        );

      case 'perf_chart':
        return (
          <NormalizedPerfChart
            priceSeries={chartSeries}
            activeSymbols={chartSymbols}
            onChangeSymbols={setChartSymbols}
            availableOptions={chartOptions}
            theme={theme}
            timeframe={chartTimeframe}
            onChangeTimeframe={setChartTimeframe}
          />
        );

      case 'sectors':
        return (
          <table className="k-table">
            <thead>
              <tr>
                <th>ICB Sector</th>
                <th className="right">1D %</th>
                <th className="right">5D %</th>
                <th className="right">Avg Risk</th>
                <th className="right">Top Risk</th>
              </tr>
            </thead>
            <tbody>
              {bundle.sectors.map((sec) => (
                <tr
                  key={sec.sector}
                  className="clickable"
                  onClick={() => onFilterSectorInScorecard(sec.sector)}
                  title={`Filter Risk Scorecard by ${sec.sector}`}
                >
                  <td className="cell-wrap">
                    <span style={{ fontWeight: 600 }}>{sec.sector}</span>
                    <span
                      className="mono"
                      style={{ marginLeft: 5, fontSize: 10, color: 'var(--text-muted)' }}
                    >
                      ({sec.ticker_count})
                    </span>
                  </td>
                  <td className="right">
                    <SignedPct value={sec.change_1d_pct} />
                  </td>
                  <td className="right">
                    <SignedPct value={sec.change_5d_pct} />
                  </td>
                  <td className="right mono">{sec.avg_risk_score.toFixed(1)}</td>
                  <td className="right">
                    <span
                      className="ticker-sym"
                      style={{ textDecoration: 'underline', textUnderlineOffset: 2 }}
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectTicker(sec.top_risk_ticker);
                      }}
                    >
                      {sec.top_risk_ticker}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        );

      case 'factor_matrix': {
        const { rows, cols, cells } = bundle.factor_heatmap;
        const cellMap = new Map(cells.map((c) => [`${c.row}|${c.col}`, c]));
        const activeCell = selectedHeatmapCell ? cellMap.get(selectedHeatmapCell) : null;

        return (
          <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
            <div className="factor-matrix" style={{ flex: 1 }}>
              <div />
              {cols.map((col) => (
                <div key={col} className="fm-col-head">
                  {col}
                </div>
              ))}

              {rows.map((row) => (
                <React.Fragment key={row}>
                  <div className="fm-row-head">{row}</div>
                  {cols.map((col) => {
                    const key = `${row}|${col}`;
                    const cell = cellMap.get(key);
                    const pct = cell?.avg_change_1d_pct ?? 0;
                    const count = cell?.count ?? 0;
                    const risk = cell?.avg_risk_score ?? 0;
                    const intensity = Math.min(0.24, Math.max(0.05, Math.abs(pct) * 0.08));
                    const bg =
                      count === 0
                        ? 'var(--panel-header-bg)'
                        : pct >= 0
                          ? `rgba(13, 148, 82, ${intensity})`
                          : `rgba(217, 56, 58, ${intensity})`;

                    return (
                      <div
                        key={key}
                        className="fm-cell"
                        style={{
                          background: bg,
                          borderColor:
                            selectedHeatmapCell === key
                              ? 'var(--text-primary)'
                              : 'var(--panel-border-subtle)',
                        }}
                        onClick={() => setSelectedHeatmapCell((prev) => (prev === key ? null : key))}
                        title={
                          cell && cell.tickers.length > 0
                            ? `${row} × ${col}: ${cell.tickers.join(', ')} (Avg Risk ${risk.toFixed(1)})`
                            : `${row} × ${col}: 0 tickers`
                        }
                      >
                        <div className={`fm-cell-pct ${pct >= 0 ? 'num-pos' : 'num-neg'}`}>
                          {count > 0 ? fmtPct(pct, 2, true) : '—'}
                        </div>
                        <div className="fm-cell-sub">
                          <span>n={count}</span>
                          <span>R:{count > 0 ? risk.toFixed(0) : '—'}</span>
                        </div>
                      </div>
                    );
                  })}
                </React.Fragment>
              ))}
            </div>
            {activeCell && activeCell.tickers.length > 0 && (
              <div
                style={{
                  padding: '5px 8px',
                  borderTop: '1px solid var(--panel-border-subtle)',
                  background: 'var(--panel-header-bg)',
                  display: 'flex',
                  alignItems: 'center',
                  flexWrap: 'wrap',
                  gap: 5,
                  fontSize: 10.5,
                }}
              >
                <span style={{ color: 'var(--text-muted)', fontWeight: 600 }}>
                  {activeCell.row} / {activeCell.col}:
                </span>
                {activeCell.tickers.map((tk) => (
                  <button
                    key={tk}
                    type="button"
                    className="btn btn-xs mono"
                    onClick={() => onSelectTicker(tk)}
                  >
                    {tk}
                  </button>
                ))}
              </div>
            )}
          </div>
        );
      }

      case 'top_risk':
        return (
          <table className="k-table">
            <thead>
              <tr>
                <th>Ticker</th>
                <th className="center">Tier</th>
                <th className="right">Risk Score</th>
                <th className="right">Margin</th>
                <th className="right">5D Δ</th>
              </tr>
            </thead>
            <tbody>
              {topRiskTickers.map((row) => (
                <tr
                  key={row.ticker}
                  className="clickable"
                  onClick={() => onSelectTicker(row.ticker)}
                  title={`${row.company_name} — Click to open [SEC]`}
                >
                  <td>
                    <span className="ticker-sym">{row.ticker}</span>{' '}
                    <span className="exch-tag">{row.exchange}</span>{' '}
                    <span style={{ fontSize: 10, color: 'var(--text-muted)' }}>{row.sector}</span>
                  </td>
                  <td className="center">
                    <TierBadge tier={row.risk_tier} />
                  </td>
                  <td className="right">
                    <RiskScoreBar score={row.risk_score} tier={row.risk_tier} />
                  </td>
                  <td className="right mono">{row.suggested_margin_ratio}%</td>
                  <td className="right mono">
                    <span
                      className={
                        row.score_change_5d > 0
                          ? 'num-neg'
                          : row.score_change_5d < 0
                            ? 'num-pos'
                            : 'num-flat'
                      }
                    >
                      {row.score_change_5d > 0 ? '+' : ''}
                      {row.score_change_5d.toFixed(1)}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        );

      case 'stress':
        return (
          <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
            <table className="k-table">
              <thead>
                <tr>
                  <th>Scenario ({fmtInt(bundle.stress_test.book_summary.total_accounts)} Accts)</th>
                  <th className="right">Calls</th>
                  <th className="right">Force Sell</th>
                  <th className="right">Shortfall</th>
                </tr>
              </thead>
              <tbody>
                {bundle.stress_test.scenarios.map((sc) => (
                  <tr
                    key={sc.id}
                    className="clickable"
                    onClick={() => onNavigateFn('STRS')}
                  >
                    <td className="cell-wrap">
                      <div style={{ fontWeight: 600 }}>{sc.name}</div>
                      <div className="mono" style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>
                        Shock {sc.shock_pct}% · Lock {sc.floor_lock_days}d · {sc.target_sector}
                      </div>
                    </td>
                    <td className="right mono">{fmtInt(sc.accounts_called)}</td>
                    <td className="right mono num-neg" style={{ fontWeight: 600 }}>
                      {fmtInt(sc.accounts_force_sell)}
                    </td>
                    <td className="right mono num-neg" style={{ fontWeight: 600 }}>
                      {fmtBn(sc.shortfall_bn_vnd, 2)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div
              style={{
                marginTop: 'auto',
                padding: '5px 8px',
                borderTop: '1px solid var(--panel-border-subtle)',
                background: 'var(--panel-header-bg)',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                fontSize: 10.5,
                color: 'var(--text-muted)',
              }}
            >
              <span className="mono">
                Book Loan: {fmtBn(bundle.stress_test.book_summary.total_loan_bn_vnd)} · Avg LTV{' '}
                {bundle.stress_test.book_summary.avg_ltv_pct.toFixed(1)}%
              </span>
              <button type="button" className="btn-link" onClick={() => onNavigateFn('STRS')}>
                Simulator <ArrowUpRight size={11} />
              </button>
            </div>
          </div>
        );

      case 'brief':
        return latestBrief ? (
          <div style={{ padding: '8px 10px', display: 'flex', flexDirection: 'column', gap: 7, height: '100%' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
              <span className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                {latestBrief.date} · 07:30 ICT
              </span>
              <span className={`tag-pill ${latestBrief.guarded_summary.guard_passed ? 'pass' : 'fail'}`}>
                {latestBrief.guarded_summary.guard_passed ? (
                  <CheckCircle2 size={10} />
                ) : (
                  <ShieldAlert size={10} />
                )}
                Numeric Guard: {latestBrief.guarded_summary.guard_passed ? 'PASS' : 'FLAG'}
              </span>
            </div>

            <div style={{ fontWeight: 700, fontSize: 12, color: 'var(--text-primary)' }}>
              {latestBrief.headline}
            </div>

            <div style={{ fontSize: 11.5, color: 'var(--text-secondary)', lineHeight: 1.45 }}>
              {latestBrief.guarded_summary.text}
            </div>

            <div
              style={{
                marginTop: 'auto',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 6,
                flexWrap: 'wrap',
                paddingTop: 5,
                borderTop: '1px solid var(--panel-border-subtle)',
              }}
            >
              <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                {latestBrief.top_sectors.slice(0, 1).map((s) => (
                  <span key={s.sector} className="tag-pill">
                    Top: {s.sector} <SignedPct value={s.change_pct} digits={1} />
                  </span>
                ))}
                {latestBrief.bottom_sectors.slice(0, 1).map((s) => (
                  <span key={s.sector} className="tag-pill">
                    Lag: {s.sector} <SignedPct value={s.change_pct} digits={1} />
                  </span>
                ))}
              </div>
              <button type="button" className="btn-link" onClick={() => onNavigateFn('BRF')}>
                Full Brief <ArrowUpRight size={11} />
              </button>
            </div>
          </div>
        ) : (
          <div style={{ padding: 12, color: 'var(--text-muted)' }}>No morning brief available.</div>
        );

      default:
        return null;
    }
  };

  const panelConfigs: {
    id: string;
    title: string;
    meta?: React.ReactNode;
    action?: React.ReactNode;
  }[] = [
    { id: 'indices', title: 'VN Market Indices & Breadth', meta: bundle.meta.as_of_date },
    {
      id: 'alerts',
      title: 'Risk Alerts Feed',
      meta: `${bundle.alerts.length} active`,
      action: (
        <button type="button" className="btn-link" onClick={() => onNavigateFn('ALRT')}>
          All <ArrowUpRight size={11} />
        </button>
      ),
    },
    { id: 'perf_chart', title: 'Normalized Performance', meta: 'Interactive' },
    {
      id: 'sectors',
      title: 'ICB Equity Sectors',
      action: (
        <button type="button" className="btn-link" onClick={() => onNavigateFn('SCR')}>
          SCR <ArrowUpRight size={11} />
        </button>
      ),
    },
    { id: 'factor_matrix', title: 'Risk Factor Matrix (3×3)', meta: 'Vol × Liq' },
    {
      id: 'top_risk',
      title: 'Top Riskiest & Margin Cuts',
      action: (
        <button type="button" className="btn-link" onClick={() => onNavigateFn('SCR')}>
          Table <ArrowUpRight size={11} />
        </button>
      ),
    },
    {
      id: 'stress',
      title: 'Stress Test Summary',
      action: (
        <button type="button" className="btn-link" onClick={() => onNavigateFn('STRS')}>
          STRS <ArrowUpRight size={11} />
        </button>
      ),
    },
    {
      id: 'brief',
      title: 'Morning Market Brief (7:30 AM)',
      action: (
        <button type="button" className="btn-link" onClick={() => onNavigateFn('BRF')}>
          BRF <ArrowUpRight size={11} />
        </button>
      ),
    },
  ];

  const maximizedConfig = panelConfigs.find((p) => p.id === maximizedId);

  return (
    <div ref={gridContainerRef} className={`risk-grid-root ${gridLocked ? 'is-locked' : 'is-editing'}`}>
      {maximizedConfig && (
        <GridPanel
          id={maximizedConfig.id}
          title={maximizedConfig.title}
          meta={maximizedConfig.meta}
          headerActions={maximizedConfig.action}
          isLocked={true}
          isMaximized={true}
          onToggleMaximize={toggleMaximize}
        >
          {renderPanelContent(maximizedConfig.id)}
        </GridPanel>
      )}

      {containerWidth > 0 && (
        <Responsive
          className="layout"
          width={containerWidth - 8}
          layouts={layouts}
          breakpoints={GRID_BREAKPOINTS}
          cols={GRID_COLS}
          rowHeight={32}
          margin={GRID_MARGIN}
          containerPadding={GRID_PADDING}
          isDraggable={!gridLocked}
          isResizable={!gridLocked}
          draggableHandle=".panel-drag-handle"
          onLayoutChange={handleLayoutChange}
        >
          {panelConfigs.map((cfg) => (
            <div key={cfg.id}>
              <GridPanel
                id={cfg.id}
                title={cfg.title}
                meta={cfg.meta}
                headerActions={cfg.action}
                isLocked={gridLocked}
                isMaximized={false}
                onToggleMaximize={toggleMaximize}
              >
                {/* Avoid mounting heavy content (e.g. a 2nd chart instance) twice while maximized. */}
                {maximizedId === cfg.id ? (
                  <div className="panel-placeholder">Maximized · press Esc to restore</div>
                ) : (
                  renderPanelContent(cfg.id)
                )}
              </GridPanel>
            </div>
          ))}
        </Responsive>
      )}

      {bundle.broker_margin_debt && (
        <div style={{ padding: '4px 8px 10px' }}>
          <BrokerMarginPanel
            data={bundle.broker_margin_debt}
            scorecardTickers={new Set(bundle.scorecard.map((r) => r.ticker))}
            onSelectTicker={(tk) => onSelectTicker(tk)}
          />
        </div>
      )}
    </div>
  );
};
