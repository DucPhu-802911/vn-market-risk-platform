import React, { useEffect, useMemo, useState } from 'react';
import { FlaskConical } from 'lucide-react';
import type { DashboardBundle, StressScenario } from '../types/market';
import { useFreshness, useTopBarStatus } from '../components/DataStatus';
import { BrokerMarginPanel } from '../components/BrokerMarginPanel';
import { Button, Notice, PageHeader, Panel, StatStrip, StatusLabel, Term } from '../components/ui';
import { runServerStressTest } from '../utils/apiEngine';
import { fmtDate } from '../utils/display';
import { fmtInt, fmtNum } from '../utils/format';
import { estimateStress, fromScenario, StressParams } from '../utils/stressEngine';
import { useApiHealth } from '../utils/useApiHealth';
import { CompareScenarios } from './stress/CompareScenarios';
import { ImpactPanel, ResultSource } from './stress/ImpactPanel';
import { LoanBookPanel } from './stress/LoanBookPanel';
import { SettingsPanel } from './stress/SettingsPanel';
import { TopImpactedPanel } from './stress/TopImpactedPanel';

interface ServerRun {
  key: string;
  result: StressScenario;
  latencyMs: number;
}

interface StressTestViewProps {
  bundle: DashboardBundle;
  presetScenarioId?: string | null;
  onSelectTicker: (ticker: string) => void;
}

export const StressTestView: React.FC<StressTestViewProps> = ({ bundle, presetScenarioId, onSelectTicker }) => {
  const { book_summary: book, scenarios, loan_book_by_ticker, account_sample } = bundle.stress_test;
  const baseCall = book.call_threshold_ltv_pct || 70;
  const baseForce = book.force_sell_threshold_ltv_pct || 85;

  const settingsOf = (sc: StressScenario | undefined) => ({
    presetId: sc?.id ?? null,
    shockPct: sc?.shock_pct ?? -10,
    floorLockDays: sc?.floor_lock_days ?? 0,
    targetSector: sc?.target_sector ?? 'ALL',
    callLtv: baseCall,
    forceSellLtv: baseForce,
  });
  const [settings, setSettings] = useState(() =>
    settingsOf(scenarios.find((s) => s.id === presetScenarioId) ?? scenarios[0])
  );
  useEffect(() => {
    const match = scenarios.find((s) => s.id === presetScenarioId);
    if (match) setSettings(settingsOf(match));
  }, [presetScenarioId, scenarios]);

  const preset = scenarios.find((s) => s.id === settings.presetId) ?? null;
  // Historical replays shock each stock by its own real drawdown, not the average.
  const tickerShocks = preset?.ticker_shocks_pct ?? null;
  const params: StressParams = { ...settings, tickerShocks };
  const paramKey = JSON.stringify(settings);
  const ownLimits = settings.callLtv !== baseCall || settings.forceSellLtv !== baseForce;

  // ---- Live API (every account) when it answers, otherwise the bundle and the browser estimate ----
  const { state: apiState, health, retry, markFailed } = useApiHealth();
  const [preferApi, setPreferApi] = useState(true);
  const [serverRun, setServerRun] = useState<ServerRun | null>(null);
  const useServer = apiState === 'live' && preferApi;

  useEffect(() => {
    if (!useServer) return;
    let current = true;
    const timer = window.setTimeout(async () => {
      const t0 = performance.now();
      const result = await runServerStressTest({
        shockPct: params.shockPct,
        floorLockDays: params.floorLockDays,
        targetSector: params.targetSector,
        callLtvPct: params.callLtv,
        forceSellLtvPct: params.forceSellLtv,
        tickerShocksPct: params.tickerShocks,
      });
      if (!current) return; // superseded by newer input
      if (result) setServerRun({ key: paramKey, result, latencyMs: Math.round(performance.now() - t0) });
      else markFailed();
    }, 250);
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [useServer, paramKey, markFailed]);

  const estimate = useMemo(() => estimateStress(book, account_sample, params), [book, account_sample, paramKey, tickerShocks]);
  const fromServer = useServer && serverRun?.key === paramKey ? serverRun : null;
  // An untouched preset already has its exact full-book result in the bundle.
  const exactPreset = preset && !ownLimits ? preset : null;
  const result = fromServer ? fromScenario(fromServer.result) : exactPreset ? fromScenario(exactPreset) : estimate;
  const accounts = fromServer && health ? health.accounts_loaded : book.total_accounts;
  const source: ResultSource = fromServer ? 'server' : exactPreset ? 'bundle' : 'estimate';

  useTopBarStatus(
    useServer && serverRun ? 'Live API' : null,
    'live',
    health ? `Stress results are calculated by the live API on ${fmtInt(health.accounts_loaded)} synthetic accounts.` : undefined
  );
  const freshness = useFreshness(bundle.meta);
  const official = useMemo(
    () => new Set(bundle.scorecard.filter((r) => r.regulatory_ineligible).map((r) => r.ticker)),
    [bundle.scorecard]
  );

  return (
    <div className="screen stress">
      <PageHeader
        title="Stress Test"
        actions={<Button onClick={() => setSettings(settingsOf(scenarios[0]))}>Reset</Button>}
      >
        <Term plain tip={`Generated accounts, not customers (random seed ${book.seed}). They hold real stocks at real closing prices.`}>
          <StatusLabel tone="warn" outline icon={<FlaskConical size={18} strokeWidth={1.8} />}>
            Synthetic book · {fmtInt(book.total_accounts)} accounts
          </StatusLabel>
        </Term>
      </PageHeader>

      <div className="stress-stack">
        {freshness.stale && (
          <Notice tone="warn" title="Market data is not up to date.">
            Collateral is priced at {fmtDate(bundle.meta.as_of_date)}. The last finished session is {fmtDate(freshness.expected)}.
          </Notice>
        )}
        {fromServer && health?.as_of_date && health.as_of_date !== bundle.meta.as_of_date && (
          <Notice tone="warn" title="Two data dates.">
            The live API uses {fmtDate(health.as_of_date)}; the book figures and presets on this page are from {fmtDate(bundle.meta.as_of_date)}.
          </Notice>
        )}

        <StatStrip label="Loan book">
          <span>Collateral <b>{fmtNum(book.total_collateral_bn_vnd, 1)} bn VND</b></span>
          <span>Margin loans <b>{fmtNum(book.total_loan_bn_vnd, 1)} bn VND</b></span>
          <span><Term plain tip="Loans divided by collateral value, before any shock.">Base LTV</Term> <b>{book.avg_ltv_pct.toFixed(1)}%</b></span>
          <span>
            <Term
              plain
              tip={
                book.positions_by_exchange
                  ? `Stock holdings across all accounts: ${Object.entries(book.positions_by_exchange).map(([ex, n]) => `${ex} ${fmtInt(n)}`).join(', ')}.`
                  : 'Stock holdings across all accounts.'
              }
            >
              Positions
            </Term>{' '}
            <b>{fmtInt(book.total_positions)}</b>
          </span>
        </StatStrip>
        <p className="stress-note">
          This book is made again every session from the {bundle.scorecard.length} Scorecard stocks. The Call List uses another synthetic
          book, with stocks from all of HOSE and HNX, so its totals differ.
        </p>

        <CompareScenarios
          scenarios={scenarios}
          selectedId={exactPreset?.id ?? null}
          callLtv={baseCall}
          forceSellLtv={baseForce}
          onSelect={(sc) => setSettings(settingsOf(sc))}
        />

        <div className="stress-split">
          <SettingsPanel
            book={book}
            scenarios={scenarios}
            sectors={[...new Set(loan_book_by_ticker.map((t) => t.sector))].sort()}
            preset={preset}
            isCustom={!exactPreset}
            params={params}
            // Changing the shock itself leaves the preset; changing only the LTV limits keeps its shocks.
            onShock={(change) => setSettings((s) => ({ ...s, ...change, presetId: null }))}
            onLimits={(change) => setSettings((s) => ({ ...s, ...change }))}
            onSelect={(sc) => setSettings(settingsOf(sc))}
          />
          <ImpactPanel
            result={result}
            accounts={accounts}
            source={source}
            sampleSize={account_sample.length}
            apiState={apiState}
            preferApi={preferApi}
            latencyMs={fromServer?.latencyMs ?? null}
            asOf={bundle.meta.as_of_date}
            onPreferApi={setPreferApi}
            onRetry={retry}
          />
        </div>

        <TopImpactedPanel
          items={result.topImpacted}
          isEstimate={source === 'estimate'}
          callLtv={settings.callLtv}
          official={official}
          onSelectTicker={onSelectTicker}
        />
        <LoanBookPanel rows={loan_book_by_ticker} official={official} onSelectTicker={onSelectTicker} />
        {bundle.broker_margin_debt && (
          <Panel id="broker_debt" title="Broker margin loans" level="supporting" autoHeight info="Real loan balances reported by listed brokers. They are separate from the synthetic book above.">
            <BrokerMarginPanel
              data={bundle.broker_margin_debt}
              scorecardTickers={new Set(bundle.scorecard.map((r) => r.ticker))}
              onSelectTicker={onSelectTicker}
            />
          </Panel>
        )}
      </div>
    </div>
  );
};
