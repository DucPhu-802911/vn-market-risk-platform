import React, { useMemo, useState } from 'react';
import { AlertTriangle, ArrowRight, CheckCircle2, Database, GitBranch, Layers, Server } from 'lucide-react';
import { DashboardBundle } from '../types/market';
import { fmtInt, fmtNum } from '../utils/format';
import { isAsOfStale, lastCompletedSessionDate } from '../utils/freshness';

interface PipelineViewProps {
  bundle: DashboardBundle;
}

export const PipelineView: React.FC<PipelineViewProps> = ({ bundle }) => {
  const { runs, quarantine_sample, summary, audit } = bundle.pipeline;
  const bands = bundle.pipeline.band_anomalies;
  const bandPct = bundle.stress_test.book_summary.price_bands_pct;
  const [checkFilter, setCheckFilter] = useState<string>('ALL');

  const now = new Date();
  const expectedSession = lastCompletedSessionDate(
    now,
    bundle.meta.market_close_cutoff,
    bundle.meta.market_timezone
  );
  const viewIsStale = isAsOfStale(
    bundle.meta.as_of_date,
    now,
    bundle.meta.market_close_cutoff,
    bundle.meta.market_timezone
  );

  const unknownSteps =
    summary.unknown_steps ?? runs.filter((r) => r.status.toLowerCase() === 'unknown').length;
  const failedSteps = runs.filter((r) => r.status === 'FAILED').length;
  const degradedSteps = runs.filter((r) => r.status === 'DEGRADED').length;
  const allVerifiedOk =
    failedSteps === 0 && degradedSteps === 0 && unknownSteps === 0 && summary.success_rate_pct === 100;

  const statusPill = (() => {
    if (failedSteps > 0) {
      return { cls: 'fail', label: `Failed (${failedSteps} step${failedSteps > 1 ? 's' : ''})`, ok: false };
    }
    if (degradedSteps > 0) {
      return { cls: 'fail', label: `Degraded (${degradedSteps} step${degradedSteps > 1 ? 's' : ''})`, ok: false };
    }
    if (viewIsStale) {
      return { cls: 'fail', label: `Stale (as of ${bundle.meta.as_of_date}, expected ${expectedSession})`, ok: false };
    }
    if (unknownSteps > 0 || summary.success_rate_pct == null) {
      return {
        cls: 'fail',
        label:
          summary.success_rate_pct == null
            ? 'Unknown'
            : `Partial (${summary.success_rate_pct.toFixed(1)}% verified · ${unknownSteps} unknown)`,
        ok: false,
      };
    }
    return { cls: 'pass', label: `Healthy (${summary.success_rate_pct.toFixed(1)}%)`, ok: true };
  })();

  const checkTypes = useMemo(() => {
    const s = new Set(quarantine_sample.map((q) => q.check_name));
    return ['ALL', ...Array.from(s).sort()];
  }, [quarantine_sample]);

  const filteredQuarantine = useMemo(
    () =>
      quarantine_sample.filter(
        (q) => checkFilter === 'ALL' || q.check_name === checkFilter
      ),
    [quarantine_sample, checkFilter]
  );

  return (
    <div className="view-container">
      <div className="view-header-bar">
        <div className="view-title-group">
          <span className="view-title">Pipeline Health &amp; Data Quality Quarantine</span>
          <span className="view-code-badge">PIPE</span>
          <span className="view-subtitle">
            Medallion Lakehouse observability · Zero-cost batch lineage
          </span>
        </div>
      </div>

      {/* Medallion Lineage Strip */}
      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">End-to-End Medallion Data Architecture</span>
          <span className={`tag-pill ${statusPill.cls}`}>
            {statusPill.ok ? <CheckCircle2 size={10} /> : <AlertTriangle size={10} />} {statusPill.label}
          </span>
        </div>
        <div className="lineage-strip">
          <div className="lineage-node">
            <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontWeight: 700, fontSize: 11 }}>
              <Server size={12} /> 1. Ingestion Source
            </div>
            <div style={{ fontSize: 10.5, color: 'var(--text-secondary)' }}>
              {bundle.meta.data_mode === 'ohlcv_live'
                ? 'CafeF OHLCV (primary) · VNDirect cross-check & gap fill'
                : 'CafeF EOD API / Historical CSV Fallback'}
            </div>
            <div className="mono" style={{ fontSize: 10, color: 'var(--text-muted)' }}>
              {bundle.meta.total_tickers} tickers · {bundle.meta.date_range.trading_days}d
            </div>
          </div>

          <div className="lineage-arrow">
            <ArrowRight size={15} />
          </div>

          <div className="lineage-node">
            <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontWeight: 700, fontSize: 11 }}>
              <GitBranch size={12} /> 2. Orchestration
            </div>
            <div style={{ fontSize: 10.5, color: 'var(--text-secondary)' }}>
              GitHub Actions Cron (16:15 &amp; 07:30 ICT)
            </div>
            <div className="mono" style={{ fontSize: 10, color: 'var(--text-muted)' }}>
              Idempotent MERGE / UPSERT
            </div>
          </div>

          <div className="lineage-arrow">
            <ArrowRight size={15} />
          </div>

          <div className="lineage-node">
            <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontWeight: 700, fontSize: 11 }}>
              <Layers size={12} /> 3. Databricks Medallion
            </div>
            <div style={{ fontSize: 10.5, color: 'var(--text-secondary)' }}>
              Bronze Raw → Silver Validated → Gold Risk
            </div>
            <div className="mono" style={{ fontSize: 10, color: 'var(--text-muted)' }}>
              DQ Quarantine: {fmtInt(summary.total_quarantined)} rows
            </div>
          </div>

          <div className="lineage-arrow">
            <ArrowRight size={15} />
          </div>

          <div className="lineage-node">
            <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontWeight: 700, fontSize: 11 }}>
              <Database size={12} /> 4. Serving Layer
            </div>
            <div style={{ fontSize: 10.5, color: 'var(--text-secondary)' }}>
              Static JSON on Render · Supabase Postgres (Power BI)
            </div>
            <div className="mono" style={{ fontSize: 10, color: viewIsStale ? 'var(--warn)' : 'var(--text-muted)' }}>
              As of {bundle.meta.as_of_date} · {viewIsStale ? `STALE (expected ${expectedSession})` : 'FRESH'}
            </div>
          </div>
        </div>
      </div>

      {/* KPI Strip */}
      <div className="kpi-strip">
        <div className="kpi-card">
          <span className="kpi-label">Verified Step Success Rate</span>
          <span
            className={`kpi-value ${
              summary.success_rate_pct == null
                ? ''
                : allVerifiedOk
                  ? 'num-pos'
                  : 'num-neg'
            }`}
          >
            {summary.success_rate_pct == null ? 'unknown' : `${summary.success_rate_pct.toFixed(1)}%`}
          </span>
          <span className="kpi-sub">
            {runs.length} steps{unknownSteps > 0 ? ` · ${unknownSteps} unknown` : ''} · build{' '}
            {audit?.build_run_id || bundle.meta.build_run_id || 'unknown'}
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Avg Step Duration</span>
          <span className="kpi-value">
            {summary.avg_duration_s == null ? 'unknown' : `${summary.avg_duration_s.toFixed(2)}s`}
          </span>
          <span className="kpi-sub">Measured across steps with known runtime</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Total Rows Processed</span>
          <span className="kpi-value">{fmtInt(summary.total_rows_processed)}</span>
          <span className="kpi-sub">
            Audit: {audit?.available ? `${audit.source_file || 'audit.json'}` : 'unknown (no audit artifact)'}
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">DQ Rows Quarantined</span>
          <span className="kpi-value" style={{ color: summary.total_quarantined > 0 ? 'var(--warn)' : 'var(--pos)' }}>
            {fmtInt(summary.total_quarantined)}
          </span>
          <span className="kpi-sub">
            {summary.total_repaired != null
              ? `${fmtInt(summary.total_repaired)} repaired from fallback`
              : 'Isolated before Gold computation'}
          </span>
        </div>
      </div>

      {/* Pipeline Runs History */}
      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">Pipeline Execution History (pipeline_runs)</span>
          <span className="panel-meta">{runs.length} steps</span>
        </div>
        <div className="panel-body">
          <table className="k-table">
            <thead>
              <tr>
                <th>Run ID</th>
                <th>Date</th>
                <th>Step</th>
                <th className="right">Rows In</th>
                <th className="right">Rows Out</th>
                <th className="right">Quarantined</th>
                <th className="right">Duration (s)</th>
                <th className="center">Status</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => {
                const isUnknown = r.status.toLowerCase() === 'unknown';
                const pillClass = r.status === 'SUCCESS' ? 'pass' : 'fail';
                return (
                  <tr key={`${r.run_id}-${r.step}`}>
                    <td className="mono">{r.run_id || 'unknown'}</td>
                    <td className="mono">{r.date || 'unknown'}</td>
                    <td className="mono" style={{ fontWeight: 600 }}>{r.step}</td>
                    <td className="right mono">{r.rows_in == null ? 'unknown' : fmtInt(r.rows_in)}</td>
                    <td className="right mono">{r.rows_out == null ? 'unknown' : fmtInt(r.rows_out)}</td>
                    <td
                      className={`right mono ${
                        r.rows_quarantined != null && r.rows_quarantined > 0 ? 'num-neg' : 'num-flat'
                      }`}
                    >
                      {r.rows_quarantined == null ? 'unknown' : fmtInt(r.rows_quarantined)}
                    </td>
                    <td className="right mono">{r.duration_s == null ? 'unknown' : fmtNum(r.duration_s, 2)}</td>
                    <td className="center">
                      <span
                        className={`tag-pill ${pillClass}`}
                        style={
                          isUnknown
                            ? { background: 'rgba(148,163,184,0.16)', color: 'var(--text-secondary)', borderColor: 'var(--panel-border)' }
                            : undefined
                        }
                      >
                        {isUnknown ? 'unknown' : r.status}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* DQ Quarantine Inspector */}
      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">Data Quality Quarantine Inspector (dq_quarantine)</span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <select
              className="k-select"
              style={{ height: 21, fontSize: 10.5 }}
              value={checkFilter}
              onChange={(e) => setCheckFilter(e.target.value)}
            >
              {checkTypes.map((c) => (
                <option key={c} value={c}>
                  {c === 'ALL' ? 'All DQ Checks' : c}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="panel-body">
          <table className="k-table">
            <thead>
              <tr>
                <th>Source Table</th>
                <th>Record Key</th>
                <th>Failed Check Name</th>
                <th className="right">Observed Value</th>
                <th className="right">Run Date</th>
              </tr>
            </thead>
            <tbody>
              {filteredQuarantine.length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ textAlign: 'center', padding: 18, color: 'var(--text-muted)' }}>
                    Zero quarantined records for this filter.
                  </td>
                </tr>
              ) : (
                filteredQuarantine.map((q, idx) => (
                  <tr key={`${q.key}-${idx}`}>
                    <td className="mono" style={{ color: 'var(--text-secondary)' }}>{q.source_table}</td>
                    <td className="mono" style={{ fontWeight: 600 }}>{q.key}</td>
                    <td>
                      <span className="sev-badge sev-MEDIUM">{q.check_name}</span>
                    </td>
                    <td className="right mono num-neg">{q.observed_value}</td>
                    <td className="right mono">{q.run_date}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {bands && (
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Exchange Price-Band Audit (Silver DQ)</span>
            <span className="panel-meta">
              {bandPct
                ? Object.entries(bandPct)
                    .map(([ex, pct]) => `${ex} ±${pct}%`)
                    .join(' · ')
                : 'HOSE ±7% · HNX ±10%'}
            </span>
          </div>
          <div className="kpi-strip" style={{ padding: 8 }}>
            <div className="kpi-card">
              <span className="kpi-label">Band-Breach Sessions</span>
              <span className="kpi-value">{fmtInt(bands.band_breach_sessions)}</span>
              <span className="kpi-sub">|raw 1D move| above the exchange band</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Corporate Actions</span>
              <span className="kpi-value">{fmtInt(bands.corporate_action)}</span>
              <span className="kpi-sub">Explained by adj_close vs close</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Venue Band / Transfer</span>
              <span className="kpi-value">{fmtInt(bands.venue_band_or_transfer)}</span>
              <span className="kpi-sub">Listed on another exchange at the time</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Unadjusted Outliers</span>
              <span className="kpi-value" style={{ color: bands.unadjusted_outlier ? 'var(--warn)' : undefined }}>
                {fmtInt(bands.unadjusted_outlier)}
              </span>
              <span className="kpi-sub">Clipped at ±{fmtNum(bands.outlier_abs_pct, 1)}% for returns</span>
            </div>
          </div>
          {Object.keys(bands.transfer_tickers).length > 0 && (
            <div className="honest-note" style={{ borderTop: '1px solid var(--panel-border-subtle)', borderBottom: 'none' }}>
              <strong>Exchange-transfer tickers</strong> (sessions traded under another venue's band):{' '}
              {Object.entries(bands.transfer_tickers)
                .sort((x, y) => y[1] - x[1])
                .map(([tk, n]) => `${tk} ${n}`)
                .join(' · ')}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
