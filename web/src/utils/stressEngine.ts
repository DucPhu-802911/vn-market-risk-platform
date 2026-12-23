import type { AccountSample, BookSummary, StressScenario } from '../types/market';

export interface StressParams {
  shockPct: number;
  floorLockDays: number;
  targetSector: string;
  callLtv: number;
  forceSellLtv: number;
  /** Historical replays: each stock has its own shock. */
  tickerShocks: Record<string, number> | null;
}

export interface StressResult {
  accountsCalled: number;
  accountsForceSell: number;
  shortfallBn: number;
  lockedCollateralBn: number;
  stressedLtvPct: number | null;
  topImpacted: StressScenario['top_impacted_tickers'];
}

export function fromScenario(sc: StressScenario): StressResult {
  return {
    accountsCalled: sc.accounts_called,
    accountsForceSell: sc.accounts_force_sell,
    shortfallBn: sc.shortfall_bn_vnd,
    lockedCollateralBn: sc.locked_collateral_bn_vnd,
    stressedLtvPct: sc.stressed_avg_ltv_pct ?? null,
    topImpacted: sc.top_impacted_tickers,
  };
}

/** Daily price band per exchange (fraction): HOSE 7%, HNX 10%, UPCoM 15% from config/risk_weights.yml. */
export function priceBands(book: BookSummary): Record<string, number> {
  const bands: Record<string, number> = { HNX: (book.hnx_price_band_pct ?? 10) / 100 };
  if (book.hose_price_band_pct) bands.HOSE = book.hose_price_band_pct / 100;
  Object.entries(book.price_bands_pct ?? {}).forEach(([ex, pct]) => {
    bands[ex] = pct / 100;
  });
  return bands;
}

/** Price change in % after `days` floor sessions in a row. */
export function floorDropPct(band: number, days: number): number {
  return days > 0 ? (Math.pow(1 - band, days) - 1) * 100 : 0;
}

/**
 * Browser estimate: the formula of risk/stress_test.py::run_custom_stress_test over the bundle's account
 * sample, scaled to the full book. It differs from the server only by sampling.
 */
export function estimateStress(book: BookSummary, sample: AccountSample[], params: StressParams): StressResult {
  const { shockPct, targetSector, tickerShocks } = params;
  const scale = book.total_accounts / Math.max(1, sample.length);
  const lockDays = Math.max(0, params.floorLockDays);
  const floorDrop: Record<string, number> = {};
  Object.entries(priceBands(book)).forEach(([ex, band]) => {
    floorDrop[ex] = floorDropPct(band, lockDays);
  });
  const targets =
    targetSector.trim().toUpperCase() === 'ALL'
      ? null
      : new Set(targetSector.split(',').map((t) => t.trim().toLowerCase()).filter(Boolean));
  const callFrac = params.callLtv / 100;
  const forceFrac = params.forceSellLtv / 100;
  // Recoverable proceeds from config/risk_weights.yml (exposed in book_summary).
  const liquidRecovery = book.liquid_recovery_rate ?? 0.97;
  const lockedRecovery = book.locked_recovery_rate ?? 0.65;

  let called = 0;
  let forced = 0;
  let shortfallMn = 0;
  let lockedMn = 0;
  let stressedMn = 0;
  let loanMn = 0;
  const byTicker = new Map<string, { loanMn: number; shortfallMn: number; accounts: number }>();

  for (const acc of sample) {
    if (acc.collateral_mn_vnd <= 0) continue;
    let accStressed = 0;
    let accLocked = 0;
    for (const pos of acc.positions) {
      // Positions without an exchange (legacy HNX30 books) use the HNX band, as in the Python engine.
      const floor = floorDrop[pos.exchange ?? 'HNX'] ?? floorDrop.HNX ?? 0;
      let shock = 0;
      let locked = false;
      if (tickerShocks) {
        shock = tickerShocks[pos.ticker] ?? shockPct;
        locked = lockDays > 0 && shock <= floor + 1e-9;
      } else if (targets === null || targets.has(pos.sector.toLowerCase())) {
        shock = lockDays > 0 ? Math.min(shockPct, floor) : shockPct;
        locked = lockDays > 0;
      }
      const value = pos.market_value_mn_vnd * Math.max(0, 1 + shock / 100);
      accStressed += value;
      if (locked) accLocked += value;
    }

    const ltv = accStressed > 1e-6 ? acc.loan_mn_vnd / accStressed : 9.99;
    stressedMn += accStressed;
    loanMn += acc.loan_mn_vnd;
    const isForced = ltv >= forceFrac;
    if (ltv >= callFrac) called += 1;
    else if (!isForced) continue;

    let accShortfall = 0;
    if (isForced) {
      forced += 1;
      lockedMn += accLocked;
      accShortfall = Math.max(0, acc.loan_mn_vnd - liquidRecovery * (accStressed - accLocked) - lockedRecovery * accLocked);
      shortfallMn += accShortfall;
    }
    for (const pos of acc.positions) {
      const weight = pos.market_value_mn_vnd / acc.collateral_mn_vnd;
      const t = byTicker.get(pos.ticker) ?? { loanMn: 0, shortfallMn: 0, accounts: 0 };
      t.loanMn += acc.loan_mn_vnd * weight;
      t.shortfallMn += accShortfall * weight;
      t.accounts += 1;
      byTicker.set(pos.ticker, t);
    }
  }

  return {
    accountsCalled: Math.round(called * scale),
    accountsForceSell: Math.round(forced * scale),
    shortfallBn: (shortfallMn * scale) / 1000,
    lockedCollateralBn: (lockedMn * scale) / 1000,
    stressedLtvPct: stressedMn > 0 ? (loanMn / stressedMn) * 100 : null,
    topImpacted: [...byTicker]
      .sort(([, a], [, b]) => b.shortfallMn - a.shortfallMn || b.loanMn - a.loanMn)
      .slice(0, 8)
      .map(([ticker, t]) => ({
        ticker,
        loan_exposure_bn_vnd: (t.loanMn * scale) / 1000,
        shortfall_bn_vnd: (t.shortfallMn * scale) / 1000,
        accounts_hit: Math.round(t.accounts * scale),
      })),
  };
}
