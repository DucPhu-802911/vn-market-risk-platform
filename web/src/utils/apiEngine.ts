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
/** Render free web services sleep after ~15 min idle and need ~30-60 s to cold-start. */
const WAKE_TIMEOUT_MS = 75000;
/** After this long without a successful API response, assume the free-tier service may be asleep. */
const STALE_AFTER_MS = 10 * 60 * 1000;
const STRESS_TIMEOUT_MS = 10000;

export interface ApiHealth {
  status: string;
  as_of_date: string | null;
  accounts_loaded: number;
  /** `true` when the server has GEMINI_API_KEY configured (POST /api/ai/chat available). */
  ai_chat_ready: boolean;
  /** `true` when POST /api/ai/agent (ReAct + regulation RAG) is available. */
  ai_agent_ready: boolean;
  /** `true` when POST /api/ai/agent?engine=langchain (LangGraph ReAct) is available. */
  ai_langchain_ready: boolean;
  /** `true` when POST /api/ai/committee (AutoGen 3-agent committee) is available. */
  ai_autogen_ready: boolean;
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
let wakePromise: Promise<ApiHealth | null> | null = null;
let lastApiOkAt = 0;

function markApiOk(): void {
  lastApiOkAt = Date.now();
}

/** True when an external API is configured but has not answered for a while (likely asleep). */
export function apiLikelyAsleep(): boolean {
  return Boolean(API_BASE_URL) && Date.now() - lastApiOkAt > STALE_AFTER_MS;
}

/**
 * Wake a sleeping free-tier API: one long health request (deduplicated across callers). On success the
 * memoized probe is replaced, so later `probeApiHealth()` calls see the live engine.
 */
export function wakeApi(): Promise<ApiHealth | null> {
  if (!API_BASE_URL) return Promise.resolve(null);
  if (!wakePromise) {
    wakePromise = probeApiHealthUncached(WAKE_TIMEOUT_MS).then((h) => {
      wakePromise = null;
      if (h) healthProbe = Promise.resolve(h);
      return h;
    });
  }
  return wakePromise;
}

/** Forget a cached probe result (e.g. after the backend stopped answering stress requests). */
export function resetApiHealthProbe(): void {
  healthProbe = null;
}

/**
 * Resolve the live API health payload, or `null` when only the static bundle is available.
 * Memoized per page load so revisiting STRS does not re-probe.
 */
export function probeApiHealth(timeoutMs: number = HEALTH_TIMEOUT_MS): Promise<ApiHealth | null> {
  if (!healthProbe) {
    healthProbe = probeApiHealthUncached(timeoutMs).then((h) => {
      // A fast probe that fails against a configured API usually means a cold start: keep waking it in
      // the background so the next visit (or a view awaiting wakeApi()) gets the live engine.
      if (!h && API_BASE_URL) void wakeApi();
      return h;
    });
  }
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
  markApiOk();
  return {
    status: body.status,
    as_of_date: body.as_of_date ?? null,
    accounts_loaded: body.accounts_loaded,
    ai_chat_ready: body.ai_chat_ready === true,
    ai_agent_ready: body.ai_agent_ready === true,
    ai_langchain_ready: body.ai_langchain_ready === true,
    ai_autogen_ready: body.ai_autogen_ready === true,
  };
}

export interface ScheduleHealth {
  status: 'ok' | 'failing' | 'stale' | 'unknown';
  last_checked_at: string | null;
  failures_7d: number | null;
  workflows: { workflow: string; dispatched_at: string; ok: boolean | null; status_code: number | null }[];
}

/** Whether the daily jobs were started on time. `null` without the live API or on one that lacks the endpoint. */
export async function fetchScheduleHealth(): Promise<ScheduleHealth | null> {
  if (!((await probeApiHealth()) ?? (await wakeApi()))) return null;
  const body = (await fetchJsonWithTimeout(
    `${API_BASE_URL}/api/health/schedules`,
    { method: 'GET', cache: 'no-store', headers: { Accept: 'application/json' } },
    STRESS_TIMEOUT_MS
  )) as ScheduleHealth | null;
  return body && Array.isArray(body.workflows) ? body : null;
}

// Server bounds its Gemini fallback chain to 30 s; leave headroom for the network round trip.
const AI_CHAT_TIMEOUT_MS = 45000;

/** An earlier question on this page with its answer, so that a follow-up is understood. */
export interface HistoryTurn {
  question: string;
  answer: string;
}

export interface AiChatResponse {
  answer: string;
  source: string;
  model: string | null;
  latency_ms: number | null;
  ticker: string | null;
  as_of_date: string | null;
  data_mode: string | null;
  guard_passed: boolean;
  checked_numbers: string[];
  rejected_numbers: string[];
  dropped_sentences?: number;
}

export type AiChatResult =
  | { ok: true; data: AiChatResponse; roundTripMs: number }
  | { ok: false; error: string };

/**
 * POST /api/ai/chat (grounded Gemini Q&A). Only called after `probeApiHealth()` reported
 * `ai_chat_ready`, so static hosts never issue this request. Errors are returned, never thrown or logged.
 */
export async function runAiChat(question: string, ticker: string | null, history: HistoryTurn[] = []): Promise<AiChatResult> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), AI_CHAT_TIMEOUT_MS);
  const t0 = performance.now();
  try {
    const res = await fetch(`${API_BASE_URL}/api/ai/chat`, {
      method: 'POST',
      cache: 'no-store',
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ question, history, ...(ticker ? { ticker } : {}) }),
    });
    const isJson = (res.headers.get('content-type') ?? '').includes('application/json');
    const body = isJson ? ((await res.json()) as Partial<AiChatResponse> & { detail?: unknown }) : null;
    if (!res.ok || !body || typeof body.answer !== 'string') {
      const detail = body && typeof body.detail === 'string' ? body.detail : `HTTP ${res.status}`;
      return { ok: false, error: detail };
    }
    markApiOk();
    return {
      ok: true,
      roundTripMs: Math.round(performance.now() - t0),
      data: {
        answer: body.answer,
        source: body.source ?? 'gemini',
        model: body.model ?? null,
        latency_ms: typeof body.latency_ms === 'number' ? body.latency_ms : null,
        ticker: body.ticker ?? null,
        as_of_date: body.as_of_date ?? null,
        data_mode: body.data_mode ?? null,
        guard_passed: body.guard_passed === true,
        checked_numbers: Array.isArray(body.checked_numbers) ? body.checked_numbers : [],
        rejected_numbers: Array.isArray(body.rejected_numbers) ? body.rejected_numbers : [],
        dropped_sentences: body.dropped_sentences ?? 0,
      },
    };
  } catch (err) {
    const aborted = err instanceof DOMException && err.name === 'AbortError';
    return { ok: false, error: aborted ? 'Request timed out' : 'Network error' };
  } finally {
    window.clearTimeout(timer);
  }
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

// ---------------------------------------------------------------------------------------------
// POST /api/ai/agent — ReAct agent (Gemini function calling) over risk tools + regulation RAG
// ---------------------------------------------------------------------------------------------
const AI_AGENT_TIMEOUT_MS = 50000; // the server bounds the whole agent run to ~38 s

export interface AgentStep {
  step: number;
  thought: string | null;
  tool: string;
  args: Record<string, unknown>;
  latency_ms: number;
  llm_latency_ms: number | null;
  result_tokens: number;
  ok: boolean;
  result_preview: string;
}

export interface AgentCitation {
  ref: number;
  chunk_id: string;
  citation: string;
  doc_title: string | null;
  doc_number: string | null;
  issuer: string | null;
  url: string | null;
  accessed: string | null;
  status_note: string | null;
  score: number;
  bm25_rank: number | null;
  vector_rank: number | null;
}

export interface AgentResponse {
  request_id: string;
  engine?: string;
  answer: string;
  source: string;
  models: string[];
  steps: AgentStep[];
  citations: AgentCitation[];
  stop_reason: string;
  guard: { passed: boolean; checked: string[]; rejected: string[]; repaired: boolean; dropped?: number };
  tokens: { prompt_tokens: number; output_tokens: number; total_tokens: number; estimated_context_tokens: number };
  latency_ms: number;
}

export type AgentResult = { ok: true; data: AgentResponse } | { ok: false; error: string };

export async function runAgent(
  question: string,
  ticker: string | null,
  engine: 'custom' | 'langchain' = 'custom',
  history: HistoryTurn[] = []
): Promise<AgentResult> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), AI_AGENT_TIMEOUT_MS);
  try {
    const payload: Record<string, unknown> = { question, engine, history };
    if (ticker) payload.ticker = ticker;
    const res = await fetch(`${API_BASE_URL}/api/ai/agent`, {
      method: 'POST',
      cache: 'no-store',
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload),
    });
    const isJson = (res.headers.get('content-type') ?? '').includes('application/json');
    const body = isJson ? ((await res.json()) as Partial<AgentResponse> & { detail?: unknown }) : null;
    if (!res.ok || !body || typeof body.answer !== 'string') {
      return { ok: false, error: body && typeof body.detail === 'string' ? body.detail : `HTTP ${res.status}` };
    }
    markApiOk();
    return {
      ok: true,
      data: {
        request_id: body.request_id ?? '',
        engine: body.engine ?? engine,
        answer: body.answer,
        source: body.source ?? (engine === 'langchain' ? 'langchain_agent' : 'gemini_agent'),
        models: Array.isArray(body.models) ? body.models : [],
        steps: Array.isArray(body.steps) ? body.steps : [],
        citations: Array.isArray(body.citations) ? body.citations : [],
        stop_reason: body.stop_reason ?? 'answered',
        guard: body.guard ?? { passed: false, checked: [], rejected: [], repaired: false },
        tokens: body.tokens ?? { prompt_tokens: 0, output_tokens: 0, total_tokens: 0, estimated_context_tokens: 0 },
        latency_ms: typeof body.latency_ms === 'number' ? body.latency_ms : 0,
      },
    };
  } catch (err) {
    const aborted = err instanceof DOMException && err.name === 'AbortError';
    return { ok: false, error: aborted ? 'Request timed out' : 'Network error' };
  } finally {
    window.clearTimeout(timer);
  }
}

// ---------------------------------------------------------------------------------------------
// POST /api/ai/committee — AutoGen 3-agent Margin Risk Committee (Quant -> Compliance -> Chair)
// ---------------------------------------------------------------------------------------------
const AI_COMMITTEE_TIMEOUT_MS = 65000;

export interface CommitteeTurn {
  agent: string;
  content: string;
}

export interface CommitteeResponse extends AgentResponse {
  turns: CommitteeTurn[];
}

export type CommitteeResult = { ok: true; data: CommitteeResponse } | { ok: false; error: string };

export async function runCommittee(question: string, ticker: string | null, history: HistoryTurn[] = []): Promise<CommitteeResult> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), AI_COMMITTEE_TIMEOUT_MS);
  try {
    const res = await fetch(`${API_BASE_URL}/api/ai/committee`, {
      method: 'POST',
      cache: 'no-store',
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ question, history, ...(ticker ? { ticker } : {}) }),
    });
    const isJson = (res.headers.get('content-type') ?? '').includes('application/json');
    const body = isJson ? ((await res.json()) as Partial<CommitteeResponse> & { detail?: unknown }) : null;
    if (!res.ok || !body || typeof body.answer !== 'string') {
      return { ok: false, error: body && typeof body.detail === 'string' ? body.detail : `HTTP ${res.status}` };
    }
    markApiOk();
    return {
      ok: true,
      data: {
        request_id: body.request_id ?? '',
        engine: body.engine ?? 'autogen',
        answer: body.answer,
        source: body.source ?? 'autogen_committee',
        models: Array.isArray(body.models) ? body.models : [],
        turns: Array.isArray(body.turns) ? body.turns : [],
        steps: Array.isArray(body.steps) ? body.steps : [],
        citations: Array.isArray(body.citations) ? body.citations : [],
        stop_reason: body.stop_reason ?? 'answered',
        guard: body.guard ?? { passed: false, checked: [], rejected: [], repaired: false },
        tokens: body.tokens ?? { prompt_tokens: 0, output_tokens: 0, total_tokens: 0, estimated_context_tokens: 0 },
        latency_ms: typeof body.latency_ms === 'number' ? body.latency_ms : 0,
      },
    };
  } catch (err) {
    const aborted = err instanceof DOMException && err.name === 'AbortError';
    return { ok: false, error: aborted ? 'Request timed out' : 'Network error' };
  } finally {
    window.clearTimeout(timer);
  }
}

// ---------------------------------------------------------------------------------------------
// POST /api/book/analyze — Real loan book CSV upload (in-memory only, never stored)
// ---------------------------------------------------------------------------------------------
const BOOK_ANALYZE_TIMEOUT_MS = 30000;

export interface BookValidationRowError {
  row: number;
  field: string;
  message: string;
}

export interface BookAccountRow {
  account_id: string;
  positions_count: number;
  top_ticker: string;
  equity_collateral_vnd: number;
  cash_vnd: number;
  collateral_vnd: number;
  haircut_collateral_vnd: number;
  loan_vnd: number;
  ltv_pct: number;
  status: 'OK' | 'MARGIN_CALL' | 'FORCE_SELL';
  haircut_breach: boolean;
  excess_margin_vnd: number;
}

export interface BookTickerExposure {
  ticker: string;
  exchange: string;
  sector: string;
  risk_tier: string;
  suggested_margin_ratio: number;
  accounts_holding: number;
  market_value_vnd: number;
  haircut_value_vnd: number;
  attributed_loan_vnd: number;
  share_of_collateral_pct: number;
  days_to_liquidate: number | null;
}

export interface BookSectorExposure {
  sector: string;
  market_value_vnd: number;
  attributed_loan_vnd: number;
  share_of_collateral_pct: number;
}

export interface BookTierExposure {
  tier: string;
  positions: number;
  market_value_vnd: number;
  haircut_value_vnd: number;
  share_of_collateral_pct: number;
}

export interface BookAnalysisResponse {
  as_of_date: string | null;
  storage_notice: string;
  summary: {
    total_rows: number;
    total_accounts: number;
    total_equity_collateral_vnd: number;
    total_cash_vnd: number;
    total_collateral_vnd: number;
    total_haircut_collateral_vnd: number;
    total_loan_vnd: number;
    avg_ltv_pct: number;
    call_threshold_ltv_pct: number;
    force_sell_threshold_ltv_pct: number;
    ok_accounts: number;
    margin_call_accounts: number;
    force_sell_accounts: number;
    haircut_breach_accounts: number;
  };
  concentration: {
    top_1_ticker_pct: number;
    top_5_tickers_pct: number;
    top_1_account_loan_pct: number;
    top_5_accounts_loan_pct: number;
    hhi_ticker: number;
    by_ticker: BookTickerExposure[];
    by_sector: BookSectorExposure[];
    by_tier: BookTierExposure[];
  };
  scenarios: StressScenario[];
  accounts: BookAccountRow[];
}

export type BookAnalyzeResult =
  | { ok: true; data: BookAnalysisResponse }
  | { ok: false; error: string; rowErrors?: BookValidationRowError[]; errorCount?: number };

export async function analyzeLoanBook(csvText: string): Promise<BookAnalyzeResult> {
  if (!API_BASE_URL && !(await sameOriginApiAvailable(HEALTH_TIMEOUT_MS))) {
    return { ok: false, error: 'Live FastAPI backend unavailable' };
  }
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), BOOK_ANALYZE_TIMEOUT_MS);
  try {
    const res = await fetch(`${API_BASE_URL}/api/book/analyze`, {
      method: 'POST',
      cache: 'no-store',
      signal: controller.signal,
      headers: { 'Content-Type': 'text/csv; charset=utf-8', Accept: 'application/json' },
      body: csvText,
    });
    const isJson = (res.headers.get('content-type') ?? '').includes('application/json');
    const body = isJson ? ((await res.json()) as Record<string, unknown>) : null;
    if (!res.ok || !body) {
      if (res.ok && !isJson) {
        return { ok: false, error: 'Live FastAPI backend unavailable' };
      }
      const detail = body?.detail;
      if (detail && typeof detail === 'object') {
        const d = detail as { message?: string; errors?: BookValidationRowError[]; error_count?: number };
        return {
          ok: false,
          error: d.message ?? `Validation failed (HTTP ${res.status})`,
          rowErrors: Array.isArray(d.errors) ? d.errors : [],
          errorCount: typeof d.error_count === 'number' ? d.error_count : undefined,
        };
      }
      return {
        ok: false,
        error: typeof detail === 'string' ? detail : `API request failed (HTTP ${res.status})`,
      };
    }
    markApiOk();
    return { ok: true, data: body as unknown as BookAnalysisResponse };
  } catch (err) {
    const aborted = err instanceof DOMException && err.name === 'AbortError';
    return { ok: false, error: aborted ? 'Request timed out' : 'Live FastAPI backend unavailable' };
  } finally {
    window.clearTimeout(timer);
  }
}
