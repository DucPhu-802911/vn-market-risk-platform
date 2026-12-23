import React, { useState } from 'react';
import type { LoanBookTicker } from '../../types/market';
import { Button, Panel, rowAction, Table, Term, TierBadge } from '../../components/ui';
import { plural } from '../../utils/display';
import { fmtInt, fmtNum } from '../../utils/format';
import { OfficialLabel } from './TopImpactedPanel';

const FIRST = 10;

/** The whole synthetic book by stock, before any shock. */
export const LoanBookPanel: React.FC<{
  rows: LoanBookTicker[];
  official: ReadonlySet<string>;
  onSelectTicker: (ticker: string) => void;
}> = ({ rows, official, onSelectTicker }) => {
  const [all, setAll] = useState(false);
  const held = rows.filter((r) => r.accounts_holding > 0);
  const unused = rows.filter((r) => r.accounts_holding === 0);
  const barred = rows.filter((r) => official.has(r.ticker));
  const tickers = (list: LoanBookTicker[]) =>
    list.map((r) => <Button key={r.ticker} variant="link" onClick={() => onSelectTicker(r.ticker)}>{r.ticker}</Button>);
  const shown = all ? held : held.slice(0, FIRST);
  return (
    <div data-panel-id="stress_book">
      <Panel
        id="stress_book"
        title="Synthetic loan book by stock"
        level="supporting"
        autoHeight
        subtitle={`${fmtInt(held.length)} of ${plural(rows.length, 'stock')} held`}
        info="The book before any shock. Loan / ADTV compares the loan with one average day of trading over 20 sessions; above 1 the loan is larger than a full day of trading."
        footer={
          <div className="stress-book-foot">
            {held.length > FIRST && (
              <Button variant="link" aria-expanded={all} onClick={() => setAll((a) => !a)}>
                {all ? `Show the largest ${FIRST}` : `Show all ${fmtInt(held.length)} stocks`}
              </Button>
            )}
            {all && unused.length > 0 && (
              <p>No loans in this book: {tickers(unused)}</p>
            )}
            {barred.length > 0 && <p>On an exchange's official non-marginable list: {tickers(barred)}</p>}
          </div>
        }
      >
        <Table className="table stacked">
          <thead>
            <tr>
              <th>Ticker</th><th>Sector</th><th className="mid">Risk level</th><th className="num">Accounts</th>
              <th className="num">Collateral (bn VND)</th><th className="num">Loan (bn VND)</th><th className="num">Average LTV</th>
              <th className="num"><Term plain tip="Average daily traded value over the last 20 sessions.">ADTV (bn VND)</Term></th>
              <th className="num">Loan / ADTV</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => {
              const ratio = r.adtv_20d_bn_vnd > 0 ? r.loan_bn_vnd / r.adtv_20d_bn_vnd : null;
              return (
                <tr key={r.ticker} {...rowAction(() => onSelectTicker(r.ticker), `Open ${r.ticker}`)}>
                  <td><span className="ticker">{r.ticker}</span> <span className="exchange">{r.exchange}</span> {official.has(r.ticker) && <OfficialLabel />}</td>
                  <td data-label="Sector">{r.sector}</td>
                  <td className="mid" data-label="Risk level"><TierBadge tier={r.risk_tier} /></td>
                  <td className="num" data-label="Accounts">{fmtInt(r.accounts_holding)}</td>
                  <td className="num" data-label="Collateral (bn VND)">{fmtNum(r.collateral_bn_vnd, 1)}</td>
                  <td className="num" data-label="Loan (bn VND)">{fmtNum(r.loan_bn_vnd, 1)}</td>
                  <td className="num" data-label="Average LTV">{fmtNum(r.avg_ltv_pct, 1)}%</td>
                  <td className="num" data-label="ADTV (bn VND)">{fmtNum(r.adtv_20d_bn_vnd, 1)}</td>
                  <td className="num" data-label="Loan / ADTV">{ratio == null ? '—' : ratio > 1 ? <b>{fmtNum(ratio, 2)}x</b> : `${fmtNum(ratio, 2)}x`}</td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      </Panel>
    </div>
  );
};
