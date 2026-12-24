import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Layout, Layouts, Responsive } from 'react-grid-layout';
import { ArrowUpRight, SlidersHorizontal } from 'lucide-react';
import { DashboardBundle, FunctionCode, ThemeMode, TimeframeKey, WorkspacePreset } from '../types/market';
import { useFreshness } from '../components/DataStatus';
import { VenueChangeNotice, moveInProgress } from '../components/VenueChangeNotice';
import { BrokerMarginPanel } from '../components/BrokerMarginPanel';
import { NormalizedPerfChart, TimeframeControl } from '../components/NormalizedPerfChart';
import { Button, Notice, PageHeader, Panel } from '../components/ui';
import { fmtDate } from '../utils/display';
import { fmtNum } from '../utils/format';
import { loadDeskOverview, useDeskOverview } from '../utils/deskOverview';
import { isChartableSymbol, useSeriesMap } from '../utils/tickerData';
import { PHONE, useMediaQuery } from '../utils/useMediaQuery';
import { AlertsPanel } from './today/AlertsPanel';
import { CustomizeDrawer } from './today/CustomizeDrawer';
import { CutsPanel } from './today/CutsPanel';
import { MarketStrip } from './today/MarketStrip';
import { BriefPanel, FactorPanel, IndicesPanel, SectorsPanel, StressPanel } from './today/MorePanels';
import { TopRiskPanel } from './today/TopRiskPanel';
import {
  AUTO_HEIGHT, BREAKPOINTS, COLS, GAP_X, PANEL_IDS, PANEL_NAMES, PanelId, ROW_PX, SavedLayout,
  loadLayout, movePanel, presetLayout, pxFor, rowsFor, saveLayout, togglePanel,
} from './today/layout';

const CHART_SYMBOLS_KEY = 'vn_risk_chart_symbols_v2';
/** Phone order: what to do, what changed, then context. Added panels follow. */
const PHONE_ORDER: PanelId[] = ['cuts', 'alerts', 'market', 'perf_chart', 'top_risk'];

// Last preset or reset already applied. Module scope, so coming back to this screen does not
// apply it again over the user's own layout.
let lastAppliedResetSignal = 0;

/** Reports the height of its content; used for panels the grid must not size. */
const Measured: React.FC<{ onHeight: (px: number) => void; children: React.ReactNode }> = ({ onHeight, children }) => {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const report = () => el.offsetHeight > 0 && onHeight(el.offsetHeight);
    report();
    const ro = new ResizeObserver(report);
    ro.observe(el);
    return () => ro.disconnect();
  }, [onHeight]);
  return <div ref={ref}>{children}</div>;
};

interface TodayRiskViewProps {
  bundle: DashboardBundle;
  theme: ThemeMode;
  gridLocked: boolean;
  onToggleGridLock: (locked: boolean) => void;
  preset: WorkspacePreset;
  onSelectPreset: (preset: WorkspacePreset) => void;
  resetSignal: number;
  onNavigateFn: (fn: FunctionCode) => void;
  onOpenDesk: (ticker?: string) => void;
  onOpenScenario: (id: string) => void;
  onSelectTicker: (ticker: string) => void;
  onFilterSectorInScorecard: (sector: string) => void;
}

export const TodayRiskView: React.FC<TodayRiskViewProps> = ({
  bundle, theme, gridLocked, onToggleGridLock, preset, onSelectPreset, resetSignal, onNavigateFn, onOpenDesk, onOpenScenario, onSelectTicker,
  onFilterSectorInScorecard,
}) => {
  const phone = useMediaQuery(PHONE);
  const editing = !gridLocked && !phone;
  const desk = useDeskOverview();
  const freshness = useFreshness(bundle.meta);
  useEffect(() => {
    void loadDeskOverview();
  }, []);

  // ---------- Layout ----------
  const [saved, setSaved] = useState<SavedLayout>(loadLayout);
  const [customizing, setCustomizing] = useState(false);
  const [maximizedId, setMaximizedId] = useState<string | null>(null);
  const update = useCallback((next: SavedLayout) => {
    setSaved(next);
    saveLayout(next);
  }, []);

  useEffect(() => {
    if (resetSignal === lastAppliedResetSignal) return;
    lastAppliedResetSignal = resetSignal;
    update(presetLayout(preset));
    setMaximizedId(null);
  }, [preset, resetSignal, update]);

  const gridRef = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = gridRef.current;
    if (!el) return;
    const measure = () => el.clientWidth > 0 && setWidth(el.clientWidth);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [phone]);
  const bp = width >= BREAKPOINTS.lg ? 'lg' : 'md';

  const [heights, setHeights] = useState<Partial<Record<string, number>>>({});
  const reporters = useMemo(
    () => Object.fromEntries([...AUTO_HEIGHT].map((id) => [id, (px: number) => setHeights((h) => (h[id] === px ? h : { ...h, [id]: px }))])),
    []
  );

  const layouts = useMemo<Layouts>(() => {
    // Sizes of self-sizing panels are filled in here, and everything under them moves by the same amount.
    const fit = (list: Layout[] = []) => {
      const next = list.map((it) => {
        const px = heights[it.i];
        return AUTO_HEIGHT.has(it.i) && px ? { ...it, h: rowsFor(px), minH: 1, resizeHandles: [] } : { ...it };
      });
      list.forEach((before, i) => {
        const delta = next[i].h - before.h;
        if (delta <= 0) return;
        next.forEach((it, j) => {
          if (list[j].y >= before.y + before.h) it.y += delta;
        });
      });
      return next;
    };
    return { lg: fit(saved.layouts.lg), md: fit(saved.layouts.md) };
  }, [saved, heights]);

  const storeGrid = (list: Layout[]) => {
    const clean = list.map(({ i, x, y, w, h }) => {
      const old = saved.layouts[bp]?.find((l) => l.i === i);
      return { i, x, y, w, h, minW: old?.minW, minH: old?.minH };
    });
    update({ ...saved, layouts: { ...saved.layouts, [bp]: clean } });
  };

  // ---------- Chart ----------
  const defaultSymbols = useMemo(() => {
    // The market index, a second index still calculated, and the riskiest ticker.
    const top = [...bundle.scorecard].sort((a, b) => b.risk_score - a.risk_score)[0]?.ticker;
    const second = bundle.market_overview.indices.some((i) => i.code === 'HNXINDEX' && !i.ended_on) ? 'HNXINDEX' : 'VN30';
    const list = ['VNINDEX', second, top].filter((s): s is string => Boolean(s) && isChartableSymbol(bundle, s));
    return list.length > 0 ? list : Object.keys(bundle.price_series).slice(0, 3);
  }, [bundle]);
  const [symbols, setSymbolsState] = useState<string[]>(() => {
    try {
      const raw = JSON.parse(localStorage.getItem(CHART_SYMBOLS_KEY) || 'null') as unknown;
      const valid = Array.isArray(raw) ? raw.filter((s): s is string => typeof s === 'string' && isChartableSymbol(bundle, s)) : [];
      if (valid.length > 0) return valid.slice(0, 6);
    } catch {
      // storage blocked or not JSON
    }
    return defaultSymbols;
  });
  const setSymbols = useCallback((next: string[]) => {
    setSymbolsState(next);
    try {
      localStorage.setItem(CHART_SYMBOLS_KEY, JSON.stringify(next));
    } catch {
      // storage blocked
    }
  }, []);
  const toggleSymbol = (code: string) => {
    if (!symbols.includes(code)) setSymbols([...symbols.slice(0, 5), code]);
    else if (symbols.length > 1) setSymbols(symbols.filter((s) => s !== code));
  };
  const [timeframe, setTimeframe] = useState<TimeframeKey>('1Y');
  const series = useSeriesMap(bundle, symbols);
  const chartChoices = useMemo(
    () => [
      ...bundle.market_overview.indices.filter((i) => isChartableSymbol(bundle, i.code)).map((i) => ({ code: i.code, label: i.name })),
      ...bundle.scorecard.map((r) => ({ code: r.ticker, label: `${r.exchange}, ${r.sector}, level ${r.risk_tier}` })),
    ],
    [bundle]
  );
  const tickers = useMemo(() => new Set(bundle.scorecard.map((r) => r.ticker)), [bundle]);

  // ---------- Panels ----------
  const toggleMaximize = useCallback((id: string) => setMaximizedId((m) => (m === id ? null : id)), []);
  const available = (id: PanelId) => id !== 'broker_debt' || Boolean(bundle.broker_margin_debt?.by_quarter.length);
  const heightOf = (id: PanelId) => pxFor(layouts[bp]?.find((l) => l.i === id)?.h ?? 0);
  const widthOf = (id: PanelId) => ((layouts[bp]?.find((l) => l.i === id)?.w ?? COLS[bp]) / COLS[bp]) * width;

  const renderPanel = (id: PanelId): React.ReactNode => {
    const maximized = maximizedId === id;
    const frame = { editing, isMaximized: maximized, onToggleMaximize: toggleMaximize };
    const more = (actions: React.ReactNode, children: React.ReactNode, meta?: React.ReactNode) => (
      <Panel id={id} title={PANEL_NAMES[id].title} level="supporting" autoHeight={phone || AUTO_HEIGHT.has(id)} meta={meta} actions={actions} maximizable={!phone} {...frame}>
        {children}
      </Panel>
    );
    const link = (label: string, fn: FunctionCode) => (
      <Button variant="link" iconEnd={<ArrowUpRight size={17} />} onClick={() => onNavigateFn(fn)}>{label}</Button>
    );
    switch (id) {
      case 'cuts':
        return <CutsPanel desk={desk} alerts={bundle.alerts} marketDate={bundle.meta.as_of_date} holidays={bundle.meta.exchange_holidays} phone={phone} maximized={maximized} onOpenDesk={onOpenDesk} frame={frame} />;
      case 'market':
        return (
          <div className="market-slot">
            {editing && <span className="panel-drag-handle market-handle" title="Drag to reposition panel" />}
            <MarketStrip bundle={bundle} phone={phone} />
          </div>
        );
      case 'alerts':
        return (
          <AlertsPanel
            bundle={bundle} phone={phone} rows={phone ? 4 : Math.max(2, Math.floor((heightOf(id) - 112) / 43))} maximized={maximized}
            onSelectTicker={onSelectTicker} onViewAll={() => onNavigateFn('ALRT')} frame={frame}
          />
        );
      case 'top_risk':
        return (
          <TopRiskPanel
            bundle={bundle} phone={phone} rows={phone ? 5 : Math.max(2, Math.floor((heightOf(id) - 76) / 39))} narrow={widthOf(id) < 760}
            maximized={maximized} onSelectTicker={onSelectTicker} onViewAll={() => onNavigateFn('SCR')} frame={frame}
          />
        );
      case 'perf_chart':
        return more(
          <TimeframeControl value={timeframe} onChange={setTimeframe} compact={phone || widthOf(id) < 560} />,
          <NormalizedPerfChart
            priceSeries={series} activeSymbols={symbols} onChangeSymbols={setSymbols} availableOptions={chartChoices} theme={theme} timeframe={timeframe}
          />
        );
      case 'indices':
        return more(null, <IndicesPanel bundle={bundle} symbols={symbols} onToggleSymbol={toggleSymbol} />, fmtDate(bundle.meta.as_of_date));
      case 'sectors':
        return more(link('Scorecard', 'SCR'), <SectorsPanel bundle={bundle} onSector={onFilterSectorInScorecard} onSelectTicker={onSelectTicker} />);
      case 'factor_matrix':
        return more(null, <FactorPanel bundle={bundle} onSelectTicker={onSelectTicker} />);
      case 'stress':
        return more(link('Stress Test', 'STRS'), <StressPanel bundle={bundle} onOpenScenario={onOpenScenario} />);
      case 'brief':
        return more(null, <BriefPanel bundle={bundle} onNavigate={onNavigateFn} />);
      case 'broker_debt':
        return bundle.broker_margin_debt
          ? more(
              null,
              <BrokerMarginPanel data={bundle.broker_margin_debt} scorecardTickers={tickers} onSelectTicker={onSelectTicker} />,
              `${bundle.broker_margin_debt.latest_quarter}: ${fmtNum(bundle.broker_margin_debt.latest_total_tn_vnd, 2)} tn VND`
            )
          : null;
    }
  };

  const visible = saved.visible.filter(available);
  const phoneOrder = [...PHONE_ORDER.filter((id) => visible.includes(id)), ...PANEL_IDS.filter((id) => visible.includes(id) && !PHONE_ORDER.includes(id))];

  return (
    <div className="screen today">
      <PageHeader
        title="Today’s Risk"
        actions={
          <Button variant="ghost" icon={<SlidersHorizontal size={20} strokeWidth={1.8} />} onClick={() => setCustomizing(true)}>
            {phone ? <span className="sr-only">Customize</span> : 'Customize'}
          </Button>
        }
      />

      {moveInProgress(bundle.meta) && <div className="today-notice"><VenueChangeNotice meta={bundle.meta} /></div>}
      {freshness.stale && (
        <div className="today-notice">
          <Notice tone="warn" title="Market data is not up to date.">
            Prices, scores and alerts are from {fmtDate(bundle.meta.as_of_date)}. The last finished session is {fmtDate(freshness.expected)}.
          </Notice>
        </div>
      )}
      {editing && (
        <div className="today-notice">
          <Notice tone="info" title="Editing the layout." action={<Button size="s" onClick={() => onToggleGridLock(true)}>Done</Button>}>
            Drag a panel by its handle, or pull its lower right corner. Changes are saved in this browser.
          </Notice>
        </div>
      )}

      {phone ? (
        <div className="today-stack">
          {phoneOrder.map((id) => <div key={id} data-panel-id={id}>{renderPanel(id)}</div>)}
        </div>
      ) : (
        <div ref={gridRef} className={editing ? 'is-editing' : undefined}>
          {width > 0 && (
            <Responsive
              width={width}
              layouts={layouts}
              breakpoint={bp}
              breakpoints={BREAKPOINTS}
              cols={COLS}
              rowHeight={ROW_PX}
              margin={[GAP_X, 0]}
              containerPadding={[0, 0]}
              isDraggable={editing}
              isResizable={editing}
              draggableHandle=".panel-drag-handle"
              onDragStop={storeGrid}
              onResizeStop={storeGrid}
            >
              {visible.map((id) => (
                <div key={id} data-panel-id={id} className="today-cell">
                  {AUTO_HEIGHT.has(id) ? <Measured onHeight={reporters[id]}>{renderPanel(id)}</Measured> : renderPanel(id)}
                  {maximizedId === id && <div className="panel-placeholder panel">Open in full view. Press Esc to return.</div>}
                </div>
              ))}
            </Responsive>
          )}
        </div>
      )}

      <CustomizeDrawer
        open={customizing}
        onClose={() => setCustomizing(false)}
        saved={saved}
        available={available}
        phone={phone}
        onToggle={(id) => update(togglePanel(saved, id))}
        onMove={(id, step) => update(movePanel(saved, id, step))}
        preset={preset}
        onSelectPreset={onSelectPreset}
        onEdit={() => {
          setCustomizing(false);
          onToggleGridLock(false);
        }}
      />
    </div>
  );
};
