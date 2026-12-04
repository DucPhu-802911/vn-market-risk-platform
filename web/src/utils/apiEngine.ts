import { StressScenario } from '../types/market';

/**
 * Optional FastAPI backend detection for the Stress Test workbench.
 *
 * - `VITE_API_BASE_URL` (build-time) points at a separately hosted API, e.g. the Render
 *   `vn-market-risk-api` service. When unset, the same origin is probed (the FastAPI process also
 *   serves the SPA from `web/dist`).
 * - On a pure Static Site, `/api/health` is rewritten to `index.html` (HTTP 200, text/html), so a
 *   response only counts as a live engine when it is JSON with `status: "ok"` and a loaded book.
 * - Every failure path (timeout, network error, CORS, HTML fallback, bad JSON) resolves to `null`
 *   without logging, so the static deployment stays console-clean.
 */

export const API_BASE_URL: string = (import.meta.env.VITE_API_BASE_URL ?? '').trim().replace(/\/+$/, '');

export const HEALTH_TIMEOUT_MS = 1500;
const STRESS_TIMEOUT_MS = 10000;

export interface ApiHealth {
  status: string;
  as_of_date: string | null;
  accounts_loaded: number;
}

export interface ServerStressParams {
  shockPct: number;
  floorLockDays: number;
  targetSector: string;
  callLtvPct: number;
  forceSellLtvPct: number;
  tickerShocksPct?: Record<string, number> | null;
}

async function fetchJsonWithTimeout(url: string, init: RequestInit, timeoutMs: number): Promise<unknown | null> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, { ...init, signal: controller.signal });
    const contentType = res.headers.get('content-type') ?? '';
    if (!res.ok || !contentType.includes('application/json')) return null;
    return await res.json();
  } catch {
    return null; // offline / aborted / CORS / malformed JSON -> silent fallback
  } finally {
    window.clearTimeout(timer);
  }
}

/**
 * Same-origin gate. Static hosts without an SPA rewrite (GitHub Pages, `vite preview`) answer
 * `/api/health` with a 404 that Chrome logs as a console error no matter how the fetch is handled.
 * The build ships `/api-runtime.json` = `{same_origin_api: false}`; FastAPI overrides that exact path
 * with `true`. So `/api/health` is only requested where it exists.
 */
async function sameOriginApiAvailable(timeoutMs: number): Promise<boolean> {
  const body = (await fetchJsonWithTimeout(
    `${import.meta.env.BASE_URL}api-runtime.json`,
    { method: 'GET', cache: 'no-store', headers: { Accept: 'application/json' } },
    timeoutMs
  )) as { same_origin_api?: unknown } | null;
  return body?.same_origin_api === true;
}

let healthProbe: Promise<ApiHealth | null> | null = null;

/** Forget a cached probe result (e.g. after the backend stopped answering stress requests). */
export function resetApiHealthProbe(): void {
  healthProbe = null;
}

/**
 * Resolve the live API health payload, or `null` when only the static bundle is available.
 * Memoized per page load so revisiting STRS does not re-probe.
 */
export function probeApiHealth(timeoutMs: number = HEALTH_TIMEOUT_MS): Promise<ApiHealth | null> {
  if (!healthProbe) healthProbe = probeApiHealthUncached(timeoutMs);
  return healthProbe;
}

async function probeApiHealthUncached(timeoutMs: number): Promise<ApiHealth | null> {
  if (!API_BASE_URL && !(await sameOriginApiAvailable(timeoutMs))) return null;
  const body = (await fetchJsonWithTimeout(
    `${API_BASE_URL}/api/health`,
    { method: 'GET', cache: 'no-store', headers: { Accept: 'application/json' } },
    timeoutMs
  )) as Partial<ApiHealth> | null;
  if (!body || body.status !== 'ok' || typeof body.accounts_loaded !== 'number' || body.accounts_loaded <= 0) {
    return null;
  }
  return {
    status: body.status,
    as_of_date: body.as_of_date ?? null,
    accounts_loaded: body.accounts_loaded,
  };
}

/** POST /api/stress-test over the full server-side book. Returns `null` on any failure. */
export async function runServerStressTest(params: ServerStressParams): Promise<StressScenario | null> {
  const body = (await fetchJsonWithTimeout(
    `${API_BASE_URL}/api/stress-test`,
    {
      method: 'POST',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({
        shock_pct: params.shockPct,
        floor_lock_days: params.floorLockDays,
        target_sector: params.targetSector,
        call_ltv: params.callLtvPct / 100,
        force_sell_ltv: params.forceSellLtvPct / 100,
        ...(params.tickerShocksPct ? { ticker_shocks_pct: params.tickerShocksPct } : {}),
      }),
    },
    STRESS_TIMEOUT_MS
  )) as StressScenario | null;
  if (!body || typeof body.accounts_called !== 'number' || !Array.isArray(body.top_impacted_tickers)) return null;
  return body;
}
