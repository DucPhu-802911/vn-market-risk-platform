import React from 'react';
import { LoaderCircle } from 'lucide-react';
import { Bar, Button, InfoTip, Panel, StatusLabel } from '../../components/ui';
import { fmtDate } from '../../utils/display';
import { fmtInt, fmtNum } from '../../utils/format';
import type { StressResult } from '../../utils/stressEngine';
import type { ApiState } from '../../utils/useApiHealth';
import { PHONE, useMediaQuery } from '../../utils/useMediaQuery';

/** `server`: live API, all accounts. `bundle`: preset result stored with the daily data. `estimate`: browser sample. */
export type ResultSource = 'server' | 'bundle' | 'estimate';

/** Round axis steps: about `parts` of them up to `max`. */
function ticks(max: number, parts: number): number[] {
  const raw = max / parts;
  const unit = 10 ** Math.floor(Math.log10(raw));
  const step = Math.max(1, ([1, 2, 2.5, 5, 10].find((m) => m * unit >= raw) ?? 10) * unit);
  return Array.from({ length: Math.floor(max / step) + 1 }, (_, i) => i * step);
}

export const ImpactPanel: React.FC<{
  result: StressResult;
  accounts: number;
  source: ResultSource;
  sampleSize: number;
  apiState: ApiState;
  preferApi: boolean;
  latencyMs: number | null;
  asOf: string;
  onPreferApi: (on: boolean) => void;
  onRetry: () => void;
}> = ({ result, accounts, source, sampleSize, apiState, preferApi, latencyMs, asOf, onPreferApi, onRetry }) => {
  const phone = useMediaQuery(PHONE);
  const max = Math.max(1, accounts);
  const share = (n: number) => `${((n / max) * 100).toFixed(1)}%`;
  const bars = [
    { label: 'Margin calls', value: result.accountsCalled, tone: 'warn' as const },
    { label: 'Force-sells', value: result.accountsForceSell, tone: 'danger' as const },
  ];

  const origin =
    source === 'server'
      ? `Live API, all ${fmtInt(accounts)} accounts, ${fmtInt(latencyMs)} ms.`
      : source === 'bundle'
        ? `All ${fmtInt(accounts)} accounts, from the ${fmtDate(asOf)} data file.`
        : `Estimated in the browser from ${fmtInt(sampleSize)} of ${fmtInt(accounts)} accounts.`;
  const running = apiState === 'live' && preferApi && source !== 'server';
  const progress =
    apiState === 'waking' ? 'The live API is starting, which can take a minute.'
    : apiState === 'checking' ? 'Contacting the live API.'
    : apiState === 'offline' ? 'The live API did not answer.'
    : apiState === 'static' ? 'The live API is not available here.'
    : running ? 'Running on the live API.'
    : '';

  return (
    <div data-panel-id="stress_impact">
      <Panel
        id="stress_impact"
        title={`Impact on ${fmtInt(accounts)} accounts`}
        level="supporting"
        pad
        info="Both bars share one scale: the number of accounts in the book. A force-sold account is also counted as a margin call."
        meta={source === 'estimate' ? <StatusLabel tone="info">Estimate</StatusLabel> : undefined}
        footer={
          <div className="stress-source" role="status">
            {(apiState === 'waking' || apiState === 'checking' || running) && <LoaderCircle size={16} className="is-busy" />}
            <span>{origin} {progress}</span>
            {(apiState === 'offline' || apiState === 'static') && <Button variant="link" onClick={onRetry}>Try again</Button>}
            {apiState === 'live' && (
              <Button variant="link" onClick={() => onPreferApi(!preferApi)}>{preferApi ? 'Use the browser instead' : 'Use the live API'}</Button>
            )}
          </div>
        }
      >
        <div className="stress-impact">
          <div className="impact-bars">
            {bars.map((b) => (
              <React.Fragment key={b.label}>
                <span>{b.label}</span>
                <Bar value={b.value} max={max} tone={b.tone} text={share(b.value)} label={`${b.label}: ${fmtInt(b.value)} of ${fmtInt(max)} accounts, ${share(b.value)}`} />
                <b>{fmtInt(b.value)}</b>
              </React.Fragment>
            ))}
            <div className="impact-axis" aria-hidden="true">
              {ticks(max, phone ? 2 : 5).map((t) => <span key={t} style={{ left: `${(t / max) * 100}%` }}>{fmtInt(t)}</span>)}
            </div>
          </div>
          <dl>
            <div className="impact-main"><dt>Estimated shortfall</dt><dd>{fmtNum(result.shortfallBn, 2)} bn VND</dd></div>
            <div>
              <dt>Locked collateral <InfoTip label="About locked collateral">Shares in force-sold accounts that cannot be sold because they are locked at the floor price.</InfoTip></dt>
              <dd>{fmtNum(result.lockedCollateralBn, 1)} bn VND</dd>
            </div>
            <div>
              <dt>Stressed LTV <InfoTip label="About stressed LTV">Loan balance divided by collateral value after the shock.</InfoTip></dt>
              <dd>{result.stressedLtvPct == null ? '—' : `${result.stressedLtvPct.toFixed(1)}%`}</dd>
            </div>
          </dl>
        </div>
      </Panel>
    </div>
  );
};
