import { ColorType, CrosshairMode, LineStyle } from 'lightweight-charts';

/** Reads a colour from tokens.css, because a canvas cannot use `var(--x)`. */
export function token(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export const SERIES_COUNT = 6;
/** CSS value for series slot 0-5, for swatches and HTML labels. */
export const seriesVar = (slot: number): string => `var(--series-${(slot % SERIES_COUNT) + 1})`;
/** Resolved colour for series slot 0-5, for the canvas. */
export const seriesColor = (slot: number): string => token(`--series-${(slot % SERIES_COUNT) + 1}`);

/**
 * Options shared by every lightweight-charts instance. Pass to `createChart`, and again to
 * `applyOptions` in an effect on `theme`. The logo is off because `<TradingViewCredit />` must be
 * rendered next to the chart.
 */
export function chartOptions() {
  const label = token('--chart-label');
  const line = { color: token('--chart-crosshair'), width: 1 as const, style: LineStyle.Dashed, labelBackgroundColor: label };
  const axis = { borderColor: token('--chart-axis') };
  return {
    layout: {
      background: { type: ColorType.Solid, color: token('--surface') },
      textColor: token('--chart-text'),
      fontFamily: token('--font'),
      fontSize: 12,
      attributionLogo: false,
    },
    grid: { vertLines: { visible: false }, horzLines: { color: token('--chart-grid') } },
    crosshair: { mode: CrosshairMode.Normal, vertLine: line, horzLine: line },
    rightPriceScale: axis,
    timeScale: { ...axis, timeVisible: false, fixLeftEdge: true, fixRightEdge: true },
  };
}

/** Candles and volume bars. */
export function candleOptions() {
  const up = token('--candle-up');
  const down = token('--candle-down');
  return { upColor: up, wickUpColor: up, borderUpColor: up, downColor: down, wickDownColor: down, borderDownColor: down };
}
