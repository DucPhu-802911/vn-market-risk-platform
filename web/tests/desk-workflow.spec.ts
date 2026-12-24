import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { type Locator, expect, test, type Page } from '@playwright/test';

const WS_GEN2_ID = '11111111-1111-4111-8111-111111111112';
const WS_GEN3_ID = '11111111-1111-4111-8111-111111111113';
const MAKER_ID = '22222222-2222-4222-8222-222222222221';
const CHECKER_ID = '22222222-2222-4222-8222-222222222222';
const POL_V1_ID = '33333333-3333-4333-8333-333333333331';
const POL_V2_ID = '33333333-3333-4333-8333-333333333332';
const RUN_ID = '44444444-4444-4444-8444-444444444441';
const BOOK_ID = '55555555-5555-4555-8555-555555555551';
const SNAP_V1_ID = '66666666-6666-4666-8666-666666666661';
const SNAP_V2_ID = '66666666-6666-4666-8666-666666666662';
const PROP_HBS_ID = '77777777-7777-4777-8777-777777777771';
const PROP_AAA_ID = '77777777-7777-4777-8777-777777777772';
const PROP_AAA_REV2_ID = '77777777-7777-4777-8777-777777777773';
const DEC_HBS_ID = '88888888-8888-4888-8888-888888888881';
const DEC_AAA_ID = '88888888-8888-4888-8888-888888888882';
const BATCH_ID = '99999999-9999-4999-8999-999999999991';
const CALL_EXPORT_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1';
const BATCH_EXPORT_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2';
const ARTIFACT_CALL_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1';
const ARTIFACT_BATCH_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2';
const JOB_V2_ID = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc1';

const MOCK_SUPABASE_URL = 'https://mock-desk-auth.example.test';
const MOCK_ANON_KEY = 'sb_publishable_demo_mock_key_001';
const MAKER_EMAIL = 'analyst.demo@example.test';
const MAKER_PASS = 'demo-maker-pass';
const CHECKER_EMAIL = 'cro.demo@example.test';
const CHECKER_PASS = 'demo-checker-pass';

const SHA_CALLS_CSV = 'a'.repeat(64);
const SHA_CALLS_JSON = 'b'.repeat(64);
const SHA_POLICY_CSV = 'c'.repeat(64);
const SHA_POLICY_JSON = 'd'.repeat(64);

interface MockServerState {
  activeWorkspaceId: string;
  generation: number;
  currentPolicyId: string;
  currentPolicyVersion: number;
  proposals: Array<Record<string, unknown>>;
  decisions: Array<Record<string, unknown>>;
  batches: Array<Record<string, unknown>>;
  batchItemsByBatch: Record<string, Array<{ proposal_id: string; decision_id: string }>>;
  policies: Array<Record<string, unknown>>;
  policyItemsByPolicy: Record<string, Array<Record<string, unknown>>>;
  auditEvents: Array<Record<string, unknown>>;
  callRecomputingRemaining: number;
  forceNextDecision409: boolean;
  failSupersededMemoReads: boolean;
  forceNextDecision503: boolean;
  forceNextMutationRetired409: boolean;
  forceOffline503: boolean;
  forceSessionVisitor503: boolean;
  forceRefreshToken400: boolean;
  forceBatchDetail503: boolean;
  delayNextCallsV1: boolean;
  delayedCallsGate: {
    started: Promise<void>;
    markStarted: () => void;
    waitToRelease: Promise<void>;
    release: () => void;
  } | null;
  decisionIdempotencyKeys: string[];
  createBatchPayloads: Array<{ decision_ids: string[]; base_policy_id: string; run_id: string }>;
  observedAuthHeaders: Array<{ path: string; auth: string }>;
  restTableRequests: string[];
  memos: Array<Record<string, any>>;
  memoRevisions: Array<Record<string, any>>;
}

const MEMO_SEED_ID = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd1';
const MEMO_CITATION = {
  ref: 1,
  chunk_id: 'qd87_2017_ubck:p1:Điều 5',
  doc_id: 'qd87_2017_ubck',
  citation: '87/QĐ-UBCK, Quy chế, Điều 5',
  doc_title: 'Quy chế hướng dẫn giao dịch ký quỹ chứng khoán',
  doc_number: '87/QĐ-UBCK',
  url: 'https://example.test/qd87.pdf',
  status_note: 'Hiệu lực từ 01/04/2017',
  text: 'Tỷ lệ ký quỹ duy trì do công ty chứng khoán quy định nhưng không được thấp hơn 30%.',
};

function seedMemo(wsId: string, id: string, overrides: Record<string, unknown> = {}): Record<string, any> {
  const sections = [
    { id: 'market_overview', title: '1. Bối cảnh & Biến động so với phiên trước', body: '- Phiên ngày 2026-12-11 ghi nhận tổng 2 đề xuất.' },
    { id: 'proposals_and_decisions', title: '2. Đề xuất danh mục ký quỹ & Quyết định bàn rủi ro', body: '- Phân bổ đề xuất: 1 mã loại bỏ, 1 mã hạ tỷ lệ.' },
    { id: 'early_warning_calls', title: '3. Cảnh báo sớm tài khoản (Tổng hợp)', body: '- 1 tài khoản gọi ký quỹ, 0 tài khoản giải chấp.' },
    { id: 'disclosures_and_watch', title: '4. Sự kiện công bố thông tin & Lưu ý giám sát', body: '- 2026-12-11 | LGC (HOSE): chậm công bố thông tin.' },
    { id: 'regulatory_basis', title: '5. Cơ sở pháp lý & Trích dẫn quy định', body: '- Tỷ lệ ký quỹ duy trì tối thiểu [1].' },
  ];
  return {
    workspace_id: wsId, id, as_of: '2026-12-11', run_id: RUN_ID, policy_id: POL_V1_ID, revision: 1,
    status: 'draft', source_kind: 'deterministic_template', title: 'Bản tin rủi ro ký quỹ ngày 2026-12-11',
    sections, rendered_markdown: sections.map((s) => `## ${s.title}\n\n${s.body}`).join('\n\n'),
    citations: [MEMO_CITATION], allowed_numbers: ['2026', '12', '11', '2', '1', '0', '30'],
    guard_meta: { source: 'deterministic_template', guard_passed: true, repaired: false, rejected_numbers: [],
      citation_errors: [], missing_sections: [], mode_used: 'bm25' },
    prompt_hash: 'e'.repeat(64), maker_id: null, checker_id: null, checker_reason: null,
    created_at: '2026-12-11T09:00:00Z', updated_at: '2026-12-11T09:00:00Z', submitted_at: null, reviewed_at: null,
    ...overrides,
  };
}

function createInitialState(): MockServerState {
  const now = '2026-12-11T09:00:00Z';
  return {
    activeWorkspaceId: WS_GEN2_ID,
    generation: 2,
    currentPolicyId: POL_V1_ID,
    currentPolicyVersion: 1,
    proposals: [
      {
        workspace_id: WS_GEN2_ID,
        id: PROP_HBS_ID,
        ticker: 'HBS',
        exchange: 'HNX',
        as_of: '2026-12-11',
        revision: 1,
        supersedes_id: null,
        base_policy_id: POL_V1_ID,
        run_id: RUN_ID,
        action: 'remove',
        current_ratio_pct: '40.00',
        proposed_ratio_pct: '0.00',
        p_ineligible_next: null,
        reasons: [
          {
            code: 'regulatory',
            category: 'regulatory',
            label: 'Official HNX non-marginable list addition',
            announce_date: '2026-12-11',
            source_url: 'https://hnx.vn/hbs',
          },
        ],
        status: 'proposed',
        created_at: '2026-12-10T09:00:00Z',
        updated_at: now,
        superseded_at: null,
      },
      {
        workspace_id: WS_GEN2_ID,
        id: PROP_AAA_ID,
        ticker: 'AAA',
        exchange: 'HOSE',
        as_of: '2026-12-11',
        revision: 1,
        supersedes_id: null,
        base_policy_id: POL_V1_ID,
        run_id: RUN_ID,
        action: 'cut_ratio',
        current_ratio_pct: '40.00',
        proposed_ratio_pct: '20.00',
        p_ineligible_next: '0.65000000',
        reasons: [
          {
            code: 'model_cut_cap',
            category: 'model',
            label: 'Model p_ineligible >= 0.60 cap at 20%',
          },
        ],
        status: 'proposed',
        created_at: now,
        updated_at: now,
        superseded_at: null,
      },
    ],
    decisions: [],
    batches: [],
    batchItemsByBatch: {},
    policies: [
      {
        workspace_id: WS_GEN2_ID,
        id: POL_V1_ID,
        version: 1,
        parent_id: null,
        batch_id: null,
        as_of: '2026-12-11',
        approved_by: null,
        approved_at: now,
        source_kind: 'bootstrap',
      },
    ],
    policyItemsByPolicy: {
      [POL_V1_ID]: [
        { workspace_id: WS_GEN2_ID, policy_id: POL_V1_ID, exchange: 'HNX', ticker: 'HBS', ratio_pct: '40.00' },
        { workspace_id: WS_GEN2_ID, policy_id: POL_V1_ID, exchange: 'HOSE', ticker: 'AAA', ratio_pct: '40.00' },
      ],
      [POL_V2_ID]: [
        { workspace_id: WS_GEN2_ID, policy_id: POL_V2_ID, exchange: 'HNX', ticker: 'HBS', ratio_pct: '0.00' },
        { workspace_id: WS_GEN2_ID, policy_id: POL_V2_ID, exchange: 'HOSE', ticker: 'AAA', ratio_pct: '30.00' },
      ],
    },
    auditEvents: [
      {
        workspace_id: WS_GEN2_ID,
        event_id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1',
        entity_type: 'policy_version',
        entity_id: POL_V1_ID,
        action: 'bootstrap_policy',
        actor_id: '00000000-0000-0000-0000-000000000001',
        actor_role: 'system',
        before_state: null,
        after_state: { version: 1, source_kind: 'bootstrap' },
        reason: 'Initial policy v1 baseline',
        request_id: 'ffffffff-ffff-4fff-8fff-fffffffffff1',
        created_at: '2026-12-11T08:00:00Z',
      },
      {
        workspace_id: WS_GEN2_ID,
        event_id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee2',
        entity_type: 'desk_run',
        entity_id: RUN_ID,
        action: 'publish_run',
        actor_id: '00000000-0000-0000-0000-000000000001',
        actor_role: 'system',
        before_state: null,
        after_state: { as_of: '2026-12-11' },
        reason: 'Daily EOD proposals published',
        request_id: 'ffffffff-ffff-4fff-8fff-fffffffffff2',
        created_at: '2026-12-11T08:05:00Z',
      },
    ],
    callRecomputingRemaining: 0,
    forceNextDecision409: false,
    failSupersededMemoReads: false,
    forceNextDecision503: false,
    forceNextMutationRetired409: false,
    forceOffline503: false,
    forceSessionVisitor503: false,
    forceRefreshToken400: false,
    forceBatchDetail503: false,
    delayNextCallsV1: false,
    delayedCallsGate: null,
    decisionIdempotencyKeys: [],
    createBatchPayloads: [],
    observedAuthHeaders: [],
    restTableRequests: [],
    memos: [seedMemo(WS_GEN2_ID, MEMO_SEED_ID)],
    memoRevisions: [],
  };
}

function createGate() {
  let markStarted!: () => void;
  let release!: () => void;
  const started = new Promise<void>((resolve) => {
    markStarted = resolve;
  });
  const waitToRelease = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { started, markStarted, waitToRelease, release };
}

async function installDeskMocks(page: Page, state: MockServerState) {
  await page.route(`${MOCK_SUPABASE_URL}/**`, async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.startsWith('/rest/v1/')) {
      state.restTableRequests.push(url.pathname);
      await route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ message: 'Forbidden' }) });
      return;
    }

    if (url.pathname === '/auth/v1/token') {
      const body = route.request().postDataJSON() as { email?: string; password?: string; refresh_token?: string };
      if (body.refresh_token && state.forceRefreshToken400) {
        await route.fulfill({
          status: 400,
          contentType: 'application/json',
          body: JSON.stringify({ error: 'invalid_grant', error_description: 'Refresh token revoked' }),
        });
        return;
      }
      let email = body.email ?? '';
      let userId = MAKER_ID;
      let accessToken = 'mock-maker-token';
      let refreshToken = 'mock-maker-refresh';

      if (body.refresh_token === 'mock-checker-refresh' || email === CHECKER_EMAIL) {
        if (body.email && body.password !== CHECKER_PASS) {
          await route.fulfill({
            status: 400,
            contentType: 'application/json',
            body: JSON.stringify({ error: 'invalid_grant', error_description: 'Invalid login credentials' }),
          });
          return;
        }
        email = CHECKER_EMAIL;
        userId = CHECKER_ID;
        accessToken = 'mock-checker-token';
        refreshToken = 'mock-checker-refresh';
      } else if (body.refresh_token === 'mock-maker-refresh' || email === MAKER_EMAIL) {
        if (body.email && body.password !== MAKER_PASS) {
          await route.fulfill({
            status: 400,
            contentType: 'application/json',
            body: JSON.stringify({ error: 'invalid_grant', error_description: 'Invalid login credentials' }),
          });
          return;
        }
        email = MAKER_EMAIL;
        userId = MAKER_ID;
        accessToken = 'mock-maker-token';
        refreshToken = 'mock-maker-refresh';
      } else {
        await route.fulfill({
          status: 400,
          contentType: 'application/json',
          body: JSON.stringify({ error: 'invalid_grant', error_description: 'Invalid login credentials' }),
        });
        return;
      }

      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          access_token: accessToken,
          token_type: 'bearer',
          expires_in: 3600,
          expires_at: Math.floor(Date.now() / 1000) + 3600,
          refresh_token: refreshToken,
          user: {
            id: userId,
            aud: 'authenticated',
            role: 'authenticated',
            email,
            user_metadata: {},
            app_metadata: {},
            created_at: '2026-12-01T00:00:00Z',
          },
        }),
      });
      return;
    }

    if (url.pathname === '/auth/v1/user') {
      const auth = route.request().headers()['authorization'] ?? '';
      if (auth === 'Bearer mock-maker-token') {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ id: MAKER_ID, email: MAKER_EMAIL, aud: 'authenticated' }),
        });
        return;
      }
      if (auth === 'Bearer mock-checker-token') {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ id: CHECKER_ID, email: CHECKER_EMAIL, aud: 'authenticated' }),
        });
        return;
      }
      await route.fulfill({ status: 401, contentType: 'application/json', body: JSON.stringify({ message: 'Unauthorized' }) });
      return;
    }

    if (url.pathname === '/auth/v1/logout') {
      await route.fulfill({ status: 204, body: '' });
      return;
    }

    await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ message: 'Not found' }) });
  });

  await page.route('**/api/desk/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const pathname = url.pathname;
    const method = req.method();
    const auth = req.headers()['authorization'] ?? '';
    state.observedAuthHeaders.push({ path: pathname, auth });
    const actor =
      auth === 'Bearer mock-maker-token'
        ? { user_id: MAKER_ID, email: MAKER_EMAIL, authenticated: true, role: 'maker' as const }
        : auth === 'Bearer mock-checker-token'
          ? { user_id: CHECKER_ID, email: CHECKER_EMAIL, authenticated: true, role: 'checker' as const }
          : { user_id: null, email: null, authenticated: false, role: 'visitor' as const };

    if (pathname === '/api/desk/session' && method === 'GET') {
      if (!auth && state.forceSessionVisitor503) {
        await route.fulfill({
          status: 503,
          contentType: 'application/json',
          headers: { 'Cache-Control': 'no-store' },
          body: JSON.stringify({ detail: 'Visitor session metadata unavailable' }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        headers: { 'Cache-Control': 'no-store' },
        body: JSON.stringify({
          actor: {
            user_id: actor.user_id,
            email: actor.email,
            authenticated: actor.authenticated,
          },
          role: actor.role,
          workspace_id: state.activeWorkspaceId,
          generation: state.generation,
          current_policy_id: state.currentPolicyId,
          demo_login: {
            enabled: true,
            maker_email: MAKER_EMAIL,
            maker_password: MAKER_PASS,
            checker_email: CHECKER_EMAIL,
            checker_password: CHECKER_PASS,
            supabase_url: MOCK_SUPABASE_URL,
            supabase_anon_key: MOCK_ANON_KEY,
            reset_schedule: 'Nightly at 00:17 ICT (17:17 UTC); retired demo workspaces retained 7 days',
          },
        }),
      });
      return;
    }

    const wsMatch = pathname.match(/^\/api\/desk\/workspaces\/([^/]+)(\/.*)$/);
    if (!wsMatch) {
      await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'Not found' }) });
      return;
    }
    const wsId = wsMatch[1];
    const subPath = wsMatch[2];

    if (method === 'POST' && state.forceNextMutationRetired409) {
      state.forceNextMutationRetired409 = false;
      state.activeWorkspaceId = WS_GEN3_ID;
      state.generation = 3;
      state.proposals = state.proposals.map((p) => ({
        ...p,
        workspace_id: WS_GEN3_ID,
        status: 'proposed',
        revision: 1,
      }));
      await route.fulfill({
        status: 409,
        contentType: 'application/json',
        body: JSON.stringify({
          detail: {
            message: 'This demo workspace generation has been retired and is read-only.',
            code: 'workspace_retired',
            active_workspace_id: WS_GEN3_ID,
          },
        }),
      });
      return;
    }

    if (state.forceOffline503 && subPath !== '/session') {
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Desk service temporarily unavailable' }),
      });
      return;
    }

    if (subPath === '/proposals' && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          items: state.proposals,
          next_cursor: null,
          limit: 100,
          workspace_id: wsId,
        }),
      });
      return;
    }

    if (subPath === '/decisions' && method === 'GET') {
      const propFilter = url.searchParams.get('proposal_id');
      const filtered = propFilter
        ? state.decisions.filter((d) => d.proposal_id === propFilter)
        : state.decisions;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          items: filtered,
          next_cursor: null,
          limit: 100,
          workspace_id: wsId,
        }),
      });
      return;
    }

    const decideMatch = subPath.match(/^\/proposals\/([^/]+)\/decisions$/);
    if (decideMatch && method === 'POST') {
      const idemHeader = req.headers()['idempotency-key'] ?? '';
      if (idemHeader) state.decisionIdempotencyKeys.push(idemHeader);
      if (state.forceNextDecision503) {
        state.forceNextDecision503 = false;
        await route.fulfill({
          status: 503,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Transient decision service outage' }),
        });
        return;
      }
      if (actor.role !== 'maker') {
        await route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ detail: 'Maker role required.' }) });
        return;
      }
      const propId = decideMatch[1];
      const body = req.postDataJSON() as {
        action: 'approve' | 'override';
        ratio_pct?: number | null;
        reason?: string | null;
        expected_revision: number;
      };
      if (state.forceNextDecision409) {
        state.forceNextDecision409 = false;
        const idx = state.proposals.findIndex((p) => p.id === propId);
        if (idx >= 0) {
          const prev = state.proposals[idx];
          state.proposals[idx] = {
            ...prev,
            status: 'superseded',
            superseded_at: '2026-12-12T08:00:00Z',
          };
          state.proposals.push({
            ...prev,
            id: PROP_AAA_REV2_ID,
            supersedes_id: propId,
            revision: 2,
            as_of: '2026-12-12',
            proposed_ratio_pct: '20.00',
            status: 'proposed',
            reasons: [{ code: 'model_cut_cap', message: 'Refreshed 2026-12-12 evidence (p=0.69)' }],
          });
        }
        await route.fulfill({
          status: 409,
          contentType: 'application/json',
          body: JSON.stringify({
            detail: 'Stale proposal revision: evidence has been updated to revision 2. Please review new evidence.',
          }),
        });
        return;
      }
      const prop = state.proposals.find((p) => p.id === propId);
      if (!prop) {
        await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'Proposal not found.' }) });
        return;
      }
      if (body.action === 'override' && (!body.reason || !body.reason.trim())) {
        await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({ detail: 'Override reason is required.' }) });
        return;
      }
      const decId = prop.ticker === 'HBS' ? DEC_HBS_ID : DEC_AAA_ID;
      const ratioPct =
        body.action === 'override' && body.ratio_pct !== undefined && body.ratio_pct !== null
          ? Number(body.ratio_pct).toFixed(2)
          : String(prop.proposed_ratio_pct);
      const decision = {
        workspace_id: wsId,
        id: decId,
        proposal_id: propId,
        proposal_revision: Number(prop.revision),
        maker_id: MAKER_ID,
        action: body.action,
        ratio_pct: ratioPct,
        reason: body.reason ?? null,
        created_at: '2026-12-11T09:15:00Z',
      };
      state.decisions = [...state.decisions.filter((d) => d.proposal_id !== propId), decision];
      prop.status = 'decided';
      state.auditEvents.unshift({
        workspace_id: wsId,
        event_id: `eeeeeeee-eeee-4eee-8eee-${String(state.auditEvents.length + 10).padStart(12, '0')}`,
        entity_type: 'decision',
        entity_id: decId,
        action: body.action === 'override' ? 'override_proposal' : 'approve_proposal',
        actor_id: MAKER_ID,
        actor_role: 'maker',
        before_state: { status: 'proposed', ratio_pct: prop.current_ratio_pct },
        after_state: { status: 'decided', ratio_pct: ratioPct, ticker: prop.ticker },
        reason: body.reason ?? 'Approved model/regulatory proposal',
        request_id: 'ffffffff-ffff-4fff-8fff-fffffffffff3',
        created_at: '2026-12-11T09:15:00Z',
      });
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(decision) });
      return;
    }

    if (subPath === '/batches' && method === 'GET') {
      const cursor = url.searchParams.get('cursor');
      const limitParam = Number.parseInt(url.searchParams.get('limit') ?? '100', 10);
      const limit = Number.isFinite(limitParam) && limitParam > 0 ? limitParam : 100;
      const offset = cursor && /^\d+$/.test(cursor) ? Number.parseInt(cursor, 10) : 0;
      const pageItems = state.batches.slice(offset, offset + limit);
      const nextCursor = offset + limit < state.batches.length ? String(offset + limit) : null;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          items: pageItems,
          next_cursor: nextCursor,
          limit,
          workspace_id: wsId,
        }),
      });
      return;
    }

    const batchDetailMatch = subPath.match(/^\/batches\/([^/]+)$/);
    if (batchDetailMatch && method === 'GET') {
      if (state.forceBatchDetail503) {
        await route.fulfill({
          status: 503,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Batch detail temporarily unavailable' }),
        });
        return;
      }
      const bId = batchDetailMatch[1];
      const batch = state.batches.find((b) => b.id === bId);
      if (!batch) {
        await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'Batch not found.' }) });
        return;
      }
      const links = state.batchItemsByBatch[bId] ?? [];
      const items = links
        .map((link) => {
          const decision = state.decisions.find((d) => d.id === link.decision_id);
          const proposal = state.proposals.find((p) => p.id === link.proposal_id);
          if (!decision || !proposal) return null;
          return {
            proposal_id: link.proposal_id,
            decision_id: link.decision_id,
            decision,
            proposal,
          };
        })
        .filter((x): x is NonNullable<typeof x> => x !== null);
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ batch, items }),
      });
      return;
    }

    if (subPath === '/batches' && method === 'POST') {
      if (actor.role !== 'maker') {
        await route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ detail: 'Maker role required.' }) });
        return;
      }
      const body = req.postDataJSON() as { decision_ids: string[]; base_policy_id: string; run_id: string };
      state.createBatchPayloads.push(body);
      const batch = {
        workspace_id: wsId,
        id: BATCH_ID,
        maker_id: MAKER_ID,
        base_policy_id: POL_V1_ID,
        run_id: RUN_ID,
        revision: 1,
        status: 'draft',
        checker_id: null,
        checker_reason: null,
        created_at: '2026-12-11T09:20:00Z',
        updated_at: '2026-12-11T09:20:00Z',
        submitted_at: null,
        reviewed_at: null,
        exported_at: null,
      };
      state.batchItemsByBatch[BATCH_ID] = body.decision_ids.map((decId) => {
        const dec = state.decisions.find((d) => d.id === decId);
        return {
          proposal_id: String(dec?.proposal_id ?? ''),
          decision_id: decId,
        };
      });
      state.batches = [batch, ...state.batches.filter((b) => b.id !== BATCH_ID)];
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(batch) });
      return;
    }

    const submitMatch = subPath.match(/^\/batches\/([^/]+)\/submit$/);
    if (submitMatch && method === 'POST') {
      if (actor.role !== 'maker') {
        await route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ detail: 'Maker role required.' }) });
        return;
      }
      const batch = state.batches.find((b) => b.id === submitMatch[1]);
      if (!batch) {
        await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'Batch not found.' }) });
        return;
      }
      batch.status = 'submitted';
      batch.revision = 2;
      batch.submitted_at = '2026-12-11T09:25:00Z';
      for (const p of state.proposals) {
        if (p.status === 'decided') p.status = 'submitted';
      }
      state.auditEvents.unshift({
        workspace_id: wsId,
        event_id: `eeeeeeee-eeee-4eee-8eee-${String(state.auditEvents.length + 10).padStart(12, '0')}`,
        entity_type: 'batch',
        entity_id: BATCH_ID,
        action: 'submit_batch',
        actor_id: MAKER_ID,
        actor_role: 'maker',
        before_state: { status: 'draft' },
        after_state: { status: 'submitted' },
        reason: 'Submitted batch for checker approval',
        request_id: 'ffffffff-ffff-4fff-8fff-fffffffffff4',
        created_at: '2026-12-11T09:25:00Z',
      });
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(batch) });
      return;
    }

    const discardMatch = subPath.match(/^\/batches\/([^/]+)\/discard$/);
    if (discardMatch && method === 'POST') {
      const batch = state.batches.find((b) => b.id === discardMatch[1]);
      if (!batch || actor.role !== 'maker') {
        await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'Batch not found.' }) });
        return;
      }
      batch.status = 'invalidated';
      batch.revision = 2;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(batch) });
      return;
    }

    const reviewMatch = subPath.match(/^\/batches\/([^/]+)\/review$/);
    if (reviewMatch && method === 'POST') {
      if (actor.role !== 'checker') {
        await route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ detail: 'Checker role required.' }) });
        return;
      }
      const body = req.postDataJSON() as { action: 'approve' | 'reject'; reason?: string | null };
      const batch = state.batches.find((b) => b.id === reviewMatch[1]);
      if (!batch) {
        await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'Batch not found.' }) });
        return;
      }
      if (body.action === 'approve') {
        batch.status = 'approved';
        batch.revision = 3;
        batch.checker_id = CHECKER_ID;
        batch.checker_reason = body.reason ?? 'Approved by Head of Risk';
        batch.reviewed_at = '2026-12-11T09:30:00Z';
        state.currentPolicyId = POL_V2_ID;
        state.currentPolicyVersion = 2;
        state.callRecomputingRemaining = 1;
        for (const p of state.proposals) {
          if (p.status === 'submitted') p.status = 'approved';
        }
        const polV2 = {
          workspace_id: wsId,
          id: POL_V2_ID,
          version: 2,
          parent_id: POL_V1_ID,
          batch_id: BATCH_ID,
          as_of: '2026-12-11',
          approved_by: CHECKER_ID,
          approved_at: '2026-12-11T09:30:00Z',
          source_kind: 'approved_batch',
        };
        state.policies = [polV2, ...state.policies];
        state.auditEvents.unshift({
          workspace_id: wsId,
          event_id: `eeeeeeee-eeee-4eee-8eee-${String(state.auditEvents.length + 10).padStart(12, '0')}`,
          entity_type: 'batch',
          entity_id: BATCH_ID,
          action: 'approve_batch',
          actor_id: CHECKER_ID,
          actor_role: 'checker',
          before_state: { status: 'submitted' },
          after_state: { status: 'approved', policy_version: 2 },
          reason: batch.checker_reason,
          request_id: 'ffffffff-ffff-4fff-8fff-fffffffffff5',
          created_at: '2026-12-11T09:30:00Z',
        });
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            ...batch,
            policy_version: polV2,
            job_id: JOB_V2_ID,
            dispatched: true,
            dispatch_status: 'dispatched',
          }),
        });
        return;
      }
      batch.status = 'rejected';
      batch.checker_id = CHECKER_ID;
      batch.checker_reason = body.reason ?? 'Rejected';
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(batch) });
      return;
    }

    if (subPath === '/calls' && method === 'GET') {
      const capturedPolicyVersion = state.currentPolicyVersion;
      if (capturedPolicyVersion === 1 && state.delayNextCallsV1 && state.delayedCallsGate) {
        state.delayNextCallsV1 = false;
        const gate = state.delayedCallsGate;
        gate.markStarted();
        await gate.waitToRelease;
        try {
          await route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({
              workspace_id: wsId,
              status: 'ready',
              as_of: '2026-12-11',
              policy_id: POL_V1_ID,
              policy_version: 1,
              policy_source_kind: 'bootstrap',
              snapshot_id: SNAP_V1_ID,
              book_id: BOOK_ID,
              run_id: RUN_ID,
              data_mode: 'full_market_live',
              ltv_basis: 'approved_collateral',
              synthetic: true,
              items: [
                {
                  account_id: 'ACC-0001',
                  loan_vnd: 340_000_000,
                  market_collateral_now_vnd: 1_000_000_000,
                  approved_collateral_now_vnd: 500_000_000,
                  approved_collateral_stress_vnd: 450_000_000,
                  ltv_now: 0.68,
                  ltv_stress: 0.75555556,
                  market_ltv_now: 0.34,
                  market_ltv_stress: 0.37777778,
                  status_now: 'OK',
                  status_stress: 'MARGIN_CALL',
                  shortfall_vnd: 25_000_000,
                  newly_crossing: true,
                  zero_capacity: false,
                  data_quality: 'OK',
                  missing_tickers: [],
                },
              ],
              next_cursor: null,
              limit: 100,
              total_rows: 1,
              job_id: null,
              job_status: null,
            }),
          });
        } catch {
          // Request may already have been aborted by CallListPanel cancellation — that's expected!
        }
        return;
      }

      if (state.currentPolicyVersion === 2 && state.callRecomputingRemaining > 0) {
        state.callRecomputingRemaining -= 1;
        await route.fulfill({
          status: 202,
          contentType: 'application/json',
          body: JSON.stringify({
            workspace_id: wsId,
            status: 'recomputing',
            as_of: '2026-12-11',
            policy_id: POL_V2_ID,
            policy_version: 2,
            policy_source_kind: 'approved_batch',
            snapshot_id: null,
            book_id: BOOK_ID,
            run_id: RUN_ID,
            data_mode: 'full_market_live',
            ltv_basis: 'approved_collateral',
            synthetic: true,
            items: [],
            next_cursor: null,
            limit: 100,
            total_rows: 0,
            job_id: JOB_V2_ID,
            job_status: 'running',
          }),
        });
        return;
      }

      const isV2 = state.currentPolicyVersion === 2;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          workspace_id: wsId,
          status: 'ready',
          as_of: '2026-12-11',
          policy_id: isV2 ? POL_V2_ID : POL_V1_ID,
          policy_version: isV2 ? 2 : 1,
          policy_source_kind: isV2 ? 'approved_batch' : 'bootstrap',
          snapshot_id: isV2 ? SNAP_V2_ID : SNAP_V1_ID,
          book_id: BOOK_ID,
          run_id: RUN_ID,
          data_mode: 'full_market_live',
          ltv_basis: 'approved_collateral',
          synthetic: true,
          items: [
            {
              account_id: 'ACC-0001',
              loan_vnd: 340_000_000,
              market_collateral_now_vnd: 1_000_000_000,
              approved_collateral_now_vnd: isV2 ? 400_000_000 : 500_000_000,
              approved_collateral_stress_vnd: isV2 ? 360_000_000 : 450_000_000,
              ltv_now: isV2 ? 0.85 : 0.68,
              ltv_stress: isV2 ? 0.94444444 : 0.75555556,
              market_ltv_now: 0.34,
              market_ltv_stress: 0.37777778,
              status_now: isV2 ? 'FORCE_SELL' : 'OK',
              status_stress: isV2 ? 'FORCE_SELL' : 'MARGIN_CALL',
              shortfall_vnd: isV2 ? 88_000_000 : 25_000_000,
              newly_crossing: !isV2,
              zero_capacity: false,
              data_quality: 'OK',
              missing_tickers: [],
            },
            {
              account_id: 'ACC-0002',
              loan_vnd: 340_000_000,
              market_collateral_now_vnd: 1_000_000_000,
              approved_collateral_now_vnd: 500_000_000,
              approved_collateral_stress_vnd: 465_000_000,
              ltv_now: 0.68,
              ltv_stress: 0.7311828,
              market_ltv_now: 0.34,
              market_ltv_stress: 0.3655914,
              status_now: 'OK',
              status_stress: 'MARGIN_CALL',
              shortfall_vnd: 14_500_000,
              newly_crossing: true,
              zero_capacity: false,
              data_quality: 'OK',
              missing_tickers: [],
            },
            {
              account_id: 'ACC-MISS',
              loan_vnd: 50_000_000,
              market_collateral_now_vnd: 0,
              approved_collateral_now_vnd: 0,
              approved_collateral_stress_vnd: 0,
              ltv_now: null,
              ltv_stress: null,
              market_ltv_now: null,
              market_ltv_stress: null,
              status_now: 'DATA_MISSING',
              status_stress: 'DATA_MISSING',
              shortfall_vnd: 0,
              newly_crossing: false,
              zero_capacity: false,
              data_quality: 'DATA_MISSING',
              missing_tickers: ['HBS'],
            },
          ],
          next_cursor: null,
          limit: 100,
          total_rows: 3,
          job_id: null,
          job_status: null,
        }),
      });
      return;
    }

    const callExpMatch = subPath.match(/^\/calls\/([^/]+)\/exports$/);
    if (callExpMatch && method === 'POST') {
      const snapId = callExpMatch[1];
      const idemKey = req.headers()['idempotency-key'] ?? '00000000-0000-4000-8000-000000000009';
      const receipt = {
        export_id: CALL_EXPORT_ID,
        artifact_id: ARTIFACT_CALL_ID,
        workspace_id: wsId,
        package_kind: 'call_only',
        batch_id: null,
        policy_id: state.currentPolicyId,
        policy_version: state.currentPolicyVersion,
        call_snapshot_id: snapId,
        as_of: '2026-12-11',
        schema_version: 'desk-export/1',
        historical_policy: false,
        current_policy_id: state.currentPolicyId,
        actor_id: actor.user_id ?? '00000000-0000-0000-0000-000000000002',
        actor_role: actor.role,
        idempotency_key: idemKey,
        replayed: false,
        status_code: 201,
        files: ['calls.csv', 'calls.json', 'manifest.json'],
        manifest: {
          schema_version: 'desk-export/1',
          package_kind: 'call_only',
          policy_id: state.currentPolicyId,
          policy_version: state.currentPolicyVersion,
          call_snapshot_id: snapId,
          files: [
            { filename: 'calls.csv', byte_count: 412, sha256: SHA_CALLS_CSV },
            { filename: 'calls.json', byte_count: 1024, sha256: SHA_CALLS_JSON },
          ],
        },
        audit_event_ids: ['eeeeeeee-eeee-4eee-8eee-eeeeeeeeee91'],
        created_at: '2026-12-11T09:26:00Z',
      };
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(receipt) });
      return;
    }

    const batchExpMatch = subPath.match(/^\/batches\/([^/]+)\/exports$/);
    if (batchExpMatch && method === 'POST') {
      const batch = state.batches.find((b) => b.id === batchExpMatch[1]);
      if (!batch || (batch.status !== 'approved' && batch.status !== 'exported')) {
        await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'Only approved batches can be exported.' }) });
        return;
      }
      batch.status = 'exported';
      batch.exported_at = '2026-12-11T09:35:00Z';
      const body = req.postDataJSON() as { call_snapshot_id: string };
      const idemKey = req.headers()['idempotency-key'] ?? '00000000-0000-4000-8000-000000000010';
      const receipt = {
        export_id: BATCH_EXPORT_ID,
        artifact_id: ARTIFACT_BATCH_ID,
        workspace_id: wsId,
        package_kind: 'approved_batch',
        batch_id: BATCH_ID,
        policy_id: POL_V2_ID,
        policy_version: 2,
        call_snapshot_id: body.call_snapshot_id,
        as_of: '2026-12-11',
        schema_version: 'desk-export/1',
        historical_policy: false,
        current_policy_id: POL_V2_ID,
        actor_id: actor.user_id ?? CHECKER_ID,
        actor_role: actor.role,
        idempotency_key: idemKey,
        replayed: false,
        status_code: 201,
        files: ['policy.csv', 'policy.json', 'calls.csv', 'calls.json', 'manifest.json'],
        manifest: {
          schema_version: 'desk-export/1',
          package_kind: 'approved_batch',
          batch_id: BATCH_ID,
          policy_id: POL_V2_ID,
          policy_version: 2,
          call_snapshot_id: body.call_snapshot_id,
          files: [
            { filename: 'policy.csv', byte_count: 256, sha256: SHA_POLICY_CSV },
            { filename: 'policy.json', byte_count: 612, sha256: SHA_POLICY_JSON },
            { filename: 'calls.csv', byte_count: 412, sha256: SHA_CALLS_CSV },
            { filename: 'calls.json', byte_count: 1024, sha256: SHA_CALLS_JSON },
          ],
        },
        audit_event_ids: ['eeeeeeee-eeee-4eee-8eee-eeeeeeeeee92'],
        created_at: '2026-12-11T09:35:00Z',
      };
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(receipt) });
      return;
    }

    const dlMatch = subPath.match(/^\/exports\/([^/]+)\/files\/([^/]+)$/);
    if (dlMatch && method === 'GET') {
      const filename = decodeURIComponent(dlMatch[2]);
      await route.fulfill({
        status: 200,
        contentType: filename.endsWith('.csv') ? 'text/csv; charset=utf-8' : 'application/json',
        headers: {
          'Content-Disposition': `attachment; filename="${filename}"`,
          'X-Export-Sha256': SHA_POLICY_CSV,
        },
        body: filename.endsWith('.csv') ? 'schema_version,ticker\ndesk-export/1,HBS\n' : '{"schema_version":"desk-export/1"}',
      });
      return;
    }

    if (subPath === '/policies' && method === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          items: state.policies,
          next_cursor: null,
          limit: 100,
          workspace_id: wsId,
        }),
      });
      return;
    }

    const polSnapMatch = subPath.match(/^\/policies\/([^/]+)$/);
    if (polSnapMatch && method === 'GET') {
      const pid = polSnapMatch[1];
      const version = state.policies.find((p) => p.id === pid);
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          version: version ?? state.policies[0],
          items: state.policyItemsByPolicy[pid] ?? [],
        }),
      });
      return;
    }

    if (subPath === '/audit' && method === 'GET') {
      const cursor = url.searchParams.get('cursor');
      const offset = cursor && /^\d+$/.test(cursor) ? Number.parseInt(cursor, 10) : 0;
      const pageItems = state.auditEvents.slice(offset, offset + 2);
      const nextCursor = offset + 2 < state.auditEvents.length ? String(offset + 2) : null;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          items: pageItems,
          next_cursor: nextCursor,
          limit: 2,
          workspace_id: wsId,
        }),
      });
      return;
    }

    // ---- Phase 4 memo routes (mirror api/desk_routes.py role and revision rules) ----
    const memoJson = async (status: number, body: unknown) =>
      route.fulfill({ status, contentType: 'application/json', headers: { 'Cache-Control': 'no-store' }, body: JSON.stringify(body) });
    const addMemoRevision = (memo: Record<string, any>, role: string, note: string | null) =>
      state.memoRevisions.push({
        workspace_id: memo.workspace_id, id: `rev-${memo.id}-${memo.revision}`, memo_id: memo.id, revision: memo.revision,
        editor_id: actor.user_id ?? 'system', editor_role: role, source_kind: memo.source_kind, sections: memo.sections,
        rendered_markdown: memo.rendered_markdown, citations: memo.citations, guard_meta: memo.guard_meta,
        edit_note: note, created_at: '2026-12-11T10:00:00Z',
      });
    if (subPath === '/memos' && method === 'GET') {
      // Newest first, paged by an offset cursor like the batches route.
      const all = state.memos.filter((m) => m.workspace_id === wsId).slice().reverse();
      const cursor = url.searchParams.get('cursor');
      const limitParam = Number.parseInt(url.searchParams.get('limit') ?? '100', 10);
      const limit = Number.isFinite(limitParam) && limitParam > 0 ? limitParam : 100;
      const offset = cursor && /^\d+$/.test(cursor) ? Number.parseInt(cursor, 10) : 0;
      const items = all.slice(offset, offset + limit);
      const nextCursor = offset + limit < all.length ? String(offset + limit) : null;
      await memoJson(200, { items, next_cursor: nextCursor, limit, workspace_id: wsId });
      return;
    }
    if (subPath === '/memos/draft' && method === 'POST') {
      if (actor.role === 'visitor') return void (await memoJson(403, { detail: 'Drafting a memo requires the maker or checker role.' }));
      const protectedMemo = state.memos.find((m) => m.workspace_id === wsId && m.as_of === '2026-12-11' &&
        (m.status === 'submitted' || m.status === 'approved' || (m.status === 'draft' && m.source_kind === 'maker_edit')));
      if (protectedMemo) {
        await memoJson(200, { workspace_id: wsId, memo_id: protectedMemo.id, memo: protectedMemo, created: false, skipped: true,
          replayed: false, skip_reason: 'existing_demo_memo_protected' });
        return;
      }
      for (const m of state.memos) if (m.workspace_id === wsId && (m.status === 'draft' || m.status === 'rejected')) m.status = 'superseded';
      const memo = seedMemo(wsId, `dddddddd-dddd-4ddd-8ddd-${String(state.memos.length + 1).padStart(12, '0')}`);
      state.memos.push(memo);
      addMemoRevision(memo, actor.role, null);
      await memoJson(201, { workspace_id: wsId, memo_id: memo.id, memo, created: true, skipped: false, replayed: false, skip_reason: null });
      return;
    }
    const memoMatch = subPath.match(/^\/memos\/([^/]+)(\/(edit|submit|review))?$/);
    if (memoMatch) {
      const memo = state.memos.find((m) => m.workspace_id === wsId && m.id === memoMatch[1]);
      if (!memo) return void (await memoJson(404, { detail: 'Memo not found.' }));
      const action = memoMatch[3];
      if (!action && method === 'GET') {
        // Set by a test: reading a replaced draft fails, so its unsaved text must not depend on that read.
        if (state.failSupersededMemoReads && memo.status === 'superseded') {
          return void (await memoJson(503, { detail: 'Desk service unavailable' }));
        }
        await memoJson(200, { memo, revisions: state.memoRevisions.filter((r) => r.memo_id === memo.id) });
        return;
      }
      const body = (req.postDataJSON() ?? {}) as Record<string, any>;
      if (body.expected_revision !== memo.revision) {
        return void (await memoJson(409, { detail: { message: 'Memo changed since it was loaded.', code: 'stale_revision' } }));
      }
      if (action === 'edit' || action === 'submit') {
        if (actor.role !== 'maker') return void (await memoJson(403, { detail: 'Maker role required.' }));
        if (memo.status !== 'draft' && memo.status !== 'rejected') return void (await memoJson(409, { detail: 'Memo is not editable.' }));
        if (action === 'edit') {
          memo.sections = memo.sections.map((s: Record<string, any>) => ({
            ...s, body: (body.sections as Array<{ id: string; body: string }>).find((e) => e.id === s.id)?.body ?? s.body,
          }));
          memo.source_kind = 'maker_edit';
          memo.guard_meta = { ...memo.guard_meta, source: 'maker_edit' };
        } else {
          memo.status = 'submitted';
        }
        memo.maker_id = actor.user_id;
        memo.revision += 1;
        addMemoRevision(memo, 'maker', action === 'edit' ? (body.edit_note ?? null) : null);
        await memoJson(200, memo);
        return;
      }
      if (action === 'review') {
        if (actor.role !== 'checker') return void (await memoJson(403, { detail: 'Checker role required.' }));
        if (memo.maker_id === actor.user_id) return void (await memoJson(403, { detail: 'Self-check prohibited.' }));
        if (body.action === 'reject' && !String(body.reason ?? '').trim()) return void (await memoJson(422, { detail: 'Reason required.' }));
        memo.status = body.action === 'approve' ? 'approved' : 'rejected';
        memo.checker_id = actor.user_id;
        memo.checker_reason = body.action === 'approve' ? null : body.reason;
        memo.revision += 1;
        addMemoRevision(memo, 'checker', null);
        await memoJson(200, memo);
        return;
      }
    }

    await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'Unknown endpoint' }) });
  });
}

/** Rows open the review pane; decisions are made there. */
async function openProposal(panel: Locator, ticker: string) {
  await panel.locator('[data-testid="proposals-table"] tbody tr', { hasText: ticker }).click();
  await expect(panel.getByRole('region', { name: 'Proposal review' })).toContainText(ticker);
}
async function startOverride(panel: Locator, ticker: string, ratio: string, reason: string) {
  await openProposal(panel, ticker);
  await panel.getByRole('radio', { name: 'Override ratio' }).check();
  await panel.getByLabel('New margin ratio').selectOption(ratio);
  await panel.getByLabel(/Reason for decision/).fill(reason);
}
async function saveDecision(panel: Locator) {
  await panel.getByRole('button', { name: 'Save decision' }).click();
}
async function acceptProposal(panel: Locator, ticker: string) {
  await openProposal(panel, ticker);
  await saveDecision(panel);
  await expect(panel.locator('tr', { hasText: ticker })).toContainText(/decided/i);
}

test('desk_roles_versions_and_exports', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);

  await page.goto('/');
  // Wait for bundle to finish loading
  await expect(page.locator('.topbar')).toBeVisible();

  // Navigate to DESK via sidebar
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();

  // Anonymous visitor sees all three panels, demo credentials, reset notice, and read-only guard
  await expect(page.locator('[data-panel-id="proposals"]')).toBeVisible();
  await expect(page.locator('[data-panel-id="calls"]')).toBeVisible();
  await expect(page.locator('[data-panel-id="audit"]')).toBeVisible();
  await expect(page.getByText(/Nightly at 00:17 ICT/i)).toBeVisible();
  await expect(page.getByText(MAKER_EMAIL)).toBeVisible();
  await expect(page.getByText(CHECKER_EMAIL)).toBeVisible();

  // Visitor cannot decide
  const proposalsPanel = page.locator('[data-panel-id="proposals"]');
  await expect(proposalsPanel.getByText(/Read-only visitor/i)).toBeVisible();
  await expect(proposalsPanel.getByRole('button', { name: 'Save decision' })).toHaveCount(0);

  // Check HBS regulatory details, source link, null p_ineligible as Unavailable, and evidence date
  const hbsRow = proposalsPanel.locator('tr', { hasText: 'HBS' });
  await expect(hbsRow).toContainText('40%');
  await expect(hbsRow).toContainText('0%');
  await expect(hbsRow).toContainText(/Unavailable/i);
  await expect(hbsRow).toContainText('11 Dec 2026');
  await openProposal(proposalsPanel, 'HBS');
  const regLink = proposalsPanel.locator('a[href="https://hnx.vn/hbs"]');
  await expect(regLink).toBeVisible();

  // CALL panel: synthetic book, approved v1, 0.68 -> 0.75555556, VND 25,000,000 shortfall, DATA_MISSING group
  const callPanel = page.locator('[data-panel-id="calls"]');
  await expect(callPanel).toContainText(/Synthetic Book/i);
  await expect(callPanel).toContainText(/Policy v1/i);
  await expect(callPanel).toContainText('68.0%');
  await expect(callPanel).toContainText('75.6%');
  await expect(callPanel.getByTitle('Exact ratio 0.75555556')).toBeAttached();
  await expect(callPanel).toContainText('25,000,000');
  await expect(callPanel).toContainText('ACC-MISS');
  await expect(callPanel).toContainText('DATA_MISSING');

  // Sign in as Maker using DeskLogin
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);
  expect(state.restTableRequests).toEqual([]);

  // Maker cannot submit empty/whitespace override reason on AAA
  const aaaRow = proposalsPanel.locator('tr', { hasText: 'AAA' });
  await startOverride(proposalsPanel, 'AAA', '30', '   ');
  await saveDecision(proposalsPanel);
  await expect(proposalsPanel.getByText(/override needs a reason/i)).toBeVisible();

  // Valid override on AAA (40% -> 30%, reason "liquidity cut")
  await proposalsPanel.getByLabel(/Reason for decision/).fill('liquidity cut');
  await saveDecision(proposalsPanel);
  await expect(aaaRow).toContainText('liquidity cut');
  await expect(aaaRow).toContainText(/decided/i);

  // Approve HBS regulatory removal
  await acceptProposal(proposalsPanel, 'HBS');
  await expect(hbsRow).toContainText(/decided/i);

  // Create and submit batch as Maker
  await proposalsPanel.getByRole('button', { name: /Create Batch/i }).click();
  await expect(proposalsPanel).toContainText(/draft/i);
  await proposalsPanel.getByRole('button', { name: /Submit Batch/i }).click();
  await expect(proposalsPanel).toContainText(/submitted/i);

  // Maker cannot approve/reject own submitted batch; Policy export is NOT enabled while pending
  await expect(proposalsPanel.getByRole('button', { name: /Approve Batch/i })).toHaveCount(0);
  const policyExportBtnPending = proposalsPanel.getByRole('button', { name: /Export Policy/i });
  if ((await policyExportBtnPending.count()) > 0) {
    await expect(policyExportBtnPending).toBeDisabled();
  }

  // Pending v2 batch does NOT relabel CALL as v2
  await expect(callPanel).toContainText(/Policy v1/i);
  await expect(callPanel).not.toContainText(/Policy v2/i);

  // Call-only export works while batch is still pending
  await callPanel.getByRole('button', { name: /Export Call List/i }).click();
  await expect(callPanel).toContainText(SHA_CALLS_CSV.slice(0, 16));
  await expect(callPanel.getByRole('button', { name: /calls\.csv/i })).toBeVisible();

  // Sign out Maker and sign in as Checker
  await page.getByRole('button', { name: /Sign Out/i }).click();
  await page.getByRole('button', { name: /Sign In as Checker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/CHECKER/i);

  // Checker approves the submitted batch -> Policy v2
  await proposalsPanel.getByRole('button', { name: /Approve Batch/i }).click();

  // CALL shows recomputing until matching v2 snapshot arrives
  await expect(callPanel).toContainText(/Recomputing/i);
  // Trigger refresh / poll to get the v2 ready snapshot
  await callPanel.getByRole('button', { name: /Refresh/i }).click();
  await expect(callPanel).toContainText(/Policy v2/i);
  await expect(callPanel).toContainText('88,000,000');

  // Policy export activates only after checker approval -> exports 5 files with SHA-256 manifest
  await proposalsPanel.getByRole('button', { name: /Export Policy/i }).click();
  const auditPanel = page.locator('[data-panel-id="audit"]');
  await auditPanel.getByRole('button', { name: /^Exports/i }).click();
  await expect(auditPanel).toContainText('policy.csv');
  await expect(auditPanel).toContainText('policy.json');
  await expect(auditPanel).toContainText('calls.csv');
  await expect(auditPanel).toContainText('calls.json');
  await expect(auditPanel).toContainText('manifest.json');
  await expect(auditPanel).toContainText(SHA_POLICY_CSV.slice(0, 16));

  // Audit panel: paginated transitions & policy diff (v2 vs v1)
  await auditPanel.getByRole('button', { name: /^Audit Log/i }).click();
  await expect(auditPanel).toContainText('Approve batch');
  const loadMoreBtn = auditPanel.getByRole('button', { name: /Load More/i });
  for (let step = 0; step < 5 && (await loadMoreBtn.isVisible()); step += 1) {
    const prevRows = await auditPanel.locator('[data-testid="audit-log-table"] tbody tr').count();
    await loadMoreBtn.click();
    await expect(auditPanel.locator('[data-testid="audit-log-table"] tbody tr')).not.toHaveCount(prevRows);
  }
  await expect(auditPanel).toContainText('Bootstrap policy');

  await auditPanel.getByRole('button', { name: /^Policy History/i }).click();
  await expect(auditPanel).toContainText(/v2/i);
  await auditPanel.getByRole('button', { name: /Diff vs v1/i }).click();
  await expect(auditPanel).toContainText('AAA');
  await expect(auditPanel).toContainText('30%');
});

test('desk_stays_usable_after_a_save_and_a_draft_batch_can_be_discarded', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);
  const panel = page.locator('[data-panel-id="proposals"]');
  await expect(panel.locator('tr', { hasText: 'HBS' })).toBeVisible();

  // Reading the whole desk takes long; two saves in a row must not wait for it.
  await page.route(/\/proposals\?/, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 8_000));
    await route.fallback().catch(() => undefined);
  });
  const started = Date.now();
  await acceptProposal(panel, 'HBS');
  await startOverride(panel, 'AAA', '30', 'liquidity cut');
  await saveDecision(panel);
  await expect(panel.locator('tr', { hasText: 'AAA' })).toContainText(/decided/i);
  expect(Date.now() - started).toBeLessThan(7_000);
  // The list shows the decided ratio, and the proposed one beside it.
  await expect(panel.locator('tr', { hasText: 'AAA' })).toContainText('30%');

  await panel.getByRole('button', { name: /Create Batch/i }).click();
  await expect(panel.getByRole('button', { name: 'Submit batch' })).toBeEnabled();
  // Its members are not offered for a second batch, and cannot be changed while they are in this one.
  await expect(panel.getByLabel('Select HBS for batch')).toHaveCount(0);
  await openProposal(panel, 'HBS');
  await expect(panel).toContainText(/In draft batch/);
  await expect(panel.getByRole('button', { name: 'Save decision' })).toHaveCount(0);
  await panel.getByRole('button', { name: 'Open batch' }).click();
  await panel.getByRole('button', { name: 'Discard batch' }).click();
  await expect(panel).toContainText(/discarded. Its decisions are kept/);
  await expect(panel.getByLabel('Select HBS for batch')).toHaveCount(1);
});

test('the_new_call_list_opens_by_itself_after_an_approval', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);
  const panel = page.locator('[data-panel-id="proposals"]');
  await acceptProposal(panel, 'HBS');
  await panel.getByRole('button', { name: /Create Batch/i }).click();
  await panel.getByRole('button', { name: 'Submit batch' }).click();
  await expect(panel).toContainText(/submitted/i);
  await page.getByRole('button', { name: /Sign Out/i }).click();
  await page.getByRole('button', { name: /Sign In as Checker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/CHECKER/i);
  await panel.getByRole('button', { name: /Approve Batch/i }).click();
  const calls = page.locator('[data-panel-id="calls"]');
  await expect(calls).toContainText(/Recomputing/i);
  await expect(calls).toContainText(/Policy v2/i, { timeout: 20_000 });
  await expect(calls).toContainText('88,000,000');
});

test('desk_refresh_and_layout', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);

  await page.goto('/');
  await expect(page.locator('.topbar')).toBeVisible();

  // '/' + DESK / CALL / AUDIT command palette navigation
  await page.keyboard.press('/');
  await expect(page.locator('.cmdk-dialog')).toBeVisible();
  await page.locator('.cmdk-input').fill('CALL');
  await page.keyboard.press('Enter');
  await expect(page.locator('[data-panel-id="calls"]')).toHaveAttribute('data-focused-panel', 'true');

  await page.keyboard.press('/');
  await page.locator('.cmdk-input').fill('AUDIT');
  await page.keyboard.press('Enter');
  await expect(page.locator('[data-panel-id="audit"]')).toHaveAttribute('data-focused-panel', 'true');

  await page.keyboard.press('/');
  await page.locator('.cmdk-input').fill('DESK');
  await page.keyboard.press('Enter');
  await expect(page.locator('[data-panel-id="proposals"]')).toHaveAttribute('data-focused-panel', 'true');

  // Sign in as Maker
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);

  // 409 conflict keeps user-entered reason and asks to review new evidence
  state.forceNextDecision409 = true;
  const proposalsPanel = page.locator('[data-panel-id="proposals"]');
  const aaaRow = proposalsPanel.locator('tr', { hasText: 'AAA' });
  await startOverride(proposalsPanel, 'AAA', '30', 'keep my liquidity cut rationale');
  await saveDecision(proposalsPanel);

  await expect(proposalsPanel).toContainText(/409/);
  await expect(proposalsPanel).toContainText(/review.*new evidence/i);
  await expect(proposalsPanel.getByTestId('override-editor')).toBeVisible();
  await expect(proposalsPanel.getByRole('region', { name: 'Proposal review' })).toContainText(/12 Dec 2026, revision 2/);
  await expect(proposalsPanel.getByLabel(/Reason for decision/)).toHaveValue('keep my liquidity cut rationale');
  await expect(aaaRow).toContainText('12 Dec 2026');

  // Decide HBS so we have a selection, then trigger nightly workspace rotation (409 workspace_retired)
  const hbsRow = proposalsPanel.locator('tr', { hasText: 'HBS' });
  await acceptProposal(proposalsPanel, 'HBS');
  const rowCheckbox = proposalsPanel.locator('[data-testid="proposals-table"] input[type="checkbox"]').first();
  await expect(rowCheckbox).toBeChecked();
  await openProposal(proposalsPanel, 'AAA');
  await expect(proposalsPanel.getByLabel(/Reason for decision/)).toHaveValue('keep my liquidity cut rationale');
  state.forceNextMutationRetired409 = true;
  await saveDecision(proposalsPanel);
  await expect(page.locator('[data-testid="desk-generation-badge"]')).toContainText(/Gen 3/i);
  await expect(page.getByText(/rotated to generation 3/i)).toBeVisible();
  await expect(proposalsPanel.locator('[data-testid="proposals-table"] input[type="checkbox"]:checked')).toHaveCount(0);

  // Offline 503 retains last known read snapshot with STALE · OFFLINE badge and blocks writes
  state.forceOffline503 = true;
  await proposalsPanel.getByRole('button', { name: /Refresh/i }).click();
  await expect(proposalsPanel.getByTestId('proposals-stale-badge')).toBeVisible();
  await expect(proposalsPanel).toContainText('HBS');
  await expect(proposalsPanel.getByRole('button', { name: 'Save decision' })).toBeDisabled();
  state.forceOffline503 = false;
  await proposalsPanel.getByRole('button', { name: /Refresh/i }).click();
  await expect(proposalsPanel.getByTestId('proposals-stale-badge')).toHaveCount(0);

  // Unlock grid, drag a panel, verify vn_desk_layout_v2 persists after reload (and vn_risk_layout_v4 untouched)
  const riskLayoutBefore = await page.evaluate(() => localStorage.getItem('vn_risk_layout_v4'));
  await page.getByRole('button', { name: /Locked/i }).click();
  await expect(page.getByRole('button', { name: /Editing Grid/i })).toBeVisible();

  const auditHandle = page.locator('[data-panel-id="audit"] .panel-drag-handle');
  await auditHandle.scrollIntoViewIfNeeded();
  const handleBox = await auditHandle.boundingBox();
  expect(handleBox).not.toBeNull();
  if (handleBox) {
    await page.mouse.move(handleBox.x + handleBox.width / 2, handleBox.y + handleBox.height / 2);
    await page.mouse.down();
    await page.mouse.move(handleBox.x + handleBox.width / 2 + 120, handleBox.y + handleBox.height / 2 + 80, {
      steps: 8,
    });
    await page.mouse.up();
  }

  const savedDeskLayout = await page.evaluate(() => localStorage.getItem('vn_desk_layout_v2'));
  const savedRiskLayout = await page.evaluate(() => localStorage.getItem('vn_risk_layout_v4'));
  expect(savedDeskLayout).not.toBeNull();
  expect(savedDeskLayout).not.toBe(savedRiskLayout);
  expect(savedRiskLayout).toBe(riskLayoutBefore);

  // Position relative to another panel, once the drop animation has settled.
  const panelOffset = async () => {
    const box = await page.locator('[data-panel-id="audit"]').boundingBox();
    const grid = await page.locator('[data-panel-id="proposals"]').boundingBox();
    return box && grid ? [Math.round(box.x - grid.x), Math.round(box.y - grid.y)] : null;
  };
  let offsetBeforeReload = await panelOffset();
  await expect
    .poll(async () => {
      const previous = offsetBeforeReload;
      offsetBeforeReload = await panelOffset();
      return JSON.stringify(previous) === JSON.stringify(offsetBeforeReload);
    }, { intervals: [300] })
    .toBe(true);

  await page.reload();
  await expect(page.locator('.topbar')).toBeVisible();
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();
  const persistedAfterReload = await page.evaluate(() => localStorage.getItem('vn_desk_layout_v2'));
  expect(persistedAfterReload).toBe(savedDeskLayout);
  // The saved layout is applied, not only kept in storage: the dragged panel is back where it was left.
  await expect.poll(panelOffset).toEqual(offsetBeforeReload);

  // Maximize panel -> single mounted dialog, Escape restores
  await page.locator('[data-panel-id="proposals"] button[aria-label^="Maximize"]').click();
  const dialog = page.locator('[role="dialog"]');
  await expect(dialog).toBeVisible();
  await expect(page.locator('[data-testid="proposals-table"]')).toHaveCount(1);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(page.locator('[data-testid="proposals-table"]')).toHaveCount(1);

  // Classic and Dark themes retain tabular numerals
  const checkTabular = async () => {
    const numCell = page.locator('[data-panel-id="calls"] .mono').first();
    const fontVariant = await numCell.evaluate((el) => getComputedStyle(el).fontVariantNumeric);
    expect(fontVariant).toContain('tabular-nums');
  };
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'classic');
  await checkTabular();

  await page.getByRole('button', { name: /Dark/i }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await checkTabular();
});

test('desk_call_list_ignores_delayed_v1_response_across_approval', async ({ page }) => {
  const state = createInitialState();
  // Seed a submitted batch so Checker can approve it immediately
  state.decisions.push({
    workspace_id: WS_GEN2_ID,
    id: DEC_AAA_ID,
    proposal_id: PROP_AAA_ID,
    proposal_revision: 1,
    maker_id: MAKER_ID,
    action: 'override',
    ratio_pct: '30.00',
    reason: 'liquidity cut',
    created_at: '2026-12-11T09:15:00Z',
  });
  state.proposals[1].status = 'submitted';
  state.batches.push({
    workspace_id: WS_GEN2_ID,
    id: BATCH_ID,
    maker_id: MAKER_ID,
    base_policy_id: POL_V1_ID,
    run_id: RUN_ID,
    revision: 2,
    status: 'submitted',
    checker_id: null,
    checker_reason: null,
    created_at: '2026-12-11T09:20:00Z',
    submitted_at: '2026-12-11T09:25:00Z',
  });
  state.batchItemsByBatch[BATCH_ID] = [{ proposal_id: PROP_AAA_ID, decision_id: DEC_AAA_ID }];

  await installDeskMocks(page, state);
  await page.goto('/');
  await expect(page.locator('.topbar')).toBeVisible();
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();

  await page.getByRole('button', { name: /Sign In as Checker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/CHECKER/i);

  const callPanel = page.locator('[data-panel-id="calls"]');
  const proposalsPanel = page.locator('[data-panel-id="proposals"]');
  await expect(callPanel).toContainText(/Policy v1/i);

  // Trigger a v1 /calls read that stays in flight across batch approval
  const gate = createGate();
  state.delayedCallsGate = gate;
  state.delayNextCallsV1 = true;
  await callPanel.getByRole('button', { name: /Refresh/i }).click();
  await gate.started;

  // Approve the batch while the v1 /calls request is still pending
  await proposalsPanel.getByRole('button', { name: /Approve Batch/i }).click();
  await expect(callPanel).toContainText(/Recomputing/i);

  // Now release the delayed v1 response — it MUST be cancelled/ignored and never overwrite recomputing!
  gate.release();
  await page.waitForTimeout(250);
  await expect(callPanel).toContainText(/Recomputing/i);
  await expect(callPanel).not.toContainText('25,000,000');

  // Refresh to load the ready v2 snapshot and confirm v2 stays intact
  await callPanel.getByRole('button', { name: /Refresh/i }).click();
  await expect(callPanel).toContainText(/Policy v2/i);
  await expect(callPanel).toContainText('88,000,000');
});

test('desk_checker_fresh_context_inspects_frozen_batch_before_approval', async ({ browser }) => {
  const state = createInitialState();

  // Context 1: Maker creates decisions, creates batch, submits batch
  const makerContext = await browser.newContext();
  const makerPage = await makerContext.newPage();
  await installDeskMocks(makerPage, state);
  await makerPage.goto('/');
  await expect(makerPage.locator('.topbar')).toBeVisible();
  await makerPage.locator('.sidebar button[title="Risk Desk [DESK]"]').click();
  await makerPage.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(makerPage.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);

  const makerProposals = makerPage.locator('[data-panel-id="proposals"]');
  await startOverride(makerProposals, 'AAA', '30', 'liquidity cut');
  await saveDecision(makerProposals);
  await acceptProposal(makerProposals, 'HBS');
  await makerProposals.getByRole('button', { name: /Create Batch/i }).click();
  await makerProposals.getByRole('button', { name: /Submit Batch/i }).click();
  await expect(makerProposals).toContainText(/submitted/i);
  await makerContext.close();

  // Context 2: Brand-new Checker browser context with zero shared in-memory state
  const checkerContext = await browser.newContext();
  const checkerPage = await checkerContext.newPage();
  await installDeskMocks(checkerPage, state);

  // First verify that if batch detail fails to load, Checker cannot blindly approve
  state.forceBatchDetail503 = true;
  await checkerPage.goto('/');
  await expect(checkerPage.locator('.topbar')).toBeVisible();
  await checkerPage.locator('.sidebar button[title="Risk Desk [DESK]"]').click();
  await checkerPage.getByRole('button', { name: /Sign In as Checker/i }).click();
  await expect(checkerPage.locator('[data-testid="desk-role-badge"]')).toContainText(/CHECKER/i);

  const checkerProposals = checkerPage.locator('[data-panel-id="proposals"]');
  const approveBatchBtn = checkerProposals.getByRole('button', { name: /Approve Batch/i });
  await expect(approveBatchBtn).toBeDisabled();

  // Restore batch detail endpoint and refresh — frozen decisions & evidence appear before approval
  state.forceBatchDetail503 = false;
  await checkerProposals.getByRole('button', { name: /Refresh/i }).click();
  const batchDetail = checkerProposals.getByTestId(`batch-detail-${BATCH_ID}`);
  await expect(batchDetail).toBeVisible();
  await expect(batchDetail).toContainText('AAA');
  await expect(batchDetail).toContainText('30%');
  await expect(batchDetail).toContainText('liquidity cut');
  await expect(batchDetail).toContainText('Model p_ineligible >= 0.60 cap at 20%');
  await expect(batchDetail).toContainText('HBS');
  await expect(batchDetail).toContainText('0%');
  await expect(batchDetail.locator('a[href="https://hnx.vn/hbs"]')).toBeVisible();

  await expect(approveBatchBtn).toBeEnabled();
  await approveBatchBtn.click();
  await expect(checkerProposals).toContainText(/approved/i);
  await checkerContext.close();
});

test('desk_rehydrates_persisted_decisions_across_reload', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await expect(page.locator('.topbar')).toBeVisible();
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();

  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);

  const proposalsPanel = page.locator('[data-panel-id="proposals"]');
  await startOverride(proposalsPanel, 'AAA', '30', 'liquidity cut');
  await saveDecision(proposalsPanel);
  await acceptProposal(proposalsPanel, 'HBS');

  // Reload the page BEFORE creating a batch
  await page.reload();
  await expect(page.locator('.topbar')).toBeVisible();
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);

  const aaaRow = proposalsPanel.locator('tr', { hasText: 'AAA' });
  const hbsRow = proposalsPanel.locator('tr', { hasText: 'HBS' });
  await expect(aaaRow).toContainText('Override 30%');
  await expect(aaaRow).toContainText('liquidity cut');
  await expect(hbsRow).toContainText('Accepted 0%');

  const aaaCheck = proposalsPanel.getByLabel('Select AAA for batch');
  const hbsCheck = proposalsPanel.getByLabel('Select HBS for batch');
  await expect(aaaCheck).toBeEnabled();
  await expect(hbsCheck).toBeEnabled();
  await aaaCheck.check();
  await hbsCheck.check();

  await proposalsPanel.getByRole('button', { name: /Create Batch \(2\)/i }).click();
  await expect(proposalsPanel).toContainText(/draft/i);
  expect(state.createBatchPayloads.length).toBe(1);
  expect([...state.createBatchPayloads[0].decision_ids].sort()).toEqual([DEC_HBS_ID, DEC_AAA_ID].sort());
});

test('desk_maximize_preserves_override_draft_selections_and_retry_key', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await expect(page.locator('.topbar')).toBeVisible();
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();

  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);

  const proposalsPanel = page.locator('[data-panel-id="proposals"]');
  // Approve HBS so it is selected in the table
  await acceptProposal(proposalsPanel, 'HBS');
  await expect(proposalsPanel.getByLabel('Select HBS for batch')).toBeChecked();

  // Open AAA override draft and fail the first submit with 503 to establish an Idempotency-Key
  await startOverride(proposalsPanel, 'AAA', '30', 'draft survives maximize');
  state.forceNextDecision503 = true;
  const keysBefore = state.decisionIdempotencyKeys.length;
  await saveDecision(proposalsPanel);
  await expect(proposalsPanel).toContainText(/503/);
  expect(state.decisionIdempotencyKeys.length).toBe(keysBefore + 1);
  const firstRetryKey = state.decisionIdempotencyKeys[keysBefore];

  // Maximize proposals panel: draft, selections, and single table remain intact inside dialog
  await page.locator('[data-panel-id="proposals"] button[aria-label^="Maximize"]').click();
  const dialog = page.locator('[role="dialog"]');
  await expect(dialog).toBeVisible();
  await expect(page.locator('[data-testid="proposals-table"]')).toHaveCount(1);
  await expect(dialog.getByLabel(/Reason for decision/)).toHaveValue('draft survives maximize');
  await expect(dialog.getByLabel('New margin ratio')).toHaveValue('30');
  await expect(dialog.getByLabel('Select HBS for batch')).toBeChecked();

  // Restore with Escape: draft and selections still intact
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(proposalsPanel.getByLabel(/Reason for decision/)).toHaveValue('draft survives maximize');
  await expect(proposalsPanel.getByLabel('New margin ratio')).toHaveValue('30');
  await expect(proposalsPanel.getByLabel('Select HBS for batch')).toBeChecked();

  // After a 503 the desk reads itself again and the buttons come back without a click on Refresh;
  // the draft, the message and the retry Idempotency-Key stay.
  await expect(proposalsPanel).toContainText(/503/);
  await expect(proposalsPanel.getByTestId('proposals-stale-badge')).toHaveCount(0);
  await expect(proposalsPanel.getByLabel(/Reason for decision/)).toHaveValue('draft survives maximize');
  await expect(proposalsPanel.getByLabel('New margin ratio')).toHaveValue('30');
  await expect(proposalsPanel.getByRole('button', { name: 'Save decision' })).toBeEnabled();

  // Retry submit after refresh: must reuse the EXACT same Idempotency-Key!
  await saveDecision(proposalsPanel);
  await expect(proposalsPanel.locator('tr', { hasText: 'AAA' })).toContainText('draft survives maximize');
  expect(state.decisionIdempotencyKeys[keysBefore + 1]).toBe(firstRetryKey);
});

test('desk_sign_out_clears_auth_on_visitor_failure_and_signed_out_event', async ({ context, page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await expect(page.locator('.topbar')).toBeVisible();
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();

  // Part A: Sign out while visitor metadata /api/desk/session fails with 503
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);

  state.forceSessionVisitor503 = true;
  state.observedAuthHeaders = [];
  await page.getByRole('button', { name: /Sign Out/i }).click();

  // Local and parent auth MUST clear immediately even though visitor metadata failed
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/VISITOR/i);
  const proposalsPanel = page.locator('[data-panel-id="proposals"]');
  await expect(proposalsPanel.getByText(/Read-only visitor/i)).toBeVisible();
  await expect(proposalsPanel.getByRole('button', { name: 'Save decision' })).toHaveCount(0);

  // Subsequent panel refresh must NOT send the previous bearer token
  state.observedAuthHeaders = [];
  await proposalsPanel.getByRole('button', { name: /Refresh/i }).click();
  await expect.poll(() => state.observedAuthHeaders.some((h) => h.path.endsWith('/proposals'))).toBe(true);
  for (const req of state.observedAuthHeaders) {
    expect(req.auth).toBe('');
  }

  // Recover visitor metadata and sign in again for Part B
  state.forceSessionVisitor503 = false;
  await page.locator('[data-testid="desk-login-bar"]').getByRole('button', { name: /Retry/i }).click();
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);

  // Part B: External Supabase SIGNED_OUT event broadcast from a second tab in the same browser context
  const secondTab = await context.newPage();
  await installDeskMocks(secondTab, state);
  await secondTab.goto('/');
  await expect(secondTab.locator('.topbar')).toBeVisible();
  await secondTab.locator('.sidebar button[title="Risk Desk [DESK]"]').click();
  await expect(secondTab.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);
  await secondTab.getByRole('button', { name: /Sign Out/i }).click();
  await expect(secondTab.locator('[data-testid="desk-role-badge"]')).toContainText(/VISITOR/i);
  await secondTab.close();

  // First tab MUST react to SIGNED_OUT and clear both local and parent auth immediately
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/VISITOR/i);
  await expect(proposalsPanel.getByText(/Read-only visitor/i)).toBeVisible();
  await expect(proposalsPanel.getByRole('button', { name: 'Save decision' })).toHaveCount(0);
  state.observedAuthHeaders = [];
  await proposalsPanel.getByRole('button', { name: /Refresh/i }).click();
  await expect.poll(() => state.observedAuthHeaders.some((h) => h.path.endsWith('/proposals'))).toBe(true);
  for (const req of state.observedAuthHeaders) {
    expect(req.auth).toBe('');
  }
});

test('desk_batches_pagination_accesses_older_pending_batch', async ({ page }) => {
  const state = createInitialState();
  // Seed 100 newer completed batches on page 1, plus 2 older pending batches on page 2
  for (let i = 0; i < 100; i += 1) {
    state.batches.push({
      workspace_id: WS_GEN2_ID,
      id: `99999999-0000-4000-8000-${String(i + 1).padStart(12, '0')}`,
      maker_id: MAKER_ID,
      base_policy_id: POL_V1_ID,
      run_id: RUN_ID,
      revision: 3,
      status: 'rejected',
      checker_id: CHECKER_ID,
      checker_reason: `Historical batch ${i + 1}`,
      created_at: `2026-12-11T08:${String(Math.floor(i / 60)).padStart(2, '0')}:${String(i % 60).padStart(2, '0')}Z`,
    });
  }
  const olderDraftId = 'dddddddd-ffff-4000-8000-000000000101';
  const olderSubmittedId = 'eeeeeeee-ffff-4000-8000-000000000102';
  state.decisions.push({
    workspace_id: WS_GEN2_ID,
    id: DEC_AAA_ID,
    proposal_id: PROP_AAA_ID,
    proposal_revision: 1,
    maker_id: MAKER_ID,
    action: 'override',
    ratio_pct: '30.00',
    reason: 'older batch liquidity cut',
    created_at: '2026-12-10T09:15:00Z',
  });
  state.batches.push(
    {
      workspace_id: WS_GEN2_ID,
      id: olderDraftId,
      maker_id: MAKER_ID,
      base_policy_id: POL_V1_ID,
      run_id: RUN_ID,
      revision: 1,
      status: 'draft',
      checker_id: null,
      checker_reason: null,
      created_at: '2026-12-10T09:20:00Z',
    },
    {
      workspace_id: WS_GEN2_ID,
      id: olderSubmittedId,
      maker_id: MAKER_ID,
      base_policy_id: POL_V1_ID,
      run_id: RUN_ID,
      revision: 2,
      status: 'submitted',
      checker_id: null,
      checker_reason: null,
      created_at: '2026-12-10T09:21:00Z',
    }
  );
  state.batchItemsByBatch[olderDraftId] = [{ proposal_id: PROP_AAA_ID, decision_id: DEC_AAA_ID }];
  state.batchItemsByBatch[olderSubmittedId] = [{ proposal_id: PROP_AAA_ID, decision_id: DEC_AAA_ID }];

  await installDeskMocks(page, state);
  await page.goto('/');
  await expect(page.locator('.topbar')).toBeVisible();
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();

  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  const proposalsPanel = page.locator('[data-panel-id="proposals"]');
  await proposalsPanel.getByRole('tab', { name: 'Batches' }).click();
  const batchesSection = page.getByTestId('desk-batches-section');
  await expect(batchesSection.getByRole('button', { name: /Load More Batches/i })).toBeVisible();
  await expect(batchesSection).not.toContainText(olderDraftId.slice(0, 8));

  await batchesSection.getByRole('button', { name: /Load More Batches/i }).click();
  const olderDraftRow = batchesSection.locator('tr', { hasText: olderDraftId.slice(0, 8) });
  await expect(olderDraftRow).toBeVisible();
  await olderDraftRow.click();
  await proposalsPanel.getByRole('button', { name: /Submit Batch/i }).click();
  await expect(olderDraftRow).toContainText(/submitted/i);

  // Checker can also page to the older submitted batch, inspect its frozen evidence, and approve it
  await page.getByRole('button', { name: /Sign Out/i }).click();
  await page.getByRole('button', { name: /Sign In as Checker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/CHECKER/i);
  await batchesSection.getByRole('button', { name: /Load More Batches/i }).click();
  const olderSubmittedRow = batchesSection.getByRole('row', { name: olderSubmittedId.slice(0, 8) });
  await expect(olderSubmittedRow).toBeVisible();
  await olderSubmittedRow.click();
  const olderDetail = proposalsPanel.getByTestId(`batch-detail-${olderSubmittedId}`);
  await expect(olderDetail).toContainText('older batch liquidity cut');
  await proposalsPanel.getByRole('button', { name: /Approve Batch/i }).click();
  await expect(olderSubmittedRow).toContainText(/approved/i);
});

test('desk_and_risk_reset_counters_are_isolated', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);

  const customRiskLayout = JSON.stringify({
    lg: [{ i: 'indices', x: 1, y: 1, w: 6, h: 8 }],
  });
  const customDeskLayout = JSON.stringify({
    lg: [
      { i: 'proposals', x: 0, y: 0, w: 12, h: 10 },
      { i: 'calls', x: 0, y: 10, w: 8, h: 10 },
      { i: 'audit', x: 8, y: 10, w: 8, h: 10 },
      { i: 'memo', x: 0, y: 20, w: 8, h: 12 },
      { i: 'mlst', x: 8, y: 20, w: 8, h: 12 },
    ],
  });

  await page.addInitScript(
    ({ riskVal, deskVal }) => {
      if (!window.localStorage.getItem('__test_seeded_layouts')) {
        window.localStorage.setItem('vn_risk_layout_v4', riskVal);
        window.localStorage.setItem('vn_desk_layout_v2', deskVal);
        window.localStorage.setItem('__test_seeded_layouts', '1');
      }
    },
    { riskVal: customRiskLayout, deskVal: customDeskLayout }
  );

  await page.goto('/');
  await expect(page.locator('.topbar')).toBeVisible();

  // Select a RISK preset and reset RISK grid — DESK saved layout MUST remain untouched when DESK next mounts
  await page.locator('.sidebar').getByRole('button', { name: 'Demo workspace' }).click();
  await page.locator('.sidebar').getByRole('menuitemradio', { name: /Compact Monitor/i }).click();
  const riskAfterPreset = await page.evaluate(() => localStorage.getItem('vn_risk_layout_v4'));
  expect(riskAfterPreset).not.toBe(customRiskLayout);

  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();
  await expect(page.locator('[data-panel-id="proposals"]')).toBeVisible();
  const deskAfterRiskPreset = await page.evaluate(() => localStorage.getItem('vn_desk_layout_v2'));
  expect(deskAfterRiskPreset).toBe(customDeskLayout);

  // Now reset DESK grid — RISK saved layout MUST remain untouched when RISK next mounts
  await page.locator('.topbar button[title="Reset dashboard layout to default"]').click();
  const deskAfterDeskReset = await page.evaluate(() => localStorage.getItem('vn_desk_layout_v2'));
  expect(deskAfterDeskReset).not.toBe(customDeskLayout);

  await page.locator('.sidebar button[title="Today\'s Risk [RISK]"]').click();
  await expect(page.locator('[data-panel-id="proposals"]')).toHaveCount(0);
  const riskAfterDeskReset = await page.evaluate(() => localStorage.getItem('vn_risk_layout_v4'));
  expect(riskAfterDeskReset).toBe(riskAfterPreset);
});

test('memo_draft_edit_citations_and_checker_approval', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await expect(page.locator('.topbar')).toBeVisible();

  await page.keyboard.press('/');
  await page.locator('.cmdk-input').fill('MEMO');
  await page.keyboard.press('Enter');
  await expect(page.locator('[data-panel-id="memo"]')).toHaveAttribute('data-focused-panel', 'true');
  const memoPanel = page.locator('[data-panel-id="memo"]');

  // Visitor: full read-only memo, citations inspectable, no mutation controls
  await expect(memoPanel.getByTestId('memo-section-market_overview')).toContainText('2026-12-11');
  await expect(memoPanel.getByTestId('memo-guard-badge')).toContainText(/guard passed/i);
  for (const name of [/Create or refresh draft/, /^Edit$/, /Submit for review/, /Approve memo/]) {
    await expect(memoPanel.getByRole('button', { name })).toHaveCount(0);
  }
  await memoPanel.getByTestId('memo-cite-1').click();
  await expect(memoPanel.getByTestId('memo-citation-card')).toContainText('87/QĐ-UBCK');
  await expect(memoPanel.getByTestId('memo-citation-card')).toContainText('Hiệu lực từ 01/04/2017');

  // Maker drafts, edits a Vietnamese section, and the unsaved text survives maximize/Escape
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/MAKER/i);
  await memoPanel.getByRole('button', { name: /Create or refresh draft/ }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  const editor = memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/);
  const edited = '- 2026-12-11 | LGC (HOSE): chậm công bố thông tin.\n- Ghi chú bàn rủi ro: theo dõi thanh khoản.';
  await editor.fill(edited);
  await page.locator('[data-panel-id="memo"] button[aria-label^="Maximize"]').click();
  const dialog = page.locator('[role="dialog"]');
  await expect(dialog.getByLabel(/Edit 4\. Sự kiện công bố thông tin/)).toHaveValue(edited);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(editor).toHaveValue(edited);
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-guard-badge')).toContainText(/Maker edit/);
  await expect(memoPanel.getByTestId('memo-section-disclosures_and_watch')).toContainText('theo dõi thanh khoản');
  await memoPanel.getByRole('button', { name: /Submit for review/ }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('submitted');
  await expect(memoPanel.getByRole('button', { name: /Approve memo/ })).toHaveCount(0); // maker cannot approve

  // Checker approves (reject needs a non-blank reason)
  await page.getByRole('button', { name: /Sign Out/i }).click();
  await page.getByRole('button', { name: /Sign In as Checker/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/CHECKER/i);
  await expect(memoPanel.getByRole('button', { name: /^Reject memo$/ })).toBeDisabled();
  await memoPanel.getByPlaceholder(/Reason for rejection/).fill('   ');
  await expect(memoPanel.getByRole('button', { name: /^Reject memo$/ })).toBeDisabled();
  await memoPanel.getByRole('button', { name: /Approve memo/ }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('approved');
  await expect(memoPanel.getByTestId('memo-timeline')).toContainText('checker');

  // 409 workspace rotation clears the old selection cleanly
  state.forceNextMutationRetired409 = true;
  await memoPanel.getByRole('button', { name: /Create or refresh draft/ }).click();
  await expect(page.getByText(/rotated to generation 3/)).toBeVisible();
  await expect(memoPanel).toContainText('No memo for this workspace yet.');
});

test('mlst_displays_phase2_metrics_and_top_scores', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  const bundle = JSON.parse(readFileSync(resolve(process.cwd(), 'public/data/dashboard_bundle.json'), 'utf-8'));
  const mg = bundle.marginability;
  // A bundle may validly withhold the evaluation or the scores; those states have their own tests below.
  test.skip(!mg?.eval_summary?.models?.length || mg.scores_top.length < 5, 'bundle has no published evaluation and scores');
  test.skip(mg.eval_summary.score_semantics === 'uncalibrated_score', 'uncalibrated scores are not shown as percentages');
  const headline = mg.eval_summary.models.find((m: { model: string }) => m.model === 'selected_procedure');

  await page.goto('/');
  await expect(page.locator('.topbar')).toBeVisible();
  await page.keyboard.press('/');
  await page.locator('.cmdk-input').fill('MLST');
  await page.keyboard.press('Enter');
  const panel = page.locator('[data-panel-id="mlst"]');
  await expect(panel).toHaveAttribute('data-focused-panel', 'true');

  await expect(panel.getByTestId('mlst-kpi-prauc')).toHaveText(headline.macro_pr_auc.toFixed(3));
  await expect(panel.getByTestId('mlst-kpi-pk')).toHaveText(`${(headline.macro_precision_at_k * 100).toFixed(1)}%`);
  await expect(panel.getByTestId('mlst-exchange-HOSE')).toBeVisible();
  await expect(panel.getByTestId('mlst-exchange-HNX')).toBeVisible();
  await expect(panel.getByTestId('mlst-model-table').locator('tbody tr')).toHaveCount(mg.eval_summary.models.length);
  for (const ex of ['HOSE', 'HNX']) {
    const sel = mg.eval_summary.by_exchange[ex].models.find((m: { model: string }) => m.model === 'selected_procedure');
    const row = panel.getByTestId(`mlst-exchange-${ex}`).locator('tbody tr').first();
    await expect(row.locator('td').nth(1)).toHaveText(sel.macro_pr_auc.toFixed(3));
  }
  const ordered = mg.scores_top.slice().sort((a: { p_ineligible_next: number }, b: { p_ineligible_next: number }) => b.p_ineligible_next - a.p_ineligible_next);
  for (let i = 0; i < 5; i += 1) {
    const cells = panel.getByTestId('mlst-scores-table').locator('tbody tr').nth(i).locator('td');
    await expect(cells.nth(1)).toHaveText(ordered[i].ticker);
    await expect(cells.nth(3)).toHaveText(`${(ordered[i].p_ineligible_next * 100).toFixed(1)}%`);
  }

  const table = panel.getByTestId('mlst-scores-table');
  await expect(table.locator('tbody tr')).toHaveCount(mg.scores_top.length);
  const hnx = mg.scores_top.filter((r: { exchange: string }) => r.exchange === 'HNX');
  await panel.getByRole('button', { name: 'HNX', exact: true }).click();
  await expect(table.locator('tbody tr')).toHaveCount(hnx.length);

  for (const theme of ['classic', 'dark']) {
    if (theme === 'dark') {
      await page.getByRole('button', { name: /Dark/i }).click();
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    }
    const fvn = await panel.getByTestId('mlst-kpi-prauc').evaluate((el) => getComputedStyle(el).fontVariantNumeric);
    expect(fvn).toContain('tabular-nums');
  }

  // Ticker click routes to SEC only for tickers SEC can show; others are plain text (no wrong-stock jump).
  const universe = new Set(bundle.scorecard.map((r: { ticker: string }) => r.ticker));
  await panel.getByRole('button', { name: 'ALL', exact: true }).click();
  const outside = mg.scores_top.find((r: { ticker: string }) => !universe.has(r.ticker));
  if (outside) {
    await expect(table.getByRole('button', { name: outside.ticker, exact: true })).toHaveCount(0);
    await expect(table.getByText(outside.ticker, { exact: true }).first()).toBeVisible();
  }
  const inside = mg.scores_top.find((r: { ticker: string }) => universe.has(r.ticker));
  if (inside) {
    await table.getByRole('button', { name: inside.ticker, exact: true }).click();
    await expect(page.locator('.topbar')).toContainText('Security Analysis');
    await expect(page.locator('main select').first()).toHaveValue(inside.ticker);
  }
});

test('memo_concurrent_edit_conflict_keeps_text_and_never_overwrites', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');

  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  const editor = memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/);
  await editor.fill('- Bản của tôi cho mục 4.');

  // Another maker saves a change to the SAME section meanwhile.
  const seed = state.memos[0];
  seed.sections = seed.sections.map((x: Record<string, any>) =>
    x.id === 'disclosures_and_watch' ? { ...x, body: '- Bản của người khác cho mục 4.' } : x);
  seed.revision += 1;
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel).toContainText(/409/);
  await expect(editor).toHaveValue('- Bản của tôi cho mục 4.');
  // Retrying on the new revision must not silently overwrite the other edit.
  const revBefore = seed.revision;
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-conflict-banner')).toContainText(/another edit changed the same section/);
  expect(seed.revision).toBe(revBefore);
  expect(seed.sections.find((x: Record<string, any>) => x.id === 'disclosures_and_watch').body).toBe('- Bản của người khác cho mục 4.');
  await memoPanel.getByRole('button', { name: /Use the new version for conflicts/ }).click();
  await expect(editor).toHaveValue('- Bản của người khác cho mục 4.');

  // A change to a DIFFERENT section by someone else is kept when my edit is saved.
  await memoPanel.getByLabel(/Edit 1\. Bối cảnh/).fill('- Phiên ngày 2026-12-11 ghi nhận tổng 2 đề xuất (đã rà soát).');
  seed.sections = seed.sections.map((x: Record<string, any>) =>
    x.id === 'early_warning_calls' ? { ...x, body: '- 1 tài khoản gọi ký quỹ, 0 tài khoản giải chấp (đã đối chiếu).' } : x);
  seed.revision += 1;
  await memoPanel.getByRole('button', { name: /Save changes/ }).click(); // 409, reload
  await expect(memoPanel).toContainText(/409/);
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-section-market_overview')).toContainText('đã rà soát');
  await expect(memoPanel.getByTestId('memo-section-early_warning_calls')).toContainText('đã đối chiếu');

  // Draft over a maker-edited memo is skipped by the server and the user is told so.
  await memoPanel.getByRole('button', { name: /Create or refresh draft/ }).click();
  await expect(memoPanel.getByTestId('memo-notice')).toContainText('existing_demo_memo_protected');
});

test('memo_switching_to_an_unloadable_memo_leaves_nothing_actionable', async ({ page }) => {
  const state = createInitialState();
  const OTHER_ID = 'dddddddd-dddd-4ddd-8ddd-dddddddddd99';
  state.memos[0].status = 'submitted';
  state.memos[0].maker_id = MAKER_ID;
  state.memos.unshift(seedMemo(WS_GEN2_ID, OTHER_ID, { as_of: '2026-12-10', status: 'submitted', maker_id: MAKER_ID }));
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  await page.getByRole('button', { name: /Sign In as Checker/i }).click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await expect(memoPanel.getByRole('button', { name: /Approve memo/ })).toBeVisible();

  state.memos = state.memos.filter((m) => m.id !== OTHER_ID); // its detail now 404s
  await memoPanel.getByLabel('Memo session').selectOption(OTHER_ID);
  await expect(memoPanel).toContainText(/404/);
  await expect(memoPanel.getByRole('button', { name: /Approve memo/ })).toHaveCount(0);
  await expect(memoPanel.getByTestId('memo-status')).toHaveCount(0);
});

test('mlst_empty_evaluation_shows_a_gap_without_breaking_the_desk', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.route('**/data/dashboard_bundle.json', async (route) => {
    const res = await route.fetch();
    const json = await res.json();
    json.marginability = { ...json.marginability, eval_summary: {}, scores_top: [],
      unavailable_reason: 'model trained on labels announced up to 2026-10-08, after as_of' };
    await route.fulfill({ response: res, json });
  });
  await page.goto('/');
  await page.locator('.sidebar button[title="Marginability [MLST]"]').click();
  await expect(page.getByTestId('mlst-unavailable')).toContainText('2026-10-08, after as_of');
  await expect(page.locator('[data-panel-id="proposals"]')).toBeVisible();
  await expect(page.locator('[data-panel-id="memo"]')).toBeVisible();
});

test('memo_conflict_resolution_keeps_others_changes_in_untouched_sections_and_survives_switching', async ({ page }) => {
  const state = createInitialState();
  state.memos.unshift(seedMemo(WS_GEN2_ID, 'dddddddd-dddd-4ddd-8ddd-dddddddddd77', { as_of: '2026-12-10' }));
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  const seed = state.memos.find((m) => m.id === MEMO_SEED_ID)!;
  await memoPanel.getByLabel('Memo session').selectOption(MEMO_SEED_ID);
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');

  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/).fill('- Bản của tôi cho mục 4.');
  // In ONE revision someone else changes section 3 (I did not touch it) and section 4 (conflict).
  seed.sections = seed.sections.map((x: Record<string, any>) =>
    x.id === 'early_warning_calls' ? { ...x, body: '- 1 tài khoản gọi ký quỹ (người khác đã đối chiếu).' }
      : x.id === 'disclosures_and_watch' ? { ...x, body: '- Bản của người khác cho mục 4.' } : x);
  seed.revision += 1;
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel).toContainText(/409/);

  // Switch to another session and back: the pending edit must still be checked against its base.
  await memoPanel.getByLabel('Memo session').selectOption('dddddddd-dddd-4ddd-8ddd-dddddddddd77');
  await memoPanel.getByLabel('Memo session').selectOption(MEMO_SEED_ID);
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-conflict-banner')).toContainText(/another edit changed the same section/);
  expect(seed.sections.find((x: Record<string, any>) => x.id === 'disclosures_and_watch').body).toBe('- Bản của người khác cho mục 4.');

  await memoPanel.getByRole('button', { name: /Use the new version for conflicts/ }).click();
  await memoPanel.getByLabel(/Edit 1\. Bối cảnh/).fill('- Phiên ngày 2026-12-11 ghi nhận tổng 2 đề xuất (đã rà soát).');
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-section-market_overview')).toContainText('đã rà soát');
  // Section 3 still holds the other person's newer text: never reverted to the old base.
  await expect(memoPanel.getByTestId('memo-section-early_warning_calls')).toContainText('người khác đã đối chiếu');
});

test('memo_conflict_resolution_rechecks_sections_edited_while_the_warning_is_open', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
  const seed = state.memos[0];

  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/).fill('- Bản của tôi cho mục 4.');
  seed.sections = seed.sections.map((x: Record<string, any>) =>
    x.id === 'early_warning_calls' ? { ...x, body: '- 1 tài khoản gọi ký quỹ (bản của người khác).' }
      : x.id === 'disclosures_and_watch' ? { ...x, body: '- Bản của người khác cho mục 4.' } : x);
  seed.revision += 1;
  await memoPanel.getByRole('button', { name: /Save changes/ }).click(); // 409 + reload
  await expect(memoPanel).toContainText(/409/);
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-conflict-banner')).toContainText(/another edit changed the same section/);

  // While the warning is open the maker also edits section 3, which the other person changed too.
  const sec3 = memoPanel.getByLabel(/Edit 3\. Cảnh báo sớm/);
  await sec3.fill('- 1 tài khoản gọi ký quỹ (bản của tôi).');
  await memoPanel.getByRole('button', { name: /Use the new version for conflicts/ }).click();
  await expect(memoPanel.getByTestId('memo-conflict-banner')).toContainText(/New conflict in early_warning_calls/);
  await expect(sec3).toHaveValue('- 1 tài khoản gọi ký quỹ (bản của tôi).');
  expect(seed.sections.find((x: Record<string, any>) => x.id === 'early_warning_calls').body).toBe('- 1 tài khoản gọi ký quỹ (bản của người khác).');

  // Taking the server text for both, then saving a change elsewhere, keeps both of the other person's sections.
  await memoPanel.getByRole('button', { name: /Use the new version for conflicts/ }).click();
  await expect(sec3).toHaveValue('- 1 tài khoản gọi ký quỹ (bản của người khác).');
  await memoPanel.getByLabel(/Edit 1\. Bối cảnh/).fill('- Mục 1 do tôi sửa.');
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-section-market_overview')).toContainText('Mục 1 do tôi sửa');
  const saved = Object.fromEntries(seed.sections.map((x: Record<string, any>) => [x.id, x.body]));
  expect(saved.market_overview).toBe('- Mục 1 do tôi sửa.');
  expect(saved.early_warning_calls).toBe('- 1 tài khoản gọi ký quỹ (bản của người khác).');
  expect(saved.disclosures_and_watch).toBe('- Bản của người khác cho mục 4.');
});

test('memo_edit_of_a_replaced_draft_keeps_the_text_and_starts_a_fresh_session_for_the_new_draft', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');

  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/).fill('- Ghi chú chưa lưu của tôi.');
  await memoPanel.getByPlaceholder(/Edit note/).fill('ghi chú cho bản cũ');

  // Someone else re-drafts meanwhile: my draft is superseded by a new one and can no longer be read.
  state.failSupersededMemoReads = true;
  const old = state.memos[0];
  old.status = 'superseded';
  const fresh = seedMemo(old.workspace_id, 'dddddddd-dddd-4ddd-8ddd-0000000000f2');
  fresh.sections = fresh.sections.map((x: Record<string, any>) =>
    x.id === 'disclosures_and_watch' ? { ...x, body: '- Bản nháp mới của người khác.' } : x);
  state.memos.push(fresh);

  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-notice')).toContainText(/no longer an editable live draft/);
  await expect(memoPanel.getByTestId('memo-orphan-note')).toHaveValue('ghi chú cho bản cũ');
  // The unsaved text stays readable, and the new draft is shown without an inherited edit session.
  await expect(memoPanel.getByTestId('memo-orphan-disclosures_and_watch')).toHaveValue('- Ghi chú chưa lưu của tôi.');
  await expect(memoPanel.getByTestId('memo-section-disclosures_and_watch')).toContainText('Bản nháp mới của người khác');
  await expect(memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/)).toHaveCount(0);
  expect(old.revision).toBe(1);

  // A fresh edit session on the new draft saves normally.
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  const editor = memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/);
  await expect(editor).toHaveValue('- Bản nháp mới của người khác.');
  // The replaced draft's edit note never travels to the new draft.
  await expect(memoPanel.getByPlaceholder(/Edit note/)).toHaveValue('');
  await editor.fill('- Bản nháp mới của người khác (đã rà soát).');
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-section-disclosures_and_watch')).toContainText('đã rà soát');
  expect(fresh.revision).toBe(2);
  const freshRevs = state.memoRevisions.filter((r: Record<string, any>) => r.memo_id === fresh.id);
  expect(freshRevs[freshRevs.length - 1].edit_note).toBeNull();

  // A second replacement while the first replaced text is still on screen keeps both.
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await memoPanel.getByLabel(/Edit 1\. Bối cảnh/).fill('- Lần sửa thứ hai chưa lưu.');
  fresh.status = 'superseded';
  state.memos.push(seedMemo(old.workspace_id, 'dddddddd-dddd-4ddd-8ddd-0000000000f3'));
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-orphan-draft')).toHaveCount(2);
  await expect(memoPanel.getByTestId('memo-orphan-market_overview').nth(1)).toHaveValue('- Lần sửa thứ hai chưa lưu.');
  await memoPanel.getByRole('button', { name: /Discard copy/ }).first().click();
  await expect(memoPanel.getByTestId('memo-orphan-draft')).toHaveCount(1);
  await expect(memoPanel.getByTestId('memo-orphan-market_overview')).toHaveValue('- Lần sửa thứ hai chưa lưu.');
});

for (const outcome of ['submitted', 'approved'] as const) {
  test(`memo_edit_interrupted_by_${outcome}_keeps_the_unsaved_text`, async ({ page }) => {
    const state = createInitialState();
    await installDeskMocks(page, state);
    await page.goto('/');
    await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
    const memoPanel = page.locator('[data-panel-id="memo"]');
    await page.getByRole('button', { name: /Sign In as Maker/i }).click();
    await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
    await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
    await memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/).fill('- Văn bản chưa lưu.');
    await memoPanel.getByPlaceholder(/Edit note/).fill('ghi chú chưa lưu');
    // Another maker submits (and a checker possibly approves) the same memo meanwhile.
    const seed = state.memos[0];
    seed.status = outcome;
    seed.revision += outcome === 'submitted' ? 1 : 2;
    await memoPanel.getByRole('button', { name: /Save changes/ }).click();
    await expect(memoPanel.getByTestId('memo-status')).toHaveText(outcome);
    await expect(memoPanel.getByTestId('memo-orphan-disclosures_and_watch')).toHaveValue('- Văn bản chưa lưu.');
    await expect(memoPanel.getByTestId('memo-orphan-note')).toHaveValue('ghi chú chưa lưu');
  });
}

test('memo_unsaved_edit_of_a_memo_left_for_another_is_kept_when_it_is_replaced', async ({ page }) => {
  const state = createInitialState();
  const first = state.memos[0];
  state.memos.unshift(seedMemo(first.workspace_id, 'dddddddd-dddd-4ddd-8ddd-0000000000e1', { as_of: '2026-12-10' }));
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
  await memoPanel.getByLabel('Memo session').selectOption(first.id);
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await memoPanel.getByLabel(/Edit 1\. Bối cảnh/).fill('- Sửa dở trên memo A.');
  // Switch to the other memo, then memo A is replaced before any reload.
  await memoPanel.getByLabel('Memo session').selectOption('dddddddd-dddd-4ddd-8ddd-0000000000e1');
  first.status = 'superseded';
  await memoPanel.getByRole('button', { name: /^Refresh$/ }).click();
  await expect(memoPanel.getByTestId('memo-orphan-market_overview')).toHaveValue('- Sửa dở trên memo A.');
});

test('memo_reopened_after_submit_and_reject_starts_from_the_current_revision', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
  const seed = state.memos[0];

  // Session 1: opened without changes; another maker edits section 4 and submits meanwhile.
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  seed.sections = seed.sections.map((x: Record<string, any>) =>
    x.id === 'disclosures_and_watch' ? { ...x, body: '- Bản của người khác.' } : x);
  seed.status = 'submitted';
  seed.revision += 2;
  await memoPanel.getByRole('button', { name: /^Refresh$/ }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('submitted');
  await expect(memoPanel.getByTestId('memo-orphan-draft')).toHaveCount(0); // nothing unsaved: no copy
  // The checker rejects; the maker reopens: the new session starts from the current text.
  seed.status = 'rejected';
  seed.checker_reason = 'bổ sung';
  seed.revision += 1;
  await memoPanel.getByRole('button', { name: /^Refresh$/ }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('rejected');
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await expect(memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/)).toHaveValue('- Bản của người khác.');
  await memoPanel.getByLabel(/Edit 1\. Bối cảnh/).fill('- Phiên ngày 2026-12-11 ghi nhận tổng 2 đề xuất (rà soát lại).');
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-section-market_overview')).toContainText('rà soát lại');
  expect(seed.sections.find((x: Record<string, any>) => x.id === 'disclosures_and_watch').body).toBe('- Bản của người khác.');
});

test('memo_rejected_again_without_seeing_submitted_ends_the_old_session', async ({ page }) => {
  // dot round 8 HIGH: between two loads another maker edits, submits and the checker rejects; the
  // panel only ever sees "rejected". The old session (old text, old revision) must not continue.
  const state = createInitialState();
  const seed = state.memos[0];
  seed.status = 'rejected';
  seed.checker_reason = 'lần 1';
  seed.reviewed_at = '2026-12-11T10:00:00Z';
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('rejected');
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/).fill('- Bản vòng trước chưa lưu.');
  seed.sections = seed.sections.map((x: Record<string, any>) =>
    x.id === 'disclosures_and_watch' ? { ...x, body: '- Bản của người khác.' } : x);
  seed.revision += 1;
  seed.checker_reason = 'lần 2';
  seed.reviewed_at = '2026-12-11T11:00:00Z';
  await memoPanel.getByRole('button', { name: /^Refresh$/ }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('rejected');
  // The unsaved text of the previous round is only a read-only copy; a new session starts from the current text.
  await expect(memoPanel.getByTestId('memo-orphan-disclosures_and_watch')).toHaveValue('- Bản vòng trước chưa lưu.');
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await expect(memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/)).toHaveValue('- Bản của người khác.');
});

test('memo_rejected_then_edited_back_to_draft_ends_the_old_session', async ({ page }) => {
  // dot post-merge HIGH: between two loads the memo is submitted, rejected by the checker and edited by
  // another maker, so it is a draft again with reviewed_at cleared. Only the revision history shows the review.
  const state = createInitialState();
  const seed = state.memos[0];
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await memoPanel.getByLabel(/Edit 1\. Bối cảnh/).fill('- Bản vòng trước chưa lưu.');
  const base = seed.revision;
  const push = (revision: number, role: string) => state.memoRevisions.push({
    workspace_id: seed.workspace_id, id: `rev-${seed.id}-${revision}`, memo_id: seed.id, revision,
    editor_id: `${role}-x`, editor_role: role, source_kind: seed.source_kind, sections: seed.sections,
    rendered_markdown: seed.rendered_markdown, citations: seed.citations, guard_meta: seed.guard_meta,
    edit_note: null, created_at: '2026-12-11T11:00:00Z' });
  push(base + 1, 'maker');    // submitted
  push(base + 2, 'checker');  // rejected
  seed.sections = seed.sections.map((x: Record<string, any>) =>
    x.id === 'disclosures_and_watch' ? { ...x, body: '- Bản của người khác.' } : x);
  push(base + 3, 'maker');    // edited by another maker: draft again
  seed.revision = base + 3;
  seed.status = 'draft';
  seed.source_kind = 'maker_edit';
  seed.reviewed_at = null;
  await memoPanel.getByRole('button', { name: /^Refresh$/ }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
  await expect(memoPanel.getByTestId('memo-orphan-market_overview')).toHaveValue('- Bản vòng trước chưa lưu.');
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await expect(memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/)).toHaveValue('- Bản của người khác.');
  await expect(memoPanel.getByLabel(/Edit 1\. Bối cảnh/)).not.toHaveValue('- Bản vòng trước chưa lưu.');
});

test('memo_kept_copy_is_independent_of_a_new_session_on_the_same_memo', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
  const seed = state.memos[0];
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/).fill('- Bản cũ chưa lưu.');
  seed.status = 'submitted';
  seed.revision += 1;
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  await expect(memoPanel.getByTestId('memo-orphan-disclosures_and_watch')).toHaveValue('- Bản cũ chưa lưu.');
  seed.status = 'rejected';
  seed.revision += 1;
  await memoPanel.getByRole('button', { name: /^Refresh$/ }).click();
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  const editor = memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/);
  await expect(editor).toHaveValue('- 2026-12-11 | LGC (HOSE): chậm công bố thông tin.');
  await editor.fill('- Bản mới đang sửa.');
  // The kept copy does not follow the new session, and discarding it keeps the new session.
  await expect(memoPanel.getByTestId('memo-orphan-disclosures_and_watch')).toHaveValue('- Bản cũ chưa lưu.');
  await memoPanel.getByRole('button', { name: /Discard copy/ }).click();
  await expect(memoPanel.getByTestId('memo-orphan-draft')).toHaveCount(0);
  await expect(editor).toHaveValue('- Bản mới đang sửa.');
});

test('memo_switching_back_to_a_memo_submitted_meanwhile_keeps_the_unsaved_text', async ({ page }) => {
  const state = createInitialState();
  const first = state.memos[0];
  state.memos.unshift(seedMemo(first.workspace_id, 'dddddddd-dddd-4ddd-8ddd-0000000000e2', { as_of: '2026-12-10' }));
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
  await memoPanel.getByLabel('Memo session').selectOption(first.id);
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  await memoPanel.getByLabel(/Edit 1\. Bối cảnh/).fill('- Sửa dở trên A.');
  await memoPanel.getByLabel('Memo session').selectOption('dddddddd-dddd-4ddd-8ddd-0000000000e2');
  first.status = 'submitted';
  first.revision += 1;
  await memoPanel.getByLabel('Memo session').selectOption(first.id); // detail only, no list reload
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('submitted');
  await expect(memoPanel.getByTestId('memo-orphan-market_overview')).toHaveValue('- Sửa dở trên A.');
});

test('memo_reject_reason_is_per_memo_and_draft_waits_for_a_loaded_selection', async ({ page }) => {
  const state = createInitialState();
  const OTHER_ID = 'dddddddd-dddd-4ddd-8ddd-dddddddddd98';
  state.memos[0].status = 'submitted';
  state.memos[0].maker_id = MAKER_ID;
  state.memos.unshift(seedMemo(WS_GEN2_ID, OTHER_ID, { as_of: '2026-12-10', status: 'submitted', maker_id: MAKER_ID }));
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  await page.getByRole('button', { name: /Sign In as Checker/i }).click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await expect(memoPanel.getByRole('button', { name: /Approve memo/ })).toBeVisible();
  await expect(memoPanel.getByRole('button', { name: /Create or refresh draft/ })).toBeEnabled();

  // A reason typed for one memo never pre-fills (or enables reject on) another memo.
  await memoPanel.getByPlaceholder(/Reason for rejection/).fill('Thiếu đối chiếu số liệu phiên 11/12.');
  await expect(memoPanel.getByRole('button', { name: /^Reject memo$/ })).toBeEnabled();
  await memoPanel.getByLabel('Memo session').selectOption(OTHER_ID);
  await expect(memoPanel.getByRole('button', { name: /Approve memo/ })).toBeVisible();
  await expect(memoPanel.getByPlaceholder(/Reason for rejection/)).toHaveValue('');
  await expect(memoPanel.getByRole('button', { name: /^Reject memo$/ })).toBeDisabled();
  await memoPanel.getByLabel('Memo session').selectOption(MEMO_SEED_ID);
  await expect(memoPanel.getByPlaceholder(/Reason for rejection/)).toHaveValue('Thiếu đối chiếu số liệu phiên 11/12.');

  // A selection whose detail failed to load blocks drafting (the API would pick another session).
  state.memos = state.memos.filter((m) => m.id !== OTHER_ID);
  await memoPanel.getByLabel('Memo session').selectOption(OTHER_ID);
  await expect(memoPanel).toContainText(/404/);
  await expect(memoPanel.getByRole('button', { name: /Create or refresh draft/ })).toBeDisabled();
  const draftsBefore = state.memos.length;
  await memoPanel.getByRole('button', { name: /Refresh/ }).click();
  await expect(memoPanel.getByRole('button', { name: /Create or refresh draft/ })).toBeEnabled();
  expect(state.memos.length).toBe(draftsBefore);
});

test('memo_list_follows_next_cursor_and_loads_older_sessions', async ({ page }) => {
  const state = createInitialState();
  // Oldest first in state (the mock lists newest first): 55 approved sessions, then 60 superseded
  // drafts that fill the first page and must not hide the live memos behind them.
  const day = (i: number) => new Date(Date.UTC(2026, 0, 1) + i * 86_400_000).toISOString().slice(0, 10);
  const id = (i: number) => `eeeeeeee-eeee-4eee-8eee-${String(i).padStart(12, '0')}`;
  state.memos = [];
  for (let i = 0; i < 55; i += 1) state.memos.push(seedMemo(WS_GEN2_ID, id(i), { as_of: day(i), status: 'approved' }));
  for (let i = 55; i < 115; i += 1) state.memos.push(seedMemo(WS_GEN2_ID, id(i), { as_of: day(i), status: 'superseded' }));
  await installDeskMocks(page, state);
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  const select = memoPanel.getByLabel('Memo session');
  // The newest live memo is selected although the first page held only superseded drafts.
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('approved');
  await expect(select).toHaveValue(id(54));
  const firstCount = await select.locator('option').count();
  expect(firstCount).toBeLessThan(55);
  await memoPanel.getByRole('button', { name: /Older sessions/ }).click();
  await expect(select.locator('option')).toHaveCount(55);
  await expect(memoPanel.getByRole('button', { name: /Older sessions/ })).toHaveCount(0);
  await expect(select.locator(`option[value="${id(0)}"]`)).toHaveCount(1);
});

test('memo_save_in_flight_at_sign_out_never_reaches_the_next_person', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  let release: () => void = () => {};
  const held = new Promise<void>((r) => { release = r; });
  let started = false;
  await page.route('**/api/desk/workspaces/*/memos/*/edit', async (route) => {
    started = true;
    await held;
    await route.fallback();
  });
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  const memoPanel = page.locator('[data-panel-id="memo"]');
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByTestId('memo-status')).toHaveText('draft');
  await memoPanel.getByRole('button', { name: /^Edit$/ }).click();
  const editor = memoPanel.getByLabel(/Edit 4\. Sự kiện công bố thông tin/);
  await editor.fill('- Nội dung chưa lưu của maker.');
  await memoPanel.getByRole('button', { name: /Save changes/ }).click();
  // Inputs are locked while the save is in flight.
  await expect(editor).toBeDisabled();
  await expect.poll(() => started).toBe(true);

  await page.getByRole('button', { name: /Sign Out/i }).click();
  await expect(page.locator('[data-testid="desk-role-badge"]')).toContainText(/VISITOR/i);
  await expect(memoPanel.getByLabel(/Edit 4\./)).toHaveCount(0);
  release();
  await expect.poll(() => state.memos[0].source_kind).toBe('maker_edit');
  // The visitor sees the saved memo read-only and no leftover banner or edit state from the maker.
  await expect(memoPanel.getByTestId('memo-guard-badge')).toContainText(/Maker edit/);
  await expect(memoPanel.getByRole('button', { name: /^Edit$/ })).toHaveCount(0);
  await expect(memoPanel.getByRole('alert')).toHaveCount(0);
  await page.getByRole('button', { name: /Sign In as Maker/i }).click();
  await expect(memoPanel.getByRole('button', { name: /^Edit$/ })).toBeEnabled();
  await expect(memoPanel.getByTestId('memo-orphan-draft')).toHaveCount(0);
});

test('calls_on_market_ltv_show_the_approved_limit_as_its_own_figure', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  state.memos = [seedMemo(WS_GEN2_ID, 'dddddddd-dddd-4ddd-8ddd-0000000000c1', { as_of: '2026-12-11' })];
  const row = {
    market_ltv_now: null, market_ltv_stress: null, status_now: 'OK', status_stress: 'OK', shortfall_vnd: 0,
    newly_crossing: false, zero_capacity: false, data_quality: 'OK', missing_tickers: [],
    market_collateral_now_vnd: 1_000_000_000, approved_collateral_now_vnd: 400_000_000, approved_collateral_stress_vnd: 372_000_000,
  };
  await page.route(/\/api\/desk\/workspaces\/[^/]+\/calls(\?|$)/, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        workspace_id: WS_GEN2_ID, status: 'ready', as_of: '2026-12-12', policy_id: 'p1', policy_version: 1, policy_source_kind: 'bootstrap',
        snapshot_id: 's1', book_id: 'b1', run_id: 'r1', data_mode: 'full_market_live', ltv_basis: 'market_collateral', synthetic: true,
        items: [
          { ...row, account_id: 'ACC-OVER', loan_vnd: 650_000_000, ltv_now: 0.65, ltv_stress: 0.6989 },
          { ...row, account_id: 'ACC-AT', loan_vnd: 400_000_000, ltv_now: 0.4, ltv_stress: 0.43 },
        ],
        next_cursor: null, limit: 100, total_rows: 2, job_id: null, job_status: null,
        status_counts: { now: { OK: 4927, MARGIN_CALL: 65, FORCE_SELL: 8 }, stress: { OK: 4366, MARGIN_CALL: 624, FORCE_SELL: 10 } },
        call_ltv_pct: 70, force_sell_ltv_pct: 85,
      }),
    }),
  );
  await page.setViewportSize({ width: 1586, height: 992 });
  await page.goto('/');
  await page.locator('.sidebar button[title="Call List [CALL]"]').click();
  const calls = page.locator('[data-panel-id="calls"]');
  await expect(calls).toContainText('loan ÷ market value');
  await expect(calls.getByTestId('calls-over-limit')).toContainText('1 of 2 accounts');
  await expect(calls.getByTestId('calls-count-now')).toHaveText('Now: 8 force sell, 65 margin call, 4,927 OK');
  await expect(calls.getByTestId('calls-count-stress')).toContainText('10 force sell, 624 margin call, 4,366 OK');
  // Over the limit is not a call: the status still comes from the server, and a loan equal to the limit is within it.
  const over = calls.locator('tr', { hasText: 'ACC-OVER' });
  await expect(over).toContainText('250,000,000');
  await expect(over).toContainText('OK');
  await expect(over).not.toContainText('Margin call');
  await expect(calls.locator('tr', { hasText: 'ACC-AT' })).toContainText('Within limit');

  // The memo is one day older than the call list and says so.
  await page.locator('.sidebar button[title="Risk Memo [MEMO]"]').click();
  await expect(page.locator('[data-panel-id="memo"]')).toContainText('The newest memo is for 11 Dec 2026, the call list is for 12 Dec 2026.');
});

test('mlst_keeps_valid_scores_when_only_the_evaluation_is_withheld', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  const bundle = JSON.parse(readFileSync(resolve(process.cwd(), 'public/data/dashboard_bundle.json'), 'utf-8'));
  test.skip(!bundle.marginability?.scores_top?.length, 'dashboard bundle has no marginability scores');
  const top = bundle.marginability.scores_top;
  await page.route('**/data/dashboard_bundle.json', async (route) => {
    const res = await route.fetch();
    const json = await res.json();
    json.marginability = { ...json.marginability, eval_summary: {},
      unavailable_reason: 'evaluation withheld: evaluation labels announced after as_of' };
    await route.fulfill({ response: res, json });
  });
  await page.goto('/');
  await page.locator('.sidebar button[title="Marginability [MLST]"]').click();
  const panel = page.locator('[data-panel-id="mlst"]');
  await expect(panel.getByTestId('mlst-eval-unavailable')).toContainText('evaluation labels announced after as_of');
  await expect(panel.getByTestId('mlst-unavailable')).toHaveCount(0);
  const table = panel.getByTestId('mlst-scores-table');
  await expect(table.locator('tbody tr')).toHaveCount(top.length);
  // Without the evaluation block the calibration is unknown: no probability is claimed.
  await expect(table.locator('thead')).toContainText('Risk score (calibration unknown)');
  const ordered = top.slice().sort((a: { p_ineligible_next: number }, b: { p_ineligible_next: number }) => b.p_ineligible_next - a.p_ineligible_next);
  const cells = table.locator('tbody tr').first().locator('td');
  await expect(cells.nth(1)).toHaveText(ordered[0].ticker);
  await expect(cells.nth(3)).toHaveText(ordered[0].p_ineligible_next.toFixed(3));
});

test('mlst_uncalibrated_scores_are_not_shown_as_probabilities', async ({ page }) => {
  const state = createInitialState();
  await installDeskMocks(page, state);
  const bundle = JSON.parse(readFileSync(resolve(process.cwd(), 'public/data/dashboard_bundle.json'), 'utf-8'));
  test.skip(!bundle.marginability?.eval_summary?.models?.length || !bundle.marginability?.scores_top?.length,
    'dashboard bundle has no marginability evaluation');
  const top = bundle.marginability.scores_top;
  await page.route('**/data/dashboard_bundle.json', async (route) => {
    const res = await route.fetch();
    const json = await res.json();
    json.marginability.eval_summary = { ...json.marginability.eval_summary, score_semantics: 'uncalibrated_score',
      probability_calibrated: false };
    await route.fulfill({ response: res, json });
  });
  await page.goto('/');
  await page.locator('.sidebar button[title="Marginability [MLST]"]').click();
  const table = page.locator('[data-panel-id="mlst"]').getByTestId('mlst-scores-table');
  await expect(table.locator('thead')).toContainText('Risk score (uncalibrated)');
  await expect(table.locator('thead')).not.toContainText('P(ineligible');
  const best = Math.max(...top.map((r: { p_ineligible_next: number }) => r.p_ineligible_next));
  await expect(table.locator('tbody tr').first().locator('td').nth(3)).toHaveText(best.toFixed(3));
});

test('mlst_stays_available_read_only_when_the_desk_session_fails', async ({ page }) => {
  const state = createInitialState();
  state.forceSessionVisitor503 = true;
  await installDeskMocks(page, state);
  const bundle = JSON.parse(readFileSync(resolve(process.cwd(), 'public/data/dashboard_bundle.json'), 'utf-8'));
  test.skip(!bundle.marginability, 'dashboard bundle has no marginability block');
  await page.goto('/');
  await page.locator('.sidebar button[title="Risk Desk [DESK]"]').click();
  await expect(page.getByText('Desk workflow backend unavailable')).toBeVisible();
  const offline = page.getByTestId('desk-offline-mlst');
  await expect(offline).toBeVisible();
  await expect(offline.getByTestId('mlst-scores-table').locator('tbody tr')).toHaveCount(bundle.marginability.scores_top.length);
  await expect(page.locator('[data-panel-id="memo"]')).toHaveCount(0);
});
