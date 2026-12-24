import React, { useEffect, useMemo, useState } from 'react';
import { CircleCheck, Database, Layers, Server, Timer, TriangleAlert } from 'lucide-react';
import type { DashboardBundle, PipelineRun } from '../types/market';
import { useFreshness } from '../components/DataStatus';
import { StaleNotice } from '../components/StaleNotice';
import { PageHeader, Panel, Select, StatStrip, StateBlock, StatusLabel, Table, Term, Tone } from '../components/ui';
import { ScheduleHealth, fetchScheduleHealth } from '../utils/apiEngine';
import { fmtDate, minus, plural } from '../utils/display';
import { fmtInt, fmtNum } from '../utils/format';
import { useQueryParam } from '../utils/route';
import { PHONE, useMediaQuery } from '../utils/useMediaQuery';

const STEPS: Record<string, string> = {
  bronze_ingest: 'Collect prices',
  silver_transform: 'Check and repair',
  gold_build: 'Score every stock',
  stress_and_validation: 'Stress test and validation',
  morning_brief: 'Write the morning brief',
};
const CHECKS: Record<string, string> = { ohlc_envelope_violation: 'Open, high, low and close do not fit together' };
const spaced = (code: string) => {
  const s = code.replace(/_/g, ' ');
  return s.charAt(0).toUpperCase() + s.slice(1);
};
const known = (v: number | null | undefined, digits = 0) => (v == null ? 'Unknown' : digits ? fmtNum(v, digits) : fmtInt(v));

/** Row timestamps are UTC; the market and its readers are in Vietnam (UTC+7, no daylight saving). */
function vnTime(iso: string | undefined): string | null {
  const t = iso ? new Date(iso) : null;
  if (!t || Number.isNaN(t.getTime())) return null;
  const vn = new Date(t.getTime() + 7 * 3600_000).toISOString();
  return `${fmtDate(vn)}, ${vn.slice(11, 16)} ICT`;
}

function runTone(status: string): { label: string; tone: Tone } {
  switch (status.toUpperCase()) {
    case 'SUCCESS': return { label: 'Succeeded', tone: 'ok' };
    case 'FAILED': return { label: 'Failed', tone: 'danger' };
    case 'DEGRADED': return { label: 'Degraded', tone: 'warn' };
    case 'UNKNOWN': return { label: 'Unknown', tone: 'neutral' };
    default: return { label: spaced(status.toLowerCase()), tone: 'warn' };
  }
}

function overall(runs: PipelineRun[], rate: number | null, unknown: number, stale: boolean): { label: string; tone: Tone } {
  const failed = runs.filter((r) => r.status === 'FAILED').length;
  const degraded = runs.filter((r) => r.status === 'DEGRADED').length;
  if (failed) return { label: `${plural(failed, 'step')} failed`, tone: 'danger' };
  if (degraded) return { label: `${plural(degraded, 'step')} degraded`, tone: 'warn' };
  if (stale) return { label: 'Behind schedule', tone: 'warn' };
  if (rate == null) return { label: 'State unknown', tone: 'neutral' };
  if (unknown) return { label: `${plural(unknown, 'step')} not verified`, tone: 'warn' };
  if (rate < 100) return { label: `${rate.toFixed(1)}% of steps succeeded`, tone: 'warn' };
  return { label: 'All steps succeeded', tone: 'ok' };
}

const JOBS: Record<string, string> = {
  'daily_ingest.yml': 'Prices',
  'morning_brief.yml': 'Morning brief',
  'daily_phase1_heavy.yml': 'Full market',
  'desk_refresh.yml': 'Risk Desk refresh',
  'desk_sandbox_reset.yml': 'Demo reset',
};

/** Live check of the job starts. Nothing is shown until the API answers. */
const Starts: React.FC = () => {
  const [health, setHealth] = useState<ScheduleHealth | null>(null);
  useEffect(() => {
    let live = true;
    fetchScheduleHealth().then((h) => live && setHealth(h));
    return () => {
      live = false;
    };
  }, []);
  if (!health || health.status === 'unknown') return <span className="muted">GitHub Actions, started by Supabase</span>;
  const failed = health.workflows.filter((w) => w.ok !== true).length;
  const [label, tone]: [string, Tone] =
    health.status === 'ok' ? ['Last starts succeeded', 'ok'] : health.status === 'stale' ? ['Starts not checked recently', 'warn'] : [`${plural(failed, 'start')} failed`, 'danger'];
  return (
    <Term
      plain
      tip={
        <>
          {health.workflows.map((w) => <p key={w.workflow}>{JOBS[w.workflow] ?? w.workflow}: {w.ok === true ? 'started' : 'failed'} {vnTime(w.dispatched_at)}</p>)}
          {health.failures_7d != null && <p>{plural(health.failures_7d, 'failed start')} in 7 days.</p>}
        </>
      }
    >
      <StatusLabel tone={tone}>{label}</StatusLabel>
    </Term>
  );
};

export const PipelineView: React.FC<{ bundle: DashboardBundle }> = ({ bundle }) => {
  const phone = useMediaQuery(PHONE);
  const { stale } = useFreshness(bundle.meta);
  const { meta, pipeline } = bundle;
  const { runs, quarantine_sample: sample, summary, audit, band_anomalies: bands } = pipeline;
  const bandPct = bundle.stress_test.book_summary.price_bands_pct;
  const [check, setCheck] = useQueryParam<string>('check', 'ALL');

  const unknown = summary.unknown_steps ?? runs.filter((r) => r.status.toLowerCase() === 'unknown').length;
  const state = overall(runs, summary.success_rate_pct, unknown, stale);
  const checks = useMemo(() => [...new Set(sample.map((q) => q.check_name))].sort(), [sample]);
  const rows = sample.filter((q) => check === 'ALL' || q.check_name === check);
  const newest = summary.total_quarantined > sample.length ? `the newest ${sample.length} of ${fmtInt(summary.total_quarantined)}` : null;
  const shown = check === 'ALL' ? newest && `Showing ${newest}` : `${rows.length} of ${newest ?? sample.length} shown`;
  const collected = vnTime(audit?.last_incremental_ran_at_utc);
  const built = vnTime(meta.generated_at);

  const stages = [
    {
      icon: <Timer size={22} strokeWidth={1.7} />,
      name: 'Start on time',
      text: 'Monday to Friday: prices at 16:23 and 19:37 ICT, morning brief at 07:30 ICT.',
      fact: <Starts />,
    },
    {
      icon: <Server size={22} strokeWidth={1.7} />,
      name: 'Collect',
      text: meta.data_mode === 'ohlcv_live' ? 'Prices from CafeF, checked against VNDirect, which also fills gaps.' : 'Closing prices from CafeF or the saved history file.',
      fact: `${fmtInt(meta.total_tickers)} stocks, ${fmtInt(meta.date_range.trading_days)} sessions`,
    },
    {
      icon: <Layers size={22} strokeWidth={1.7} />,
      name: 'Check and score',
      text: 'Raw rows are kept, broken ones are set aside, then scores are computed.',
      fact: `${fmtInt(summary.total_quarantined)} rows set aside`,
    },
    {
      icon: <Database size={22} strokeWidth={1.7} />,
      name: 'Publish',
      text: 'A data file for this site and a Postgres copy for Power BI.',
      fact: `As of ${fmtDate(meta.as_of_date)}${stale ? ', stale' : ''}`,
    },
  ];

  return (
    <div className="screen pipe">
      <PageHeader title="Pipeline">
        <StatusLabel tone={state.tone} icon={state.tone === 'ok' ? <CircleCheck size={17} /> : <TriangleAlert size={17} />}>{state.label}</StatusLabel>
      </PageHeader>
      <div className="screen-stack">
        <StaleNotice meta={meta} what="The last published data is" />

        <section className="panel pipe-flow" aria-label="How the data gets here">
          <ol>
            {stages.map((s) => (
              <li key={s.name}>
                <h2>{s.icon} {s.name}</h2>
                <p>{s.text}</p>
                {typeof s.fact === 'string' ? <span className="muted">{s.fact}</span> : s.fact}
              </li>
            ))}
          </ol>
        </section>

        <StatStrip label="Latest run">
          <span>Steps succeeded <b>{summary.success_rate_pct == null ? 'Unknown' : `${summary.success_rate_pct.toFixed(1)}%`}</b></span>
          <span><Term plain tip="Rows kept after the checks. Rows set aside are not in this number.">Rows processed</Term> <b>{fmtInt(summary.total_rows_processed)}</b></span>
          <span>Set aside <b>{fmtInt(summary.total_quarantined)}</b>{!phone && summary.total_repaired != null && <span className="muted">{fmtInt(summary.total_repaired)} repaired</span>}</span>
          <span>Average step <b>{summary.avg_duration_s == null ? 'Unknown' : `${summary.avg_duration_s.toFixed(2)} s`}</b></span>
        </StatStrip>

        <div data-panel-id="pipe_runs">
          <Panel
            id="pipe_runs"
            title="Latest run, step by step"
            level="supporting"
            autoHeight
            maximizable={!phone}
            footer={
              <p className="muted">
                {collected && `Prices last collected ${collected}. `}
                {built && `Data file built ${built}. `}
                Build {audit?.build_run_id || meta.build_run_id || 'unknown'}. {audit?.available ? `Audit file: ${audit.source_file || 'audit.json'}.` : 'No audit file for this build.'}
              </p>
            }
          >
            {runs.length === 0 ? <StateBlock kind="empty" title="No steps recorded" /> : (
              <Table>
                <thead>
                  <tr>
                    <th>Step</th>{!phone && <><th>Session</th><th className="num">Rows in</th></>}<th className="num">Rows out</th>{!phone && <th className="num">Set aside</th>}{!phone && <th className="num">Seconds</th>}<th>Result</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((r) => {
                    const t = runTone(r.status);
                    return (
                      <tr key={`${r.run_id}-${r.step}`} title={`Run ${r.run_id || 'unknown'}`}>
                        <td>{STEPS[r.step] ?? spaced(r.step)}<span className="pipe-code">{r.step}</span></td>
                        {!phone && <><td>{r.date ? fmtDate(r.date) : 'Unknown'}</td><td className="num">{known(r.rows_in)}</td></>}
                        <td className="num">{known(r.rows_out)}</td>
                        {!phone && <td className="num">{known(r.rows_quarantined)}</td>}
                        {!phone && <td className="num">{known(r.duration_s, 2)}</td>}
                        <td><StatusLabel tone={t.tone}>{t.label}</StatusLabel></td>
                      </tr>
                    );
                  })}
                </tbody>
              </Table>
            )}
          </Panel>
        </div>

        <div data-panel-id="pipe_quarantine">
          <Panel
            id="pipe_quarantine"
            title="Rows set aside"
            level="supporting"
            autoHeight
            maximizable={!phone}
            subtitle={shown}
            info="Prices that failed a check. They are kept apart from the scores. A repaired row was replaced with the second source’s figures."
            actions={
              checks.length > 1 ? (
                <Select aria-label="Failed check" value={check} onChange={(e) => setCheck(e.target.value)}>
                  <option value="ALL">All checks</option>
                  {checks.map((c) => <option key={c} value={c}>{CHECKS[c] ?? spaced(c)}</option>)}
                </Select>
              ) : undefined
            }
          >
            {rows.length === 0 ? <StateBlock kind="empty" title="No rows set aside">Every row passed{check === 'ALL' ? ' the checks' : ' this check'}.</StateBlock> : phone ? (
              <ul className="pipe-rows">
                {rows.map((q, i) => {
                  const [symbol, day] = q.key.split('|');
                  return <li key={`${q.key}-${i}`}><b>{symbol}</b><span>{day ? fmtDate(day) : ''}</span><p>{CHECKS[q.check_name] ?? spaced(q.check_name)}</p><p className="muted">{minus(q.observed_value)}</p></li>;
                })}
              </ul>
            ) : (
              <div className="table-wrap pipe-scroll" tabIndex={0} role="region" aria-label="Rows set aside">
                <table className="table">
                  <thead><tr><th>Symbol</th><th>Session</th><th>Failed check</th><th>Value found</th><th>Outcome</th></tr></thead>
                  <tbody>
                    {rows.map((q, i) => {
                      const [symbol, day] = q.key.split('|');
                      return (
                        <tr key={`${q.key}-${i}`} title={`${q.source_table}, found ${fmtDate(q.run_date)}`}>
                          <td className="ticker">{symbol}</td>
                          <td className="nowrap">{day ? fmtDate(day) : '—'}</td>
                          <td title={q.check_name}>{CHECKS[q.check_name] ?? spaced(q.check_name)}</td>
                          <td>{minus(q.observed_value)}</td>
                          <td>{q.repaired_from_fallback === undefined ? '—' : q.repaired_from_fallback ? 'Repaired' : 'Left out'}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </div>

        {bands && (
          <div data-panel-id="pipe_bands">
            <Panel
              id="pipe_bands"
              title="Moves beyond the daily price limit"
              level="supporting"
              autoHeight
              maximizable={false}
              info="A stock cannot move more than its exchange’s limit in a day. A larger move needs an explanation before it may count in the scores."
              meta={(bandPct ? Object.entries(bandPct) : [['HOSE', 7], ['HNX', 10]]).map(([ex, pct]) => `${ex} ±${pct}%`).join(', ')}
            >
              <dl className="pipe-bands">
                <div><dt>Sessions beyond the limit</dt><dd>{fmtInt(bands.band_breach_sessions)}</dd></div>
                <div><dt>Dividends, splits and share issues</dt><dd>{fmtInt(bands.corporate_action)}</dd></div>
                <div>
                  <dt>
                    {Object.keys(bands.transfer_tickers).length ? (
                      <Term tip={Object.entries(bands.transfer_tickers).sort((a, b) => b[1] - a[1]).map(([t, n]) => `${t} ${n}`).join(', ')}>Listed on another exchange then</Term>
                    ) : 'Listed on another exchange then'}
                  </dt>
                  <dd>{fmtInt(bands.venue_band_or_transfer)}</dd>
                </div>
                <div><dt>Not explained, capped at ±{fmtNum(bands.outlier_abs_pct, 1)}%</dt><dd>{fmtInt(bands.unadjusted_outlier)}</dd></div>
              </dl>
            </Panel>
          </div>
        )}
      </div>
    </div>
  );
};
