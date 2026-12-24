import { useSyncExternalStore } from 'react';
import type { DeskRole, DeskSession, DeskSessionResponse, ProposalRow } from '../types/desk';
import { parseDecimalRatio, parseProbability } from '../types/desk';
import { API_BASE_URL, wakeApi } from './apiEngine';
import { DeskApiError, fetchDeskSession, fetchProposals } from './deskApi';
import { formatProposalReasons, newestPerTicker } from './deskState';

/**
 * Read-only summary of the Risk Desk for Today's Risk and the account button. GET requests only.
 * One store for the page, so moving between screens does not fetch again.
 */
export interface DeskOverview {
  /** `waking`: the API is on free hosting and may need up to a minute to start. */
  phase: 'idle' | 'loading' | 'waking' | 'ready' | 'offline';
  role: DeskRole | null;
  /** Lowered or removed ratios on the newest proposal date, open ones first. */
  cuts: ProposalRow[];
  /** Proposals on that date; when there are cuts, only their number. */
  total: number;
  asOf: string | null;
  loadedAt: number | null;
  /** The last refresh failed; the figures above are from `loadedAt`. */
  refreshFailed: boolean;
}

const OPEN = new Set(['proposed', 'decided', 'submitted']);
export const isOpenProposal = (p: ProposalRow): boolean => OPEN.has(p.status);

const MAX_AGE_MS = 60_000;
const MAX_PAGES = 30;
const CUT_ACTIONS = ['cut_ratio', 'remove'] as const;

let state: DeskOverview = {
  phase: 'idle', role: null, cuts: [], total: 0, asOf: null, loadedAt: null, refreshFailed: false,
};
let dirty = false;
let inFlight = false;
const listeners = new Set<() => void>();

function set(patch: Partial<DeskOverview>): void {
  state = { ...state, ...patch };
  listeners.forEach((l) => l());
}

export function useDeskOverview(): DeskOverview {
  return useSyncExternalStore((l) => {
    listeners.add(l);
    return () => listeners.delete(l);
  }, () => state);
}

/** The Risk Desk reports its session here, so the account button follows sign-in and sign-out. */
export function publishDeskSession(session: DeskSession | null): void {
  dirty = true;
  set({ role: session?.role ?? null });
}

export function markDeskOverviewDirty(): void {
  dirty = true;
}

/** Access token that the Risk Desk's sign-in left in this browser, if it is still valid. */
function savedToken(session: DeskSessionResponse): string | null {
  try {
    const ref = new URL(session.demo_login.supabase_url ?? '').hostname.split('.')[0];
    const saved = JSON.parse(localStorage.getItem(`sb-${ref}-auth-token`) ?? 'null') as
      | { access_token?: string; expires_at?: number }
      | null;
    return saved?.access_token && (saved.expires_at ?? 0) * 1000 > Date.now() + 30_000 ? saved.access_token : null;
  } catch {
    return null;
  }
}

async function read(): Promise<Partial<DeskOverview>> {
  let session = await fetchDeskSession(null);
  let token = savedToken(session);
  if (token) {
    try {
      session = await fetchDeskSession(token);
    } catch {
      token = null;
    }
  }
  // Pages come newest date first and every session adds 711 rows, so stop after the newest date.
  const newestDate = async (action?: typeof CUT_ACTIONS): Promise<ProposalRow[]> => {
    const rows = new Map<string, ProposalRow>();
    let cursor: string | null = null;
    for (let pages = 0; pages < MAX_PAGES; pages += 1) {
      const page: Awaited<ReturnType<typeof fetchProposals>> = await fetchProposals(
        session.workspace_id,
        { action, cursor, limit: 200 },
        token
      );
      page.items.forEach((p) => rows.set(p.id, p));
      cursor = page.next_cursor;
      const live = [...rows.values()].filter((p) => p.status !== 'superseded');
      const date = live[0]?.as_of;
      const last = page.items[page.items.length - 1];
      if (!cursor || !last || (date && last.as_of < date)) return newestPerTicker(live.filter((p) => p.as_of === date));
    }
    // A partial list would give a wrong count, so treat it as a failure.
    throw new DeskApiError(503, 'Too many proposal pages.');
  };
  const [head, listed] = await Promise.all([
    fetchProposals(session.workspace_id, { limit: 1 }, token),
    newestDate(CUT_ACTIONS),
  ]);
  const asOf = head.items[0]?.as_of ?? null;
  const cuts = listed
    .filter((p) => p.as_of === asOf && (p.action === 'cut_ratio' || p.action === 'remove'))
    .sort(
      (a, b) =>
        Number(isOpenProposal(b)) - Number(isOpenProposal(a)) ||
        parseDecimalRatio(a.proposed_ratio_pct) - parseDecimalRatio(b.proposed_ratio_pct) ||
        (parseProbability(b.p_ineligible_next) ?? 0) - (parseProbability(a.p_ineligible_next) ?? 0) ||
        a.ticker.localeCompare(b.ticker)
    );
  // Only the "nothing to cut" message needs the number of checked tickers.
  const total = cuts.length || (asOf ? (await newestDate()).length : 0);
  return { role: session.role, cuts, total, asOf };
}

export async function loadDeskOverview(force = false): Promise<void> {
  if (inFlight) return;
  const fresh = state.loadedAt !== null && Date.now() - state.loadedAt < MAX_AGE_MS;
  if (!force && fresh && !dirty) return;
  inFlight = true;
  const first = state.loadedAt === null;
  if (first) set({ phase: 'loading' });
  const slow = window.setTimeout(() => first && API_BASE_URL && set({ phase: 'waking' }), 4000);
  try {
    let next: Partial<DeskOverview>;
    try {
      next = await read();
    } catch (err) {
      if (!API_BASE_URL || !(err instanceof DeskApiError && err.isNetworkError)) throw err;
      if (first) set({ phase: 'waking' });
      if (!(await wakeApi())) throw err;
      next = await read();
    }
    dirty = false;
    set({ ...next, phase: 'ready', loadedAt: Date.now(), refreshFailed: false });
  } catch {
    set(first ? { phase: 'offline' } : { refreshFailed: true });
  } finally {
    window.clearTimeout(slow);
    inFlight = false;
  }
}

/** The main reason for a cut as one short sentence, built from the proposal's own rule data. */
export function cutReason(p: ProposalRow): { short: string; rest: string } {
  const rule = p.reasons?.find((r) => r.code === 'model_cut_cap' || r.code === 'model_remove');
  const prob = parseProbability(p.p_ineligible_next);
  if (rule && prob !== null) {
    const limit = parseProbability(rule.threshold as string | number | null | undefined);
    return {
      short: `Ineligibility probability ${(prob * 100).toFixed(2)}%`,
      rest: limit === null ? '' : ` ${prob > limit ? 'exceeds' : 'reaches'} ${Number((limit * 100).toFixed(2))}%`,
    };
  }
  const first = formatProposalReasons(p.reasons)[0]?.text;
  return { short: first ?? 'No reason recorded', rest: '' };
}
