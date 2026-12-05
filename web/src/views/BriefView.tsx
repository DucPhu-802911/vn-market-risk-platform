import React, { useState } from 'react';
import { CheckCircle2, Download, FileCode, FileText, ShieldAlert } from 'lucide-react';
import { DashboardBundle } from '../types/market';
import { SignedPct } from '../components/TickerBadges';
import { fmtNum } from '../utils/format';

interface BriefViewProps {
  bundle: DashboardBundle;
  onSelectTicker: (ticker: string) => void;
}

export const BriefView: React.FC<BriefViewProps> = ({ bundle, onSelectTicker }) => {
  const [selectedDate, setSelectedDate] = useState<string>(bundle.briefs[0]?.date || '');
  const [tab, setTab] = useState<'structured' | 'email'>('structured');

  const brief =
    bundle.briefs.find((b) => b.date === selectedDate) || bundle.briefs[0] || null;

  const handleDownloadHtml = () => {
    if (!brief) return;
    const blob = new Blob([brief.html], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `vn_morning_brief_${brief.date}.html`;
    a.click();
    URL.revokeObjectURL(url);
  };

  if (!brief) {
    return (
      <div className="view-container">
        <div className="panel">
          <div className="panel-body panel-body-pad">No Morning Market Briefs available.</div>
        </div>
      </div>
    );
  }

  return (
    <div className="view-container" style={{ height: '100%' }}>
      <div className="view-header-bar">
        <div className="view-title-group">
          <span className="view-title">Morning Market Brief Archive (07:30 ICT)</span>
          <span className="view-code-badge">BRF</span>
          <span className="view-subtitle">
            Deterministic Gold-layer dispatch with numeric anti-hallucination guard
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <div className="segmented">
            <button
              type="button"
              className={tab === 'structured' ? 'active' : ''}
              onClick={() => setTab('structured')}
            >
              <FileText size={11} style={{ marginRight: 4, verticalAlign: -1 }} />
              Structured Brief
            </button>
            <button
              type="button"
              className={tab === 'email' ? 'active' : ''}
              onClick={() => setTab('email')}
            >
              <FileCode size={11} style={{ marginRight: 4, verticalAlign: -1 }} />
              HTML Email Preview
            </button>
          </div>
          <button type="button" className="btn" onClick={handleDownloadHtml}>
            <Download size={12} /> Download HTML
          </button>
        </div>
      </div>

      <div className="grid-sidebar-split">
        {/* Left Date Archive List */}
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Dispatch Archive</span>
            <span className="panel-meta">{bundle.briefs.length} issues</span>
          </div>
          <div className="panel-body">
            {bundle.briefs.map((item) => {
              const active = item.date === brief.date;
              return (
                <div
                  key={item.date}
                  onClick={() => setSelectedDate(item.date)}
                  style={{
                    padding: '8px 10px',
                    borderBottom: '1px solid var(--panel-border-subtle)',
                    cursor: 'pointer',
                    background: active ? 'var(--row-selected)' : 'transparent',
                    borderLeft: active ? '3px solid var(--info)' : '3px solid transparent',
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      marginBottom: 3,
                    }}
                  >
                    <span className="mono" style={{ fontWeight: 700, fontSize: 11.5 }}>
                      {item.date}
                    </span>
                    <span className={`tag-pill ${item.status === 'FRESH' ? 'pass' : 'fail'}`}>
                      {item.status}
                    </span>
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--text-secondary)', lineHeight: 1.35 }}>
                    {item.headline}
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* Right Detail Reader */}
        <div className="panel">
          <div className="panel-header">
            <div className="panel-header-left">
              <span className="panel-title">{brief.date} · {brief.headline}</span>
            </div>
            <span
              className={`tag-pill ${brief.guarded_summary.guard_passed ? 'pass' : 'fail'}`}
            >
              {brief.guarded_summary.guard_passed ? (
                <CheckCircle2 size={10} />
              ) : (
                <ShieldAlert size={10} />
              )}
              Numeric Guard: {brief.guarded_summary.guard_passed ? 'PASS' : 'FAILED'}
            </span>
          </div>

          {tab === 'email' ? (
            <div className="panel-body" style={{ background: '#ffffff' }}>
              <iframe
                title={`Morning Brief Email ${brief.date}`}
                srcDoc={brief.html}
                sandbox="allow-same-origin"
                style={{
                  width: '100%',
                  height: '100%',
                  minHeight: 560,
                  border: 'none',
                  display: 'block',
                }}
              />
            </div>
          ) : (
            <div
              className="panel-body panel-body-pad"
              style={{ display: 'flex', flexDirection: 'column', gap: 12 }}
            >
              {/* Section 1: Guarded Executive Narrative */}
              <div
                style={{
                  padding: '10px 12px',
                  background: 'var(--panel-header-bg)',
                  border: '1px solid var(--panel-border)',
                  borderRadius: 3,
                }}
              >
                <div
                  style={{
                    fontSize: 10,
                    fontWeight: 700,
                    textTransform: 'uppercase',
                    letterSpacing: '0.05em',
                    color: 'var(--text-muted)',
                    marginBottom: 5,
                  }}
                >
                  Executive Market Summary (Guard-Verified)
                </div>
                <p style={{ fontSize: 12, lineHeight: 1.55, color: 'var(--text-primary)' }}>
                  {brief.guarded_summary.text}
                </p>

                <div
                  style={{
                    marginTop: 8,
                    paddingTop: 7,
                    borderTop: '1px solid var(--panel-border-subtle)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    flexWrap: 'wrap',
                    gap: 6,
                    fontSize: 10.5,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                    <span style={{ color: 'var(--text-muted)', fontWeight: 600 }}>
                      Verified Numeric Tokens ({brief.guarded_summary.checked_numbers.length}):
                    </span>
                    {brief.guarded_summary.checked_numbers.slice(0, 12).map((n, i) => (
                      <span key={`${n}-${i}`} className="tag-pill mono">
                        {n}
                      </span>
                    ))}
                  </div>
                  <span className="mono" style={{ color: 'var(--text-muted)' }}>
                    Rejected: {brief.guarded_summary.rejected_numbers.length}
                  </span>
                </div>
              </div>

              {/* Section 2 & 3: Indices & Breadth */}
              <div className="grid-2">
                <div className="panel">
                  <div className="panel-header">
                    <span className="panel-title">1. Market Indices Summary</span>
                  </div>
                  <table className="k-table">
                    <thead>
                      <tr>
                        <th>Index</th>
                        <th className="right">Close</th>
                        <th className="right">1D %</th>
                      </tr>
                    </thead>
                    <tbody>
                      {brief.indices_summary.map((ix) => (
                        <tr key={ix.code}>
                          <td className="mono" style={{ fontWeight: 600 }}>{ix.code}</td>
                          <td className="right mono">{fmtNum(ix.close, 2)}</td>
                          <td className="right">
                            <SignedPct value={ix.change_pct} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="panel">
                  <div className="panel-header">
                    <span className="panel-title">2. Market Breadth &amp; Limit Hits</span>
                  </div>
                  <div
                    className="panel-body-pad mono"
                    style={{
                      display: 'grid',
                      gridTemplateColumns: 'repeat(5, 1fr)',
                      gap: 6,
                      textAlign: 'center',
                    }}
                  >
                    <div>
                      <div style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>ADV</div>
                      <div className="num-pos" style={{ fontSize: 16, fontWeight: 700 }}>
                        {brief.breadth.advances}
                      </div>
                    </div>
                    <div>
                      <div style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>DEC</div>
                      <div className="num-neg" style={{ fontSize: 16, fontWeight: 700 }}>
                        {brief.breadth.declines}
                      </div>
                    </div>
                    <div>
                      <div style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>FLAT</div>
                      <div style={{ fontSize: 16, fontWeight: 700 }}>
                        {brief.breadth.unchanged}
                      </div>
                    </div>
                    <div>
                      <div style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>CEIL</div>
                      <div className="num-pos" style={{ fontSize: 16, fontWeight: 700 }}>
                        {brief.breadth.ceiling}
                      </div>
                    </div>
                    <div>
                      <div style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>FLOOR</div>
                      <div className="num-neg" style={{ fontSize: 16, fontWeight: 700 }}>
                        {brief.breadth.floor}
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              {/* Section 4 & 5: Top/Bottom Sectors & Top Turnover */}
              <div className="grid-2">
                <div className="panel">
                  <div className="panel-header">
                    <span className="panel-title">3. Leading &amp; Lagging ICB Sectors</span>
                  </div>
                  <table className="k-table">
                    <thead>
                      <tr>
                        <th>Bucket</th>
                        <th>Sector</th>
                        <th className="right">1D %</th>
                      </tr>
                    </thead>
                    <tbody>
                      {brief.top_sectors.map((s) => (
                        <tr key={`top-${s.sector}`}>
                          <td className="mono num-pos" style={{ fontSize: 10 }}>TOP</td>
                          <td style={{ fontWeight: 600 }}>{s.sector}</td>
                          <td className="right">
                            <SignedPct value={s.change_pct} />
                          </td>
                        </tr>
                      ))}
                      {brief.bottom_sectors.map((s) => (
                        <tr key={`bot-${s.sector}`}>
                          <td className="mono num-neg" style={{ fontSize: 10 }}>LAG</td>
                          <td style={{ fontWeight: 600 }}>{s.sector}</td>
                          <td className="right">
                            <SignedPct value={s.change_pct} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="panel">
                  <div className="panel-header">
                    <span className="panel-title">4. Top Liquidity / Turnover</span>
                  </div>
                  <table className="k-table">
                    <thead>
                      <tr>
                        <th>Ticker</th>
                        <th className="right">{bundle.meta.data_mode === 'ohlcv_live' ? 'Traded Value (Bn)' : 'Est. Value (Bn)'}</th>
                        <th className="right">1D %</th>
                      </tr>
                    </thead>
                    <tbody>
                      {brief.top_turnover.map((t) => (
                        <tr
                          key={t.ticker}
                          className="clickable"
                          onClick={() => onSelectTicker(t.ticker)}
                        >
                          <td className="ticker-sym">{t.ticker}</td>
                          <td className="right mono">{fmtNum(t.value_bn_vnd, 1)}</td>
                          <td className="right">
                            <SignedPct value={t.change_pct} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Section 6 & 7: Unusual Signals & Risk Alerts */}
              <div className="grid-2">
                <div className="panel">
                  <div className="panel-header">
                    <span className="panel-title">5. Unusual Price &amp; Volatility Signals</span>
                  </div>
                  <table className="k-table">
                    <thead>
                      <tr>
                        <th>Ticker</th>
                        <th>Signal</th>
                        <th>Detail</th>
                      </tr>
                    </thead>
                    <tbody>
                      {brief.unusual_signals.length === 0 ? (
                        <tr>
                          <td colSpan={3} style={{ color: 'var(--text-muted)' }}>
                            No unusual signals triggered.
                          </td>
                        </tr>
                      ) : (
                        brief.unusual_signals.map((u, idx) => (
                          <tr
                            key={`${u.ticker}-${idx}`}
                            className="clickable"
                            onClick={() => onSelectTicker(u.ticker)}
                          >
                            <td className="ticker-sym">{u.ticker}</td>
                            <td className="mono" style={{ fontSize: 10 }}>{u.signal}</td>
                            <td style={{ whiteSpace: 'normal', fontSize: 11 }}>{u.detail}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>

                <div className="panel">
                  <div className="panel-header">
                    <span className="panel-title">6. Margin Risk Alerts Triggered</span>
                  </div>
                  <table className="k-table">
                    <thead>
                      <tr>
                        <th>Ticker</th>
                        <th>Alert Type</th>
                        <th>Detail</th>
                      </tr>
                    </thead>
                    <tbody>
                      {brief.risk_alerts.length === 0 ? (
                        <tr>
                          <td colSpan={3} style={{ color: 'var(--text-muted)' }}>
                            No risk alerts in this issue.
                          </td>
                        </tr>
                      ) : (
                        brief.risk_alerts.map((r, idx) => (
                          <tr
                            key={`${r.ticker}-${idx}`}
                            className="clickable"
                            onClick={() => onSelectTicker(r.ticker)}
                          >
                            <td className="ticker-sym">{r.ticker}</td>
                            <td className="mono" style={{ fontSize: 10 }}>{r.alert_type}</td>
                            <td style={{ whiteSpace: 'normal', fontSize: 11 }}>{r.detail}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
