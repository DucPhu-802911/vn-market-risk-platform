import React, { useEffect, useMemo, useRef, useState } from 'react';
import { CornerDownLeft } from 'lucide-react';
import { DashboardBundle, RiskAlert, ScorecardRow } from '../types/market';
import { TierBadge } from '../components/TickerBadges';
import { fmtNum, fmtPct } from '../utils/format';
import {
  API_BASE_URL,
  AgentCitation,
  AgentStep,
  ApiHealth,
  CommitteeTurn,
  apiLikelyAsleep,
  probeApiHealth,
  runAgent,
  runAiChat,
  runCommittee,
  wakeApi,
} from '../utils/apiEngine';
import { GuardResult, verifyNumericGrounding } from '../utils/numericGuard';

/**
 * [AI] Risk Analyst — grounded Q&A over the point-in-time dashboard bundle.
 *
 * Live mode   : `probeApiHealth()` (same /api-runtime.json + VITE_API_BASE_URL gate as STRS) reports
 *               `ai_chat_ready` -> POST /api/ai/chat; the server's numeric guard verdict is displayed.
 * Offline mode: deterministic synthesis from dashboard_bundle.json; every number in the answer is
 *               re-checked in the browser against the exact FACTS object used to write it.
 */

type Intent = 'top5' | 'factor' | 'shock' | 'alerts' | 'overview';
type EngineState = 'probing' | 'live' | 'offline';
type AiMode = 'agent' | 'langchain' | 'committee' | 'qa';

interface QuickQuery {
  intent: Intent;
  label: string;
}

const QUICK_QUERIES: QuickQuery[] = [
  { intent: 'top5', label: 'Top 5 riskiest tickers & margin cuts' },
  { intent: 'factor', label: 'Analyze selected ticker 6-factor breakdown' },
  { intent: 'shock', label: 'Impact of -10% market shock on the margin loan book' },
  { intent: 'alerts', label: "Summarize today's active risk alerts" },
];

const FACTOR_LABELS: Record<keyof ScorecardRow['pct_ranks'], string> = {
  vol_20d: 'Volatility 20D',
  adtv_20d_inv: 'Illiquidity (inverse ADTV 20D)',
  amihud_20d: 'Amihud price impact 20D',
  floor_streak: 'Floor-lock streak',
  max_drawdown_250d: 'Max drawdown 250D',
  beta_120d: 'Beta 120D',
};

interface Synthesis {
  answer: string;
  facts: Record<string, unknown>;
  ticker: string | null;
}

interface TranscriptEntry {
  id: number;
  question: string;
  scope: string;
  askedAt: string;
  status: 'pending' | 'done';
  engine: 'live' | 'offline';
  answer?: string;
  model?: string | null;
  latencyMs?: number | null;
  source?: string;
  guard?: GuardResult;
  note?: string;
  mode?: AiMode;
  turns?: CommitteeTurn[];
  steps?: AgentStep[];
  citations?: AgentCitation[];
  totalTokens?: number;
  repaired?: boolean;
}

const AGENT_QUERIES: string[] = [
  'Hạn mức cho vay giao dịch ký quỹ của công ty chứng khoán được quy định thế nào?',
  'So sánh biên độ giá HOSE và HNX, rồi chạy stress test giảm 15% với 3 phiên khóa sàn',
];

const COMMITTEE_QUERIES: string[] = [
  'Thẩm định hạn mức margin cho nhóm mã rủi ro cao nhất: phân tích định lượng và đối chiếu quy định UBCK',
  'Đánh giá rủi ro toàn sổ vay khi thị trường giảm 15% kèm 2 phiên khóa sàn và cơ sở pháp lý xử lý ký quỹ',
];

/** Trim to at most `d` decimals, no grouping changes beyond en-US thousands separators. */
const n = (v: number | null | undefined, d = 2): string =>
  v === null || v === undefined || Number.isNaN(v)
    ? 'n/a'
    : v.toLocaleString('en-US', { maximumFractionDigits: d });

const signed = (v: number, d = 2): string => `${v > 0 ? '+' : ''}${n(v, d)}`;

function classifyQuestion(q: string): Intent {
  const s = q.toLowerCase();
  if (/alert/.test(s)) return 'alerts';
  if (/shock|stress|loan book|account book|force.?sell|margin call/.test(s)) return 'shock';
  if (/factor|breakdown|analy[sz]e|driver|why/.test(s)) return 'factor';
  if (/top|riskiest|highest|rank|margin cut|downgrade/.test(s)) return 'top5';
  return 'overview';
}

function rankByRisk(scorecard: ScorecardRow[]): ScorecardRow[] {
  return [...scorecard].sort((a, b) => b.risk_score - a.risk_score);
}

const SEVERITY_ORDER = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'];

/** The alert log is a rolling window; keep the most recent alert per ticker (severity, then newest first). */
function latestPerTicker(alerts: RiskAlert[]): RiskAlert[] {
  const byTicker = new Map<string, RiskAlert>();
  alerts.forEach((a) => {
    const prev = byTicker.get(a.ticker);
    if (!prev || a.date > prev.date) byTicker.set(a.ticker, a);
  });
  return [...byTicker.values()].sort(
    (a, b) =>
      SEVERITY_ORDER.indexOf(a.severity) - SEVERITY_ORDER.indexOf(b.severity) ||
      b.date.localeCompare(a.date) ||
      b.value - a.value
  );
}

function synthesize(bundle: DashboardBundle, intent: Intent, scopeTicker: string | null): Synthesis {
  const asOf = bundle.meta.as_of_date;
  const ranked = rankByRisk(bundle.scorecard);
  const allDowngrades = bundle.alerts.filter((a) => a.alert_type === 'TIER_DOWNGRADE');
  const downgrades = latestPerTicker(allDowngrades);

  if (intent === 'top5') {
    const top = ranked.slice(0, 5);
    const topSet = new Set(top.map((r) => r.ticker));
    const topCuts = downgrades.filter((a) => topSet.has(a.ticker));
    const otherCuts = downgrades.filter((a) => !topSet.has(a.ticker)).slice(0, 3);
    const scoped = scopeTicker ? bundle.scorecard.find((r) => r.ticker === scopeTicker) ?? null : null;
    const scopedRank = scoped ? ranked.findIndex((r) => r.ticker === scoped.ticker) + 1 : null;
    const facts = {
      as_of_date: asOf,
      top_n: top.length,
      universe_size: bundle.scorecard.length,
      top_risky: top.map((r) => ({
        ticker: r.ticker,
        sector: r.sector,
        risk_score: r.risk_score,
        risk_tier: r.risk_tier,
        prev_tier_5d: r.prev_tier_5d,
        suggested_margin_ratio: r.suggested_margin_ratio,
        score_change_5d: r.score_change_5d,
      })),
      total_tier_downgrades: allDowngrades.length,
      downgraded_tickers: downgrades.length,
      downgrades: [...topCuts, ...otherCuts].map((a) => ({ date: a.date, title: a.title })),
      scoped: scoped
        ? { ticker: scoped.ticker, rank: scopedRank, risk_score: scoped.risk_score, tier: scoped.risk_tier,
            margin: scoped.suggested_margin_ratio }
        : null,
    };
    const lines = [
      `Top ${top.length} of ${bundle.scorecard.length} ${bundle.meta.universe_name} names by risk score as of ${asOf}:`,
      ...top.map(
        (r) =>
          `- ${r.ticker} (${r.sector}): score ${n(r.risk_score)}, tier ${r.risk_tier} (5D ago ${r.prev_tier_5d}), ` +
          `suggested margin ${n(r.suggested_margin_ratio)}%, 5D score change ${signed(r.score_change_5d)}`
      ),
      `Margin cuts: ${allDowngrades.length} tier-downgrade alert(s) across ${downgrades.length} ticker(s) in the ` +
        `rolling alert log (latest per ticker):`,
      ...(topCuts.length
        ? topCuts.map((a) => `- ${a.date} ${a.title} (top-risk name)`)
        : ['- None of the top-risk names has a downgrade in the alert log.']),
      ...otherCuts.map((a) => `- ${a.date} ${a.title}`),
    ];
    if (scoped && scopedRank) {
      lines.push(
        `Scope ${scoped.ticker}: rank ${scopedRank} of ${bundle.scorecard.length}, score ${n(scoped.risk_score)}, ` +
          `tier ${scoped.risk_tier}, suggested margin ${n(scoped.suggested_margin_ratio)}%.`
      );
    }
    return { answer: lines.join('\n'), facts, ticker: scopeTicker };
  }

  if (intent === 'factor') {
    const row = (scopeTicker && bundle.scorecard.find((r) => r.ticker === scopeTicker)) || ranked[0];
    const w = bundle.meta.weights;
    const keys = Object.keys(FACTOR_LABELS) as (keyof ScorecardRow['pct_ranks'])[];
    const raw: Record<string, string> = {
      vol_20d: `${n(row.vol_20d)}% annualised`,
      adtv_20d_inv: `ADTV ${n(row.adtv_20d_bn_vnd)}B VND`,
      amihud_20d: n(row.amihud_20d, 4),
      floor_streak: `${n(row.floor_streak, 0)} session(s), ${n(row.floor_days_60d, 0)} floor day(s) in 60D`,
      max_drawdown_250d: `${n(row.max_drawdown_250d)}%`,
      beta_120d: n(row.beta_120d),
    };
    const driver = keys.reduce((best, k) =>
      w[k] * row.pct_ranks[k] > w[best] * row.pct_ranks[best] ? k : best
    );
    const facts = {
      as_of_date: asOf,
      factor_count: keys.length,
      row: {
        ticker: row.ticker, sector: row.sector, risk_score: row.risk_score, risk_tier: row.risk_tier,
        suggested_margin_ratio: row.suggested_margin_ratio, vol_20d: row.vol_20d,
        adtv_20d_bn_vnd: row.adtv_20d_bn_vnd, amihud_20d: row.amihud_20d, floor_streak: row.floor_streak,
        floor_days_60d: row.floor_days_60d, max_drawdown_250d: row.max_drawdown_250d, beta_120d: row.beta_120d,
        pct_ranks: row.pct_ranks, reasons: row.reasons,
      },
      weights: w,
    };
    const lines = [
      `${row.ticker} (${row.sector})${scopeTicker ? '' : ' — highest-risk name, no ticker selected'}: ` +
        `risk score ${n(row.risk_score)}, tier ${row.risk_tier}, suggested margin ${n(row.suggested_margin_ratio)}% as of ${asOf}.`,
      `${keys.length}-factor breakdown (raw value | universe percentile | weight):`,
      ...keys.map((k) => `- ${FACTOR_LABELS[k]}: ${raw[k]} | pct ${n(row.pct_ranks[k], 1)} | w ${n(w[k])}`),
      `Largest weighted driver: ${FACTOR_LABELS[driver]}.`,
      ...(row.reasons.length ? [`Scorecard flags: ${row.reasons.join('; ')}.`] : []),
    ];
    return { answer: lines.join('\n'), facts, ticker: row.ticker };
  }

  if (intent === 'shock') {
    const st = bundle.stress_test;
    const bs = st.book_summary;
    const scen =
      st.scenarios.find((s) => s.shock_pct === -10 && s.target_sector === 'ALL') ??
      [...st.scenarios].sort((a, b) => Math.abs(a.shock_pct + 10) - Math.abs(b.shock_pct + 10))[0];
    const top = scen.top_impacted_tickers.slice(0, 3);
    const lb = scopeTicker ? st.loan_book_by_ticker.find((r) => r.ticker === scopeTicker) ?? null : null;
    const scopedHit = scopeTicker ? scen.top_impacted_tickers.find((t) => t.ticker === scopeTicker) ?? null : null;
    const facts = {
      as_of_date: asOf,
      scenario: {
        name: scen.name, shock_pct: scen.shock_pct, accounts_called: scen.accounts_called,
        accounts_force_sell: scen.accounts_force_sell, shortfall_bn_vnd: scen.shortfall_bn_vnd,
        stressed_avg_ltv_pct: scen.stressed_avg_ltv_pct ?? null,
      },
      book: {
        seed: bs.seed, total_accounts: bs.total_accounts, total_loan_bn_vnd: bs.total_loan_bn_vnd,
        total_collateral_bn_vnd: bs.total_collateral_bn_vnd, avg_ltv_pct: bs.avg_ltv_pct,
        call: bs.call_threshold_ltv_pct, force_sell: bs.force_sell_threshold_ltv_pct,
      },
      top_impacted: top,
      scoped_loan_book: lb ? { ...lb, ltv_distribution: undefined } : null,
      scoped_hit: scopedHit,
    };
    const lines = [
      `Scenario "${scen.name}" (shock ${n(scen.shock_pct)}%) on the synthetic ${n(bs.total_accounts, 0)}-account ` +
        `margin book (seed ${bs.seed}), precomputed from data as of ${asOf}:`,
      `- Margin calls (LTV >= ${n(bs.call_threshold_ltv_pct)}%): ${n(scen.accounts_called, 0)} accounts; ` +
        `force-sell (LTV >= ${n(bs.force_sell_threshold_ltv_pct)}%): ${n(scen.accounts_force_sell, 0)} accounts.`,
      `- Book avg LTV ${n(bs.avg_ltv_pct)}%` +
        (scen.stressed_avg_ltv_pct != null ? ` -> stressed ${n(scen.stressed_avg_ltv_pct)}%` : '') +
        `; collateral shortfall ${n(scen.shortfall_bn_vnd)}B VND.`,
      `- Loans outstanding ${n(bs.total_loan_bn_vnd)}B VND against ${n(bs.total_collateral_bn_vnd)}B VND collateral.`,
      `- Most impacted by loan exposure: ` +
        top.map((t) => `${t.ticker} ${n(t.loan_exposure_bn_vnd)}B (${n(t.accounts_hit, 0)} accounts hit)`).join(', ') +
        '.',
    ];
    if (lb) {
      lines.push(
        `- ${lb.ticker} exposure: ${n(lb.accounts_holding, 0)} accounts holding, loan ${n(lb.loan_bn_vnd)}B VND, ` +
          `avg LTV ${n(lb.avg_ltv_pct)}%` +
          (scopedHit
            ? `; ${n(scopedHit.accounts_hit, 0)} accounts hit in this scenario.`
            : '; not among the top-impacted names in this scenario.')
      );
    }
    lines.push('Custom shock sizes and floor-lock days: open STRS.');
    return { answer: lines.join('\n'), facts, ticker: scopeTicker };
  }

  if (intent === 'alerts') {
    const pool = scopeTicker ? bundle.alerts.filter((a) => a.ticker === scopeTicker) : bundle.alerts;
    const bySev: Record<string, number> = {};
    const byType: Record<string, number> = {};
    pool.forEach((a) => {
      bySev[a.severity] = (bySev[a.severity] ?? 0) + 1;
      byType[a.alert_type] = (byType[a.alert_type] ?? 0) + 1;
    });
    const latest = latestPerTicker(pool);
    const shown = scopeTicker
      ? [...pool].sort((a, b) => b.date.localeCompare(a.date)).slice(0, 6)
      : latest.slice(0, 6);
    const facts = {
      as_of_date: asOf,
      scope: scopeTicker ?? 'ALL',
      total_alerts: pool.length,
      tickers_alerted: latest.length,
      universe_total_alerts: bundle.alerts.length,
      severity_counts: bySev,
      type_counts: byType,
      shown_count: shown.length,
      shown: shown.map((a) => ({ date: a.date, ticker: a.ticker, title: a.title, value: a.value,
        threshold: a.threshold, metric_label: a.metric_label })),
    };
    if (!pool.length) {
      return {
        answer: `No active risk alerts for ${scopeTicker} in the rolling alert log as of ${asOf} ` +
          `(universe total: ${bundle.alerts.length}).`,
        facts,
        ticker: scopeTicker,
      };
    }
    const lines = [
      `${pool.length} active risk alert(s)${scopeTicker ? ` for ${scopeTicker}` : ''} across ${latest.length} ` +
        `ticker(s) in the rolling alert log as of ${asOf} — ` +
        SEVERITY_ORDER.filter((s) => bySev[s]).map((s) => `${s} ${bySev[s]}`).join(', ') +
        '; by type: ' +
        Object.entries(byType).map(([t, c]) => `${t} ${c}`).join(', ') +
        '.',
      scopeTicker ? `Most recent ${shown.length}:` : `Latest alert per ticker, highest priority first (${shown.length} shown):`,
      ...shown.map(
        (a) => `- ${a.date} ${a.ticker}: ${a.title} — ${a.metric_label} ${n(a.value)} vs threshold ${n(a.threshold)}`
      ),
    ];
    return { answer: lines.join('\n'), facts, ticker: scopeTicker };
  }

  // overview: free-form question that the offline engine cannot interpret
  const b = bundle.market_overview.breadth;
  const tiers = (['A', 'B', 'C', 'D', 'E'] as const).map((t) => `${t} ${b.tier_counts[t] ?? 0}`).join(', ');
  const facts = { as_of_date: asOf, breadth: b, total_alerts: bundle.alerts.length, top: ranked[0].ticker,
    top_score: ranked[0].risk_score };
  return {
    answer:
      `Offline engine answers the four preset analyses; free-form questions need the live Gemini engine. ` +
      `Grounded snapshot as of ${asOf}: average risk score ${n(b.avg_risk_score)}, ${b.high_risk_count} high-risk ` +
      `names, tier mix ${tiers}; ${bundle.alerts.length} active alerts; highest risk ${ranked[0].ticker} ` +
      `(${n(ranked[0].risk_score)}).`,
    facts,
    ticker: scopeTicker,
  };
}

interface AiAnalystViewProps {
  bundle: DashboardBundle;
  onSelectTicker: (ticker: string) => void;
}

export const AiAnalystView: React.FC<AiAnalystViewProps> = ({ bundle, onSelectTicker }) => {
  const [health, setHealth] = useState<ApiHealth | null>(null);
  const [probed, setProbed] = useState(false);
  const [waking, setWaking] = useState(false);
  const [mode, setMode] = useState<AiMode>('agent');
  const [scope, setScope] = useState<string>('ALL');
  const [question, setQuestion] = useState('');
  const [entries, setEntries] = useState<TranscriptEntry[]>([]);
  const seq = useRef(0);

  useEffect(() => {
    let cancelled = false;
    probeApiHealth().then((h) => {
      if (cancelled) return;
      setHealth(h);
      setProbed(true);
      if (h || !API_BASE_URL) return;
      // Fast probe missed: the free-tier API is probably cold-starting. Switch to Live once it answers.
      setWaking(true);
      wakeApi().then((woken) => {
        if (cancelled) return;
        setWaking(false);
        if (woken) setHealth(woken);
      });
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const engine: EngineState = !probed ? 'probing' : health?.ai_chat_ready ? 'live' : 'offline';
  const scopeTicker = scope === 'ALL' ? null : scope;
  const ranked = useMemo(() => rankByRisk(bundle.scorecard), [bundle.scorecard]);
  const tickers = useMemo(
    () => [...bundle.scorecard].sort((a, b) => a.ticker.localeCompare(b.ticker)),
    [bundle.scorecard]
  );
  const contextRow = scopeTicker ? bundle.scorecard.find((r) => r.ticker === scopeTicker) ?? null : null;
  const pending = entries.some((e) => e.status === 'pending');
  const latest = entries.find((e) => e.status === 'done') ?? null;

  const patch = (id: number, p: Partial<TranscriptEntry>) =>
    setEntries((prev) => prev.map((e) => (e.id === id ? { ...e, ...p } : e)));

  const ask = async (text: string, presetIntent?: Intent) => {
    const q = text.trim();
    if (q.length < 3 || pending || engine === 'probing') return;
    const id = ++seq.current;
    const intent = presetIntent ?? classifyQuestion(q);
    // "selected ticker" with no scope -> highest-risk name, both engines.
    const ticker = scopeTicker ?? (intent === 'factor' ? ranked[0]?.ticker ?? null : null);
    const scopeLabel = ticker ?? `ALL ${bundle.meta.universe_name}`;
    const askedAt = new Date().toLocaleTimeString('en-GB', { hour12: false });

    const offline = (note?: string): Partial<TranscriptEntry> => {
      const t0 = performance.now();
      const syn = synthesize(bundle, intent, ticker);
      return {
        status: 'done',
        engine: 'offline',
        answer: syn.answer,
        model: 'deterministic-bundle-synthesis',
        latencyMs: Math.max(1, Math.round(performance.now() - t0)),
        source: 'grounded_offline',
        guard: verifyNumericGrounding(syn.answer, syn.facts),
        note,
      };
    };

    if (engine !== 'live') {
      setEntries((prev) => [{ id, question: q, scope: scopeLabel, askedAt, ...offline() } as TranscriptEntry, ...prev]);
      setQuestion('');
      return;
    }

    setEntries((prev) => [{ id, question: q, scope: scopeLabel, askedAt, status: 'pending', engine: 'live' }, ...prev]);
    setQuestion('');
    if (apiLikelyAsleep()) {
      patch(id, { note: 'Waking the live API (Render free tier cold start, up to ~60 s)…' });
      await wakeApi();
      patch(id, { note: undefined });
    }
    if (mode === 'committee' && health?.ai_autogen_ready) {
      patch(id, {
        note: 'AutoGen Committee: Quant_Risk_Analyst -> Compliance_Officer -> Risk_Committee_Chair…',
      });
      let cr = await runCommittee(q, scopeTicker);
      if (!cr.ok && (cr.error === 'Request timed out' || cr.error === 'Network error')) {
        patch(id, { note: 'Live API did not answer; waking it and retrying once…' });
        const woken = await wakeApi();
        if (woken?.ai_autogen_ready) cr = await runCommittee(q, scopeTicker);
      }
      if (cr.ok) {
        const d = cr.data;
        patch(id, {
          status: 'done',
          mode: 'committee',
          answer: d.answer,
          turns: d.turns,
          model: d.models.join(' → ') || null,
          latencyMs: d.latency_ms,
          source: d.source,
          guard: { passed: d.guard.passed, checked: d.guard.checked, rejected: d.guard.rejected },
          repaired: d.guard.repaired,
          steps: d.steps,
          citations: d.citations,
          totalTokens: d.tokens.total_tokens,
          note: undefined,
        });
      } else {
        patch(id, offline(`AutoGen committee unavailable (${cr.error}); answered by grounded offline synthesis.`));
      }
      return;
    }
    if (
      (mode === 'agent' && health?.ai_agent_ready) ||
      (mode === 'langchain' && health?.ai_langchain_ready)
    ) {
      const engineParam: 'custom' | 'langchain' = mode === 'langchain' ? 'langchain' : 'custom';
      patch(id, {
        note:
          engineParam === 'langchain'
            ? 'LangChain / LangGraph ReAct: invoking StructuredTools & Qdrant regulation RAG…'
            : 'Agent reasoning: choosing tools (scorecard / stress / alerts / regulation search)…',
      });
      let ar = await runAgent(q, scopeTicker, engineParam);
      if (!ar.ok && (ar.error === 'Request timed out' || ar.error === 'Network error')) {
        patch(id, { note: 'Live API did not answer; waking it and retrying once…' });
        const woken = await wakeApi();
        if (woken && (engineParam === 'langchain' ? woken.ai_langchain_ready : woken.ai_agent_ready)) {
          ar = await runAgent(q, scopeTicker, engineParam);
        }
      }
      if (ar.ok) {
        const d = ar.data;
        patch(id, {
          status: 'done',
          mode,
          answer: d.answer,
          model: d.models.join(' → ') || null,
          latencyMs: d.latency_ms,
          source: d.source,
          guard: { passed: d.guard.passed, checked: d.guard.checked, rejected: d.guard.rejected },
          repaired: d.guard.repaired,
          steps: d.steps,
          citations: d.citations,
          totalTokens: d.tokens.total_tokens,
          note: undefined,
        });
      } else {
        patch(id, offline(`Agent unavailable (${ar.error}); answered by grounded offline synthesis.`));
      }
      return;
    }
    let res = await runAiChat(q, ticker);
    if (!res.ok && (res.error === 'Request timed out' || res.error === 'Network error')) {
      // One retry after waking: covers a service that fell asleep since the last probe.
      patch(id, { note: 'Live API did not answer; waking it and retrying once…' });
      const woken = await wakeApi();
      if (woken?.ai_chat_ready) res = await runAiChat(q, ticker);
    }
    if (res.ok) {
      const d = res.data;
      patch(id, {
        status: 'done',
        answer: d.answer,
        model: d.model,
        latencyMs: d.latency_ms ?? res.roundTripMs,
        source: d.source,
        guard: { passed: d.guard_passed, checked: d.checked_numbers, rejected: d.rejected_numbers },
        note: undefined,
      });
    } else {
      patch(id, offline(`Live engine unavailable (${res.error}); answered by grounded offline synthesis.`));
    }
  };

  const engineLabel =
    engine === 'live'
      ? 'Engine: Live Gemini API'
      : engine === 'offline'
        ? waking
          ? 'Engine: Grounded Offline · waking live API…'
          : 'Engine: Grounded Offline'
        : 'Engine: probing…';

  return (
    <div className="view-container ai-view">
      <div className="view-header-bar">
        <div className="view-title-group">
          <span className="view-title">AI Risk Analyst</span>
          <span className="view-code-badge">AI</span>
          <span className="view-subtitle">
            Grounded on dashboard_bundle.json · as of {bundle.meta.as_of_date} · data_mode {bundle.meta.data_mode}
          </span>
        </div>
        <div className="view-header-actions">
          <label className="ai-scope">
            <span className="ai-scope-label">Scope</span>
            <select
              className="k-select mono"
              value={scope}
              onChange={(e) => setScope(e.target.value)}
              aria-label="Ticker scope"
            >
              <option value="ALL">ALL {bundle.meta.universe_name.toUpperCase()}</option>
              {tickers.map((r) => (
                <option key={r.ticker} value={r.ticker}>
                  {r.ticker} · {r.exchange} · {r.sector} · Tier {r.risk_tier}
                </option>
              ))}
            </select>
          </label>
          <span
            className="engine-badge"
            title={
              engine === 'live'
                ? `POST /api/ai/chat · API as_of ${health?.as_of_date ?? '—'}`
                : 'Static hosting: deterministic synthesis from the bundle'
            }
          >
            <span className={`ai-engine-dot ${engine}`} aria-hidden="true" />
            {engineLabel}
          </span>
        </div>
      </div>

      <div className="ai-layout">
        <section className="panel ai-console">
          <div className="panel-header">
            <div className="panel-header-left">
              <span className="panel-title">Analyst Console</span>
              <span className="panel-meta">
                {entries.filter((e) => e.status === 'done').length} answered · newest first
              </span>
            </div>
            {engine === 'live' &&
              (health?.ai_agent_ready || health?.ai_langchain_ready || health?.ai_autogen_ready) && (
                <div className="segmented ai-mode-switch" role="group" aria-label="AI mode">
                  {health?.ai_agent_ready && (
                    <button
                      type="button"
                      className={mode === 'agent' ? 'active' : ''}
                      aria-pressed={mode === 'agent'}
                      onClick={() => setMode('agent')}
                      title="Custom ReAct agent: native Gemini function calling over 5 risk tools + Qdrant RAG"
                    >
                      ReAct
                    </button>
                  )}
                  {health?.ai_langchain_ready && (
                    <button
                      type="button"
                      className={mode === 'langchain' ? 'active' : ''}
                      aria-pressed={mode === 'langchain'}
                      onClick={() => setMode('langchain')}
                      title="LangChain / LangGraph ReAct agent (StructuredTool + StateGraph/ToolNode loop)"
                    >
                      LangChain
                    </button>
                  )}
                  {health?.ai_autogen_ready && (
                    <button
                      type="button"
                      className={mode === 'committee' ? 'active' : ''}
                      aria-pressed={mode === 'committee'}
                      onClick={() => setMode('committee')}
                      title="AutoGen 3-agent Margin Risk Committee (Quant -> Compliance -> Chair)"
                    >
                      AutoGen · Committee
                    </button>
                  )}
                  <button
                    type="button"
                    className={mode === 'qa' ? 'active' : ''}
                    aria-pressed={mode === 'qa'}
                    onClick={() => setMode('qa')}
                    title="Single-shot data-grounded Q&A over the dashboard bundle (POST /api/ai/chat)"
                  >
                    Q&amp;A
                  </button>
                </div>
              )}
          </div>

          <div className="ai-chips" role="toolbar" aria-label="Quick institutional queries">
            {QUICK_QUERIES.map((qq, i) => (
              <button
                key={qq.intent}
                type="button"
                className="ai-chip"
                disabled={pending || engine === 'probing'}
                onClick={() => ask(qq.label, qq.intent)}
              >
                <span className="ai-chip-idx mono">{i + 1}</span>
                {qq.label}
              </button>
            ))}
            {engine === 'live' &&
              (mode === 'agent' || mode === 'langchain') &&
              (health?.ai_agent_ready || health?.ai_langchain_ready) &&
              AGENT_QUERIES.map((aq, i) => (
                <button key={aq} type="button" className="ai-chip ai-chip-agent" disabled={pending} onClick={() => ask(aq)}>
                  <span className="ai-chip-idx mono">{QUICK_QUERIES.length + i + 1}</span>
                  {aq}
                </button>
              ))}
            {engine === 'live' &&
              mode === 'committee' &&
              health?.ai_autogen_ready &&
              COMMITTEE_QUERIES.map((cq, i) => (
                <button key={cq} type="button" className="ai-chip ai-chip-agent" disabled={pending} onClick={() => ask(cq)}>
                  <span className="ai-chip-idx mono">{QUICK_QUERIES.length + i + 1}</span>
                  {cq}
                </button>
              ))}
          </div>

          <form
            className="ai-input-row"
            onSubmit={(e) => {
              e.preventDefault();
              ask(question);
            }}
          >
            <span className="ai-prompt mono">{scopeTicker ?? 'VN100'} &gt;</span>
            <input
              className="k-input ai-input"
              value={question}
              maxLength={1000}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder={
                engine === 'live'
                  ? 'Ask about scores, tiers, margin ratios, alerts or stress results…'
                  : 'Preset analyses run offline · free-form needs the live engine'
              }
              aria-label="Question"
            />
            <button
              type="submit"
              className="btn"
              disabled={pending || engine === 'probing' || question.trim().length < 3}
            >
              <CornerDownLeft size={12} /> Run
            </button>
          </form>

          <div className="ai-transcript" aria-live="polite">
            {entries.length === 0 && (
              <div className="ai-empty">
                Pick a query above or type a question. Every number in an answer is checked against the
                point-in-time bundle by the numeric guard.
              </div>
            )}
            {entries.map((e) => (
              <article key={e.id} className="ai-entry">
                <header className="ai-entry-head">
                  <span className="mono ai-entry-time">{e.askedAt}</span>
                  <span className="ai-entry-scope mono">{e.scope}</span>
                  <span className="ai-entry-q">{e.question}</span>
                </header>
                {e.status === 'pending' ? (
                  <div className="ai-entry-body ai-pending mono">{e.note ?? 'Querying /api/ai/chat…'}</div>
                ) : (
                  <>
                    <div className="ai-entry-body ai-answer">{e.answer}</div>
                    {e.turns && e.turns.length > 0 && (
                      <details className="ai-turns" open>
                        <summary className="mono">
                          Committee deliberation ({e.turns.length} agent turn{e.turns.length === 1 ? '' : 's'})
                        </summary>
                        <ol className="ai-turn-list">
                          {e.turns.map((t, i) => (
                            <li key={i} className="ai-turn-item">
                              <span className="ai-turn-agent mono">{t.agent}</span>
                              <div className="ai-turn-text">{t.content}</div>
                            </li>
                          ))}
                        </ol>
                      </details>
                    )}
                    {e.steps && e.steps.length > 0 && (
                      <ol className="ai-trace mono" aria-label="Agent reasoning trace">
                        {e.steps.map((s, i) => (
                          <li key={i} className={s.ok ? '' : 'ai-trace-err'}>
                            <span className="ai-trace-step">#{s.step}</span>
                            <span className="ai-trace-tool">{s.tool}</span>
                            <span className="ai-trace-args">{JSON.stringify(s.args)}</span>
                            <span className="ai-trace-meta">
                              {fmtNum(s.latency_ms, 0)} ms · ~{s.result_tokens} tok
                            </span>
                            <span className="ai-trace-preview" title={s.result_preview}>
                              {s.result_preview}
                            </span>
                          </li>
                        ))}
                      </ol>
                    )}
                    {e.citations && e.citations.length > 0 && (
                      <ul className="ai-cites" aria-label="Sources">
                        {e.citations.map((c) => (
                          <li key={c.chunk_id} title={c.status_note ?? ''}>
                            <span className="ai-cite-ref mono">[{c.ref}]</span>{' '}
                            {c.url && c.url.startsWith('http') ? (
                              <a href={c.url} target="_blank" rel="noopener noreferrer">
                                {c.citation}
                              </a>
                            ) : (
                              <span>{c.citation}</span>
                            )}
                            {c.doc_title && <span className="ai-cite-doc"> — {c.doc_title}</span>}
                            {c.status_note && <span className="ai-cite-note"> · {c.status_note}</span>}
                          </li>
                        ))}
                      </ul>
                    )}
                    <footer className="ai-entry-meta mono">
                      <span>
                        {e.engine !== 'live'
                          ? 'Grounded Offline'
                          : e.mode === 'committee'
                            ? 'AutoGen · 3-Agent Committee'
                            : e.mode === 'langchain'
                              ? 'LangChain · LangGraph ReAct'
                              : e.mode === 'agent'
                                ? 'ReAct Agent · Gemini'
                                : 'Live Gemini API'}
                      </span>
                      <span>Model: {e.model ?? '—'}</span>
                      <span>Latency: {e.latencyMs != null ? `${fmtNum(e.latencyMs, 0)} ms` : '—'}</span>
                      {e.guard && (
                        <span className="ai-guard">
                          Numeric Guard:{' '}
                          <b className={e.guard.passed ? 'num-pos' : 'num-neg'}>
                            {e.guard.passed ? 'PASS' : 'FAIL'}
                          </b>{' '}
                          ({e.guard.checked.length} checked
                          {e.guard.rejected.length ? `, ${e.guard.rejected.length} rejected` : ''})
                        </span>
                      )}
                      {e.totalTokens != null && e.totalTokens > 0 && <span>Tokens: {fmtNum(e.totalTokens, 0)}</span>}
                      {e.repaired && <span>Guard repair: 1 rewrite</span>}
                      {e.source === 'guard_fallback' && <span>Agent text rejected → tool summary shown</span>}
                      {e.source === 'grounded_fallback_guard_rejected' && (
                        <span>LLM text rejected → deterministic fallback shown</span>
                      )}
                    </footer>
                    {e.note && <div className="ai-entry-note">{e.note}</div>}
                  </>
                )}
              </article>
            ))}
          </div>

          {engine === 'offline' && (
            <div className="ai-footnote">
              Static deployment: answers are synthesized from <code>dashboard_bundle.json</code>. Set{' '}
              <code>VITE_API_BASE_URL</code> on <code>vn-market-risk-workspace</code> to the{' '}
              <code>vn-market-risk-api</code> URL (with <code>GEMINI_API_KEY</code> set there) to enable free-form
              Gemini chat.
            </div>
          )}
        </section>

        <aside className="ai-side">
          <section className="panel">
            <div className="panel-header">
              <div className="panel-header-left">
                <span className="panel-title">Grounding Context</span>
                <span className="panel-meta">{contextRow ? contextRow.ticker : 'Top 5 by risk score'}</span>
              </div>
            </div>
            <div className="panel-body">
              {contextRow ? (
                <>
                  <div className="ai-ctx-head">
                    <button
                      type="button"
                      className="ai-ticker-link ticker-sym"
                      onClick={() => onSelectTicker(contextRow.ticker)}
                      title={`Open ${contextRow.ticker} in SEC`}
                    >
                      {contextRow.ticker}
                    </button>
                    <TierBadge tier={contextRow.risk_tier} />
                    <span className="mono">Score {fmtNum(contextRow.risk_score)}</span>
                    <span className="mono">Margin {fmtNum(contextRow.suggested_margin_ratio, 0)}%</span>
                  </div>
                  <table className="k-table k-table-dense">
                    <thead>
                      <tr>
                        <th>Factor</th>
                        <th className="right">Pct</th>
                        <th className="right">Weight</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(Object.keys(FACTOR_LABELS) as (keyof ScorecardRow['pct_ranks'])[]).map((k) => (
                        <tr key={k}>
                          <td>{FACTOR_LABELS[k]}</td>
                          <td className="right mono">{fmtNum(contextRow.pct_ranks[k], 1)}</td>
                          <td className="right mono">{fmtNum(bundle.meta.weights[k], 2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              ) : (
                <table className="k-table k-table-dense">
                  <thead>
                    <tr>
                      <th>Ticker</th>
                      <th className="right">Score</th>
                      <th className="center">Tier</th>
                      <th className="right">Margin</th>
                      <th className="right">5D Δ</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ranked.slice(0, 5).map((r) => (
                      <tr key={r.ticker} className="clickable" onClick={() => onSelectTicker(r.ticker)}>
                        <td className="ticker-sym">{r.ticker}</td>
                        <td className="right mono">{fmtNum(r.risk_score)}</td>
                        <td className="center">
                          <TierBadge tier={r.risk_tier} />
                        </td>
                        <td className="right mono">{fmtNum(r.suggested_margin_ratio, 0)}%</td>
                        <td className={`right mono ${r.score_change_5d > 0 ? 'num-neg' : r.score_change_5d < 0 ? 'num-pos' : ''}`}>
                          {fmtPct(r.score_change_5d, 2).replace('%', '')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </section>

          <section className="panel">
            <div className="panel-header">
              <div className="panel-header-left">
                <span className="panel-title">Guard Ledger</span>
                <span className="panel-meta">latest answer</span>
              </div>
            </div>
            <div className="panel-body panel-body-pad">
              {latest?.guard ? (
                <>
                  <div className="ai-ledger-summary mono">
                    <span>
                      Verdict:{' '}
                      <b className={latest.guard.passed ? 'num-pos' : 'num-neg'}>
                        {latest.guard.passed ? 'PASS' : 'FAIL'}
                      </b>
                    </span>
                    <span>Checked {latest.guard.checked.length}</span>
                    <span>Rejected {latest.guard.rejected.length}</span>
                  </div>
                  <div className="ai-ledger-tokens mono">
                    {latest.guard.checked.length === 0 && <span className="ai-muted">No numeric tokens.</span>}
                    {latest.guard.checked.map((t, i) => (
                      <span key={`${t}-${i}`} className={`ai-token ${latest.guard!.rejected.includes(t) ? 'rejected' : ''}`}>
                        {t}
                      </span>
                    ))}
                  </div>
                </>
              ) : (
                <div className="ai-muted">
                  Each answer's numbers are matched against FACTS (exact, 1–2 dp rounding, or ±0.01).
                </div>
              )}
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
};

export default AiAnalystView;
