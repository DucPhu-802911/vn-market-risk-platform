import React, { useEffect, useMemo, useRef, useState } from 'react';
import { RotateCcw, Sliders } from 'lucide-react';
import { DashboardBundle, StressScenario } from '../types/market';
import { TierBadge } from '../components/TickerBadges';
import { Panel } from '../components/ui';
import { BrokerMarginPanel } from '../components/BrokerMarginPanel';
import { fmtBn, fmtInt, fmtNum } from '../utils/format';
import {
  API_BASE_URL,
  ApiHealth,
  probeApiHealth,
  resetApiHealthProbe,
  runServerStressTest,
  wakeApi,
} from '../utils/apiEngine';

type EngineMode = 'api' | 'client';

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

export const StressTestView: React.FC<StressTestViewProps> = ({
  bundle,
  presetScenarioId,
  onSelectTicker,
}) => {
  const { book_summary, scenarios, loan_book_by_ticker, account_sample } = bundle.stress_test;

  const [shockPct, setShockPct] = useState<number>(-10);
  const [floorLockDays, setFloorLockDays] = useState<number>(0);
  const [targetSector, setTargetSector] = useState<string>('ALL');
  const [callLtv, setCallLtv] = useState<number>(book_summary.call_threshold_ltv_pct || 70);
  const [forceSellLtv, setForceSellLtv] = useState<number>(
    book_summary.force_sell_threshold_ltv_pct || 85
  );
  const [activePresetId, setActivePresetId] = useState<string | null>(scenarios[0]?.id ?? null);

  // ---- Engine selection: live FastAPI (all accounts) when reachable, else instant client-side ----
  const [apiHealth, setApiHealth] = useState<ApiHealth | null>(null);
  const [preferApi, setPreferApi] = useState<boolean>(true);
  const [serverRun, setServerRun] = useState<ServerRun | null>(null);
  const [serverPending, setServerPending] = useState<boolean>(false);
  const requestSeq = useRef(0);

  useEffect(() => {
    let cancelled = false;
    probeApiHealth().then((health) => {
      if (cancelled) return;
      if (health) {
        setApiHealth(health);
        return;
      }
      if (!API_BASE_URL) return;
      wakeApi().then((woken) => {
        if (!cancelled && woken) setApiHealth(woken);
      });
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const activePreset = useMemo(
    () => scenarios.find((s) => s.id === activePresetId) ?? null,
    [scenarios, activePresetId]
  );
  // Historical replays (2022 crash) shock each ticker by its own real drawdown, not the average.
  const tickerShocks = activePreset?.ticker_shocks_pct ?? null;
  // Slider must be able to represent every preset (2022 replay avg is below -30%).
  const shockMin = Math.min(-30, ...scenarios.map((s) => Math.floor(s.shock_pct)));

  const engine: EngineMode = apiHealth && preferApi ? 'api' : 'client';
  const paramKey = `${shockPct}|${floorLockDays}|${targetSector}|${callLtv}|${forceSellLtv}|${
    tickerShocks ? activePresetId : '-'
  }`;
  // The API rejects force-sell <= call (HTTP 422); those slider combos stay on the client engine.
  const serverEligible = engine === 'api' && forceSellLtv > callLtv;

  useEffect(() => {
    if (!serverEligible) {
      setServerPending(false);
      return;
    }
    const seq = ++requestSeq.current;
    setServerPending(true);
    const timer = window.setTimeout(() => {
      const t0 = performance.now();
      runServerStressTest({
        shockPct,
        floorLockDays,
        targetSector,
        callLtvPct: callLtv,
        forceSellLtvPct: forceSellLtv,
        tickerShocksPct: tickerShocks,
      }).then((result) => {
        if (seq !== requestSeq.current) return; // superseded by newer slider input
        setServerPending(false);
        if (result) {
          setServerRun({ key: paramKey, result, latencyMs: Math.round(performance.now() - t0) });
        } else {
          setApiHealth(null); // backend went away -> silent fallback to client engine
          resetApiHealthProbe(); // next STRS visit re-probes instead of trusting a stale "ok"
        }
      });
    }, 250);
    return () => window.clearTimeout(timer);
  }, [serverEligible, paramKey]);

  const sectorList = useMemo(() => {
    const s = new Set<string>();
    loan_book_by_ticker.forEach((t) => s.add(t.sector));
    // Multi-sector presets (e.g. "Real Estate,Financials") must stay selectable in the dropdown.
    const combos = scenarios.map((sc) => sc.target_sector).filter((t) => t.includes(','));
    return ['ALL', ...Array.from(new Set(combos)), ...Array.from(s).sort()];
  }, [loan_book_by_ticker, scenarios]);

  // Daily price band per exchange (fraction): HOSE 7%, HNX 10%, UPCoM 15% from config/risk_weights.yml.
  const priceBands = useMemo(() => {
    const bands: Record<string, number> = { HNX: (book_summary.hnx_price_band_pct ?? 10) / 100 };
    if (book_summary.hose_price_band_pct) bands.HOSE = book_summary.hose_price_band_pct / 100;
    Object.entries(book_summary.price_bands_pct ?? {}).forEach(([ex, pct]) => {
      bands[ex] = pct / 100;
    });
    return bands;
  }, [book_summary]);

  const applyPreset = (sc: StressScenario) => {
    setActivePresetId(sc.id);
    setShockPct(sc.shock_pct);
    setFloorLockDays(sc.floor_lock_days);
    setTargetSector(sc.target_sector);
    setCallLtv(book_summary.call_threshold_ltv_pct || 70);
    setForceSellLtv(book_summary.force_sell_threshold_ltv_pct || 85);
  };

  useEffect(() => {
    if (!presetScenarioId) return;
    const match = scenarios.find((s) => s.id === presetScenarioId);
    if (match) applyPreset(match);
  }, [presetScenarioId, scenarios]);

  // Client-side engine: same formula as risk/stress_test.py::run_custom_stress_test, run over the
  // deterministic account_sample and scaled to the full book (differences vs. server = sampling only).
  const simResult = useMemo(() => {
    const sampleSize = Math.max(1, account_sample.length);
    const scale = book_summary.total_accounts / sampleSize;
    const lockDays = Math.max(0, floorLockDays);
    const floorDropByExch: Record<string, number> = {};
    Object.entries(priceBands).forEach(([ex, band]) => {
      floorDropByExch[ex] = lockDays > 0 ? (Math.pow(1 - band, lockDays) - 1) * 100 : 0;
    });
    // Positions without an exchange (legacy HNX30 books) use the HNX band, as in the Python engine.
    const defaultFloorDrop = floorDropByExch.HNX ?? 0;
    const targetSet =
      targetSector.trim().toUpperCase() === 'ALL'
        ? null
        : new Set(targetSector.split(',').map((t) => t.trim().toLowerCase()).filter(Boolean));
    const callFrac = callLtv / 100;
    const forceFrac = forceSellLtv / 100;

    let calledSample = 0;
    let forceSample = 0;
    let shortfallMn = 0;
    let lockedCollateralMn = 0;
    let stressedCollateralMn = 0;
    let totalLoanMn = 0;

    const tickerImpact = new Map<
      string,
      { loanExposureMn: number; shortfallMn: number; accountsHit: number }
    >();

    for (const acc of account_sample) {
      const origCollat = acc.collateral_mn_vnd;
      if (origCollat <= 0) continue;
      let accStressed = 0;
      let accLocked = 0;

      for (const pos of acc.positions) {
        let effShockPct: number;
        let isLocked: boolean;
        const floorDropPct = floorDropByExch[pos.exchange ?? 'HNX'] ?? defaultFloorDrop;
        if (tickerShocks) {
          effShockPct = tickerShocks[pos.ticker] ?? shockPct;
          isLocked = lockDays > 0 && effShockPct <= floorDropPct + 1e-9;
        } else if (targetSet === null || targetSet.has(pos.sector.toLowerCase())) {
          effShockPct = lockDays > 0 ? Math.min(shockPct, floorDropPct) : shockPct;
          isLocked = lockDays > 0;
        } else {
          effShockPct = 0;
          isLocked = false;
        }
        const stressedVal = pos.market_value_mn_vnd * Math.max(0, 1 + effShockPct / 100);
        accStressed += stressedVal;
        if (isLocked) accLocked += stressedVal;
      }

      const stressedLtv = accStressed > 1e-6 ? acc.loan_mn_vnd / accStressed : 9.99;
      stressedCollateralMn += accStressed;
      totalLoanMn += acc.loan_mn_vnd;
      const isCalled = stressedLtv >= callFrac;
      const isForce = stressedLtv >= forceFrac;
      if (isCalled) calledSample += 1;
      if (!isCalled && !isForce) continue;

      let accShortfall = 0;
      if (isForce) {
        forceSample += 1;
        lockedCollateralMn += accLocked;
        // Recoverable proceeds from config/risk_weights.yml (exposed in book_summary).
        const liquidRecovery = book_summary.liquid_recovery_rate ?? 0.97;
        const lockedRecovery = book_summary.locked_recovery_rate ?? 0.65;
        const recoverable = liquidRecovery * (accStressed - accLocked) + lockedRecovery * accLocked;
        accShortfall = Math.max(0, acc.loan_mn_vnd - recoverable);
        shortfallMn += accShortfall;
      }
      for (const pos of acc.positions) {
        const w = pos.market_value_mn_vnd / origCollat;
        const prev = tickerImpact.get(pos.ticker) || { loanExposureMn: 0, shortfallMn: 0, accountsHit: 0 };
        prev.loanExposureMn += acc.loan_mn_vnd * w;
        prev.shortfallMn += accShortfall * w;
        prev.accountsHit += 1;
        tickerImpact.set(pos.ticker, prev);
      }
    }

    const topImpacted = Array.from(tickerImpact.entries())
      .sort((a, b) => b[1].shortfallMn - a[1].shortfallMn || b[1].loanExposureMn - a[1].loanExposureMn)
      .slice(0, 8)
      .map(([ticker, v]) => ({
        ticker,
        loan_exposure_bn_vnd: (v.loanExposureMn * scale) / 1000,
        shortfall_bn_vnd: (v.shortfallMn * scale) / 1000,
        accounts_hit: Math.round(v.accountsHit * scale),
      }));

    return {
      accountsCalled: Math.round(calledSample * scale),
      accountsForceSell: Math.round(forceSample * scale),
      shortfallBn: (shortfallMn * scale) / 1000,
      lockedCollateralBn: (lockedCollateralMn * scale) / 1000,
      stressedAvgLtv: stressedCollateralMn > 0 ? (totalLoanMn / stressedCollateralMn) * 100 : 0,
      topImpacted,
    };
  }, [account_sample, book_summary, priceBands, shockPct, floorLockDays, targetSector, callLtv, forceSellLtv, tickerShocks]);

  const fromScenario = (sc: StressScenario, fallbackLtv: number) => ({
    accountsCalled: sc.accounts_called,
    accountsForceSell: sc.accounts_force_sell,
    shortfallBn: sc.shortfall_bn_vnd,
    lockedCollateralBn: sc.locked_collateral_bn_vnd,
    stressedAvgLtv: sc.stressed_avg_ltv_pct ?? fallbackLtv,
    topImpacted: sc.top_impacted_tickers,
  });

  const serverResult = serverEligible && serverRun?.key === paramKey ? serverRun.result : null;
  // An untouched preset (default LTV triggers) already has an exact full-book result in the bundle.
  const presetExact =
    activePreset &&
    callLtv === (book_summary.call_threshold_ltv_pct || 70) &&
    forceSellLtv === (book_summary.force_sell_threshold_ltv_pct || 85)
      ? activePreset
      : null;
  const display = serverResult
    ? fromScenario(serverResult, simResult.stressedAvgLtv)
    : presetExact
      ? fromScenario(presetExact, simResult.stressedAvgLtv)
      : simResult;
  const bookAccounts = serverResult && apiHealth ? apiHealth.accounts_loaded : book_summary.total_accounts;
  const sampleN = account_sample.length;

  const engineBadge =
    engine === 'api' && apiHealth
      ? `Engine: Live API · ${fmtInt(apiHealth.accounts_loaded)} accts`
      : 'Engine: Client-Side · 0ms';
  const engineMeta =
    engine === 'api' && serverEligible
      ? serverPending || !serverResult
        ? 'Server · running…'
        : `Server · ${fmtInt(serverRun?.latencyMs ?? 0)}ms · ${fmtInt(apiHealth?.accounts_loaded ?? 0)} accounts`
      : presetExact
        ? `Preset · exact full-book result (${fmtInt(book_summary.total_accounts)} accts)`
        : engine === 'api'
          ? 'Client-side (force-sell LTV must exceed call LTV for API)'
          : `0ms client-side · ${fmtInt(sampleN)}-acct sample ×${fmtNum(book_summary.total_accounts / Math.max(1, sampleN), Number.isInteger(book_summary.total_accounts / Math.max(1, sampleN)) ? 0 : 1)}`;

  const maxExposure = Math.max(
    1,
    ...display.topImpacted.map((t) => t.loan_exposure_bn_vnd)
  );

  return (
    <div className="view-container">
      <div className="view-header-bar">
        <div className="view-title-group">
          <span className="view-title">Interactive Margin Stress Test Workbench</span>
          <span className="view-code-badge">STRS</span>
          <span className="view-subtitle">
            Synthetic {fmtInt(book_summary.total_accounts)}-account book (seed={book_summary.seed}) ·{' '}
            {engine === 'api' ? 'Live FastAPI execution over the full book' : 'Instant client-side shock engine'}
          </span>
        </div>
        <div className="view-header-actions">
          <span className="engine-badge" title={apiHealth ? `API as_of ${apiHealth.as_of_date ?? '—'}` : 'Static bundle'}>
            {engineBadge}
          </span>
          {apiHealth && (
            <button
              type="button"
              className="btn btn-xs"
              onClick={() => setPreferApi((v) => !v)}
              title="Switch between the live FastAPI engine and the instant client-side engine"
            >
              {preferApi ? 'Use Client-Side' : 'Use Live API'}
            </button>
          )}
        <button
          type="button"
          className="btn"
          onClick={() => {
            if (scenarios[0]) applyPreset(scenarios[0]);
          }}
        >
          <RotateCcw size={12} /> Reset Preset
        </button>
        </div>
      </div>

      {/* Synthetic Book Summary KPIs */}
      <div className="kpi-strip">
        <div className="kpi-card">
          <span className="kpi-label">Margin Book Accounts</span>
          <span className="kpi-value">{fmtInt(book_summary.total_accounts)}</span>
          <span className="kpi-sub">
            {fmtInt(book_summary.total_positions)} positions
            {book_summary.positions_by_exchange &&
              ` · ${Object.entries(book_summary.positions_by_exchange)
                .map(([ex, n]) => `${ex} ${fmtInt(n)}`)
                .join(' / ')}`}
          </span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Total Collateral</span>
          <span className="kpi-value">{fmtBn(book_summary.total_collateral_bn_vnd)}</span>
          <span className="kpi-sub">VND mark-to-market</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Total Margin Loan</span>
          <span className="kpi-value">{fmtBn(book_summary.total_loan_bn_vnd)}</span>
          <span className="kpi-sub">Baseline Avg LTV {book_summary.avg_ltv_pct.toFixed(1)}%</span>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Call / Force-Sell Rules</span>
          <span className="kpi-value">
            {callLtv}% / {forceSellLtv}%
          </span>
          <span className="kpi-sub">Configurable LTV triggers</span>
        </div>
      </div>

      {/* Preset Scenario Cards */}
      <div className="grid-3">
        {scenarios.map((sc) => {
          const isActive = activePresetId === sc.id;
          return (
            <div
              key={sc.id}
              className="panel"
              style={{
                cursor: 'pointer',
                borderColor: isActive ? 'var(--text-primary)' : 'var(--panel-border)',
              }}
              onClick={() => applyPreset(sc)}
            >
              <div className="panel-header">
                <span className="panel-title">{sc.name}</span>
                <span className="mono" style={{ fontSize: 12, color: 'var(--neg)', fontWeight: 700 }}>
                  {sc.shock_pct}%
                </span>
              </div>
              <div className="panel-body panel-body-pad">
                <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginBottom: 8 }}>
                  {sc.description}
                </div>
                <div
                  className="mono"
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(3, 1fr)',
                    gap: 6,
                    fontSize: 12,
                    borderTop: '1px solid var(--panel-border-subtle)',
                    paddingTop: 6,
                  }}
                >
                  <div>
                    <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>CALLS</div>
                    <strong>{fmtInt(sc.accounts_called)}</strong>
                  </div>
                  <div>
                    <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>FORCE SELL</div>
                    <strong className="num-neg">{fmtInt(sc.accounts_force_sell)}</strong>
                  </div>
                  <div>
                    <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>SHORTFALL</div>
                    <strong className="num-neg">{fmtBn(sc.shortfall_bn_vnd, 2)}</strong>
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Live Simulator + Results */}
      <div className="grid-2">
        <div className="panel">
          <div className="panel-header">
            <div className="panel-header-left">
              <Sliders size={12} />
              <span className="panel-title">Live Custom Shock Parameters</span>
            </div>
            <span className="panel-meta">{engineMeta}</span>
          </div>
          <div className="panel-body panel-body-pad" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div className="slider-field">
              <div className="slider-label-row">
                <span>
                  Equity Collateral Shock
                  {tickerShocks && (
                    <span style={{ color: 'var(--text-muted)', fontSize: 12 }}>
                      {' '}· per-ticker 2022 replay ({Object.keys(tickerShocks).length} tickers, avg)
                    </span>
                  )}
                </span>
                <strong className="mono num-neg">{shockPct}%</strong>
              </div>
              <input
                type="range"
                className="k-range"
                min={shockMin}
                max={-2}
                step={1}
                value={shockPct}
                onChange={(e) => {
                  setActivePresetId(null);
                  setShockPct(Number(e.target.value));
                }}
              />
            </div>

            <div className="slider-field">
              <div className="slider-label-row">
                <span>Floor-Lock Sessions (Zero-Bid Liquidity Freeze)</span>
                <strong className="mono">{floorLockDays} sessions</strong>
              </div>
              {floorLockDays > 0 && (
                <div className="mono" style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
                  Floor path:{' '}
                  {Object.entries(priceBands)
                    .filter(([ex]) => ex === 'HOSE' || ex === 'HNX')
                    .map(
                      ([ex, band]) =>
                        `${ex} ±${(band * 100).toFixed(0)}% → ${((Math.pow(1 - band, floorLockDays) - 1) * 100).toFixed(1)}%`
                    )
                    .join(' · ')}
                </div>
              )}
              <input
                type="range"
                className="k-range"
                min={0}
                max={5}
                step={1}
                value={floorLockDays}
                onChange={(e) => {
                  setActivePresetId(null);
                  setFloorLockDays(Number(e.target.value));
                }}
              />
            </div>

            <div className="slider-field">
              <div className="slider-label-row">
                <span>Target Shock Scope (ICB Sector)</span>
                <select
                  className="k-select"
                  value={targetSector}
                  onChange={(e) => {
                    setActivePresetId(null);
                    setTargetSector(e.target.value);
                  }}
                >
                  {sectorList.map((sec) => (
                    <option key={sec} value={sec}>
                      {sec === 'ALL' ? 'ALL SECTORS (HOSE + HNX)' : sec.split(',').join(' + ')}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid-2">
              <div className="slider-field">
                <div className="slider-label-row">
                  <span>Margin Call LTV</span>
                  <strong className="mono">{callLtv}%</strong>
                </div>
                <input
                  type="range"
                  className="k-range"
                  min={60}
                  max={80}
                  step={1}
                  value={callLtv}
                  onChange={(e) => setCallLtv(Number(e.target.value))}
                />
              </div>

              <div className="slider-field">
                <div className="slider-label-row">
                  <span>Force-Sell LTV</span>
                  <strong className="mono">{forceSellLtv}%</strong>
                </div>
                <input
                  type="range"
                  className="k-range"
                  min={75}
                  max={95}
                  step={1}
                  value={forceSellLtv}
                  onChange={(e) => setForceSellLtv(Number(e.target.value))}
                />
              </div>
            </div>

            {/* Simulated Outputs KPI Grid */}
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(2, 1fr)',
                gap: 8,
                paddingTop: 8,
                borderTop: '1px solid var(--panel-border-subtle)',
              }}
            >
              <div className="kpi-card" style={{ background: 'var(--panel-header-bg)' }}>
                <span className="kpi-label">Accounts Margin Called</span>
                <span className="kpi-value" style={{ color: 'var(--warn)' }}>
                  {fmtInt(display.accountsCalled)}
                </span>
                <span className="kpi-sub">
                  {((display.accountsCalled / bookAccounts) * 100).toFixed(1)}% of book
                </span>
              </div>

              <div className="kpi-card" style={{ background: 'var(--panel-header-bg)' }}>
                <span className="kpi-label">Accounts Force-Sell</span>
                <span className="kpi-value num-neg">{fmtInt(display.accountsForceSell)}</span>
                <span className="kpi-sub">
                  {((display.accountsForceSell / bookAccounts) * 100).toFixed(1)}% of book
                </span>
              </div>

              <div className="kpi-card" style={{ background: 'var(--panel-header-bg)' }}>
                <span className="kpi-label">Unrecoverable Shortfall</span>
                <span className="kpi-value num-neg">{fmtBn(display.shortfallBn, 2)}</span>
                <span className="kpi-sub">Post-liquidation negative equity</span>
              </div>

              <div className="kpi-card" style={{ background: 'var(--panel-header-bg)' }}>
                <span className="kpi-label">Floor-Locked Collateral</span>
                <span className="kpi-value">{fmtBn(display.lockedCollateralBn, 1)}</span>
                <span className="kpi-sub">
                  Stressed Portfolio LTV {display.stressedAvgLtv.toFixed(1)}%
                </span>
              </div>
            </div>
          </div>
        </div>

        {/* Top Impacted Tickers */}
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Top Impacted Collateral Tickers (Live)</span>
            <span className="panel-meta">Force-sell exposure &amp; shortfall</span>
          </div>
          <div className="panel-body">
            <table className="k-table">
              <thead>
                <tr>
                  <th>Ticker</th>
                  <th className="right">Accts Hit</th>
                  <th className="right">Force-Sell Loan</th>
                  <th className="right">Shortfall (Bn)</th>
                  <th style={{ width: 110 }}>Exposure</th>
                </tr>
              </thead>
              <tbody>
                {display.topImpacted.length === 0 ? (
                  <tr>
                    <td colSpan={5} style={{ textAlign: 'center', padding: 20, color: 'var(--text-muted)' }}>
                      No accounts breached Force-Sell LTV ({forceSellLtv}%) under current parameters.
                    </td>
                  </tr>
                ) : (
                  display.topImpacted.map((item) => (
                    <tr
                      key={item.ticker}
                      className="clickable"
                      onClick={() => onSelectTicker(item.ticker)}
                    >
                      <td>
                        <span className="ticker-sym">{item.ticker}</span>
                      </td>
                      <td className="right mono">{fmtInt(item.accounts_hit)}</td>
                      <td className="right mono">{fmtBn(item.loan_exposure_bn_vnd, 2)}</td>
                      <td className="right mono num-neg" style={{ fontWeight: 600 }}>
                        {fmtBn(item.shortfall_bn_vnd, 2)}
                      </td>
                      <td>
                        <div className="risk-bar-track" style={{ width: '100%' }}>
                          <div
                            className="risk-bar-fill"
                            style={{
                              width: `${Math.min(100, (item.loan_exposure_bn_vnd / maxExposure) * 100)}%`,
                              background: 'var(--neg)',
                            }}
                          />
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Full Loan Book Concentration by Ticker */}
      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">Margin Loan Book Concentration by Collateral Ticker</span>
          <span className="panel-meta">{loan_book_by_ticker.length} tickers held</span>
        </div>
        <div className="panel-body">
          <table className="k-table">
            <thead>
              <tr>
                <th>Ticker</th>
                <th>Sector</th>
                <th className="center">Tier</th>
                <th className="right">Accounts</th>
                <th className="right">Collateral (Bn)</th>
                <th className="right">Loan (Bn)</th>
                <th className="right">Avg LTV</th>
                <th className="right">ADTV 20D (Bn)</th>
                <th className="right">Loan / ADTV</th>
              </tr>
            </thead>
            <tbody>
              {loan_book_by_ticker.map((row) => {
                const loanToAdtv = row.adtv_20d_bn_vnd > 0 ? row.loan_bn_vnd / row.adtv_20d_bn_vnd : 0;
                return (
                  <tr
                    key={row.ticker}
                    className="clickable"
                    onClick={() => onSelectTicker(row.ticker)}
                  >
                    <td>
                      <span className="ticker-sym">{row.ticker}</span>{' '}
                      {row.exchange && <span className="exch-tag">{row.exchange}</span>}
                    </td>
                    <td style={{ color: 'var(--text-secondary)' }}>{row.sector}</td>
                    <td className="center">
                      <TierBadge tier={row.risk_tier} />
                    </td>
                    <td className="right mono">{fmtInt(row.accounts_holding)}</td>
                    <td className="right mono">{fmtNum(row.collateral_bn_vnd, 1)}</td>
                    <td className="right mono" style={{ fontWeight: 600 }}>
                      {fmtNum(row.loan_bn_vnd, 1)}
                    </td>
                    <td className="right mono">{fmtNum(row.avg_ltv_pct, 1)}%</td>
                    <td className="right mono">{fmtNum(row.adtv_20d_bn_vnd, 1)}</td>
                    <td className={`right mono ${loanToAdtv > 1 ? 'num-neg' : ''}`}>
                      {fmtNum(loanToAdtv, 2)}x
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {bundle.broker_margin_debt && (
        <Panel id="broker_debt" title="Broker margin loans" level="supporting" autoHeight>
          <BrokerMarginPanel
            data={bundle.broker_margin_debt}
            scorecardTickers={new Set(bundle.scorecard.map((r) => r.ticker))}
            onSelectTicker={onSelectTicker}
          />
        </Panel>
      )}
    </div>
  );
};
