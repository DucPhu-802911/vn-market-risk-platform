import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  extractNumericTokens,
  verifyNumericGrounding,
} from '../src/utils/numericGuard.ts';
import { filterSeriesByTimeframe, normalizeSeriesToPct } from '../src/utils/format.ts';
import { isAsOfStale, lastCompletedSessionDate, sessionsBetween } from '../src/utils/freshness.ts';
import { featureName } from '../src/utils/modelFeatures.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

/**
 * Load apiEngine.ts in Node with a configurable `import.meta.env` stub so we can test
 * static SPA-rewrite behavior without changing Vite's compile-time `import.meta.env.*` references.
 */
async function loadApiEngineWithEnv({ viteApiBaseUrl = '', baseUrl = '/' } = {}) {
  const srcPath = path.resolve(__dirname, '../src/utils/apiEngine.ts');
  let src = fs.readFileSync(srcPath, 'utf8');
  src = src.replace(/import\s+(?:type\s+)?\{\s*StressScenario\s*\}\s+from\s+'\.\.\/types\/market';/, '');
  src = src.replaceAll('import.meta.env.VITE_API_BASE_URL', JSON.stringify(viteApiBaseUrl));
  src = src.replaceAll('import.meta.env.BASE_URL', JSON.stringify(baseUrl));
  const js = stripTypeScriptTypes(src);
  const dataUrl = `data:text/javascript;base64,${Buffer.from(js, 'utf8').toString('base64')}`;
  return import(dataUrl);
}

test('Bug 1 (TS): extractNumericTokens and verifyNumericGrounding preserve sign on >=4-digit negatives', () => {
  assert.deepEqual(extractNumericTokens('Move -1250.5 pts and \u221210000.'), ['-1250.5', '-10000']);
  const flipped = verifyNumericGrounding('Index rose 1250.5.', { val: -1250.5 });
  assert.equal(flipped.passed, false);
  assert.ok(flipped.rejected.length > 0);

  const exact = verifyNumericGrounding('Index -1250.5.', { val: -1250.5 });
  assert.equal(exact.passed, true);
});

test('Bug 2 (TS): verifyNumericGrounding does not flip noun magnitudes or level comparisons', () => {
  const cases = [
    ['Estimated shortfall of 257.77B VND.', { shortfall_bn_vnd: 257.77 }],
    ['collateral shortfall 257.77B VND.', { shortfall_bn_vnd: 257.77 }],
    ['Estimated loss of 257.77B VND.', { loss_bn_vnd: 257.77 }],
    ['Max drawdown of 25.4%.', { max_drawdown: 25.4 }],
    ['Thua l\u1ed7 257.77 t\u1ef7 v\u00e0 l\u1ed7 12.5 t\u1ef7.', { a: 257.77, b: 12.5 }],
    ['Index closed at 1250.5 below resistance 1300.', { close: 1250.5, res: 1300 }],
    ['Gi\u00e1 24.5 d\u01b0\u1edbi m\u1ed1c 25.0.', { p: 24.5, ref: 25.0 }],
  ];
  for (const [text, facts] of cases) {
    const res = verifyNumericGrounding(text, facts);
    assert.equal(res.passed, true, `False rejection on "${text}": rejected=${JSON.stringify(res.rejected)}`);
  }
});

test('Bug 4 (TS): analyzeLoanBook checks sameOriginApiAvailable and handles SPA HTML 200 cleanly', async () => {
  const prevWindow = globalThis.window;
  const prevFetch = globalThis.fetch;
  globalThis.window = globalThis;

  try {
    // Case A: Static host with SPA rewrite (VITE_API_BASE_URL unset, api-runtime.json -> same_origin_api: false)
    const calls = [];
    globalThis.fetch = async (url, init) => {
      calls.push({ url: String(url), method: init?.method ?? 'GET' });
      if (String(url).endsWith('api-runtime.json')) {
        return new Response(JSON.stringify({ same_origin_api: false }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }
      return new Response('<!doctype html><html><body>SPA</body></html>', {
        status: 200,
        headers: { 'content-type': 'text/html; charset=utf-8' },
      });
    };

    const modStatic = await loadApiEngineWithEnv({ viteApiBaseUrl: '', baseUrl: '/' });
    const resStatic = await modStatic.analyzeLoanBook('account_id,ticker,quantity,loan_vnd\nA1,HPG,100,1000\n');
    assert.equal(resStatic.ok, false);
    assert.equal(resStatic.error, 'Live FastAPI backend unavailable');
    assert.equal(
      calls.some((c) => c.url.includes('/api/book/analyze')),
      false,
      'Must not POST /api/book/analyze when sameOriginApiAvailable is false'
    );

    // Case B: Even if a POST returns HTTP 200 text/html (SPA fallback), return clear message instead of HTTP 200
    globalThis.fetch = async () =>
      new Response('<!doctype html><html><body>SPA</body></html>', {
        status: 200,
        headers: { 'content-type': 'text/html; charset=utf-8' },
      });
    const modConfigured = await loadApiEngineWithEnv({ viteApiBaseUrl: 'https://example.test', baseUrl: '/' });
    const resHtml = await modConfigured.analyzeLoanBook('account_id,ticker,quantity,loan_vnd\nA1,HPG,100,1000\n');
    assert.equal(resHtml.ok, false);
    assert.equal(resHtml.error, 'Live FastAPI backend unavailable');
  } finally {
    globalThis.window = prevWindow;
    globalThis.fetch = prevFetch;
  }
});

test('YTD starts from the last close of the prior year', () => {
  const pts = [
    { time: '2025-12-30', value: 90 },
    { time: '2025-12-31', value: 100 },
    { time: '2026-01-05', value: 110 },
    { time: '2026-12-22', value: 121 },
  ];
  const ytd = filterSeriesByTimeframe(pts, 'YTD');
  assert.equal(ytd[0].time, '2025-12-31');
  assert.equal(normalizeSeriesToPct(ytd).at(-1).value, 21);
  // Listed this year: no earlier close, so the first session is the base.
  assert.equal(filterSeriesByTimeframe(pts.slice(2), 'YTD')[0].time, '2026-01-05');
  // First session of a new year still has a base.
  assert.deepEqual(filterSeriesByTimeframe(pts.slice(0, 3), 'YTD').map((p) => p.time), ['2025-12-31', '2026-01-05']);

  // The published bundle: chart and table agree.
  const bundle = JSON.parse(fs.readFileSync(path.resolve(__dirname, '../public/data/dashboard_bundle.json'), 'utf8'));
  for (const idx of bundle.market_overview.indices) {
    const series = bundle.price_series[idx.code];
    if (!series) continue;
    if (idx.ended_on) {
      assert.equal(idx.change_ytd_pct, null); // an ended index has no change to show
      continue;
    }
    const chart = normalizeSeriesToPct(filterSeriesByTimeframe(series, 'YTD')).at(-1).value;
    assert.ok(Math.abs(chart - idx.change_ytd_pct) < 0.02, `${idx.code}: chart ${chart}, table ${idx.change_ytd_pct}`);
  }
});

test('Exchange holidays are not sessions', () => {
  const holidays = ['2026-09-01', '2026-09-02'];
  // Wednesday 2 Sep 2026, 17:00 ICT. The last session is Monday 31 Aug.
  const now = new Date('2026-09-02T10:00:00Z');
  assert.equal(lastCompletedSessionDate(now, '15:30', undefined, holidays), '2026-08-31');
  assert.equal(isAsOfStale('2026-08-31', now, '15:30', undefined, holidays), false);
  assert.equal(isAsOfStale('2026-08-28', now, '15:30', undefined, holidays), true);
  // An older bundle without the list still skips weekends.
  assert.equal(isAsOfStale('2026-08-31', now), true);
  assert.equal(sessionsBetween('2026-08-28', '2026-09-04', holidays), 3);
  assert.equal(sessionsBetween('2026-08-28', '2026-09-04'), 5);
});

test('a "+/-" band is not read as a negative number', () => {
  for (const facts of [{ t: '± 10% so với giá tham chiếu' }, { t: '+/-10%' }]) {
    for (const ok of ['HNX: +/-10%.', 'HNX: ±10%.', 'HNX: 10%.']) assert.equal(verifyNumericGrounding(ok, facts).passed, true, ok);
    for (const bad of ['HNX: -10%.', 'HNX: +/-9%.']) assert.equal(verifyNumericGrounding(bad, facts).passed, false, bad);
  }
});

test('every model input has a plain name', () => {
  const evaluation = JSON.parse(fs.readFileSync(path.join(__dirname, '../../data/marginability_eval.json'), 'utf8'));
  const features = evaluation.primary.feature_names;
  assert.ok(features.length > 0);
  for (const f of features) {
    const name = featureName(f);
    assert.ok(name && !/_|\b(ev|fin|vol|adtv|pct|ord|bn)\b|\d[dqy]\b/.test(name), `${f}: ${name}`);
  }
  assert.equal(featureName('ev_late_filing_365d'), 'late filing notices in 365 days');
  assert.equal(featureName('new_input'), 'new input');
});

test('a question names a stock only when it means one', async () => {
  const src = fs.readFileSync(path.resolve(__dirname, '../src/views/ai/synthesize.ts'), 'utf8').replace(/^import .*$/gm, '');
  const js = stripTypeScriptTypes(src);
  const { namedTicker } = await import(`data:text/javascript;base64,${Buffer.from(js, 'utf8').toString('base64')}`);
  const rows = ['FPT', 'VND', 'CAP', 'DVM', 'VCB'].map((ticker) => ({ ticker }));
  assert.equal(namedTicker('fpt có rủi ro cao không?', rows), 'FPT');
  assert.equal(namedTicker('Why did the market fall?', rows), null);
  assert.equal(namedTicker('Mã nào giao dịch dưới 5 tỷ VND?', rows), null);
  assert.equal(namedTicker('Is VND risky?', rows), 'VND');
  assert.equal(namedTicker('does the cap apply?', rows), null);
  assert.equal(namedTicker('Compare FPT and VCB', rows), null);
});
