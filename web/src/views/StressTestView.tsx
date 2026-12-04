import React, { useEffect, useMemo, useState } from 'react';
import { RotateCcw, Sliders } from 'lucide-react';
import { DashboardBundle, StressScenario } from '../types/market';
import { TierBadge } from '../components/TickerBadges';
import { fmtBn, fmtInt, fmtNum } from '../utils/format';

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

  const sectorList = useMemo(() => {
    const s = new Set<string>();
    loan_book_by_ticker.forEach((t) => s.add(t.sector));
    return ['ALL', ...Array.from(s).sort()];
  }, [loan_book_by_ticker]);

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

  // Live zero-latency client-side stress engine over account_sample scaled to 2,000-account book
  const simResult = useMemo(() => {
    const sampleSize = Math.max(1, account_sample.length);
    const scale = book_summary.total_accounts / sampleSize;

    // Floor-lock adds illiquidity haircut: ~7% per floor-locked session when unable to execute force-sell
    const extraLockHaircut = floorLockDays > 0 ? 1 - Math.pow(0.93, floorLockDays) : 0;
    const shockFrac = Math.min(0.95, Math.abs(shockPct) / 100);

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
      let accStressedCollat = 0;
      let accRealizableCollat = 0;
      let accLocked = 0;
      const impactedTickers = new Set<string>();

      for (const pos of acc.positions) {
        const hit = targetSector === 'ALL' || pos.sector === targetSector;
        const stressedVal = hit ? pos.market_value_mn_vnd * (1 - shockFrac) : pos.market_value_mn_vnd;
        accStressedCollat += stressedVal;

        if (hit && floorLockDays > 0) {
          accLocked += stressedVal;
          accRealizableCollat += stressedVal * (1 - extraLockHaircut);
        } else {
          accRealizableCollat += stressedVal;
        }
        if (hit) impactedTickers.add(pos.ticker);
      }

      stressedCollateralMn += accStressedCollat;
      totalLoanMn += acc.loan_mn_vnd;
      lockedCollateralMn += accLocked;

      const stressedLtv =
        accStressedCollat > 0 ? (acc.loan_mn_vnd / accStressedCollat) * 100 : 999;

      const isCalled = stressedLtv >= callLtv;
      const isForce = stressedLtv >= forceSellLtv;

      if (isCalled) calledSample += 1;
      if (isForce) {
        forceSample += 1;
        const accShortfall = Math.max(0, acc.loan_mn_vnd - accRealizableCollat);
        shortfallMn += accShortfall;

        // Allocate exposure & shortfall proportionally across impacted holdings
        const totalPosVal = acc.positions.reduce((s, p) => s + p.market_value_mn_vnd, 0) || 1;
        for (const pos of acc.positions) {
          const w = pos.market_value_mn_vnd / totalPosVal;
          const prev = tickerImpact.get(pos.ticker) || {
            loanExposureMn: 0,
            shortfallMn: 0,
            accountsHit: 0,
          };
          prev.loanExposureMn += acc.loan_mn_vnd * w;
          prev.shortfallMn += accShortfall * w;
          prev.accountsHit += 1;
          tickerImpact.set(pos.ticker, prev);
        }
      }
    }

    const topImpacted = Array.from(tickerImpact.entries())
      .map(([ticker, v]) => ({
        ticker,
        loan_exposure_bn_vnd: (v.loanExposureMn * scale) / 1000,
        shortfall_bn_vnd: (v.shortfallMn * scale) / 1000,
        accounts_hit: Math.round(v.accountsHit * scale),
      }))
      .sort((a, b) => b.shortfall_bn_vnd - a.shortfall_bn_vnd || b.accounts_hit - a.accounts_hit)
      .slice(0, 10);

    return {
      accountsCalled: Math.round(calledSample * scale),
      accountsForceSell: Math.round(forceSample * scale),
      shortfallBn: (shortfallMn * scale) / 1000,
      lockedCollateralBn: (lockedCollateralMn * scale) / 1000,
      stressedAvgLtv: stressedCollateralMn > 0 ? (totalLoanMn / stressedCollateralMn) * 100 : 0,
      topImpacted,
    };
  }, [account_sample, book_summary.total_accounts, shockPct, floorLockDays, targetSector, callLtv, forceSellLtv]);

  const maxExposure = Math.max(
    1,
    ...simResult.topImpacted.map((t) => t.loan_exposure_bn_vnd)
  );

  return (
    <div className="view-container">
      <div className="view-header-bar">
        <div className="view-title-group">
          <span className="view-title">Interactive Margin Stress Test Workbench</span>
          <span className="view-code-badge">STRS</span>
          <span className="view-subtitle">
            Synthetic {fmtInt(book_summary.total_accounts)}-account book (seed={book_summary.seed}) · Instant client-side shock engine
          </span>
        </div>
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

      {/* Synthetic Book Summary KPIs */}
      <div className="kpi-strip">
        <div className="kpi-card">
          <span className="kpi-label">Margin Book Accounts</span>
          <span className="kpi-value">{fmtInt(book_summary.total_accounts)}</span>
          <span className="kpi-sub">{fmtInt(book_summary.total_positions)} collateral positions</span>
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
                <span className="mono" style={{ fontSize: 10, color: 'var(--neg)', fontWeight: 700 }}>
                  {sc.shock_pct}%
                </span>
              </div>
              <div className="panel-body panel-body-pad">
                <div style={{ fontSize: 11, color: 'var(--text-secondary)', marginBottom: 8 }}>
                  {sc.description}
                </div>
                <div
                  className="mono"
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(3, 1fr)',
                    gap: 6,
                    fontSize: 11,
                    borderTop: '1px solid var(--panel-border-subtle)',
                    paddingTop: 6,
                  }}
                >
                  <div>
                    <div style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>CALLS</div>
                    <strong>{fmtInt(sc.accounts_called)}</strong>
                  </div>
                  <div>
                    <div style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>FORCE SELL</div>
                    <strong className="num-neg">{fmtInt(sc.accounts_force_sell)}</strong>
                  </div>
                  <div>
                    <div style={{ fontSize: 9.5, color: 'var(--text-muted)' }}>SHORTFALL</div>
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
            <span className="panel-meta">0ms client-side simulation</span>
          </div>
          <div className="panel-body panel-body-pad" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div className="slider-field">
              <div className="slider-label-row">
                <span>Equity Collateral Shock</span>
                <strong className="mono num-neg">{shockPct}%</strong>
              </div>
              <input
                type="range"
                className="k-range"
                min={-30}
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
                      {sec === 'ALL' ? 'ALL HNX30 SECTORS' : sec}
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
                  {fmtInt(simResult.accountsCalled)}
                </span>
                <span className="kpi-sub">
                  {((simResult.accountsCalled / book_summary.total_accounts) * 100).toFixed(1)}% of book
                </span>
              </div>

              <div className="kpi-card" style={{ background: 'var(--panel-header-bg)' }}>
                <span className="kpi-label">Accounts Force-Sell</span>
                <span className="kpi-value num-neg">{fmtInt(simResult.accountsForceSell)}</span>
                <span className="kpi-sub">
                  {((simResult.accountsForceSell / book_summary.total_accounts) * 100).toFixed(1)}% of book
                </span>
              </div>

              <div className="kpi-card" style={{ background: 'var(--panel-header-bg)' }}>
                <span className="kpi-label">Unrecoverable Shortfall</span>
                <span className="kpi-value num-neg">{fmtBn(simResult.shortfallBn, 2)}</span>
                <span className="kpi-sub">Post-liquidation negative equity</span>
              </div>

              <div className="kpi-card" style={{ background: 'var(--panel-header-bg)' }}>
                <span className="kpi-label">Floor-Locked Collateral</span>
                <span className="kpi-value">{fmtBn(simResult.lockedCollateralBn, 1)}</span>
                <span className="kpi-sub">
                  Stressed Portfolio LTV {simResult.stressedAvgLtv.toFixed(1)}%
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
                {simResult.topImpacted.length === 0 ? (
                  <tr>
                    <td colSpan={5} style={{ textAlign: 'center', padding: 20, color: 'var(--text-muted)' }}>
                      No accounts breached Force-Sell LTV ({forceSellLtv}%) under current parameters.
                    </td>
                  </tr>
                ) : (
                  simResult.topImpacted.map((item) => (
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
                      <span className="ticker-sym">{row.ticker}</span>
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
    </div>
  );
};
