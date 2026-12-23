import React, { useMemo } from 'react';
import { ArrowUpRight } from 'lucide-react';
import type { DashboardBundle, ScorecardRow } from '../../types/market';
import { Bar, Button, Panel, Table, TierBadge, rowAction } from '../../components/ui';
import { minus } from '../../utils/display';
import { fmtScore } from '../../utils/format';

interface TopRiskPanelProps {
  bundle: DashboardBundle;
  phone: boolean;
  rows: number;
  /** Not enough width for exchange and sector. */
  narrow: boolean;
  maximized: boolean;
  onSelectTicker: (ticker: string) => void;
  onViewAll: () => void;
  frame: { editing: boolean; isMaximized: boolean; onToggleMaximize: (id: string) => void };
}

const ScoreBar: React.FC<{ r: ScorecardRow }> = ({ r }) => (
  <Bar value={r.risk_score} max={100} tier={r.risk_tier} label={`Risk score ${fmtScore(r.risk_score)} out of 100`} />
);

export const TopRiskPanel: React.FC<TopRiskPanelProps> = ({
  bundle, phone, rows, narrow, maximized, onSelectTicker, onViewAll, frame,
}) => {
  const top = useMemo(() => [...bundle.scorecard].sort((a, b) => b.risk_score - a.risk_score).slice(0, 10), [bundle.scorecard]);
  const shown = maximized ? top : top.slice(0, rows);
  const wide = maximized || !narrow;
  return (
    <Panel
      id="top_risk"
      title="Highest risk scores"
      level="supporting"
      autoHeight={phone}
      info={
        <>
          <p>The score runs from 0 to 100; higher is riskier. It ranks volatility, liquidity, floor sessions, drawdown and beta against the other tickers.</p>
          <p>The margin rate is what the scorecard suggests, not the approved policy. Low turnover puts a ticker in level E at any score.</p>
        </>
      }
      actions={<Button variant="link" iconEnd={<ArrowUpRight size={17} />} onClick={onViewAll}>Scorecard</Button>}
      maximizable={!phone}
      {...frame}
    >
      {phone ? (
        <ul className="list top-list">
          {shown.map((r) => (
            <li key={r.ticker}>
              <button type="button" onClick={() => onSelectTicker(r.ticker)}>
                <span className="ticker">{r.ticker}</span>
                <span>{fmtScore(r.risk_score)}</span>
                <ScoreBar r={r} />
                <TierBadge tier={r.risk_tier} size="m" />
                <span className="top-rate">{r.suggested_margin_ratio}%</span>
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <Table>
          <thead>
            <tr>
              <th>Ticker</th>
              {wide && <th>Exchange</th>}
              {wide && <th>Sector</th>}
              <th>Risk score</th>
              {maximized && <th className="num">5-session change</th>}
              <th>Risk level</th>
              <th>Margin rate</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.ticker} title={r.company_name} {...rowAction(() => onSelectTicker(r.ticker), `Open ${r.ticker}, ${r.company_name}`)}>
                <td className="ticker">{r.ticker}</td>
                {wide && <td>{r.exchange}</td>}
                {wide && <td>{r.sector}</td>}
                <td>
                  <span className="top-score">
                    <span>{fmtScore(r.risk_score)}</span>
                    <ScoreBar r={r} />
                  </span>
                </td>
                {maximized && (
                  <td className="num">{minus(`${r.score_change_5d > 0 ? '+' : ''}${fmtScore(r.score_change_5d)}`)}</td>
                )}
                <td><TierBadge tier={r.risk_tier} size="m" /></td>
                <td>{r.suggested_margin_ratio}%</td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Panel>
  );
};
