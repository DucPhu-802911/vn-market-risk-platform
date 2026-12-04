import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ColorType, CrosshairMode, LineStyle, Time, createChart } from 'lightweight-charts';
import {
  DashboardBundle,
  SecuritySubTab,
  ThemeMode,
  TimeframeKey,
} from '../types/market';
import {
  RiskScoreBar,
  SeverityBadge,
  SignedPct,
  TierBadge,
} from '../components/TickerBadges';
import {
  filterSeriesByTimeframe,
  fmtBn,
  fmtInt,
  fmtNum,
  fmtPct,
  tierColor,
} from '../utils/format';

interface SecurityViewProps {
  bundle: DashboardBundle;
  ticker: string;
  subTab: SecuritySubTab;
  theme: ThemeMode;
  onSelectTicker: (ticker: string, tab?: SecuritySubTab) => void;
  onChangeSubTab: (tab: SecuritySubTab) => void;
}

const TIMEFRAMES: TimeframeKey[] = ['1M', '3M', '6M', 'YTD', '1Y', '3Y', 'ALL'];

export const SecurityView: React.FC<SecurityViewProps> = ({
  bundle,
  ticker,
  subTab,
  theme,
  onSelectTicker,
  onChangeSubTab,
}) => {
  const [chartMode, setChartMode] = useState<'price' | 'risk'>('price');
  const [timeframe, setTimeframe] = useState<TimeframeKey>('1Y');
  const chartRef = useRef<HTMLDivElement | null>(null);

  const row = useMemo(
    () => bundle.scorecard.find((r) => r.ticker === ticker) || bundle.scorecard[0],
    [bundle.scorecard, ticker]
  );

  const peers = useMemo(
    () =>
      row
        ? bundle.scorecard
            .filter((r) => r.sector === row.sector)
            .sort((a, b) => b.risk_score - a.risk_score)
        : [],
    [bundle.scorecard, row]
  );

  const loanExposure = useMemo(
    () => bundle.stress_test.loan_book_by_ticker.find((l) => l.ticker === row?.ticker) || null,
    [bundle.stress_test.loan_book_by_ticker, row]
  );

  const tickerAlerts = useMemo(
    () => bundle.alerts.filter((a) => a.ticker === row?.ticker),
    [bundle.alerts, row]
  );

  useEffect(() => {
    if (subTab === 'chart') {
      setChartMode('risk');
    }
  }, [subTab]);

  useEffect(() => {
    const el = chartRef.current;
    if (!el || !row) return;

    const isDark = theme === 'dark';
    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: isDark ? '#161b26' : '#ffffff' },
        textColor: isDark ? '#8892a6' : '#6b7280',
        fontFamily: "'JetBrains Mono', monospace",
        fontSize: 10,
      },
      grid: {
        vertLines: { color: isDark ? '#1f2636' : '#eff2f6' },
        horzLines: { color: isDark ? '#1f2636' : '#eff2f6' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { style: LineStyle.Dashed, width: 1, color: isDark ? '#4b5563' : '#94a3b8' },
        horzLine: { style: LineStyle.Dashed, width: 1, color: isDark ? '#4b5563' : '#94a3b8' },
      },
      rightPriceScale: { borderColor: isDark ? '#262e3f' : '#e2e6ee' },
      leftPriceScale: {
        visible: chartMode === 'risk',
        borderColor: isDark ? '#262e3f' : '#e2e6ee',
      },
      timeScale: { borderColor: isDark ? '#262e3f' : '#e2e6ee' },
      width: el.clientWidth,
      height: 290,
    });

    if (chartMode === 'price') {
      const raw = bundle.price_series[row.ticker] || [];
      const sliced = filterSeriesByTimeframe(raw, timeframe);
      const area = chart.addAreaSeries({
        lineColor: '#2563eb',
        topColor: isDark ? 'rgba(37, 99, 235, 0.28)' : 'rgba(37, 99, 235, 0.16)',
        bottomColor: 'rgba(37, 99, 235, 0.01)',
        lineWidth: 2,
      });
      area.setData(sliced.map((p) => ({ time: p.time as Time, value: p.value })));
    } else {
      const riskHist = bundle.ticker_risk_history[row.ticker] || [];
      const ddSeries = chart.addHistogramSeries({
        priceScaleId: 'left',
        color: isDark ? 'rgba(240, 82, 82, 0.38)' : 'rgba(217, 56, 58, 0.30)',
        title: 'Drawdown %',
      });
      const scoreSeries = chart.addLineSeries({
        priceScaleId: 'right',
        color: '#7c3aed',
        lineWidth: 2,
        title: 'Risk Score',
      });
      ddSeries.setData(
        riskHist.map((p) => ({ time: p.time as Time, value: p.drawdown_pct }))
      );
      scoreSeries.setData(
        riskHist.map((p) => ({ time: p.time as Time, value: p.risk_score }))
      );
    }

    chart.timeScale().fitContent();

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const { width } = entry.contentRect;
        if (width > 20) chart.applyOptions({ width });
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
    };
  }, [bundle.price_series, bundle.ticker_risk_history, row, chartMode, timeframe, theme]);

  if (!row) {
    return (
      <div className="view-container">
        <div className="panel">
          <div className="panel-body-pad">No security selected.</div>
        </div>
      </div>
    );
  }

  const w = bundle.meta.weights;
  const factors = [
    {
      label: '20D Annualized Volatility',
      raw: `${fmtNum(row.vol_20d, 1)}%`,
      pct: row.pct_ranks.vol_20d,
      weight: w.vol_20d,
    },
    {
      label: 'Liquidity (Inverse ADTV 20D)',
      raw: `${fmtNum(row.adtv_20d_bn_vnd, 1)} Bn VND`,
      pct: row.pct_ranks.adtv_20d_inv,
      weight: w.adtv_20d_inv,
    },
    {
      label: 'Amihud Illiquidity (20D)',
      raw: fmtNum(row.amihud_20d, 4),
      pct: row.pct_ranks.amihud_20d,
      weight: w.amihud_20d,
    },
    {
      label: 'Floor-Limit Pressure / Streak',
      raw: `${row.floor_streak} streak · ${row.floor_days_60d}d / 60D`,
      pct: row.pct_ranks.floor_streak,
      weight: w.floor_streak,
    },
    {
      label: '250D Max Drawdown',
      raw: fmtPct(row.max_drawdown_250d, 1, false),
      pct: row.pct_ranks.max_drawdown_250d,
      weight: w.max_drawdown_250d,
    },
    {
      label: '120D Market Beta (vs HNX)',
      raw: fmtNum(row.beta_120d, 2),
      pct: row.pct_ranks.beta_120d,
      weight: w.beta_120d,
    },
  ];

  return (
    <div className="view-container">
      {/* Security Header Strip */}
      <div className="view-header-bar">
        <div className="view-title-group" style={{ flexWrap: 'wrap' }}>
          <select
            className="k-select mono"
            style={{ fontWeight: 700, fontSize: 12 }}
            value={row.ticker}
            onChange={(e) => onSelectTicker(e.target.value, subTab)}
          >
            {bundle.scorecard.map((r) => (
              <option key={r.ticker} value={r.ticker}>
                {r.ticker}
              </option>
            ))}
          </select>
          <span className="view-title">{row.company_name}</span>
          <span className="view-code-badge">{row.exchange}</span>
          <span className="tag-pill">{row.sector}</span>
          <TierBadge tier={row.risk_tier} />
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <div className="segmented">
            <button
              type="button"
              className={subTab === 'snapshot' ? 'active' : ''}
              onClick={() => onChangeSubTab('snapshot')}
            >
              Risk Snapshot
            </button>
            <button
              type="button"
              className={subTab === 'chart' ? 'active' : ''}
              onClick={() => {
                onChangeSubTab('chart');
                setChartMode('risk');
              }}
            >
              Price &amp; Drawdown
            </button>
            <button
              type="button"
              className={subTab === 'peers' ? 'active' : ''}
              onClick={() => onChangeSubTab('peers')}
            >
              Peer Metrics
            </button>
          </div>
        </div>
      </div>

      {/* Headline KPI Strip */}
      <div className="kpi-strip">
        <div className="kpi-card">
          <span className="kpi-label">Last Close</span>
          <span className="kpi-value">{fmtNum(row.close, 2)}</span>
          <span className="kpi-sub">
            1D: <SignedPct value={row.change_1d_pct} /> · 5D: <SignedPct value={row.change_5d_pct} />
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Composite Risk Score</span>
          <span className="kpi-value" style={{ color: tierColor(row.risk_tier) }}>
            {row.risk_score.toFixed(1)} / 100
          </span>
          <span className="kpi-sub">
            Tier {row.risk_tier} (5D Δ: {row.score_change_5d > 0 ? '+' : ''}
            {row.score_change_5d.toFixed(1)})
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Suggested Margin Ratio</span>
          <span className="kpi-value">{row.suggested_margin_ratio}%</span>
          <span className="kpi-sub">Prev 5D Tier: {row.prev_tier_5d}</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Liquidity / Liquidation</span>
          <span className="kpi-value">{fmtNum(row.adtv_20d_bn_vnd, 1)}B</span>
          <span className="kpi-sub">Est. {fmtNum(row.days_to_liquidate, 2)} days to liquidate</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">1M Return / MaxDD 250D</span>
          <span className="kpi-value">
            <SignedPct value={row.change_1m_pct} digits={1} />
          </span>
          <span className="kpi-sub num-neg">MaxDD 250D: {fmtPct(row.max_drawdown_250d, 1, false)}</span>
        </div>
      </div>

      {/* Primary Risk Drivers Strip */}
      {row.reasons.length > 0 && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            flexWrap: 'wrap',
            padding: '5px 10px',
            background: 'var(--panel-bg)',
            border: '1px solid var(--panel-border)',
            borderRadius: 3,
          }}
        >
          <span
            style={{
              fontSize: 10,
              fontWeight: 700,
              textTransform: 'uppercase',
              color: 'var(--text-muted)',
            }}
          >
            Primary Drivers:
          </span>
          {row.reasons.map((r, i) => (
            <span key={i} className="tag-pill">
              {r}
            </span>
          ))}
        </div>
      )}

      {/* Main Chart + 6-Factor Breakdown */}
      <div className="grid-2">
        <div className="panel">
          <div className="panel-header">
            <div className="panel-header-left">
              <span className="panel-title">
                {chartMode === 'price'
                  ? `${row.ticker} Adjusted Price History`
                  : `${row.ticker} Risk Score & Drawdown (250D)`}
              </span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <div className="segmented">
                <button
                  type="button"
                  className={chartMode === 'price' ? 'active' : ''}
                  onClick={() => setChartMode('price')}
                >
                  Price
                </button>
                <button
                  type="button"
                  className={chartMode === 'risk' ? 'active' : ''}
                  onClick={() => setChartMode('risk')}
                >
                  Risk &amp; DD
                </button>
              </div>
            </div>
          </div>

          {chartMode === 'price' && (
            <div className="chart-toolbar">
              <span className="mono" style={{ fontSize: 10, color: 'var(--text-muted)' }}>
                EOD ADJUSTED CLOSE ({timeframe})
              </span>
              <div className="segmented">
                {TIMEFRAMES.map((tf) => (
                  <button
                    key={tf}
                    type="button"
                    className={timeframe === tf ? 'active' : ''}
                    onClick={() => setTimeframe(tf)}
                  >
                    {tf}
                  </button>
                ))}
              </div>
            </div>
          )}

          {chartMode === 'risk' && (
            <div className="chart-legend-strip">
              <span style={{ color: '#7c3aed' }}>■ Risk Score (Right Axis, 0–100)</span>
              <span style={{ color: 'var(--neg)' }}>▤ Trailing Drawdown % (Left Axis)</span>
            </div>
          )}

          <div className="panel-body">
            <div ref={chartRef} style={{ width: '100%', height: 290 }} />
          </div>
        </div>

        {/* 6-Factor Percentile Breakdown */}
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">6-Factor Risk Score Decomposition</span>
            <span className="panel-meta">Cross-sectional percentile ranks</span>
          </div>
          <div className="panel-body">
            <table className="k-table">
              <thead>
                <tr>
                  <th>Risk Factor</th>
                  <th className="right">Raw Metric</th>
                  <th style={{ width: 110 }}>Percentile (0–100)</th>
                  <th className="right">Wt</th>
                  <th className="right">Contrib</th>
                </tr>
              </thead>
              <tbody>
                {factors.map((f) => {
                  const contrib = f.pct * f.weight;
                  const barColor =
                    f.pct >= 80 ? 'var(--neg)' : f.pct >= 60 ? 'var(--warn)' : 'var(--info)';
                  return (
                    <tr key={f.label}>
                      <td style={{ fontWeight: 500 }}>{f.label}</td>
                      <td className="right mono">{f.raw}</td>
                      <td>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <div className="risk-bar-track" style={{ flex: 1 }}>
                            <div
                              className="risk-bar-fill"
                              style={{ width: `${Math.min(100, f.pct)}%`, background: barColor }}
                            />
                          </div>
                          <span className="mono" style={{ width: 28, textAlign: 'right', fontSize: 10.5 }}>
                            {f.pct.toFixed(0)}
                          </span>
                        </div>
                      </td>
                      <td className="right mono" style={{ color: 'var(--text-muted)' }}>
                        {(f.weight * 100).toFixed(0)}%
                      </td>
                      <td className="right mono" style={{ fontWeight: 600 }}>
                        {contrib.toFixed(1)}
                      </td>
                    </tr>
                  );
                })}
                <tr style={{ background: 'var(--panel-header-bg)', fontWeight: 700 }}>
                  <td colSpan={3}>Composite Margin Risk Score</td>
                  <td className="right mono">100%</td>
                  <td className="right mono">{row.risk_score.toFixed(1)}</td>
                </tr>
              </tbody>
            </table>

            {/* Loan Book Exposure Mini Card */}
            {loanExposure && (
              <div
                style={{
                  padding: '9px 10px',
                  borderTop: '1px solid var(--panel-border)',
                  background: 'var(--panel-header-bg)',
                  display: 'grid',
                  gridTemplateColumns: 'repeat(4, 1fr)',
                  gap: 8,
                  fontSize: 11,
                }}
              >
                <div>
                  <div className="kpi-label">Margin Accounts</div>
                  <div className="mono" style={{ fontWeight: 700 }}>
                    {fmtInt(loanExposure.accounts_holding)}
                  </div>
                </div>
                <div>
                  <div className="kpi-label">Collateral Value</div>
                  <div className="mono" style={{ fontWeight: 700 }}>
                    {fmtBn(loanExposure.collateral_bn_vnd)}
                  </div>
                </div>
                <div>
                  <div className="kpi-label">Margin Loan</div>
                  <div className="mono" style={{ fontWeight: 700 }}>
                    {fmtBn(loanExposure.loan_bn_vnd)}
                  </div>
                </div>
                <div>
                  <div className="kpi-label">Avg LTV</div>
                  <div className="mono" style={{ fontWeight: 700 }}>
                    {loanExposure.avg_ltv_pct.toFixed(1)}%
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Peer Comparison + Security Alerts */}
      <div className="grid-2">
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">ICB Sector Peers ({row.sector})</span>
            <span className="panel-meta">{peers.length} securities</span>
          </div>
          <div className="panel-body">
            <table className="k-table">
              <thead>
                <tr>
                  <th>Ticker</th>
                  <th className="right">Close</th>
                  <th className="right">1D %</th>
                  <th className="right">Vol 20D</th>
                  <th className="right">Risk Score</th>
                  <th className="center">Tier</th>
                  <th className="right">Margin</th>
                </tr>
              </thead>
              <tbody>
                {peers.map((p) => (
                  <tr
                    key={p.ticker}
                    className="clickable"
                    style={{
                      background: p.ticker === row.ticker ? 'var(--row-selected)' : undefined,
                    }}
                    onClick={() => onSelectTicker(p.ticker, subTab)}
                  >
                    <td className="ticker-sym">{p.ticker}</td>
                    <td className="right mono">{fmtNum(p.close, 2)}</td>
                    <td className="right">
                      <SignedPct value={p.change_1d_pct} />
                    </td>
                    <td className="right mono">{fmtNum(p.vol_20d, 1)}%</td>
                    <td className="right">
                      <RiskScoreBar score={p.risk_score} tier={p.risk_tier} />
                    </td>
                    <td className="center">
                      <TierBadge tier={p.risk_tier} />
                    </td>
                    <td className="right mono">{p.suggested_margin_ratio}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Active Risk Alerts for {row.ticker}</span>
            <span className="panel-meta">{tickerAlerts.length} alerts</span>
          </div>
          <div className="panel-body">
            {tickerAlerts.length === 0 ? (
              <div style={{ padding: 14, color: 'var(--text-muted)', fontSize: 11.5 }}>
                No active risk alerts triggered for {row.ticker} as of {bundle.meta.as_of_date}.
              </div>
            ) : (
              <table className="k-table">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Severity</th>
                    <th>Alert</th>
                    <th className="right">Observed</th>
                  </tr>
                </thead>
                <tbody>
                  {tickerAlerts.map((al) => (
                    <tr key={al.id}>
                      <td className="mono">{al.date}</td>
                      <td>
                        <SeverityBadge severity={al.severity} />
                      </td>
                      <td style={{ whiteSpace: 'normal' }}>{al.title}</td>
                      <td className="right mono">{fmtNum(al.value, 1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
