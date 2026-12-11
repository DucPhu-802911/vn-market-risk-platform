import React from 'react';
import { BrokerMarginDebtBundle } from '../types/market';
import { fmtNum } from '../utils/format';

interface BrokerMarginPanelProps {
  data?: BrokerMarginDebtBundle | null;
  scorecardTickers?: ReadonlySet<string>;
  onSelectTicker?: (ticker: string) => void;
}

function fmtSigned(val: number | null): string {
  if (val == null) return '—';
  return `${val >= 0 ? '+' : ''}${fmtNum(val, 1)}%`;
}

export const BrokerMarginPanel: React.FC<BrokerMarginPanelProps> = ({
  data,
  scorecardTickers,
  onSelectTicker,
}) => {
  if (!data || !data.by_quarter.length) {
    return null;
  }

  const recentQuarters = data.by_quarter.slice(-10);
  const maxTn = Math.max(...recentQuarters.map((q) => q.total_loans_tn_vnd), 1);
  const reportedLabel =
    data.reported_label || `${data.latest_broker_count}/${data.broker_count} brokers reported`;

  return (
    <div className="panel">
      <div className="panel-header">
        <span className="panel-title">
          Listed VN Brokers — {data.metric_label || 'Loans (margin + advances)'}
        </span>
        <span className="panel-meta">
          {data.latest_quarter} · {fmtNum(data.latest_total_tn_vnd, 2)}T VND ({reportedLabel} · field {data.metric_field})
        </span>
      </div>

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))',
          gap: 10,
          padding: 8,
        }}
      >
        {/* System Total by Quarter */}
        <div>
          <div style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--text-secondary)', marginBottom: 4 }}>
            System Total by Quarter — Loans (margin + advances)
          </div>
          <table className="k-table">
            <thead>
              <tr>
                <th>Quarter</th>
                <th className="right">Brokers</th>
                <th className="right">Total (Tn VND)</th>
                <th>Scale</th>
                <th className="right" title="Quarter-over-quarter change computed on matched brokers present in both quarters">
                  QoQ % (matched)
                </th>
              </tr>
            </thead>
            <tbody>
              {[...recentQuarters].reverse().map((q) => {
                const barPct = Math.max(4, Math.round((q.total_loans_tn_vnd / maxTn) * 100));
                const totalBrokers = q.total_brokers ?? data.broker_count;
                return (
                  <tr key={q.quarter}>
                    <td className="mono" style={{ fontWeight: 600 }}>{q.quarter}</td>
                    <td className="right mono">
                      {q.broker_count}/{totalBrokers}
                    </td>
                    <td className="right mono" style={{ fontWeight: 600 }}>
                      {fmtNum(q.total_loans_tn_vnd, 2)}T
                    </td>
                    <td style={{ width: 90 }}>
                      <div
                        style={{
                          height: 7,
                          width: `${barPct}%`,
                          background: 'var(--accent, #3b82f6)',
                          borderRadius: 1,
                          opacity: 0.78,
                        }}
                      />
                    </td>
                    <td
                      className={`right mono ${
                        q.qoq_change_pct == null
                          ? 'num-flat'
                          : q.qoq_change_pct > 0
                            ? 'num-pos'
                            : q.qoq_change_pct < 0
                              ? 'num-neg'
                              : 'num-flat'
                      }`}
                    >
                      {fmtSigned(q.qoq_change_pct)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* Per-Broker Latest Quarter Table */}
        <div>
          <div style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--text-secondary)', marginBottom: 4 }}>
            Per-Broker Breakdown ({data.latest_quarter} · {reportedLabel})
          </div>
          <div style={{ maxHeight: 280, overflowY: 'auto' }}>
            <table className="k-table">
              <thead>
                <tr>
                  <th>Broker</th>
                  <th className="right">Loans (Bn VND)</th>
                  <th className="right">Share</th>
                  <th className="right">QoQ %</th>
                  <th className="right">YoY %</th>
                </tr>
              </thead>
              <tbody>
                {data.per_broker_latest.map((b) => {
                  const canJump = Boolean(onSelectTicker && (!scorecardTickers || scorecardTickers.has(b.ticker)));
                  return (
                    <tr
                      key={b.ticker}
                      className={canJump ? 'clickable' : undefined}
                      onClick={() => {
                        if (canJump && onSelectTicker) onSelectTicker(b.ticker);
                      }}
                    >
                      <td className="mono" style={{ fontWeight: 700 }}>{b.ticker}</td>
                      <td className="right mono" style={{ fontWeight: 600 }}>
                        {fmtNum(b.loans_bn_vnd, 1)}
                      </td>
                      <td className="right mono">{fmtNum(b.share_pct, 1)}%</td>
                      <td
                        className={`right mono ${
                          b.qoq_change_pct == null
                            ? 'num-flat'
                            : b.qoq_change_pct > 0
                              ? 'num-pos'
                              : b.qoq_change_pct < 0
                                ? 'num-neg'
                                : 'num-flat'
                        }`}
                      >
                        {fmtSigned(b.qoq_change_pct)}
                      </td>
                      <td
                        className={`right mono ${
                          b.yoy_change_pct == null
                            ? 'num-flat'
                            : b.yoy_change_pct > 0
                              ? 'num-pos'
                              : b.yoy_change_pct < 0
                                ? 'num-neg'
                                : 'num-flat'
                        }`}
                      >
                        {fmtSigned(b.yoy_change_pct)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="honest-note" style={{ borderTop: '1px solid var(--panel-border-subtle)', borderBottom: 'none' }}>
        <strong>Loans (margin + advances):</strong> {data.source_note} Fetched {data.fetched_at}.
      </div>
    </div>
  );
};
