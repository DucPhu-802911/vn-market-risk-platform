import React from 'react';
import type { BrokerMarginDebtBundle } from '../types/market';
import { fmtNum } from '../utils/format';
import { fmtDate, minus } from '../utils/display';
import { Bar, Table, rowAction } from './ui';

interface BrokerMarginPanelProps {
  data: BrokerMarginDebtBundle;
  scorecardTickers?: ReadonlySet<string>;
  onSelectTicker?: (ticker: string) => void;
}

/** Loan growth is neither good nor bad news, so it carries no colour. */
const signed = (val: number | null) => (val == null ? '—' : minus(`${val >= 0 ? '+' : ''}${fmtNum(val, 1)}%`));

export const BrokerMarginPanel: React.FC<BrokerMarginPanelProps> = ({ data, scorecardTickers, onSelectTicker }) => {
  const quarters = data.by_quarter.slice(-10);
  const max = Math.max(...quarters.map((q) => q.total_loans_tn_vnd), 1);
  const reported = data.reported_label || `${data.latest_broker_count}/${data.broker_count} brokers reported`;
  return (
    <div className="broker">
      <div>
        <h3>By quarter</h3>
        <Table>
          <thead>
            <tr>
              <th>Quarter</th><th className="num">Brokers</th><th className="num">Total (tn VND)</th><th><span className="sr-only">Size</span></th>
              <th className="num" title="Change from the quarter before, using only brokers that reported both quarters">Change (matched)</th>
            </tr>
          </thead>
          <tbody>
            {[...quarters].reverse().map((q) => (
              <tr key={q.quarter}>
                <td>{q.quarter}</td>
                <td className="num">{q.broker_count}/{q.total_brokers ?? data.broker_count}</td>
                <td className="num">{fmtNum(q.total_loans_tn_vnd, 2)}</td>
                <td className="broker-bar"><Bar value={q.total_loans_tn_vnd} max={max} label={`${fmtNum(q.total_loans_tn_vnd, 2)} trillion VND`} /></td>
                <td className="num">{signed(q.qoq_change_pct)}</td>
              </tr>
            ))}
          </tbody>
        </Table>
      </div>
      <div>
        <h3>By broker, {data.latest_quarter} ({reported})</h3>
        <div className="broker-scroll">
          <Table>
            <thead>
              <tr><th>Broker</th><th className="num">Loans (bn VND)</th><th className="num">Share</th><th className="num">1 quarter</th><th className="num">1 year</th></tr>
            </thead>
            <tbody>
              {data.per_broker_latest.map((b) => {
                const open = onSelectTicker && (!scorecardTickers || scorecardTickers.has(b.ticker));
                return (
                  <tr key={b.ticker} {...(open ? rowAction(() => onSelectTicker(b.ticker), `Open ${b.ticker}`) : {})}>
                    <td className="ticker">{b.ticker}</td>
                    <td className="num">{fmtNum(b.loans_bn_vnd, 1)}</td>
                    <td className="num">{fmtNum(b.share_pct, 1)}%</td>
                    <td className="num">{signed(b.qoq_change_pct)}</td>
                    <td className="num">{signed(b.yoy_change_pct)}</td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        </div>
      </div>
      <p className="broker-note">
        <span title={data.source_note}>Loans are margin loans plus cash advances on share sales, so margin lending alone is smaller.</span>{' '}
        Source: balance sheets of the brokers on Vietcap IQ, read {fmtDate(data.fetched_at)}.
      </p>
    </div>
  );
};
