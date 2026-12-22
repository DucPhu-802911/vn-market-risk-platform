import React, { useMemo, useState } from 'react';
import { ArrowUpRight, Search } from 'lucide-react';
import { AlertSeverity, DashboardBundle, ExchangeFilter } from '../types/market';
import { SeverityBadge } from '../components/TickerBadges';
import { fmtNum } from '../utils/format';

interface AlertsViewProps {
  bundle: DashboardBundle;
  onSelectTicker: (ticker: string) => void;
}

// Preferred display order; any other type present in the bundle is appended.
const ALERT_TYPE_ORDER = ['TIER_DOWNGRADE', 'FLOOR_STREAK', 'SCORE_SPIKE_5D', 'VOLUME_SPIKE', 'HIGH_RISK_ENTRY'];
const SEVERITIES: ('ALL' | AlertSeverity)[] = ['ALL', 'CRITICAL', 'HIGH', 'MEDIUM'];

export const AlertsView: React.FC<AlertsViewProps> = ({ bundle, onSelectTicker }) => {
  const [typeFilter, setTypeFilter] = useState<string>('ALL');
  const [sevFilter, setSevFilter] = useState<'ALL' | AlertSeverity>('ALL');
  const [query, setQuery] = useState('');
  const [exchangeFilter, setExchangeFilter] = useState<ExchangeFilter>('ALL');

  const exchangeByTicker = useMemo(
    () => new Map(bundle.scorecard.map((r) => [r.ticker, r.exchange])),
    [bundle.scorecard]
  );
  const hasMultiExchange = new Set(bundle.scorecard.map((r) => r.exchange)).size > 1;

  const alertTypes = useMemo(() => {
    const present = new Set(bundle.alerts.map((a) => a.alert_type));
    const ordered = ALERT_TYPE_ORDER.filter((t) => present.has(t));
    const extra = Array.from(present).filter((t) => !ALERT_TYPE_ORDER.includes(t)).sort();
    return ['ALL', ...ordered, ...extra];
  }, [bundle.alerts]);

  const counts = useMemo(() => {
    const c = { total: bundle.alerts.length, CRITICAL: 0, HIGH: 0, MEDIUM: 0, tickers: new Set<string>() };
    bundle.alerts.forEach((a) => {
      c.tickers.add(a.ticker);
      if (a.severity === 'CRITICAL') c.CRITICAL += 1;
      if (a.severity === 'HIGH') c.HIGH += 1;
      if (a.severity === 'MEDIUM') c.MEDIUM += 1;
    });
    return c;
  }, [bundle.alerts]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return bundle.alerts.filter((a) => {
      if (exchangeFilter !== 'ALL' && exchangeByTicker.get(a.ticker) !== exchangeFilter) return false;
      if (typeFilter !== 'ALL' && a.alert_type !== typeFilter) return false;
      if (sevFilter !== 'ALL' && a.severity !== sevFilter) return false;
      if (q) {
        const hay = `${a.ticker} ${a.sector} ${a.title} ${a.alert_type}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [bundle.alerts, typeFilter, sevFilter, query, exchangeFilter, exchangeByTicker]);

  return (
    <div className="view-container">
      <div className="view-header-bar">
        <div className="view-title-group">
          <span className="view-title">Risk Alerts Center</span>
          <span className="view-code-badge">ALRT</span>
          <span className="view-subtitle">
            Automated EOD margin risk triggers · As of {bundle.meta.as_of_date}
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <div style={{ position: 'relative' }}>
            <Search
              size={12}
              style={{
                position: 'absolute',
                left: 7,
                top: '50%',
                transform: 'translateY(-50%)',
                color: 'var(--text-muted)',
              }}
            />
            <input
              type="text"
              className="k-input"
              style={{ paddingLeft: 24, width: 170 }}
              placeholder="Search ticker or alert..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>

          {hasMultiExchange && (
            <div className="segmented" role="group" aria-label="Exchange filter">
              {(['ALL', 'HOSE', 'HNX'] as ExchangeFilter[]).map((ex) => (
                <button
                  key={ex}
                  type="button"
                  className={exchangeFilter === ex ? 'active' : ''}
                  aria-pressed={exchangeFilter === ex}
                  onClick={() => setExchangeFilter(ex)}
                >
                  {ex === 'ALL' ? 'All Exchanges' : ex}
                </button>
              ))}
            </div>
          )}

          <div className="segmented">
            {SEVERITIES.map((s) => (
              <button
                key={s}
                type="button"
                className={sevFilter === s ? 'active' : ''}
                onClick={() => setSevFilter(s)}
              >
                {s}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="kpi-strip">
        <div className="kpi-card">
          <span className="kpi-label">Active Alerts</span>
          <span className="kpi-value">{counts.total}</span>
          <span className="kpi-sub">{counts.tickers.size} unique securities</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Critical</span>
          <span className="kpi-value num-neg">{counts.CRITICAL}</span>
          <span className="kpi-sub">Immediate margin action</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">High Severity</span>
          <span className="kpi-value" style={{ color: 'var(--change)' }}>{counts.HIGH}</span>
          <span className="kpi-sub">Tier downgrade / spike</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Medium Severity</span>
          <span className="kpi-value" style={{ color: 'var(--warn)' }}>{counts.MEDIUM}</span>
          <span className="kpi-sub">Watchlist monitoring</span>
        </div>
      </div>

      <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
        {alertTypes.map((t) => (
          <button
            key={t}
            type="button"
            className={`btn btn-xs ${typeFilter === t ? 'active' : ''}`}
            onClick={() => setTypeFilter(t)}
          >
            {t === 'ALL' ? 'All Alert Types' : t.replace(/_/g, ' ')}
          </button>
        ))}
      </div>

      <div className="panel" style={{ flex: 1 }}>
        <div className="panel-body">
          <table className="k-table">
            <thead>
              <tr>
                <th>Date</th>
                <th>Severity</th>
                <th>Type</th>
                <th>Ticker</th>
                <th>Sector</th>
                <th>Alert Detail</th>
                <th className="right">Observed</th>
                <th className="right">Threshold</th>
                <th className="right">Inspect</th>
              </tr>
            </thead>
            <tbody>
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={9} style={{ textAlign: 'center', padding: 20, color: 'var(--text-muted)' }}>
                    No alerts match current filters.
                  </td>
                </tr>
              ) : (
                filtered.map((al) => (
                  <tr
                    key={al.id}
                    className="clickable"
                    onClick={() => onSelectTicker(al.ticker)}
                  >
                    <td className="mono">{al.date}</td>
                    <td>
                      <SeverityBadge severity={al.severity} />
                    </td>
                    <td className="mono" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                      {al.alert_type}
                    </td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      <span className="ticker-sym">{al.ticker}</span>{' '}
                      {exchangeByTicker.get(al.ticker) && (
                        <span className="exch-tag">{exchangeByTicker.get(al.ticker)}</span>
                      )}
                    </td>
                    <td style={{ color: 'var(--text-secondary)' }}>{al.sector}</td>
                    <td style={{ fontWeight: 500 }}>{al.title}</td>
                    <td className="right mono" style={{ fontWeight: 600 }}>
                      {fmtNum(al.value, 1)}
                    </td>
                    <td className="right mono" style={{ color: 'var(--text-muted)' }}>
                      {fmtNum(al.threshold, 1)}
                    </td>
                    <td className="right">
                      <span className="btn-link">
                        SEC <ArrowUpRight size={11} />
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
