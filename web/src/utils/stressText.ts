import type { StressScenario } from '../types/market';
import { minus, plural } from './display';

/** Short scenario names for tables. Scenarios this file does not know keep the name from the data. */
export function scenarioLabel(sc: StressScenario): string {
  if (sc.id === 'market_shock_10') return 'Broad market';
  if (sc.id === 're_fin_floor_lock') return 'Real estate & financials';
  if (sc.replay_window) {
    const from = sc.replay_window.start.slice(0, 4);
    const to = sc.replay_window.end.slice(0, 4);
    return `${from === to ? from : `${from}\u2013${to.slice(2)}`} crash replay`;
  }
  return sc.name;
}

/** One line on what the scenario does, built from its own figures. */
export function scenarioNote(sc: StressScenario): string {
  if (sc.replay_window) return `Worst ${sc.replay_window.window_days}-session drawdown for each stock.`;
  const drop = sc.floor_drop_pct_by_exchange;
  if (sc.floor_lock_days > 0 && drop?.HOSE != null && drop.HNX != null) {
    return minus(`At the floor every session: HOSE ${drop.HOSE}%, HNX ${drop.HNX}%.`);
  }
  if (sc.target_sector === 'ALL') return `Every stock falls ${Math.abs(sc.shock_pct)}%.`;
  return sc.description;
}

export function shockText(pct: number): string {
  return minus(`${pct}%`);
}

export function scopeLabel(sector: string): string {
  return sector === 'ALL' ? 'All sectors' : sector.split(',').join(', ');
}

export function sessions(n: number): string {
  return n === 0 ? 'None' : plural(n, 'session');
}
