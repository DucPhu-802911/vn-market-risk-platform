import React, { useEffect, useMemo, useRef, useState } from 'react';
import { MouseEventParams, TickMarkType, Time, createChart } from 'lightweight-charts';
import type { OhlcvBar, PricePoint, RiskHistoryPoint, ThemeMode } from '../../types/market';
import { Swatch, TradingViewCredit } from '../../components/ui';
import { Signed } from './Signed';
import { candleOptions, chartOptions, refitOnResize, seriesColor, seriesVar, token } from '../../utils/chartTheme';
import { fmtDate, minus } from '../../utils/display';
import { fmtNum, fmtScore } from '../../utils/format';
import { fmtVolume } from './explain';

export type HistoryData =
  | { kind: 'candles'; bars: OhlcvBar[] }
  | { kind: 'close'; points: PricePoint[] }
  | { kind: 'risk'; points: RiskHistoryPoint[] };

/** Trailing average of the close: a value at t uses bars up to t only. */
function smaClose(bars: OhlcvBar[], n: number): PricePoint[] {
  const out: PricePoint[] = [];
  let sum = 0;
  bars.forEach((b, i) => {
    sum += b.close;
    if (i >= n) sum -= bars[i - n].close;
    if (i >= n - 1) out.push({ time: b.time, value: Math.round((sum / n) * 100) / 100 });
  });
  return out;
}

const at = (time: string) => time as unknown as Time;

const CandleLegend: React.FC<{ bars: OhlcvBar[]; sma: PricePoint[]; time: string | null; compact: boolean }> = ({ bars, sma, time, compact }) => {
  const found = time ? bars.findIndex((b) => b.time === time) : -1;
  const i = found >= 0 ? found : bars.length - 1;
  const bar = bars[i];
  if (!bar) return null;
  const prev = bars[i - 1];
  const last20 = bars.slice(-20);
  const average = sma.find((p) => p.time === bar.time);
  return (
    <>
      <b>{fmtDate(bar.time)}</b>
      <span>Open {fmtNum(bar.open, 2)}</span>
      <span>High {fmtNum(bar.high, 2)}</span>
      <span>Low {fmtNum(bar.low, 2)}</span>
      <span>Close {fmtNum(bar.close, 2)} {prev && <Signed value={((bar.close - prev.close) / prev.close) * 100} />}</span>
      <span>Volume {fmtVolume(bar.volume)}</span>
      {!compact && <span>20-day average volume {fmtVolume(last20.reduce((s, b) => s + b.volume, 0) / last20.length)}</span>}
      {!compact && <span className="sec-key"><Swatch color={seriesVar(0)} /> SMA20 {fmtNum(average?.value, 2)}</span>}
    </>
  );
};

/**
 * One stock's history: candles with volume, adjusted close, or score with drawdown.
 * `compact` is the small chart of the snapshot: it says its figures only while pointed at.
 */
export const HistoryChart: React.FC<{ data: HistoryData; label: string; note: string; theme: ThemeMode; compact?: boolean }> = ({
  data, label, note, theme, compact = false,
}) => {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [time, setTime] = useState<string | null>(null);
  const sma = useMemo(() => (data.kind === 'candles' ? smaClose(data.bars, 20) : []), [data]);

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    const base = chartOptions();
    const many = data.kind === 'close' && data.points.length > 400;
    const chart = createChart(el, {
      ...base,
      autoSize: true,
      grid: { vertLines: { color: token('--chart-grid') }, horzLines: { color: token('--chart-grid') } },
      leftPriceScale: { visible: data.kind === 'risk', borderColor: token('--chart-axis') },
      localization: { timeFormatter: (t: Time) => fmtDate(String(t)) },
      timeScale: {
        ...base.timeScale,
        tickMarkFormatter: (t: Time, type: TickMarkType) => {
          const [day, month, year] = fmtDate(String(t)).split(' ');
          return type === TickMarkType.Year && many ? year : type === TickMarkType.DayOfMonth ? `${day} ${month}` : month;
        },
      },
      // A page scroll that starts on the chart must stay a page scroll.
      handleScroll: { vertTouchDrag: false, mouseWheel: false },
      handleScale: { mouseWheel: false },
    });

    if (data.kind === 'candles') {
      const candles = chart.addCandlestickSeries({ ...candleOptions(), priceLineVisible: false, lastValueVisible: false });
      candles.priceScale().applyOptions({ scaleMargins: { top: compact ? 0.05 : 0.08, bottom: 0.2 } });
      candles.setData(data.bars.map((b) => ({ ...b, time: at(b.time) })));
      const last = data.bars[data.bars.length - 1];
      if (!compact) {
        // The built-in label takes the candle colour, too light for its text in dark.
        candles.createPriceLine({
          price: last.close, title: '', lineVisible: false, axisLabelVisible: true,
          axisLabelColor: token('--chart-label'), axisLabelTextColor: token('--nav-ink'),
        });
        const line = chart.addLineSeries({ color: seriesColor(0), lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
        line.setData(sma.map((p) => ({ time: at(p.time), value: p.value })));
      }
      const volume = chart.addHistogramSeries({ priceFormat: { type: 'volume' }, priceScaleId: 'vol', lastValueVisible: false, priceLineVisible: false });
      chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
      const up = `${token('--candle-up')}b0`;
      const down = `${token('--candle-down')}b0`;
      volume.setData(data.bars.map((b, i) => ({ time: at(b.time), value: b.volume, color: b.close >= (data.bars[i - 1]?.close ?? b.open) ? up : down })));
    } else if (data.kind === 'close') {
      const color = seriesColor(4);
      const area = chart.addAreaSeries({ lineColor: color, topColor: `${color}33`, bottomColor: `${color}03`, lineWidth: 2, priceLineVisible: false });
      area.setData(data.points.map((p) => ({ time: at(p.time), value: p.value })));
    } else {
      const pct = { type: 'custom' as const, minMove: 0.1, formatter: (v: number) => minus(`${v.toFixed(1)}%`) };
      const drawdown = chart.addHistogramSeries({ priceScaleId: 'left', color: `${seriesColor(2)}70`, priceFormat: pct, priceLineVisible: false, lastValueVisible: false });
      drawdown.setData(data.points.map((p) => ({ time: at(p.time), value: p.drawdown_pct })));
      const score = chart.addLineSeries({
        priceScaleId: 'right', color: seriesColor(0), lineWidth: 2, priceLineVisible: false,
        priceFormat: { type: 'custom', minMove: 0.1, formatter: fmtScore },
      });
      score.setData(data.points.map((p) => ({ time: at(p.time), value: p.risk_score })));
    }

    const onMove = (param: MouseEventParams) => setTime(param.time ? String(param.time) : null);
    chart.subscribeCrosshairMove(onMove);
    chart.timeScale().fitContent();
    const stopRefit = refitOnResize(chart, el);
    return () => {
      stopRefit();
      chart.unsubscribeCrosshairMove(onMove);
      chart.remove();
    };
  }, [data, sma, theme, compact]);

  let legend: React.ReactNode = null;
  if (data.kind === 'candles') {
    legend = (!compact || time) && <CandleLegend bars={data.bars} sma={sma} time={time} compact={compact} />;
  } else if (data.kind === 'close') {
    const p = data.points.find((x) => x.time === time) ?? data.points[data.points.length - 1];
    legend = p && <><b>{fmtDate(p.time)}</b><span>Adjusted close {fmtNum(p.value, 2)}</span></>;
  } else {
    const p = data.points.find((x) => x.time === time) ?? data.points[data.points.length - 1];
    legend = p && (
      <>
        <b>{fmtDate(p.time)}</b>
        <span className="sec-key"><Swatch color={seriesVar(0)} /> Risk score {fmtScore(p.risk_score)} (right axis)</span>
        <span className="sec-key"><Swatch color={seriesVar(2)} /> Drawdown {minus(`${fmtNum(p.drawdown_pct, 1)}%`)} (left axis)</span>
      </>
    );
  }

  return (
    <div className="sec-chart" data-compact={compact || undefined}>
      {legend && <div className="sec-legend">{legend}</div>}
      <div className="sec-plot"><div ref={hostRef} className="sec-canvas" role="img" aria-label={label} /></div>
      <div className="sec-chart-foot">
        <TradingViewCredit />
        <span>{note}</span>
      </div>
    </div>
  );
};
