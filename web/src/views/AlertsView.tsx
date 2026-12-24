import React, { useMemo } from 'react';
import { ChevronRight } from 'lucide-react';
import type { AlertSeverity, DashboardBundle, ExchangeFilter, RiskAlert } from '../types/market';
import { StaleNotice } from '../components/StaleNotice';
import { Button, PageHeader, Panel, SearchInput, Segmented, Select, StatStrip, StateBlock, StatusLabel, rowAction } from '../components/ui';
import { alertCount, alertRule, describeAlert } from '../utils/alertText';
import { fmtDate, foldText, plural } from '../utils/display';
import { useQueryParam } from '../utils/route';
import { PHONE, useMediaQuery } from '../utils/useMediaQuery';
import { SEVERITY } from './security/explain';

const TYPES: Record<string, string> = {
  TIER_DOWNGRADE: 'Lower suggested margin',
  FLOOR_STREAK: 'Floor closes in a row',
  HIGH_RISK_ENTRY: 'Entered high risk',
  SCORE_SPIKE_5D: 'Risk score jump',
  VOLUME_SPIKE: 'Volume spike',
};
const typeLabel = (type: string) => TYPES[type] ?? type.replace(/_/g, ' ').toLowerCase();
const LEVELS: AlertSeverity[] = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'];

export const AlertsView: React.FC<{ bundle: DashboardBundle; onSelectTicker: (ticker: string) => void }> = ({ bundle, onSelectTicker }) => {
  const phone = useMediaQuery(PHONE);
  const { alerts, scorecard } = bundle;
  const [query, setQuery] = useQueryParam<string>('q', '');
  const [type, setType] = useQueryParam<string>('type', 'ALL');
  const [severity, setSeverity] = useQueryParam<'ALL' | AlertSeverity>('severity', 'ALL', ['ALL', ...LEVELS]);
  const [exchange, setExchange] = useQueryParam<ExchangeFilter>('exchange', 'ALL', ['ALL', 'HOSE', 'HNX']);

  const exchangeOf = useMemo(() => new Map(scorecard.map((r) => [r.ticker, r.exchange])), [scorecard]);
  const types = useMemo(() => {
    const present = [...new Set(alerts.map((a) => a.alert_type))];
    const known = Object.keys(TYPES);
    return present.sort((a, b) => (known.indexOf(a) + 1 || 99) - (known.indexOf(b) + 1 || 99));
  }, [alerts]);

  const shown = useMemo(() => {
    const q = foldText(query.trim());
    return alerts.filter(
      (a) =>
        (exchange === 'ALL' || exchangeOf.get(a.ticker) === exchange) &&
        (type === 'ALL' || a.alert_type === type) &&
        (severity === 'ALL' || a.severity === severity) &&
        (!q || foldText(`${a.ticker} ${a.sector} ${a.title} ${typeLabel(a.alert_type)}`).includes(q))
    );
  }, [alerts, exchangeOf, exchange, type, severity, query]);

  const days = useMemo(() => {
    const by = new Map<string, RiskAlert[]>();
    shown.forEach((a) => by.set(a.date, [...(by.get(a.date) ?? []), a]));
    return [...by].sort(([a], [b]) => b.localeCompare(a));
  }, [shown]);

  const sessions = new Set(alerts.map((a) => a.date)).size;
  const cut = (bundle.alerts_total ?? 0) > alerts.length;
  const filtered = Boolean(query.trim()) || type !== 'ALL' || severity !== 'ALL' || exchange !== 'ALL';
  const clear = () => {
    setQuery('');
    setType('ALL');
    setSeverity('ALL');
    setExchange('ALL');
  };
  const count = (s: AlertSeverity) => shown.filter((a) => a.severity === s).length;
  const severityLabel = (s: string) => SEVERITY[s] ?? { label: s, tone: 'neutral' as const };

  return (
    <div className="screen alrt">
      <PageHeader title="Alerts" />
      <div className="screen-stack">
        <StaleNotice meta={bundle.meta} what="The alerts are" />

        <StatStrip label={filtered ? 'Alerts that match the filters' : 'All alerts'}>
          <span>{filtered ? 'Matching' : 'Alerts'} <b>{filtered ? `${shown.length} of ${alerts.length}` : alertCount(bundle)}</b></span>
          <span>Stocks <b>{new Set(shown.map((a) => a.ticker)).size}</b></span>
          {LEVELS.filter((s) => s !== 'LOW' || count(s) > 0).map((s) => (
            <span key={s}>{severityLabel(s).label} <b>{count(s)}</b></span>
          ))}
        </StatStrip>

        <div className="filters" role="search">
          <SearchInput label="Filter ticker, sector or alert" value={query} onChange={(e) => setQuery(e.target.value)} />
          <Select aria-label="Alert type" value={type} onChange={(e) => setType(e.target.value)}>
            <option value="ALL">All alert types</option>
            {types.map((t) => <option key={t} value={t}>{typeLabel(t)}</option>)}
          </Select>
          <Select aria-label="Severity" value={severity} onChange={(e) => setSeverity(e.target.value as AlertSeverity)}>
            <option value="ALL">All severities</option>
            {LEVELS.filter((s) => alerts.some((a) => a.severity === s)).map((s) => <option key={s} value={s}>{severityLabel(s).label}</option>)}
          </Select>
          {new Set(exchangeOf.values()).size > 1 && (
            <Segmented
              label="Exchange"
              value={exchange}
              onChange={setExchange}
              options={[{ value: 'ALL', label: 'Both' }, { value: 'HOSE', label: 'HOSE' }, { value: 'HNX', label: 'HNX' }]}
            />
          )}
          {filtered && <Button variant="link" onClick={clear}>Clear filters</Button>}
        </div>

        <div data-panel-id="alert_log">
          <Panel
            id="alert_log"
            title="By session"
            level="supporting"
            autoHeight
            maximizable={!phone}
            subtitle={cut ? `Newest ${alertCount(bundle)} alerts, ${plural(sessions, 'session')}` : `Last ${plural(sessions, 'session')} with alerts`}
            info={
              <>
                <p>Rules run on end-of-day data. A stock is compared with its own level five sessions earlier, so one change can appear on several days.</p>
                <p>A suggested margin comes from the Scorecard. The ratio that applies is decided on the Risk Desk, which can keep it higher or lower.</p>
                <p>Critical means the stock closed at its floor price repeatedly. High is a lower suggested margin or a move into high risk. Medium is worth watching.</p>
              </>
            }
          >
            {days.length === 0 ? (
              <StateBlock
                kind="empty"
                title={filtered ? 'No alerts match these filters' : 'No risk alerts'}
                action={filtered ? <Button size="s" onClick={clear}>Clear filters</Button> : undefined}
              >
                {filtered ? `${plural(alerts.length, 'alert')} in the last ${plural(sessions, 'session')}.` : `Nothing crossed an alert limit up to ${fmtDate(bundle.meta.as_of_date)}.`}
              </StateBlock>
            ) : phone ? (
              days.map(([date, list]) => (
                <section key={date} className="alrt-day">
                  <h3>{fmtDate(date)} <span>{plural(list.length, 'alert')}</span></h3>
                  <ul className="list">
                    {list.map((a) => {
                      const view = describeAlert(a);
                      const rule = alertRule(a, bundle);
                      return (
                        <li key={a.id}>
                          <button type="button" onClick={() => onSelectTicker(a.ticker)}>
                            <span className="alert-icon" data-tone={view.tone}>{view.icon}</span>
                            <span className="ticker">{a.ticker}</span>
                            <span className="alrt-what">{view.text}</span>
                            <ChevronRight size={20} strokeWidth={1.8} />
                            <span className="alrt-rule">{severityLabel(a.severity).label}. {rule.observed}, limit: {rule.limit.toLowerCase()}</span>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              ))
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr><th>Ticker</th><th>What happened</th><th>Measured</th><th>Limit</th><th>Severity</th><th className="alrt-sector">Sector</th><th><span className="sr-only">Open</span></th></tr>
                  </thead>
                  {days.map(([date, list]) => (
                    <tbody key={date}>
                      <tr className="table-group"><th colSpan={7} scope="rowgroup">{fmtDate(date)} <span>{plural(list.length, 'alert')}</span></th></tr>
                      {list.map((a) => {
                        const view = describeAlert(a);
                        const rule = alertRule(a, bundle);
                        const sev = severityLabel(a.severity);
                        return (
                          <tr key={a.id} {...rowAction(() => onSelectTicker(a.ticker), `Open ${a.ticker}: ${a.title}`)}>
                            <td>
                              <span className="alrt-name">
                                <span className="alert-icon" data-tone={view.tone}>{view.icon}</span>
                                <span className="ticker">{a.ticker}</span>
                                <span className="exchange">{exchangeOf.get(a.ticker)}</span>
                              </span>
                            </td>
                            <td>{view.text}{rule.level && <span className="muted">, {rule.level}</span>}</td>
                            <td>{rule.observed}</td>
                            <td>{rule.limit}</td>
                            <td><StatusLabel tone={sev.tone}>{sev.label}</StatusLabel></td>
                            <td className="alrt-sector">{a.sector}</td>
                            <td className="chevron"><ChevronRight size={20} strokeWidth={1.8} /></td>
                          </tr>
                        );
                      })}
                    </tbody>
                  ))}
                </table>
              </div>
            )}
          </Panel>
        </div>
      </div>
    </div>
  );
};
