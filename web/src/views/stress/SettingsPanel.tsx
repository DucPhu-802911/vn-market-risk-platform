import React, { useState } from 'react';
import type { BookSummary, StressScenario } from '../../types/market';
import { Button, Field, Panel, Select, Slider } from '../../components/ui';
import { minus } from '../../utils/display';
import { floorDropPct, priceBands, StressParams } from '../../utils/stressEngine';
import { scenarioLabel, scenarioNote, scopeLabel, sessions, shockText } from '../../utils/stressText';

const CALL = { min: 60, max: 80 };
const FORCE = { min: 75, max: 95 };
const percent = (v: number) => `${v}%`;

export const SettingsPanel: React.FC<{
  book: BookSummary;
  scenarios: StressScenario[];
  sectors: string[];
  preset: StressScenario | null;
  isCustom: boolean;
  params: StressParams;
  onShock: (change: Partial<Pick<StressParams, 'shockPct' | 'floorLockDays' | 'targetSector'>>) => void;
  onLimits: (change: Partial<Pick<StressParams, 'callLtv' | 'forceSellLtv'>>) => void;
  onSelect: (sc: StressScenario) => void;
}> = ({ book, scenarios, sectors, preset, isCustom, params, onShock, onLimits, onSelect }) => {
  const [editing, setEditing] = useState(false);
  const { shockPct, floorLockDays, targetSector, callLtv, forceSellLtv } = params;
  // The slider must reach every preset: the crash replay averages below -30%.
  const shockMin = Math.min(-30, ...scenarios.map((s) => Math.floor(s.shock_pct)));
  // Presets that hit several sectors stay selectable.
  const combos = [...new Set(scenarios.map((s) => s.target_sector).filter((t) => t.includes(',')))];
  const bands = priceBands(book);
  const floorPath = ['HOSE', 'HNX']
    .filter((ex) => bands[ex])
    .map((ex) => `${ex} ${floorDropPct(bands[ex], floorLockDays).toFixed(1)}%`)
    .join(', ');

  const note = preset
    ? `${scenarioNote(preset)}${isCustom ? ' Your own LTV limits.' : ''}`
    : floorLockDays > 0
      ? minus(`Your settings. Stocks in scope fall ${Math.abs(shockPct)}%, or to the floor if that is lower: ${floorPath}.`)
      : `Your settings. Stocks in scope fall ${Math.abs(shockPct)}%.`;

  return (
    <div data-panel-id="stress_settings">
      <Panel id="stress_settings" title="Scenario settings" level="supporting" pad info={preset?.description}>
        <div className="stress-settings">
          <div className="stress-pick">
            <Select
              aria-label="Scenario"
              value={isCustom ? 'custom' : preset?.id}
              onChange={(e) => {
                const sc = scenarios.find((s) => s.id === e.target.value);
                if (sc) onSelect(sc);
              }}
            >
              {isCustom && <option value="custom">Custom{preset ? `, from ${scenarioLabel(preset)}` : ''}</option>}
              {scenarios.map((s) => <option key={s.id} value={s.id}>{scenarioLabel(s)}</option>)}
            </Select>
            <p>{note}</p>
          </div>

          {editing ? (
            <div className="stress-edit" id="stress-parameters">
              <Slider
                label={params.tickerShocks ? 'Average shock' : 'Shock'}
                value={shockPct} min={shockMin} max={-2}
                format={shockText}
                onChange={(v) => onShock({ shockPct: v })}
              />
              {params.tickerShocks && (
                <p>Each of {Object.keys(params.tickerShocks).length} stocks has its own drop. Changing a value here applies one shock to all of them.</p>
              )}
              <Slider label="Floor lock" value={floorLockDays} min={0} max={5} format={sessions} onChange={(v) => onShock({ floorLockDays: v })} />
              <Field label="Scope">
                {(control) => (
                  <Select {...control} value={targetSector} onChange={(e) => onShock({ targetSector: e.target.value })}>
                    {['ALL', ...combos, ...sectors].map((s) => <option key={s} value={s}>{scopeLabel(s)}</option>)}
                  </Select>
                )}
              </Field>
            </div>
          ) : (
            <dl>
              {!preset && <div><dt>Shock</dt><dd>{shockText(shockPct)}</dd></div>}
              <div><dt>Floor lock</dt><dd>{sessions(floorLockDays)}</dd></div>
              <div><dt>Scope</dt><dd>{scopeLabel(targetSector)}</dd></div>
            </dl>
          )}

          {/* A force-sell limit at or below the call limit has no meaning, and the API rejects it. */}
          <Slider
            label="Margin call LTV" value={callLtv} {...CALL} format={percent}
            onChange={(v) => onLimits({ callLtv: v, forceSellLtv: Math.max(forceSellLtv, v + 1) })}
          />
          <Slider
            label="Force-sell LTV" value={forceSellLtv} {...FORCE} format={percent}
            onChange={(v) => onLimits({ forceSellLtv: v, callLtv: Math.min(callLtv, v - 1) })}
          />
          <Button block aria-expanded={editing} onClick={() => setEditing((e) => !e)}>
            {editing ? 'Done' : 'Edit parameters'}
          </Button>
        </div>
      </Panel>
    </div>
  );
};
