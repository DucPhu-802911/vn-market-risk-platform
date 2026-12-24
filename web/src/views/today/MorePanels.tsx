import React, { useState } from 'react';
import { ArrowUpRight, CircleCheck, ShieldAlert } from 'lucide-react';
import type { DashboardBundle, FunctionCode, RiskTier } from '../../types/market';
import { Signed } from '../security/Signed';
import { Button, StateBlock, StatusLabel, Table, Term, TierBadge, rowAction } from '../../components/ui';
import { fmtBn, fmtInt, fmtNum, fmtPct, fmtScore, signClass } from '../../utils/format';
import { fmtDate, minus, plural, readable, writtenAt } from '../../utils/display';
import { scenarioLabel, scopeLabel, shockText } from '../../utils/stressText';

/** Panels that are off by default and can be added under Customize. */

const TIERS: RiskTier[] = ['A', 'B', 'C', 'D', 'E'];

export const IndicesPanel: React.FC<{ bundle: DashboardBundle; symbols: string[]; onToggleSymbol: (code: string) => void }> = ({
  bundle, symbols, onToggleSymbol,
}) => {
  const { indices, breadth } = bundle.market_overview;
  return (
    <>
      <Table>
        <thead>
          <tr><th><span className="sr-only">On chart</span></th><th>Index</th><th className="num">Last</th><th className="num">1 day</th><th className="num"><abbr title="Year to date">YTD</abbr></th></tr>
        </thead>
        <tbody>
          {indices.map((i) => {
            const has = Boolean(bundle.price_series[i.code]?.length);
            return (
              <tr key={i.code}>
                <td>
                  <input type="checkbox" className="plain-check" checked={symbols.includes(i.code)} disabled={!has} aria-label={`Show ${i.name} on the chart`} title={has ? undefined : 'No price history for this index'} onChange={() => onToggleSymbol(i.code)} />
                </td>
                <td title={i.code}>{i.name}{i.ended_on && `, ended ${fmtDate(i.ended_on)}`}</td>
                <td className="num">{fmtNum(i.close, 2)}</td>
                <td className="num"><Signed value={i.change_1d_pct} /></td>
                <td className="num"><Signed value={i.change_ytd_pct} /></td>
              </tr>
            );
          })}
        </tbody>
      </Table>
      <div className="more-foot">
        <span>Ceiling {breadth.ceiling_count}, floor {breadth.floor_count}, average risk {fmtScore(breadth.avg_risk_score)}</span>
        <span className="tier-counts">
          {TIERS.map((t) => <span key={t}><TierBadge tier={t} /> {breadth.tier_counts[t] ?? 0}</span>)}
        </span>
      </div>
    </>
  );
};

export const SectorsPanel: React.FC<{ bundle: DashboardBundle; onSector: (s: string) => void; onSelectTicker: (t: string) => void }> = ({
  bundle, onSector, onSelectTicker,
}) => (
  <Table>
    <thead>
      <tr><th>Sector</th><th className="num">1 day</th><th className="num">5 sessions</th><th className="num">Average risk</th><th className="num">Riskiest</th></tr>
    </thead>
    <tbody>
      {bundle.sectors.map((s) => (
        <tr key={s.sector} {...rowAction(() => onSector(s.sector), `Show ${s.sector} in the Scorecard`)}>
          <td>{s.sector} <span className="exchange">{s.ticker_count}</span></td>
          <td className="num"><Signed value={s.change_1d_pct} /></td>
          <td className="num"><Signed value={s.change_5d_pct} /></td>
          <td className="num">{fmtScore(s.avg_risk_score)}</td>
          <td className="num">
            <Button variant="link" onClick={(e) => { e.stopPropagation(); onSelectTicker(s.top_risk_ticker); }}>{s.top_risk_ticker}</Button>
          </td>
        </tr>
      ))}
    </tbody>
  </Table>
);

export const FactorPanel: React.FC<{ bundle: DashboardBundle; onSelectTicker: (t: string) => void }> = ({ bundle, onSelectTicker }) => {
  const { rows, cols, cells } = bundle.factor_heatmap;
  const [picked, setPicked] = useState<string | null>(null);
  const at = new Map(cells.map((c) => [`${c.row}|${c.col}`, c]));
  const active = picked ? at.get(picked) : null;
  return (
    <div className="factor">
      <div className="factor-grid">
        <span />
        {cols.map((c) => <span key={c} className="factor-head">{c}</span>)}
        {rows.map((r) => (
          <React.Fragment key={r}>
            <span className="factor-head">{r}</span>
            {cols.map((c) => {
              const key = `${r}|${c}`;
              const cell = at.get(key);
              return cell?.count ? (
                <button key={key} type="button" className="factor-cell" aria-pressed={picked === key} onClick={() => setPicked(picked === key ? null : key)}>
                  <b className={signClass(cell.avg_change_1d_pct)}>{minus(fmtPct(cell.avg_change_1d_pct))}</b>
                  <span>{plural(cell.count, 'ticker')}</span>
                  <span>Average risk {cell.avg_risk_score.toFixed(0)}</span>
                </button>
              ) : (
                <span key={key} className="factor-cell">No tickers</span>
              );
            })}
          </React.Fragment>
        ))}
      </div>
      {active && (
        <div className="factor-tickers">
          <span className="muted">{active.row}, {active.col}:</span>
          {active.tickers.map((t) => <Button key={t} variant="link" onClick={() => onSelectTicker(t)}>{t}</Button>)}
        </div>
      )}
    </div>
  );
};

export const StressPanel: React.FC<{ bundle: DashboardBundle; onOpenScenario: (id: string) => void }> = ({ bundle, onOpenScenario }) => {
  const { scenarios, book_summary: book } = bundle.stress_test;
  return (
    <>
      <Table>
        <thead>
          <tr>
            <th>Scenario</th>
            <th className="num"><Term tip="Accounts asked to add cash or collateral.">Calls</Term></th>
            <th className="num"><Term tip="Accounts whose shares would be sold by the broker.">Force-sells</Term></th>
            <th className="num"><Term tip="Loan value that the sale of collateral would not cover.">Shortfall</Term></th>
          </tr>
        </thead>
        <tbody>
          {scenarios.map((s) => (
            <tr key={s.id} {...rowAction(() => onOpenScenario(s.id), `Open Stress Test, ${scenarioLabel(s)}`)}>
              <td title={s.name}>{scenarioLabel(s)}<div className="exchange">{shockText(s.shock_pct)}{s.replay_window ? ' on average' : ''}, {scopeLabel(s.target_sector).toLowerCase()}{s.floor_lock_days > 0 && `, ${plural(s.floor_lock_days, 'session')} at the floor without buyers`}</div></td>
              <td className="num">{fmtInt(s.accounts_called)}</td>
              <td className="num">{fmtInt(s.accounts_force_sell)}</td>
              <td className="num">{fmtBn(s.shortfall_bn_vnd, 2)}</td>
            </tr>
          ))}
        </tbody>
      </Table>
      <div className="more-foot">
        <StatusLabel tone="warn" outline>Synthetic book, {fmtInt(book.total_accounts)} accounts</StatusLabel>
        <span>Loans {fmtBn(book.total_loan_bn_vnd)} VND, average LTV {book.avg_ltv_pct.toFixed(1)}%</span>
      </div>
    </>
  );
};

export const BriefPanel: React.FC<{ bundle: DashboardBundle; onNavigate: (fn: FunctionCode) => void }> = ({ bundle, onNavigate }) => {
  const b = bundle.briefs[0];
  if (!b) return <StateBlock kind="empty" title="No morning brief yet" />;
  const ok = b.guarded_summary.guard_passed;
  return (
    <div className="brief-card">
      <div className="more-line">
        <span className="muted">Session of {fmtDate(b.date)}, {writtenAt(b.generated_at)}</span>
        <Term plain tip={ok ? 'Every figure in this text was found in the source data.' : 'Some figures in this text were not found in the source data.'}>
          <StatusLabel tone={ok ? 'ok' : 'danger'} icon={ok ? <CircleCheck size={15} /> : <ShieldAlert size={15} />}>
            {ok ? 'Figures checked' : 'Figures not verified'}
          </StatusLabel>
        </Term>
      </div>
      <h3>{readable(b.headline)}</h3>
      <p>{readable(b.guarded_summary.text)}</p>
      <div className="more-line">
        <span>
          {b.top_sectors[0] && <>Best sector {b.top_sectors[0].sector} <Signed value={b.top_sectors[0].change_pct} digits={1} /></>}
          {b.bottom_sectors[0] && <>, weakest {b.bottom_sectors[0].sector} <Signed value={b.bottom_sectors[0].change_pct} digits={1} /></>}
        </span>
        <Button variant="link" iconEnd={<ArrowUpRight size={16} />} onClick={() => onNavigate('BRF')}>Full brief</Button>
      </div>
    </div>
  );
};
