import React, { useEffect, useRef } from 'react';
import { ColorType, CrosshairMode, LineStyle, Time, createChart } from 'lightweight-charts';
import { DashboardBundle, ThemeMode } from '../types/market';
import { fmtInt, fmtNum, fmtPct } from '../utils/format';

interface ValidationViewProps {
  bundle: DashboardBundle;
  theme: ThemeMode;
}

export const ValidationView: React.FC<ValidationViewProps> = ({ bundle, theme }) => {
  const { methodology, summary, monthly_series, legacy_walkforward } = bundle.validation;
  const chartContainerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = chartContainerRef.current;
    if (!el || !monthly_series.length) return;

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
      rightPriceScale: {
        borderColor: isDark ? '#262e3f' : '#e2e6ee',
      },
      timeScale: {
        borderColor: isDark ? '#262e3f' : '#e2e6ee',
      },
      localization: {
        priceFormatter: (v: number) => `${v.toFixed(1)}%`,
      },
      width: el.clientWidth,
      height: 260,
    });

    const scorecardSeries = chart.addLineSeries({
      color: '#2563eb',
      lineWidth: 2,
      title: '6-Factor Scorecard',
    });
    const volSeries = chart.addLineSeries({
      color: '#ea580c',
      lineWidth: 2,
      lineStyle: LineStyle.Dashed,
      title: 'Vol-Only Baseline',
    });
    const baseRateSeries = chart.addAreaSeries({
      lineColor: '#94a3b8',
      topColor: isDark ? 'rgba(148,163,184,0.18)' : 'rgba(148,163,184,0.22)',
      bottomColor: 'rgba(148,163,184,0.01)',
      lineWidth: 1,
      title: 'Universe Bad-Event Rate',
    });

    scorecardSeries.setData(
      monthly_series.map((p) => ({ time: p.time as Time, value: p.scorecard_precision }))
    );
    volSeries.setData(
      monthly_series.map((p) => ({ time: p.time as Time, value: p.vol_precision }))
    );
    baseRateSeries.setData(
      monthly_series.map((p) => ({ time: p.time as Time, value: p.bad_event_rate }))
    );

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
  }, [monthly_series, theme]);

  const primaryModel = summary[0];

  return (
    <div className="view-container">
      <div className="view-header-bar">
        <div className="view-title-group">
          <span className="view-title">Walk-Forward Out-of-Sample Validation Report</span>
          <span className="view-code-badge">VAL</span>
          <span className="view-subtitle">
            Strict point-in-time evaluation ({methodology.evaluation_periods} monthly periods ·{' '}
            {fmtInt(methodology.total_stock_months)} stock-months)
          </span>
        </div>
      </div>

      {/* Headline KPI Cards */}
      <div className="kpi-strip">
        <div className="kpi-card">
          <span className="kpi-label">Scorecard Precision@{methodology.top_k_pct}%</span>
          <span className="kpi-value num-pos">
            {primaryModel ? `${primaryModel.precision_at_k_pct.toFixed(1)}%` : '—'}
          </span>
          <span className="kpi-sub">Flagged top-decile risk bucket</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Lift vs Random Baseline</span>
          <span className="kpi-value" style={{ color: 'var(--info)' }}>
            {primaryModel ? `${primaryModel.lift_vs_random.toFixed(2)}x` : '—'}
          </span>
          <span className="kpi-sub">Out-of-sample discrimination power</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Bad Events Captured</span>
          <span className="kpi-value">
            {primaryModel ? `${primaryModel.bad_events_caught} / ${methodology.total_bad_events}` : '—'}
          </span>
          <span className="kpi-sub">
            Recall: {primaryModel ? `${primaryModel.recall_pct.toFixed(1)}%` : '—'}
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Forward Horizon</span>
          <span className="kpi-value">{methodology.horizon_days}D</span>
          <span className="kpi-sub">{methodology.rebalance_freq}</span>
        </div>
      </div>

      {/* Model Comparison Table */}
      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">Model Benchmark Comparison (Out-of-Sample Top {methodology.top_k_pct}% Risk Flag)</span>
          <span className="panel-meta">Bad Events in Universe: {methodology.total_bad_events}</span>
        </div>
        <table className="k-table">
          <thead>
            <tr>
              <th>Model Specification</th>
              <th className="right">Precision@{methodology.top_k_pct}%</th>
              <th className="right">Recall %</th>
              <th className="right">Lift vs Random</th>
              <th className="right">Bad Events Caught</th>
              <th className="right">Total Flagged</th>
            </tr>
          </thead>
          <tbody>
            {summary.map((row, idx) => (
              <tr
                key={row.model}
                style={{ fontWeight: idx === 0 ? 600 : 400 }}
              >
                <td>{row.model}</td>
                <td className="right mono">{row.precision_at_k_pct.toFixed(2)}%</td>
                <td className="right mono">{row.recall_pct.toFixed(2)}%</td>
                <td className={`right mono ${row.lift_vs_random >= 1.5 ? 'num-pos' : ''}`}>
                  {row.lift_vs_random.toFixed(2)}x
                </td>
                <td className="right mono">{fmtInt(row.bad_events_caught)}</td>
                <td className="right mono">{fmtInt(row.flagged_count)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Rolling Monthly Chart */}
      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">Rolling Monthly Precision@K vs Universe Bad-Event Rate</span>
          <div style={{ display: 'flex', gap: 12, fontSize: 10.5 }} className="mono">
            <span style={{ color: '#2563eb' }}>■ 6-Factor Scorecard</span>
            <span style={{ color: '#ea580c' }}>┅ Vol-Only Baseline</span>
            <span style={{ color: '#94a3b8' }}>▤ Bad-Event Rate</span>
          </div>
        </div>
        <div className="panel-body">
          <div ref={chartContainerRef} style={{ width: '100%', height: 260 }} />
        </div>
      </div>

      {/* Legacy Phase-0 Walk-Forward & Transparent Limitations */}
      <div className="grid-2">
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Walk-Forward Strategy Benchmark (Net of Costs)</span>
            <span className="panel-meta">
              Tx Cost: {legacy_walkforward.transaction_cost_bps} bps / leg
            </span>
          </div>
          <table className="k-table">
            <thead>
              <tr>
                <th>Strategy</th>
                <th className="right">CAGR %</th>
                <th className="right">Sharpe</th>
                <th className="right">Max Drawdown</th>
              </tr>
            </thead>
            <tbody>
              {legacy_walkforward.strategies.map((st) => (
                <tr key={st.name}>
                  <td style={{ fontWeight: 500 }}>{st.name}</td>
                  <td className={`right mono ${st.cagr_pct >= 0 ? 'num-pos' : 'num-neg'}`}>
                    {fmtPct(st.cagr_pct, 2, true)}
                  </td>
                  <td className="right mono">{fmtNum(st.sharpe, 2)}</td>
                  <td className="right mono num-neg">{fmtPct(st.max_drawdown_pct, 1, false)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Methodology &amp; Known Data Limitations</span>
            <span className="panel-meta">Audit Transparency</span>
          </div>
          <div
            className="panel-body panel-body-pad"
            style={{ fontSize: 11.5, color: 'var(--text-secondary)', lineHeight: 1.55 }}
          >
            <p style={{ marginBottom: 7 }}>
              <strong style={{ color: 'var(--text-primary)' }}>Bad-Event Label:</strong>{' '}
              {methodology.bad_event_rule}.
            </p>
            <p style={{ marginBottom: 7 }}>
              <strong style={{ color: 'var(--text-primary)' }}>No Lookahead Guarantee:</strong> All 6
              factor cross-sectional percentile ranks and tier thresholds at rebalance date <code>t</code>{' '}
              use strictly historical market data on or before <code>t</code>.
            </p>
            <p style={{ marginBottom: 7 }}>
              <strong style={{ color: 'var(--text-primary)' }}>Data Mode Notice:</strong>{' '}
              {bundle.meta.data_mode_note}
            </p>
            <p>
              <strong style={{ color: 'var(--text-primary)' }}>Synthetic Margin Book:</strong>{' '}
              Stress-test loan accounts (n={fmtInt(bundle.stress_test.book_summary.total_accounts)},
              seed={bundle.stress_test.book_summary.seed}) are deterministically simulated because live
              brokerage client margin balances are proprietary PII.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
};
