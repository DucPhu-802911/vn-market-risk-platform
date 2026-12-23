import React from 'react';
import type { ScorecardRow } from '../../types/market';
import { Bar, Panel, Table, TierBadge, rowAction } from '../../components/ui';
import { Signed } from './Signed';
import { fmtNum, fmtScore } from '../../utils/format';
import { plural } from '../../utils/display';
import { marginText } from './explain';

const Score: React.FC<{ row: ScorecardRow }> = ({ row }) => (
  <span className="sec-peer-score">
    <span>{fmtScore(row.risk_score)}</span>
    <Bar value={row.risk_score ?? 0} max={100} tier={row.risk_tier} label={`Risk score ${fmtScore(row.risk_score)} of 100`} />
  </span>
);

export const PeersPanel: React.FC<{ row: ScorecardRow; peers: ScorecardRow[]; phone: boolean; onSelect: (ticker: string) => void }> = ({ row, peers, phone, onSelect }) => (
  <Panel
    id="peers"
    title={`${row.sector} peers`}
    level="supporting"
    autoHeight
    maximizable={!phone}
    meta={`${plural(peers.length, 'stock')}, highest score first`}
  >
    {phone ? (
      <ul className="list sec-peers">
        {peers.map((p) => (
          <li key={p.ticker}>
            <button type="button" aria-current={p.ticker === row.ticker || undefined} onClick={() => onSelect(p.ticker)}>
              <span className="ticker">{p.ticker} <span className="exchange">{p.exchange}</span></span>
              <Score row={p} />
              <TierBadge tier={p.risk_tier} size="m" />
              <span className="sec-peer-detail">
                <span>{fmtNum(p.close, 2)} <Signed value={p.change_1d_pct} /></span>
                <span>volatility {fmtNum(p.vol_20d, 1)}%</span>
                <span>margin {marginText(p)}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    ) : (
      <Table>
        <thead>
          <tr>
            <th>Ticker</th><th>Exchange</th><th className="num">Close</th><th className="num">1 day</th><th className="num">Volatility (20D)</th>
            <th>Risk score</th><th className="mid">Risk level</th><th className="num">Margin</th>
          </tr>
        </thead>
        <tbody>
          {peers.map((p) => (
            <tr key={p.ticker} {...rowAction(() => onSelect(p.ticker), `Open ${p.ticker}`, p.ticker === row.ticker)}>
              <td className="ticker">{p.ticker}</td>
              <td>{p.exchange}</td>
              <td className="num">{fmtNum(p.close, 2)}</td>
              <td className="num"><Signed value={p.change_1d_pct} /></td>
              <td className="num">{fmtNum(p.vol_20d, 1)}%</td>
              <td><Score row={p} /></td>
              <td className="mid"><TierBadge tier={p.risk_tier} size="m" /></td>
              <td className="num">{marginText(p)}{p.regulatory_ineligible && <span className="exchange"> official</span>}</td>
            </tr>
          ))}
        </tbody>
      </Table>
    )}
  </Panel>
);
