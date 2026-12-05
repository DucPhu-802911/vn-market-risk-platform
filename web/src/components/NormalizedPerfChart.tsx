import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ColorType,
  CrosshairMode,
  IChartApi,
  IPriceLine,
  ISeriesApi,
  LineStyle,
  MouseEventParams,
  Time,
  createChart,
} from 'lightweight-charts';
import { Plus, X } from 'lucide-react';
import { PricePoint, ThemeMode, TimeframeKey } from '../types/market';
import {
  CHART_SERIES_COLORS,
  filterSeriesByTimeframe,
  fmtPct,
  normalizeSeriesToPct,
} from '../utils/format';

interface NormalizedPerfChartProps {
  priceSeries: Record<string, PricePoint[]>;
  activeSymbols: string[];
  onChangeSymbols: (symbols: string[]) => void;
  availableOptions: { code: string; label: string }[];
  theme: ThemeMode;
  defaultTimeframe?: TimeframeKey;
  /** Optional controlled timeframe (keeps grid + maximized views in sync). */
  timeframe?: TimeframeKey;
  onChangeTimeframe?: (tf: TimeframeKey) => void;
}

const TIMEFRAMES: TimeframeKey[] = ['1M', '3M', '6M', 'YTD', '1Y', '3Y', 'ALL'];
const MAX_SYMBOLS = 6;

function chartThemeOptions(theme: ThemeMode) {
  const isDark = theme === 'dark';
  const grid = isDark ? '#1f2636' : '#eff2f6';
  const border = isDark ? '#262e3f' : '#e2e6ee';
  const crosshair = isDark ? '#4b5563' : '#94a3b8';
  return {
    layout: {
      background: { type: ColorType.Solid, color: isDark ? '#161b26' : '#ffffff' },
      textColor: isDark ? '#8892a6' : '#6b7280',
    },
    grid: { vertLines: { color: grid }, horzLines: { color: grid } },
    crosshair: {
      vertLine: { color: crosshair, labelBackgroundColor: '#131722' },
      horzLine: { color: crosshair, labelBackgroundColor: '#131722' },
    },
    rightPriceScale: { borderColor: border },
    timeScale: { borderColor: border },
  };
}

/** Assigns each symbol a color that stays fixed while it remains on the chart. */
function useStableSeriesColors(symbols: string[]): Record<string, string> {
  const assigned = useRef<Record<string, string>>({});
  return useMemo(() => {
    const next: Record<string, string> = {};
    symbols.forEach((s) => {
      if (assigned.current[s]) next[s] = assigned.current[s];
    });
    const used = new Set(Object.values(next));
    symbols.forEach((s, idx) => {
      if (next[s]) return;
      const free = CHART_SERIES_COLORS.find((c) => !used.has(c));
      next[s] = free ?? CHART_SERIES_COLORS[idx % CHART_SERIES_COLORS.length];
      used.add(next[s]);
    });
    assigned.current = next;
    return next;
  }, [symbols]);
}

export const NormalizedPerfChart: React.FC<NormalizedPerfChartProps> = ({
  priceSeries,
  activeSymbols,
  onChangeSymbols,
  availableOptions,
  theme,
  defaultTimeframe = '1Y',
  timeframe: controlledTimeframe,
  onChangeTimeframe,
}) => {
  const [localTimeframe, setLocalTimeframe] = useState<TimeframeKey>(defaultTimeframe);
  const timeframe = controlledTimeframe ?? localTimeframe;
  const setTimeframe = (tf: TimeframeKey) => {
    setLocalTimeframe(tf);
    onChangeTimeframe?.(tf);
  };

  const [adding, setAdding] = useState(false);
  const [hoverDate, setHoverDate] = useState<string | null>(null);
  const [hoverValues, setHoverValues] = useState<Record<string, number>>({});

  const hostRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<Map<string, ISeriesApi<'Line'>>>(new Map());
  const zeroLinesRef = useRef<Map<string, IPriceLine>>(new Map());

  const colors = useStableSeriesColors(activeSymbols);

  const normalizedMap = useMemo(() => {
    const out: Record<string, PricePoint[]> = {};
    activeSymbols.forEach((sym) => {
      const raw = priceSeries[sym] || [];
      out[sym] = normalizeSeriesToPct(filterSeriesByTimeframe(raw, timeframe));
    });
    return out;
  }, [priceSeries, activeSymbols, timeframe]);

  const latestValues = useMemo(() => {
    const out: Record<string, number> = {};
    activeSymbols.forEach((sym) => {
      const pts = normalizedMap[sym];
      if (pts && pts.length > 0) out[sym] = pts[pts.length - 1].value;
    });
    return out;
  }, [normalizedMap, activeSymbols]);

  // 1) Create the chart exactly once. autoSize tracks the absolutely-positioned host,
  //    so the panel can grow AND shrink freely (no fixed-size canvas blocking flex shrink).
  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;

    const chart = createChart(el, {
      autoSize: true,
      layout: { fontFamily: "'JetBrains Mono', monospace", fontSize: 10 },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { width: 1, style: LineStyle.Dashed },
        horzLine: { width: 1, style: LineStyle.Dashed },
      },
      rightPriceScale: { scaleMargins: { top: 0.1, bottom: 0.08 } },
      timeScale: { timeVisible: false, fixLeftEdge: true, fixRightEdge: true },
      localization: {
        priceFormatter: (val: number) => `${val > 0 ? '+' : ''}${val.toFixed(1)}%`,
      },
      handleScale: { axisPressedMouseMove: { time: true, price: false } },
    });
    chartRef.current = chart;
    const seriesMap = seriesRef.current;

    const onCrosshair = (param: MouseEventParams) => {
      if (!param.time || param.seriesData.size === 0) {
        setHoverDate(null);
        setHoverValues({});
        return;
      }
      const vals: Record<string, number> = {};
      seriesMap.forEach((api, sym) => {
        const d = param.seriesData.get(api);
        if (d && 'value' in d && typeof d.value === 'number') vals[sym] = d.value;
      });
      setHoverDate(String(param.time));
      setHoverValues(vals);
    };
    chart.subscribeCrosshairMove(onCrosshair);

    return () => {
      chart.unsubscribeCrosshairMove(onCrosshair);
      chart.remove();
      seriesMap.clear();
      zeroLinesRef.current.clear();
      chartRef.current = null;
    };
  }, []);

  // 2) Theme changes only restyle the existing chart.
  useEffect(() => {
    chartRef.current?.applyOptions(chartThemeOptions(theme));
    const zeroColor = theme === 'dark' ? '#334155' : '#cbd5e1';
    zeroLinesRef.current.forEach((pl) => pl.applyOptions({ color: zeroColor }));
  }, [theme]);

  // 3) Diff series in place: remove dropped symbols, add new ones, refresh data.
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const seriesMap = seriesRef.current;

    const zeroLines = zeroLinesRef.current;

    seriesMap.forEach((api, sym) => {
      if (!activeSymbols.includes(sym) || !normalizedMap[sym]?.length) {
        chart.removeSeries(api);
        seriesMap.delete(sym);
        zeroLines.delete(sym);
      }
    });

    activeSymbols.forEach((sym) => {
      const pts = normalizedMap[sym] || [];
      if (pts.length === 0) return;
      let api = seriesMap.get(sym);
      if (!api) {
        api = chart.addLineSeries({
          color: colors[sym],
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: true,
          crosshairMarkerRadius: 3,
        });
        const zeroLine = api.createPriceLine({
          price: 0,
          color: theme === 'dark' ? '#334155' : '#cbd5e1',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: false,
          title: '',
        });
        seriesMap.set(sym, api);
        zeroLines.set(sym, zeroLine);
      } else {
        api.applyOptions({ color: colors[sym] });
      }
      api.setData(pts.map((p) => ({ time: p.time as Time, value: p.value })));
    });

    chart.timeScale().fitContent();
    // `theme` intentionally excluded: restyling is handled by effect (2).
  }, [activeSymbols, normalizedMap, colors]);

  const removeSymbol = (sym: string) => {
    if (activeSymbols.length <= 1) return;
    onChangeSymbols(activeSymbols.filter((s) => s !== sym));
  };

  const addSymbol = (sym: string) => {
    if (!sym || activeSymbols.includes(sym)) return;
    onChangeSymbols([...activeSymbols, sym]);
    setAdding(false);
  };

  // Ticker series load lazily once added, so every option in the universe is offered.
  const remainingOptions = availableOptions.filter((opt) => !activeSymbols.includes(opt.code));

  return (
    <div className="chart-root">
      <div className="chart-toolbar">
        <div className="chart-chips">
          {activeSymbols.map((sym) => (
            <span key={sym} className="ticker-chip">
              <span className="chip-swatch" style={{ backgroundColor: colors[sym] }} />
              <span>{sym}</span>
              {!priceSeries[sym]?.length && (
                <span className="chip-loading" aria-label={`Loading ${sym}`}>
                  …
                </span>
              )}
              {activeSymbols.length > 1 && (
                <button
                  type="button"
                  className="chip-remove"
                  onClick={() => removeSymbol(sym)}
                  title={`Remove ${sym}`}
                  aria-label={`Remove ${sym} from chart`}
                >
                  <X size={10} />
                </button>
              )}
            </span>
          ))}

          {activeSymbols.length < MAX_SYMBOLS &&
            remainingOptions.length > 0 &&
            (adding ? (
              <select
                className="k-select"
                style={{ height: 20, fontSize: 10.5, padding: '0 4px' }}
                autoFocus
                defaultValue=""
                onBlur={() => setAdding(false)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') setAdding(false);
                }}
                onChange={(e) => addSymbol(e.target.value)}
                aria-label="Add comparison symbol"
              >
                <option value="" disabled>
                  Select ticker...
                </option>
                {remainingOptions.map((o) => (
                  <option key={o.code} value={o.code}>
                    {o.code} — {o.label}
                  </option>
                ))}
              </select>
            ) : (
              <button
                type="button"
                className="btn btn-xs"
                style={{ height: 20 }}
                onClick={() => setAdding(true)}
              >
                <Plus size={10} /> Add
              </button>
            ))}
        </div>

        <div className="segmented" role="group" aria-label="Timeframe">
          {TIMEFRAMES.map((tf) => (
            <button
              key={tf}
              type="button"
              className={timeframe === tf ? 'active' : ''}
              aria-pressed={timeframe === tf}
              onClick={() => setTimeframe(tf)}
            >
              {tf}
            </button>
          ))}
        </div>
      </div>

      <div className="chart-legend-strip">
        <span className="chart-legend-date">
          {hoverDate ?? `${timeframe} · NORMALIZED %`}
        </span>
        {activeSymbols.map((sym) => {
          const val = hoverValues[sym] !== undefined ? hoverValues[sym] : latestValues[sym];
          if (val === undefined) return null;
          return (
            <span key={sym} className="chart-legend-item">
              <span className="chip-swatch" style={{ backgroundColor: colors[sym] }} />
              <span style={{ color: 'var(--text-primary)', fontWeight: 600 }}>{sym}</span>
              <span className={val > 0 ? 'num-pos' : val < 0 ? 'num-neg' : 'num-flat'}>
                {fmtPct(val, 2, true)}
              </span>
            </span>
          );
        })}
      </div>

      <div className="chart-canvas-wrap">
        <div ref={hostRef} className="chart-canvas-host" />
      </div>
    </div>
  );
};
