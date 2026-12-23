import React from 'react';
import { CircleCheck, Download, ShieldAlert } from 'lucide-react';
import type { DashboardBundle, MorningBrief } from '../types/market';
import { StaleNotice } from '../components/StaleNotice';
import { Button, PageHeader, Panel, Segmented, Select, SplitBar, StatStrip, StateBlock, StatusLabel, Table, Term, rowAction } from '../components/ui';
import { describeAlert } from '../utils/alertText';
import { fmtDate, fmtDay, minus, plural, readable } from '../utils/display';
import { fmtNum } from '../utils/format';
import { useQueryParam } from '../utils/route';
import { PHONE, useMediaQuery } from '../utils/useMediaQuery';
import { Signed } from './security/Signed';

const SIGNALS: Record<string, string> = {
  CEILING_LIMIT_HIT: 'Ceiling price',
  FLOOR_LIMIT_HIT: 'Floor price',
  VOLUME_SPIKE: 'Volume spike',
  '52W_LOW': '52-week low',
  '52W_HIGH': '52-week high',
};
const words = (code: string) => {
  const s = code.replace(/_/g, ' ').toLowerCase();
  return s.charAt(0).toUpperCase() + s.slice(1);
};

/**
 * `VN-Index +0.06% | Breadth 44/38 | 5 Risk Alerts` -> `VN-Index +0.06%, breadth 44/38`. The alert count is left out
 * because the brief counts only the alerts it lists; the panel says how many there were.
 */
const headline = (b: MorningBrief) =>
  minus(b.headline.split('|').map((s) => s.trim()).filter((s) => !/risk alert/i.test(s)).join(', ').replace(', Breadth', ', breadth'));

const Status: React.FC<{ status: string }> = ({ status }) =>
  status === 'FRESH' ? <StatusLabel tone="ok">Fresh</StatusLabel> : <StatusLabel tone="warn">{words(status)}</StatusLabel>;

export const BriefView: React.FC<{ bundle: DashboardBundle; onSelectTicker: (ticker: string) => void }> = ({ bundle, onSelectTicker }) => {
  const phone = useMediaQuery(PHONE);
  const { briefs } = bundle;
  const [date, setDate] = useQueryParam<string>('date', briefs[0]?.date ?? '');
  const [view, setView] = useQueryParam<'read' | 'email'>('view', 'read', ['read', 'email']);
  const brief = briefs.find((b) => b.date === date) ?? briefs[0];

  if (!brief) {
    return (
      <div className="screen">
        <PageHeader title="Morning Brief" />
        <section className="panel"><StateBlock kind="empty" title="No morning brief yet">The first one appears after the next 07:30 run.</StateBlock></section>
      </div>
    );
  }

  const download = () => {
    const url = URL.createObjectURL(new Blob([brief.html], { type: 'text/html;charset=utf-8' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = `vn_morning_brief_${brief.date}.html`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const { guarded_summary: summary, breadth } = brief;
  const { guard_passed: ok, checked_numbers: checked, rejected_numbers: rejected } = summary;
  const names = new Map(bundle.market_overview.indices.map((i) => [i.code, i.name]));
  // The brief keeps a short list. Older briefs do not say of how many: the feed knows the full count, except for its oldest session, which may be cut.
  const oldest = bundle.alerts.reduce((min, a) => (a.date < min ? a.date : min), brief.date);
  const inFeed = brief.date > oldest ? bundle.alerts.filter((a) => a.date === brief.date).length : 0;
  const total = brief.risk_alerts_total ?? inFeed;
  const listed = brief.risk_alerts.length;
  const alertMeta = total > listed ? `${listed} of ${total} that day` : plural(listed, 'alert');

  const box = (id: string, title: string, children: React.ReactNode, meta?: React.ReactNode) => (
    <div data-panel-id={id}><Panel id={id} title={title} level="supporting" autoHeight={phone} maximizable={!phone} meta={meta}>{children}</Panel></div>
  );

  return (
    <div className="screen brf">
      <PageHeader
        title="Morning Brief"
        actions={
          <>
            <Segmented label="Show as" value={view} onChange={setView} options={[{ value: 'read', label: 'Brief' }, { value: 'email', label: 'E-mail' }]} />
            <Button icon={<Download size={18} strokeWidth={1.8} />} onClick={download} aria-label="Download HTML">{phone ? 'HTML' : 'Download HTML'}</Button>
          </>
        }
      />
      <div className="screen-stack">
        <StaleNotice meta={bundle.meta} what="The newest brief uses prices" />
        <div className="brf-layout">
          {phone ? (
            <Select aria-label="Session" value={brief.date} onChange={(e) => setDate(e.target.value)}>
              {briefs.map((b) => <option key={b.date} value={b.date}>Session of {fmtDate(b.date)}</option>)}
            </Select>
          ) : (
            <nav className="panel brf-archive" aria-label="Earlier briefs">
              <h2>Sessions</h2>
              <ul className="list">
                {briefs.map((b) => (
                  <li key={b.date}>
                    <button type="button" aria-current={b.date === brief.date || undefined} onClick={() => setDate(b.date)}>
                      <b>{fmtDate(b.date)}</b>
                      {b.status !== 'FRESH' && <Status status={b.status} />}
                      <span>{headline(b)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </nav>
          )}

          {view === 'email' ? (
            <section className="panel brf-mail">
              <iframe title={`Morning brief e-mail, session of ${brief.date}`} srcDoc={brief.html} sandbox="allow-same-origin" />
            </section>
          ) : (
            <div className="screen-stack">
              <section className="panel brf-lead" data-level="primary" aria-labelledby="brf-title">
                <h2 id="brf-title">{headline(brief)}</h2>
                <p>{readable(summary.text)}</p>
                <div className="brf-guard">
                  <span className="muted">
                    Session of {fmtDate(brief.date)}
                    {brief.risk_alerts_total !== undefined && `, written ${fmtDay(brief.generated_at)} at ${brief.generated_at.slice(11, 16)} ICT`}
                  </span>
                  <Status status={brief.status} />
                  <Term
                    plain
                    tip={
                      <>
                        <p>{ok ? 'Every figure in this text was found in the source data.' : 'Some figures in this text were not found in the source data.'}</p>
                        <p>Checked: {minus(checked.join(', ')) || 'none'}.</p>
                        {rejected.length > 0 && <p>Not found: {minus(rejected.join(', '))}.</p>}
                      </>
                    }
                  >
                    <StatusLabel tone={ok ? 'ok' : 'danger'} icon={ok ? <CircleCheck size={16} /> : <ShieldAlert size={16} />}>
                      {ok ? `${plural(checked.length, 'figure')} checked` : `${rejected.length} of ${plural(checked.length, 'figure')} not verified`}
                    </StatusLabel>
                  </Term>
                </div>
              </section>

              <StatStrip label="Market breadth">
                <span className="brf-breadth">
                  Breadth
                  <SplitBar
                    parts={[
                      { value: breadth.advances, text: `${breadth.advances} up`, fill: 'up' },
                      { value: breadth.unchanged, text: `${breadth.unchanged} flat`, fill: 'flat' },
                      { value: breadth.declines, text: `${breadth.declines} down`, fill: 'down' },
                    ]}
                  />
                </span>
                <span>At ceiling <b>{breadth.ceiling}</b></span>
                <span>At floor <b>{breadth.floor}</b></span>
              </StatStrip>

              <div className="screen-pair">
                {box(
                  'brief_alerts',
                  'Risk alerts',
                  listed === 0 ? <StateBlock kind="empty" title="No risk alerts that day" /> : (
                    <ul className="list brf-list">
                      {brief.risk_alerts.map((r, i) => {
                        const v = describeAlert({ ticker: r.ticker, alert_type: r.alert_type, title: r.detail, severity: 'HIGH' });
                        return (
                          <li key={`${r.ticker}-${i}`}>
                            <button type="button" onClick={() => onSelectTicker(r.ticker)}>
                              <span className="ticker">{r.ticker}</span>
                              <span>{v.text}</span>
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  ),
                  alertMeta
                )}
                {box(
                  'brief_signals',
                  'Unusual moves',
                  brief.unusual_signals.length === 0 ? <StateBlock kind="empty" title="Nothing unusual that day" /> : (
                    <ul className="list brf-list">
                      {brief.unusual_signals.map((s, i) => (
                        <li key={`${s.ticker}-${i}`}>
                          <button type="button" onClick={() => onSelectTicker(s.ticker)}>
                            <span className="ticker">{s.ticker}</span>
                            <span>{SIGNALS[s.signal] ?? words(s.signal)}<small>{minus(s.detail)}</small></span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )
                )}
                {box(
                  'brief_indices',
                  'Indices',
                  <Table>
                    <thead><tr><th>Index</th><th className="num">Close</th><th className="num">1 day</th></tr></thead>
                    <tbody>
                      {brief.indices_summary.map((x) => (
                        <tr key={x.code}><td title={x.code}>{names.get(x.code) ?? x.code}</td><td className="num">{fmtNum(x.close, 2)}</td><td className="num"><Signed value={x.change_pct} /></td></tr>
                      ))}
                    </tbody>
                  </Table>,
                  fmtDay(brief.date)
                )}
                {box(
                  'brief_sectors',
                  'Best and weakest sectors',
                  <Table>
                    <thead><tr><th>Sector</th><th>Place</th><th className="num">1 day</th></tr></thead>
                    <tbody>
                      {[...brief.top_sectors.map((s) => ({ ...s, place: 'Best' })), ...brief.bottom_sectors.map((s) => ({ ...s, place: 'Weakest' }))].map((s) => (
                        <tr key={`${s.place}-${s.sector}`}><td>{s.sector}</td><td>{s.place}</td><td className="num"><Signed value={s.change_pct} /></td></tr>
                      ))}
                    </tbody>
                  </Table>
                )}
                {box(
                  'brief_turnover',
                  'Most traded',
                  <Table>
                    <thead>
                      <tr><th>Ticker</th><th className="num">{bundle.meta.data_mode === 'ohlcv_live' ? 'Value (bn VND)' : 'Estimated value (bn VND)'}</th><th className="num">1 day</th></tr>
                    </thead>
                    <tbody>
                      {brief.top_turnover.map((t) => (
                        <tr key={t.ticker} {...rowAction(() => onSelectTicker(t.ticker), `Open ${t.ticker}`)}>
                          <td className="ticker">{t.ticker}</td><td className="num">{fmtNum(t.value_bn_vnd, 1)}</td><td className="num"><Signed value={t.change_pct} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </Table>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
