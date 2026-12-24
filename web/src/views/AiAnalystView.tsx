import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import type { DashboardBundle } from '../types/market';
import { StaleNotice } from '../components/StaleNotice';
import { Button, Input, PageHeader, Panel, Segmented, Select, StateBlock, StatusLabel, Table, TierBadge, Tone, rowAction } from '../components/ui';
import { API_BASE_URL, ApiHealth, apiLikelyAsleep, probeApiHealth, runAgent, runAiChat, runCommittee, wakeApi } from '../utils/apiEngine';
import { minus } from '../utils/display';
import { fmtNum, fmtScore } from '../utils/format';
import { verifyNumericGrounding } from '../utils/numericGuard';
import { PHONE, useMediaQuery } from '../utils/useMediaQuery';
import { Answer, AiMode, TranscriptEntry } from './ai/Answer';
import { Intent, classifyQuestion, namedTicker, rankByRisk, synthesize } from './ai/synthesize';
import { scoreFactors } from './security/explain';

/**
 * Questions over the dashboard data. With the live API the server answers and its number check is shown.
 * Without it the preset questions are answered from the bundle and checked in the browser.
 */

const QUICK_QUERIES: { intent: Intent; label: string }[] = [
  { intent: 'top5', label: 'Which five stocks are riskiest?' },
  { intent: 'factor', label: 'What drives this stock’s score?' },
  { intent: 'shock', label: 'What does a 10% fall do to the loan book?' },
  { intent: 'alerts', label: 'Summarise the recent alerts' },
];

/** In Vietnamese because the regulations they search are. */
const AGENT_QUERIES: string[] = [
  'Hạn mức cho vay giao dịch ký quỹ của công ty chứng khoán được quy định thế nào?',
  'So sánh biên độ giá HOSE và HNX, rồi chạy stress test giảm 15% với 3 phiên khóa sàn',
];

const COMMITTEE_QUERIES: string[] = [
  'Thẩm định hạn mức margin cho nhóm mã rủi ro cao nhất: phân tích định lượng và đối chiếu quy định UBCK',
  'Đánh giá rủi ro toàn sổ vay khi thị trường giảm 15% kèm 2 phiên khóa sàn và cơ sở pháp lý xử lý ký quỹ',
];

const MODE_HINT: Record<AiMode, string> = {
  agent: 'Looks up scores, Risk Desk proposals, stress results and regulations.',
  langchain: 'The same tools, run with LangChain.',
  committee: 'Three roles discuss it: risk, compliance and chair.',
  qa: 'One short answer from the scores.',
};

export const AiAnalystView: React.FC<{ bundle: DashboardBundle; onSelectTicker: (ticker: string) => void }> = ({ bundle, onSelectTicker }) => {
  const phone = useMediaQuery(PHONE);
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

  const engine: 'probing' | 'live' | 'offline' = !probed ? 'probing' : health?.ai_chat_ready ? 'live' : 'offline';
  const scopeTicker = scope === 'ALL' ? null : scope;
  const ranked = useMemo(() => rankByRisk(bundle.scorecard), [bundle.scorecard]);
  const tickers = useMemo(
    () => [...bundle.scorecard].sort((a, b) => a.ticker.localeCompare(b.ticker)),
    [bundle.scorecard]
  );
  const contextRow = scopeTicker ? bundle.scorecard.find((r) => r.ticker === scopeTicker) ?? null : null;
  const pending = entries.some((e) => e.status === 'pending');

  const patch = (id: number, p: Partial<TranscriptEntry>) =>
    setEntries((prev) => prev.map((e) => (e.id === id ? { ...e, ...p } : e)));

  const ask = async (text: string, presetIntent?: Intent) => {
    const q = text.trim();
    if (q.length < 3 || pending || engine === 'probing') return;
    const id = ++seq.current;
    const named = scopeTicker ?? namedTicker(q, bundle.scorecard);
    // Without a named stock "why" and "analyse" are no reason to pick one: that made the AI answer about the wrong stock.
    const intent = presetIntent ?? (classifyQuestion(q) === 'factor' && !named ? 'overview' : classifyQuestion(q));
    // Only the preset "What drives the score of ...?" stands for the riskiest stock.
    const ticker = named ?? (presetIntent === 'factor' ? ranked[0]?.ticker ?? null : null);
    // The last answers of the AI, oldest first, so that "and its beta?" is understood.
    const history = entries
      .filter((e) => e.status === 'done' && e.engine === 'live' && e.answer)
      .slice(0, 3)
      .reverse()
      .map((e) => ({ question: e.question, answer: (e.answer ?? '').slice(0, 1500) }));
    const scopeLabel = ticker ?? 'All stocks';
    const askedAt = new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });

    const offline = (note?: string): Partial<TranscriptEntry> => {
      const t0 = performance.now();
      const syn = synthesize(bundle, intent, ticker, q);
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
      patch(id, { note: 'Starting the AI service. This can take a minute.' });
      await wakeApi();
      patch(id, { note: undefined });
    }
    /** One model call over the published data. Also the second chance when the agent or the committee fails. */
    const quick = async (note?: string) => {
      if (note) patch(id, { note });
      let res = await runAiChat(q, ticker, history);
      if (!res.ok && (res.error === 'Request timed out' || res.error === 'Network error')) {
        // One retry after waking: covers a service that fell asleep since the last probe.
        patch(id, { note: 'No answer yet. Starting the AI service and trying once more.' });
        const woken = await wakeApi();
        if (woken?.ai_chat_ready) res = await runAiChat(q, ticker, history);
      }
      if (res.ok) {
        const d = res.data;
        patch(id, {
          status: 'done',
          mode: 'qa',
          answer: d.answer,
          model: d.model,
          latencyMs: d.latency_ms ?? res.roundTripMs,
          source: d.source,
          guard: { passed: d.guard_passed, checked: d.checked_numbers, rejected: d.rejected_numbers, dropped: d.dropped_sentences },
          note: undefined,
        });
      } else {
        patch(id, offline(`The AI did not answer (${res.error}). This was written from the published data instead.`));
      }
    };

    if (mode === 'committee' && health?.ai_autogen_ready) {
      patch(id, {
        note: 'A risk analyst, a compliance officer and a chair are discussing this.',
      });
      let cr = await runCommittee(q, scopeTicker, history);
      if (!cr.ok && (cr.error === 'Request timed out' || cr.error === 'Network error')) {
        patch(id, { note: 'No answer yet. Starting the AI service and trying once more.' });
        const woken = await wakeApi();
        if (woken?.ai_autogen_ready) cr = await runCommittee(q, scopeTicker, history);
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
          guard: { passed: d.guard.passed, checked: d.guard.checked, rejected: d.guard.rejected, dropped: d.guard.dropped },
          repaired: d.guard.repaired,
          steps: d.steps,
          citations: d.citations,
          totalTokens: d.tokens.total_tokens,
          note: undefined,
        });
      } else {
        await quick('The committee did not answer. Asking the AI for a quick answer.');
      }
      return;
    }
    if (
      (mode === 'agent' && health?.ai_agent_ready) ||
      (mode === 'langchain' && health?.ai_langchain_ready)
    ) {
      const engineParam: 'custom' | 'langchain' = mode === 'langchain' ? 'langchain' : 'custom';
      patch(id, {
        note: 'Looking up scores, stress results and regulations.',
      });
      let ar = await runAgent(q, scopeTicker, engineParam, history);
      if (!ar.ok && (ar.error === 'Request timed out' || ar.error === 'Network error')) {
        patch(id, { note: 'No answer yet. Starting the AI service and trying once more.' });
        const woken = await wakeApi();
        if (woken && (engineParam === 'langchain' ? woken.ai_langchain_ready : woken.ai_agent_ready)) {
          ar = await runAgent(q, scopeTicker, engineParam, history);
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
          guard: { passed: d.guard.passed, checked: d.guard.checked, rejected: d.guard.rejected, dropped: d.guard.dropped },
          repaired: d.guard.repaired,
          steps: d.steps,
          citations: d.citations,
          totalTokens: d.tokens.total_tokens,
          note: undefined,
        });
      } else {
        await quick('The agent did not answer. Asking the AI for a quick answer.');
      }
      return;
    }
    await quick();
  };

  const modes: { value: AiMode; label: string }[] = engine !== 'live' ? [] : [
    ...(health?.ai_agent_ready ? [{ value: 'agent' as const, label: 'Agent' }] : []),
    ...(health?.ai_langchain_ready ? [{ value: 'langchain' as const, label: 'LangChain' }] : []),
    ...(health?.ai_autogen_ready ? [{ value: 'committee' as const, label: 'Committee' }] : []),
    { value: 'qa' as const, label: 'Quick' },
  ];
  // A mode the server does not offer is answered by the quick path, so show that one as chosen.
  const shownMode = modes.some((x) => x.value === mode) ? mode : 'qa';
  const [stateLabel, tone]: [string, Tone] =
    engine === 'live' ? ['Live AI', 'ok']
    : engine === 'probing' ? ['Checking the AI service', 'neutral']
    : waking ? ['AI service is starting', 'info']
    : ['Suggested questions only', 'neutral'];
  const disabled = pending || engine === 'probing';
  const live = engine === 'live' ? (shownMode === 'committee' ? COMMITTEE_QUERIES : shownMode === 'qa' ? [] : AGENT_QUERIES) : [];

  return (
    <div className="screen ai">
      <PageHeader title="AI Analyst">
        <StatusLabel tone={tone}>{stateLabel}</StatusLabel>
      </PageHeader>
      <div className="screen-stack">
        <StaleNotice meta={bundle.meta} what="Answers use prices" />
        <div className="ai-layout">
          <section className="panel ai-console" data-level="primary" data-panel-id="ai_console" aria-label="Ask a question">
            <form
              className="ai-ask"
              onSubmit={(e) => {
                e.preventDefault();
                ask(question);
              }}
            >
              <Select aria-label="Ask about" value={scope} onChange={(e) => setScope(e.target.value)}>
                <option value="ALL">All stocks</option>
                {tickers.map((r) => <option key={r.ticker} value={r.ticker}>{r.ticker} ({r.exchange}, level {r.risk_tier})</option>)}
              </Select>
              <Input
                aria-label="Question"
                value={question}
                maxLength={1000}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder={engine === 'live' ? 'Ask about scores, margin, alerts or regulations' : 'Ask about scores, margin or alerts'}
              />
              <Button type="submit" variant="primary" busy={pending} disabled={disabled || question.trim().length < 3}>Ask</Button>
            </form>
            {modes.length > 1 && (
              <div className="ai-mode">
                <Segmented label="Who answers" value={shownMode} onChange={setMode} options={modes} />
                <span className="muted">{MODE_HINT[shownMode]}</span>
              </div>
            )}
            <div className="ai-suggest" role="group" aria-label="Suggested questions">
              {QUICK_QUERIES.map((s) => {
                const label = s.intent === 'factor' && !scopeTicker ? `What drives the score of ${ranked[0]?.ticker}?` : s.intent === 'factor' ? `What drives the score of ${scopeTicker}?` : s.intent === 'alerts' && scopeTicker ? `Summarise the recent alerts for ${scopeTicker}` : s.label;
                return <Button key={s.intent} size="s" disabled={disabled} onClick={() => ask(label, s.intent)}>{label}</Button>;
              })}
              {live.map((s) => <Button key={s} size="s" lang="vi" disabled={disabled} onClick={() => ask(s)}>{s}</Button>)}
            </div>
            <div className="ai-answers" aria-live="polite">
              {entries.length === 0 ? (
                <StateBlock kind="empty" title="Choose a question or write your own">
                  Every number in an answer is checked against the data on this site.
                  {engine === 'offline' && !waking && ' The live AI is not available now, so answers come from the published data.'}
                </StateBlock>
              ) : entries.map((e) => <Answer key={e.id} entry={e} onAskAgain={disabled ? undefined : () => ask(e.question)} />)}
            </div>
          </section>

          <Panel
            id="ai_context"
            title={contextRow ? `What scores ${contextRow.ticker}` : 'Riskiest stocks'}
            level="supporting"
            autoHeight
            maximizable={false}
            info={contextRow ? 'Points are the rank on each factor times its weight. Together they make the score.' : 'The five highest risk scores. Answers draw on the same data.'}
            actions={contextRow ? <Button variant="link" iconEnd={<ArrowUpRight size={17} />} onClick={() => onSelectTicker(contextRow.ticker)}>Open</Button> : undefined}
          >
            {contextRow ? (
              <>
                <p className="ai-context"><TierBadge tier={contextRow.risk_tier} /> Score <b>{fmtScore(contextRow.risk_score)}</b> {contextRow.regulatory_ineligible ? <StatusLabel tone="danger">Not marginable</StatusLabel> : <>Margin <b>{fmtNum(contextRow.suggested_margin_ratio, 0)}%</b></>}</p>
                <Table>
                  <thead><tr><th>Factor</th><th className="num">Weight</th><th className="num">Points</th></tr></thead>
                  <tbody>
                    {scoreFactors(contextRow, bundle).map((f) => (
                      <tr key={f.key} title={f.meaning}><td>{f.label}</td><td className="num">{fmtNum(f.weight * 100, 0)}%</td><td className="num">{f.points == null ? '—' : fmtNum(f.points, 1)}</td></tr>
                    ))}
                  </tbody>
                </Table>
              </>
            ) : (
              <Table>
                <thead><tr><th>Ticker</th><th className="num">Score</th><th>Level</th><th className="num">Margin</th>{!phone && <th className="num">5 days</th>}</tr></thead>
                <tbody>
                  {ranked.slice(0, 5).map((r) => (
                    <tr key={r.ticker} {...rowAction(() => onSelectTicker(r.ticker), `Open ${r.ticker}`)}>
                      <td className="ticker">{r.ticker}</td>
                      <td className="num">{fmtScore(r.risk_score)}</td>
                      <td><TierBadge tier={r.risk_tier} /></td>
                      <td className="num">{fmtNum(r.regulatory_ineligible ? 0 : r.suggested_margin_ratio, 0)}%</td>
                      {!phone && <td className="num">{r.score_change_5d > 0 ? '+' : ''}{minus(fmtScore(r.score_change_5d))}</td>}
                    </tr>
                  ))}
                </tbody>
              </Table>
            )}
          </Panel>
        </div>
      </div>
    </div>
  );
};

export default AiAnalystView;
