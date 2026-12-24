import type { Layout, Layouts } from 'react-grid-layout';
import type { WorkspacePreset } from '../../types/market';

export type PanelId =
  | 'cuts' | 'market' | 'perf_chart' | 'alerts' | 'top_risk'
  | 'indices' | 'sectors' | 'factor_matrix' | 'stress' | 'brief' | 'broker_debt';

export const PANEL_NAMES: Record<PanelId, { title: string; about: string }> = {
  cuts: { title: 'Margin cuts to review', about: 'Lower ratios proposed on the Risk Desk' },
  market: { title: 'Market line', about: 'Indices, advancing and falling stocks' },
  perf_chart: { title: 'Relative performance', about: 'Indices and tickers on one scale' },
  alerts: { title: 'Risk alerts', about: 'Lower suggested margins, score jumps, floor sessions' },
  top_risk: { title: 'Highest risk scores', about: 'Tickers with the highest score' },
  indices: { title: 'Indices and tiers', about: 'All indices, year to date, tickers per tier' },
  sectors: { title: 'Sectors', about: 'Change and average risk by sector' },
  factor_matrix: { title: 'Volatility and liquidity', about: 'Nine groups by volatility and liquidity' },
  stress: { title: 'Stress test summary', about: 'Three scenarios on the simulated book' },
  brief: { title: 'Morning brief', about: 'Summary of the latest brief' },
  broker_debt: { title: 'Broker margin loans', about: 'Loans reported by listed brokers' },
};
export const PANEL_IDS = Object.keys(PANEL_NAMES) as PanelId[];

/** These take the height of their content; the grid never sets it. */
export const AUTO_HEIGHT: ReadonlySet<string> = new Set<PanelId>(['cuts', 'market', 'broker_debt']);

export const ROW_PX = 4;
export const GAP_X = 12;
export const GAP_Y = 16;
export const COLS = { lg: 18, md: 10 };
export const BREAKPOINTS = { lg: 900, md: 0 };
/** Grid rows for a panel of `px` pixels plus the gap under it. */
export const rowsFor = (px: number): number => Math.ceil((px + GAP_Y) / ROW_PX);
export const pxFor = (rows: number): number => rows * ROW_PX - GAP_Y;

const SIZES: Record<PanelId, { w: number; px: number }> = {
  cuts: { w: 18, px: 194 },
  market: { w: 18, px: 50 },
  perf_chart: { w: 11, px: 356 },
  alerts: { w: 7, px: 356 },
  top_risk: { w: 18, px: 204 },
  indices: { w: 9, px: 330 },
  sectors: { w: 9, px: 440 },
  factor_matrix: { w: 9, px: 330 },
  stress: { w: 9, px: 340 },
  brief: { w: 9, px: 340 },
  broker_debt: { w: 18, px: 520 },
};

type Slot = [id: PanelId, x: number, w: number, px?: number];

const PRESET_ROWS: Record<WorkspacePreset, Slot[][]> = {
  default: [
    [['cuts', 0, 18]],
    [['market', 0, 18]],
    [['perf_chart', 0, 11], ['alerts', 11, 7]],
    [['top_risk', 0, 18]],
  ],
  broker: [
    [['cuts', 0, 18]],
    [['market', 0, 18]],
    [['brief', 0, 9, 330], ['alerts', 9, 9, 330]],
    [['perf_chart', 0, 11], ['indices', 11, 7, 356]],
    [['top_risk', 0, 18]],
    [['sectors', 0, 9], ['stress', 9, 9, 440]],
  ],
  compact: [
    [['cuts', 0, 18]],
    [['market', 0, 18]],
    [['perf_chart', 0, 9, 320], ['top_risk', 9, 9, 320]],
    [['alerts', 0, 6, 376], ['indices', 6, 6, 376], ['factor_matrix', 12, 6, 376]],
    [['stress', 0, 9], ['brief', 9, 9]],
  ],
};

const item = (id: PanelId, x: number, y: number, w: number, px: number): Layout => ({
  i: id, x, y, w, h: rowsFor(px), minW: 4, minH: rowsFor(AUTO_HEIGHT.has(id) ? 40 : 180),
});

export interface SavedLayout {
  /** Raised when the grid changes; other versions (the bare layouts of v4 included) are ignored. */
  v: 5;
  visible: PanelId[];
  layouts: Layouts;
}

export function presetLayout(preset: WorkspacePreset): SavedLayout {
  const lg: Layout[] = [];
  const md: Layout[] = [];
  let y = 0;
  let yMd = 0;
  for (const row of PRESET_ROWS[preset]) {
    for (const [id, x, w, px = SIZES[id].px] of row) {
      lg.push(item(id, x, y, w, px));
      md.push(item(id, 0, yMd, COLS.md, px));
      yMd += rowsFor(px);
    }
    y += Math.max(...row.map(([id, , , px = SIZES[id].px]) => rowsFor(px)));
  }
  return { v: 5, visible: lg.map((l) => l.i as PanelId), layouts: { lg, md } };
}

/** Shows or hides one panel; a new one goes to the bottom. */
export function togglePanel(saved: SavedLayout, id: PanelId): SavedLayout {
  if (saved.visible.includes(id)) {
    const drop = (l: Layout[] = []) => l.filter((it) => it.i !== id);
    return {
      v: 5,
      visible: saved.visible.filter((p) => p !== id),
      layouts: { lg: drop(saved.layouts.lg), md: drop(saved.layouts.md) },
    };
  }
  const { w, px } = SIZES[id];
  const add = (l: Layout[] = [], cols: number) => {
    const bottom = l.reduce((m, it) => Math.max(m, it.y + it.h), 0);
    // Half-width panels fill the free right half of the last row.
    const last = l.filter((it) => it.y + it.h === bottom);
    const right = Math.max(0, ...last.map((it) => it.x + it.w));
    const width = Math.min(w, cols);
    return right + width <= cols && last.length
      ? [...l, item(id, right, last[0].y, width, px)]
      : [...l, item(id, 0, bottom, width, px)];
  };
  return {
    v: 5,
    visible: [...saved.visible, id],
    layouts: { lg: add(saved.layouts.lg, COLS.lg), md: add(saved.layouts.md, COLS.md) },
  };
}

const readingOrder = (l: Layout[]): Layout[] => [...l].sort((a, b) => a.y - b.y || a.x - b.x);

/** Keyboard way to reorder: the panel and its neighbour in reading order exchange places. */
export function movePanel(saved: SavedLayout, id: PanelId, step: -1 | 1): SavedLayout {
  const swap = (l: Layout[] = []) => {
    const order = readingOrder(l);
    const at = order.findIndex((it) => it.i === id);
    const other = order[at + step];
    if (at < 0 || !other) return l;
    const me = order[at];
    const [first, second] = step < 0 ? [me, other] : [other, me];
    const top = Math.min(me.y, other.y);
    // Slots trade columns; heights stay with their panel, except side by side where the row sets them.
    const row = me.y === other.y;
    return l.map((it) => {
      if (it.i === first.i) return { ...it, x: second.x, w: second.w, y: top, h: row ? second.h : first.h };
      if (it.i === second.i) return { ...it, x: first.x, w: first.w, y: row ? top : top + first.h, h: row ? first.h : second.h };
      return it;
    });
  };
  return { ...saved, layouts: { lg: swap(saved.layouts.lg), md: swap(saved.layouts.md) } };
}

export const inOrder = (saved: SavedLayout): PanelId[] => readingOrder(saved.layouts.lg ?? []).map((l) => l.i as PanelId);

const STORAGE_KEY = 'vn_risk_layout_v4';

export function loadLayout(): SavedLayout {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? 'null') as SavedLayout | null;
    const known = (list: unknown): list is Layout[] =>
      Array.isArray(list) &&
      list.every((it) => it && PANEL_IDS.includes(it.i) && [it.x, it.y, it.w, it.h].every(Number.isFinite));
    if (raw?.v === 5 && Array.isArray(raw.visible) && known(raw.layouts?.lg) && known(raw.layouts?.md)) {
      const placed = (id: PanelId) => raw.layouts.lg.some((l) => l.i === id) && raw.layouts.md.some((l) => l.i === id);
      if (raw.visible.every((id) => PANEL_IDS.includes(id) && placed(id))) return raw;
    }
  } catch {
    // storage blocked or not JSON
  }
  return presetLayout('default');
}

export function saveLayout(saved: SavedLayout): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(saved));
  } catch {
    // storage blocked
  }
}
