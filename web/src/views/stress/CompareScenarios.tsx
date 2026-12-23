import React from 'react';
import type { StressScenario } from '../../types/market';
import { Choice, Panel, Table, Term } from '../../components/ui';
import { fmtInt, fmtNum } from '../../utils/format';
import { scenarioLabel, shockText } from '../../utils/stressText';

export const CompareScenarios: React.FC<{
  scenarios: StressScenario[];
  /** `null` while the settings differ from every preset. */
  selectedId: string | null;
  callLtv: number;
  forceSellLtv: number;
  onSelect: (sc: StressScenario) => void;
}> = ({ scenarios, selectedId, callLtv, forceSellLtv, onSelect }) => (
  <div data-panel-id="stress_scenarios">
    <Panel
      id="stress_scenarios"
      title="Compare scenarios"
      level="supporting"
      autoHeight
      info={`Results for the full book with a margin call at ${callLtv}% LTV and a force-sell at ${forceSellLtv}%. Choose a row to load it below.`}
    >
      <Table className="table stacked">
        <thead>
          <tr>
            <th><span className="sr-only">Select</span></th>
            <th>Scenario</th>
            <th className="num"><Term plain tip="Fall in share prices. For the crash replay this is the average; each stock has its own.">Shock</Term></th>
            <th className="num"><Term plain tip="Accounts asked to add cash or collateral.">Calls</Term></th>
            <th className="num"><Term plain tip="Accounts whose shares the broker would sell. They are also counted under Calls.">Force-sells</Term></th>
            <th className="num"><Term plain tip="Loan value that selling the collateral would not cover.">Shortfall (bn VND)</Term></th>
          </tr>
        </thead>
        <tbody>
          {scenarios.map((sc) => {
            const selected = sc.id === selectedId;
            return (
              <tr key={sc.id} className={`is-clickable${selected ? ' is-selected' : ''}`} onClick={() => onSelect(sc)}>
                <td>
                  <Choice
                    type="radio"
                    name="stress-scenario"
                    checked={selected}
                    onChange={() => onSelect(sc)}
                    onClick={(e) => e.stopPropagation()}
                    label={<span className="sr-only">{scenarioLabel(sc)}</span>}
                  />
                </td>
                <td title={sc.name}>{scenarioLabel(sc)}</td>
                <td className="num" data-label="Shock">{shockText(sc.shock_pct)}</td>
                <td className="num" data-label="Calls">{fmtInt(sc.accounts_called)}</td>
                <td className="num" data-label="Force-sells">{fmtInt(sc.accounts_force_sell)}</td>
                <td className="num" data-label="Shortfall (bn VND)">{fmtNum(sc.shortfall_bn_vnd, 2)}</td>
              </tr>
            );
          })}
        </tbody>
      </Table>
    </Panel>
  </div>
);
