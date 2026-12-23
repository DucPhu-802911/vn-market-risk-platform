import React from 'react';
import type { StressScenario } from '../../types/market';
import { Bar, Panel, rowAction, StateBlock, StatusLabel, Table, Term } from '../../components/ui';
import { fmtInt, fmtNum } from '../../utils/format';

export const OfficialLabel: React.FC = () => (
  <StatusLabel tone="danger">Officially non-marginable</StatusLabel>
);

export const TopImpactedPanel: React.FC<{
  items: StressScenario['top_impacted_tickers'];
  isEstimate: boolean;
  callLtv: number;
  official: ReadonlySet<string>;
  onSelectTicker: (ticker: string) => void;
}> = ({ items, isEstimate, callLtv, official, onSelectTicker }) => {
  const max = Math.max(...items.map((t) => t.loan_exposure_bn_vnd), 0.01);
  return (
    <div data-panel-id="stress_tickers">
      <Panel
        id="stress_tickers"
        title="Most affected stocks"
        level="supporting"
        autoHeight
        info="Stocks held by accounts that get a margin call or a force-sell, by shortfall and then by loan. Bars are measured against the largest loan in this list."
        meta={isEstimate ? <StatusLabel tone="info">Estimate</StatusLabel> : undefined}
      >
        {items.length === 0 ? (
          <StateBlock kind="empty" title="No account reaches a margin call">Every account stays below {callLtv}% LTV with these settings.</StateBlock>
        ) : (
          <Table className="table stacked">
            <thead>
              <tr>
                <th>Ticker</th>
                <th className="num">Accounts</th>
                <th className="num">
                  <Term plain tip="Loans of the accounts called or force-sold, split between their stocks by collateral value. It is not the amount force-sold.">
                    Loan in called accounts (bn VND)
                  </Term>
                </th>
                <th><span className="sr-only">Size</span></th>
                <th className="num">Shortfall (bn VND)</th>
              </tr>
            </thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.ticker} {...rowAction(() => onSelectTicker(t.ticker), `Open ${t.ticker}`)}>
                  <td><span className="ticker">{t.ticker}</span> {official.has(t.ticker) && <OfficialLabel />}</td>
                  <td className="num" data-label="Accounts">{fmtInt(t.accounts_hit)}</td>
                  <td className="num" data-label="Loan in called accounts (bn VND)">{fmtNum(t.loan_exposure_bn_vnd, 2)}</td>
                  <td className="stress-size"><Bar value={t.loan_exposure_bn_vnd} max={max} label={`${fmtNum(t.loan_exposure_bn_vnd, 2)} bn VND`} /></td>
                  <td className="num" data-label="Shortfall (bn VND)">{fmtNum(t.shortfall_bn_vnd, 2)}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Panel>
    </div>
  );
};
