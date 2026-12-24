import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { IChartApi, ISeriesApi, MouseEventParams, TickMarkType, Time, createChart } from 'lightweight-charts';
import { ChevronDown, Plus, X } from 'lucide-react';
import { PricePoint, ThemeMode, TimeframeKey } from '../types/market';
import { filterSeriesByTimeframe, fmtPct, normalizeSeriesToPct } from '../utils/format';
import { SERIES_COUNT, chartOptions, refitOnResize, seriesColor, seriesVar } from '../utils/chartTheme';
import { fmtDate, minus } from '../utils/display';
import { Menu, MenuItem, Segmented, Swatch, TradingViewCredit } from './ui';

const MAIN_FRAMES: TimeframeKey[] = ['1M', '3M', '6M', '1Y'];
const MORE_FRAMES: { value: TimeframeKey; label: string }[] = [
  { value: 'YTD', label: 'Year to date' },
  { value: '3Y', label: '3 years' },
  { value: 'ALL', label: 'All history' },
];

/** Range buttons for the panel header; the longer and rarer ranges sit in a menu. */
export const TimeframeControl: React.FC<{ value: TimeframeKey; onChange: (tf: TimeframeKey) => void; compact?: boolean }> = ({
  value, onChange, compact = false,
}) => {
  const other = MORE_FRAMES.find((f) => f.value === value);
  return (
    <div className="timeframe" data-compact={compact || undefined}>
      <Segmented label="Time range" value={value} onChange={onChange} options={MAIN_FRAMES.map((f) => ({ value: f, label: f }))} />
      <Menu
        label="More time ranges"
        trigger={(p) => (
          <button type="button" className="icon-btn timeframe-more" aria-label={`More time ranges${other ? `, now ${other.label}` : ''}`} title="More time ranges" {...p}>
            {other?.value}
            <ChevronDown size={16} />
          </button>
        )}
      >
        {MORE_FRAMES.map((f) => (
          <MenuItem key={f.value} checked={f.value === value} onSelect={() => onChange(f.value)}>{f.label}</MenuItem>
        ))}
      </Menu>
    </div>
  );
};

/** Each symbol keeps its colour while it stays on the chart. */
function useSeriesSlots(symbols: string[]): Record<string, number> {
  const assigned = useRef<Record<string, number>>({});
  return useMemo(() => {
    const next: Record<string, number> = {};
    symbols.forEach((s) => {
      if (assigned.current[s] !== undefined) next[s] = assigned.current[s];
    });
    symbols.forEach((s) => {
      if (next[s] !== undefined) return;
      const used = new Set(Object.values(next));
      next[s] = [...Array(SERIES_COUNT).keys()].find((c) => !used.has(c)) ?? 0;
    });
    assigned.current = next;
    return next;
  }, [symbols]);
}

const LABEL_GAP = 23;

interface NormalizedPerfChartProps {
  priceSeries: Record<string, PricePoint[]>;
  activeSymbols: string[];
  onChangeSymbols: (symbols: string[]) => void;
  availableOptions: { code: string; label: string }[];
  theme: ThemeMode;
  timeframe: TimeframeKey;
}

export const NormalizedPerfChart: React.FC<NormalizedPerfChartProps> = ({
  priceSeries, activeSymbols, onChangeSymbols, availableOptions, theme, timeframe,
}) => {
  const [adding, setAdding] = useState(false);
  const [hover, setHover] = useState<{ date: string; values: Record<string, number> } | null>(null);
  const [endLabels, setEndLabels] = useState<{ sym: string; y: number }[]>([]);
  const hostRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<Map<string, ISeriesApi<'Line'>>>(new Map());
  const slots = useSeriesSlots(activeSymbols);

  const normalized = useMemo(() => {
    const out: Record<string, PricePoint[]> = {};
    activeSymbols.forEach((sym) => {
      out[sym] = normalizeSeriesToPct(filterSeriesByTimeframe(priceSeries[sym] || [], timeframe));
    });
    return out;
  }, [priceSeries, activeSymbols, timeframe]);

  const latest = useMemo(() => {
    const out: Record<string, number> = {};
    activeSymbols.forEach((sym) => {
      const pts = normalized[sym];
      if (pts?.length) out[sym] = pts[pts.length - 1].value;
    });
    return out;
  }, [normalized, activeSymbols]);
  const latestRef = useRef(latest);
  latestRef.current = latest;

  // Last values sit beside the axis as HTML, so their text can meet contrast on a light tint.
  const placeLabels = useCallback(() => {
    const height = hostRef.current?.clientHeight ?? 0;
    const placed: { sym: string; y: number }[] = [];
    seriesRef.current.forEach((api, sym) => {
      const y = latestRef.current[sym] === undefined ? null : api.priceToCoordinate(latestRef.current[sym]);
      if (y !== null) placed.push({ sym, y });
    });
    placed.sort((a, b) => a.y - b.y);
    for (let i = 1; i < placed.length; i += 1) placed[i].y = Math.max(placed[i].y, placed[i - 1].y + LABEL_GAP);
    for (let i = placed.length - 1, max = height - 12; i >= 0; i -= 1, max -= LABEL_GAP) placed[i].y = Math.min(placed[i].y, max);
    setEndLabels((prev) => (JSON.stringify(prev) === JSON.stringify(placed) ? prev : placed));
  }, []);

  // The chart is created once; symbols, range and theme change it in place.
  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const chart = createChart(el, {
      ...chartOptions(),
      autoSize: true,
      localization: { priceFormatter: (v: number) => minus(`${v.toFixed(0)}%`), timeFormatter: (t: Time) => fmtDate(String(t)) },
      handleScale: { axisPressedMouseMove: { time: true, price: false } },
      // A page scroll that starts on the chart must stay a page scroll.
      handleScroll: { vertTouchDrag: false, mouseWheel: false },
    });
    chartRef.current = chart;
    const series = seriesRef.current;

    const onMove = (param: MouseEventParams) => {
      if (!param.time || param.seriesData.size === 0) {
        setHover(null);
        return;
      }
      const values: Record<string, number> = {};
      series.forEach((api, sym) => {
        const d = param.seriesData.get(api);
        if (d && 'value' in d && typeof d.value === 'number') values[sym] = d.value;
      });
      setHover({ date: String(param.time), values });
    };
    let frame = 0;
    const later = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(placeLabels);
    };
    chart.subscribeCrosshairMove(onMove);
    chart.timeScale().subscribeVisibleLogicalRangeChange(later);
    const ro = new ResizeObserver(later);
    ro.observe(el);
    const stopRefit = refitOnResize(chart, el);
    return () => {
      stopRefit();
      cancelAnimationFrame(frame);
      ro.disconnect();
      chart.remove();
      series.clear();
      chartRef.current = null;
    };
  }, [placeLabels]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.applyOptions({
      ...chartOptions(),
      rightPriceScale: { ...chartOptions().rightPriceScale, scaleMargins: { top: 0.06, bottom: 0.05 } },
      timeScale: {
        ...chartOptions().timeScale,
        tickMarkFormatter: (t: Time, type: TickMarkType) => {
          const [day, month, year] = fmtDate(String(t)).split(' ');
          const long = timeframe === '3Y' || timeframe === 'ALL';
          return type === TickMarkType.Year && long ? year : type === TickMarkType.DayOfMonth ? `${day} ${month}` : month;
        },
      },
    });

    const series = seriesRef.current;
    series.forEach((api, sym) => {
      if (activeSymbols.includes(sym) && normalized[sym]?.length) return;
      chart.removeSeries(api);
      series.delete(sym);
    });
    activeSymbols.forEach((sym) => {
      const pts = normalized[sym] ?? [];
      if (pts.length === 0) return;
      let api = series.get(sym);
      if (!api) {
        api = chart.addLineSeries({ lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerRadius: 4 });
        series.set(sym, api);
      }
      const color = seriesColor(slots[sym]);
      api.applyOptions({ color });
      api.setData(pts.map((p) => ({ time: p.time as Time, value: p.value })));
      api.setMarkers([{ time: pts[pts.length - 1].time as Time, position: 'inBar', shape: 'circle', color, size: 0.4 }]);
    });
    chart.timeScale().fitContent();
    const frame = requestAnimationFrame(() => requestAnimationFrame(placeLabels));
    return () => cancelAnimationFrame(frame);
  }, [activeSymbols, normalized, slots, theme, timeframe, placeLabels]);

  const left = availableOptions.filter((o) => !activeSymbols.includes(o.code));

  return (
    <div className="perf">
      <div className="perf-legend">
        {activeSymbols.map((sym) => {
          const value = hover?.values[sym] ?? latest[sym];
          return (
            <span key={sym} className="perf-key">
              <Swatch color={seriesVar(slots[sym])} />
              {sym} <span>{value === undefined ? 'loading…' : minus(fmtPct(value, 2, true))}</span>
              {activeSymbols.length > 1 && (
                <button type="button" aria-label={`Remove ${sym} from chart`} title={`Remove ${sym}`} onClick={() => onChangeSymbols(activeSymbols.filter((s) => s !== sym))}>
                  <X size={14} />
                </button>
              )}
            </span>
          );
        })}
        {activeSymbols.length < SERIES_COUNT && left.length > 0 &&
          (adding ? (
            <>
              <input
                className="input perf-add"
                autoFocus
                list="perf-choices"
                autoComplete="off"
                placeholder="Ticker or index"
                aria-label="Add a ticker or index to the chart"
                onBlur={() => setAdding(false)}
                onKeyDown={(e) => {
                  if (e.key !== 'Escape') return;
                  e.preventDefault();
                  setAdding(false);
                }}
                onChange={(e) => {
                  // Only a complete code adds a line, so typing FPT never stops at another F.
                  const typed = e.target.value.trim().toUpperCase();
                  if (!left.some((o) => o.code === typed)) return;
                  onChangeSymbols([...activeSymbols, typed]);
                  setAdding(false);
                }}
              />
              <datalist id="perf-choices">
                {left.map((o) => <option key={o.code} value={o.code}>{o.label === o.code ? 'Index' : o.label}</option>)}
              </datalist>
            </>
          ) : (
            <button type="button" className="perf-compare" onClick={() => setAdding(true)}>
              <Plus size={15} /> Compare
            </button>
          ))}
        {hover && <span className="perf-date">{fmtDate(hover.date)}</span>}
      </div>

      <div className="perf-plot">
        <div ref={hostRef} className="perf-canvas" role="img" aria-label={`Change since the start of the range: ${activeSymbols.map((s) => `${s} ${fmtPct(latest[s])}`).join(', ')}`} />
        {endLabels.map(({ sym, y }) =>
          slots[sym] === undefined ? null : (
            <span
              key={sym}
              className="perf-end"
              aria-hidden="true"
              style={{ top: y, '--end-ink': seriesVar(slots[sym]), '--end-bg': `var(--series-${slots[sym] + 1}-bg)` } as React.CSSProperties}
            >
              {minus(fmtPct(latest[sym]))}
            </span>
          )
        )}
      </div>
      <TradingViewCredit />
    </div>
  );
};
