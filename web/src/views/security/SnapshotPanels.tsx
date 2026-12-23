import React from 'react';
import type { DashboardBundle, LoanBookTicker, RiskAlert, ScorecardRow } from '../../types/market';
import { Bar, InfoTip, Panel, StateBlock, StatusLabel, Term, TierBadge } from '../../components/ui';
import { Signed } from './Signed';
import { fmtBn, fmtInt, fmtNum, fmtPct } from '../../utils/format';
import { fmtDate, fmtDay, minus, plural } from '../../utils/display';
import { Factor, SEVERITY, alertSentence, explainTier, marginText, tierText } from './explain';

const has = (v: number | null | undefined): v is number => typeof v === 'number' && !Number.isNaN(v);

export const Verdict: React.FC<{ row: ScorecardRow; factors: Factor[]; bundle: DashboardBundle }> = ({ row, factors, bundle }) => (
  <section className="panel sec-verdict" data-panel-id="verdict" aria-labelledby="sec-why">
    <div className="sec-why">
      <h2 id="sec-why">
        {row.risk_tier ? `Why is ${row.ticker} rated ${row.risk_tier}?` : `${row.ticker} is not rated`}
        {row.risk_tier && <TierBadge tier={row.risk_tier} size="l" />}
      </h2>
      <p>{explainTier(row, factors, bundle)}</p>
    </div>
    <dl className="sec-headline">
      <div>
        <dt>Risk score</dt>
        <dd><b>{fmtNum(row.risk_score, 2)}</b> {has(row.risk_score) && <span>/ 100</span>}</dd>
      </div>
      <div>
        <dt>
          Suggested margin
          <InfoTip label="About the suggested margin">
            The share of the stock’s value that may be lent. It follows from the risk level. Level E, 0%, also applies to a stock whose average turnover is below the
            lending minimum, whatever its score.
          </InfoTip>
        </dt>
        <dd>
          <b>{marginText(row)}</b>
          {row.regulatory_ineligible && <StatusLabel tone="danger">Officially non-marginable</StatusLabel>}
        </dd>
        {row.regulatory_ineligible && row.suggested_margin_ratio > 0 && (
          <dd className="sec-headline-note">The score alone would allow {row.suggested_margin_ratio}%.</dd>
        )}
      </div>
    </dl>
  </section>
);

const fmtRank = (pct: number | null) => (pct === null ? '—' : fmtNum(pct, Number.isInteger(pct) ? 0 : 1));

export const ScorePanel: React.FC<{ row: ScorecardRow; factors: Factor[]; bundle: DashboardBundle; phone: boolean }> = ({ row, factors, bundle, phone }) => {
  const max = Math.max(...factors.map((f) => f.weight)) * 100;
  const missing = factors.filter((f) => f.pct === null);
  const bar = (f: Factor) => f.points !== null && <Bar value={f.points} max={max} label={`${fmtNum(f.points, 2)} of ${fmtNum(max, 0)} points`} />;
  const name = (f: Factor) => <Term plain tip={f.meaning}>{f.label}</Term>;
  const weight = (f: Factor) => `${fmtNum(f.weight * 100, 0)}%`;
  return (
    <Panel
      id="score"
      title="What makes up the score"
      level="supporting"
      autoHeight
      maximizable={!phone}
      info={
        <>
          <p>
            Each factor is ranked from 0 to 100 against the {fmtInt(bundle.meta.total_tickers)} stocks covered. That percentile times the factor’s weight gives its points, and the points
            add up to the score.
          </p>
          <p>All bars share one scale: full length is {fmtNum(max, 0)} points, the largest weight. Point at a factor for its meaning.</p>
        </>
      }
    >
      <div className="sec-score">
        {phone ? (
          <ul className="sec-factors">
            {factors.map((f) => (
              <li key={f.key}>
                <span className="sec-factor-name">{name(f)}</span>
                <b>{fmtNum(f.points, 2)}</b>
                {bar(f)}
                <span className="sec-factor-detail">
                  <span>{f.observed}</span>
                  <span>{f.pct === null ? 'no rank' : `percentile ${fmtRank(f.pct)}`}</span>
                  <span>weight {weight(f)}</span>
                </span>
              </li>
            ))}
            <li className="sec-factor-total"><span>Composite risk score</span><b>{fmtNum(row.risk_score, 2)}</b></li>
          </ul>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Factor</th><th scope="col">Observed</th><th scope="col" className="mid">Percentile</th><th scope="col" className="mid">Weight</th>
                  <th scope="col" className="num">Points</th><th scope="col"><span className="sr-only">Share of the largest weight</span></th>
                </tr>
              </thead>
              <tbody>
                {factors.map((f) => (
                  <tr key={f.key}>
                    <td>{name(f)}</td>
                    <td>{f.observed}</td>
                    <td className="mid">{fmtRank(f.pct)}</td>
                    <td className="mid">{weight(f)}</td>
                    <td className="num">{fmtNum(f.points, 2)}</td>
                    <td>{bar(f) || <span className="muted">No data</span>}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr><th scope="row" colSpan={5}>Composite risk score</th><td className="num">{fmtNum(row.risk_score, 2)}</td></tr>
              </tfoot>
            </table>
          </div>
        )}
        <p className="sec-note">
          {missing.length > 0
            ? `No percentile for ${missing.map((f) => f.label).join(', ')}, ${has(row.risk_score) ? 'so the points shown do not add up to the score' : 'so there is no score'}.`
            : 'Higher percentiles mean higher risk relative to other stocks.'}
          {bundle.meta.data_mode === 'eod_close_proxy' && ' Turnover is estimated from closing prices (eod_close_proxy).'}
        </p>
      </div>
    </Panel>
  );
};

export const AlertsList: React.FC<{ alerts: RiskAlert[]; row: ScorecardRow; bundle: DashboardBundle; phone: boolean }> = ({ alerts, row, bundle, phone }) => (
  <Panel id="sec-alerts" title="Recent alerts" level="supporting" autoHeight={phone} maximizable={!phone}>
    {alerts.length === 0 ? (
      <StateBlock kind="empty" title={`No alerts for ${row.ticker}`}>
        It crossed no alert limit in the sessions kept here, up to {fmtDate(bundle.meta.as_of_date)}.
      </StateBlock>
    ) : (
      <ul className="sec-alerts">
        {alerts.map((a) => {
          const s = alertSentence(a);
          const sev = SEVERITY[a.severity] ?? { label: a.severity, tone: 'neutral' as const };
          return (
            <li key={a.id}>
              <time dateTime={a.date}>{fmtDay(a.date)}</time>
              <span>{s.text}{s.note && <span className="muted">, {s.note}</span>}</span>
              <StatusLabel tone={sev.tone}>{sev.label}</StatusLabel>
            </li>
          );
        })}
      </ul>
    )}
  </Panel>
);

const Figure: React.FC<{ label: string; tip?: string; children: React.ReactNode }> = ({ label, tip, children }) => (
  <div><dt>{tip ? <Term tip={tip}>{label}</Term> : label}</dt><dd>{children}</dd></div>
);

const high52 = (row: ScorecardRow) =>
  has(row.high_52w_pct) ? `${minus(fmtPct(row.high_52w_pct, 1))}${row.is_52w_high ? ', new high' : row.is_52w_low ? ', new low' : ''}` : '—';

/** Everything else the bundle knows about the stock. */
export const FiguresPanel: React.FC<{ row: ScorecardRow; loan: LoanBookTicker | null; bundle: DashboardBundle; phone: boolean }> = ({ row, loan, bundle, phone }) => (
  <Panel id="figures" title="Other figures" level="supporting" autoHeight maximizable={!phone}>
    <div className="sec-figures">
      <section>
        <h3>Score and returns</h3>
        <dl>
          <Figure label="Score 5 sessions ago">{fmtNum(row.prev_risk_score_5d, 2)}{tierText(row.prev_tier_5d)}</Figure>
          <Figure label="Change in score">{has(row.score_change_5d) ? minus(`${row.score_change_5d > 0 ? '+' : ''}${fmtNum(row.score_change_5d, 2)}`) : '—'}</Figure>
          <Figure label="5-day return"><Signed value={row.change_5d_pct} /></Figure>
          <Figure label="1-month return"><Signed value={row.change_1m_pct} digits={1} /></Figure>
        </dl>
      </section>
      <section>
        <h3>Trading</h3>
        <dl>
          <Figure label="Volume today" tip="Today’s volume divided by the average of the last 20 sessions.">{has(row.vol_ratio_20d) ? `${fmtNum(row.vol_ratio_20d, 2)}× average` : '—'}</Figure>
          <Figure label="From 52-week high">{high52(row)}</Figure>
          <Figure label="Days to liquidate" tip="Sessions needed to sell the model’s benchmark position while staying a small part of daily trading.">{fmtNum(row.days_to_liquidate, 2)}</Figure>
          <Figure label="Index group">{row.index_group?.replace(/_/g, ' ') ?? '—'}</Figure>
        </dl>
      </section>
      <section>
        <h3>Simulated loan book <StatusLabel tone="info">Synthetic, {plural(bundle.stress_test.book_summary.total_accounts, 'account')}</StatusLabel></h3>
        <dl>
          <Figure label="Accounts holding it">{fmtInt(loan?.accounts_holding)}</Figure>
          <Figure label="Collateral value">{loan ? `${fmtBn(loan.collateral_bn_vnd).slice(0, -1)} bn VND` : '—'}</Figure>
          <Figure label="Margin loans">{loan ? `${fmtBn(loan.loan_bn_vnd).slice(0, -1)} bn VND` : '—'}</Figure>
          <Figure label="Average loan to value" tip="Loans divided by the value of the collateral.">{loan ? `${fmtNum(loan.avg_ltv_pct, 1)}%` : '—'}</Figure>
        </dl>
      </section>
    </div>
  </Panel>
);
