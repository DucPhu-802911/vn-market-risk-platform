import React from 'react';
import { CircleCheck, ShieldAlert } from 'lucide-react';
import { Skeleton, StatusLabel } from '../../components/ui';
import type { AgentCitation, AgentStep, CommitteeTurn } from '../../utils/apiEngine';
import { minus, plural, readable } from '../../utils/display';
import { fmtInt } from '../../utils/format';
import type { GuardResult } from '../../utils/numericGuard';

export type AiMode = 'agent' | 'langchain' | 'committee' | 'qa';

export interface TranscriptEntry {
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

const bold = (line: string) =>
  line.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <b key={i}>{part}</b> : part));

/** Paragraphs, headings and lists: the only marks the answers use. Text only, never HTML. */
export const AnswerText: React.FC<{ text: string }> = ({ text }) => {
  const blocks: { list: boolean; lines: string[] }[] = [];
  readable(text).split('\n').forEach((raw) => {
    const line = raw.trim();
    if (!line) return;
    const item = /^(?:[-*•]|\d+[.)])\s+(.*)$/.exec(line);
    const last = blocks[blocks.length - 1];
    if (item && last?.list) last.lines.push(item[1]);
    else blocks.push({ list: Boolean(item), lines: [item ? item[1] : line.replace(/^#+\s*/, '')] });
  });
  return (
    <div className="ai-text">
      {blocks.map((b, i) => (b.list ? <ul key={i}>{b.lines.map((l, j) => <li key={j}>{bold(l)}</li>)}</ul> : <p key={i}>{bold(b.lines[0])}</p>))}
    </div>
  );
};

const words = (code: string) => {
  const s = code.replace(/_/g, ' ');
  return s.charAt(0).toUpperCase() + s.slice(1);
};

function writer(e: TranscriptEntry): string {
  if (e.engine !== 'live') return 'Written from the published data';
  if (e.mode === 'committee') return 'Committee of three AI roles';
  if (e.mode === 'langchain') return 'AI agent, LangChain';
  if (e.mode === 'agent') return 'AI agent';
  return 'AI, quick answer';
}

export const Answer: React.FC<{ entry: TranscriptEntry }> = ({ entry: e }) => {
  const g = e.guard;
  const replaced = e.source === 'guard_fallback' || e.source === 'grounded_fallback_guard_rejected';
  return (
    <article className="ai-entry" aria-busy={e.status === 'pending' || undefined}>
      <header>
        <h2>{e.question}</h2>
        <span className="muted">{e.scope}, {e.askedAt}</span>
      </header>
      {e.status === 'pending' ? (
        <>
          <p className="muted">{e.note ?? 'Writing an answer.'}</p>
          <Skeleton rows={3} label="Waiting for the answer" />
        </>
      ) : (
        <>
          {e.note && <p className="muted">{e.note}</p>}
          {replaced && <p className="muted">The AI’s own text had numbers that are not in the data, so a summary of the data is shown.</p>}
          <AnswerText text={e.answer ?? ''} />
          {e.turns && e.turns.length > 0 && (
            <details>
              <summary>Read the discussion ({plural(e.turns.length, 'turn')})</summary>
              <ol className="ai-turns">{e.turns.map((t, i) => <li key={i}><b>{words(t.agent)}</b><AnswerText text={t.content} /></li>)}</ol>
            </details>
          )}
          {e.citations && e.citations.length > 0 && (
            <ul className="ai-cites" aria-label="Sources">
              {e.citations.map((c) => (
                <li key={c.chunk_id}>
                  [{c.ref}] {c.url?.startsWith('http') ? <a href={c.url} target="_blank" rel="noopener noreferrer">{c.citation}</a> : c.citation}
                  {c.doc_title && `, ${c.doc_title}`}
                  {c.status_note && <span className="muted"> ({c.status_note})</span>}
                </li>
              ))}
            </ul>
          )}
          <footer>
            <span className="muted">{writer(e)}</span>
            {g && (
              <StatusLabel tone={g.passed ? 'ok' : 'danger'} icon={g.passed ? <CircleCheck size={16} /> : <ShieldAlert size={16} />}>
                {g.passed ? `${plural(g.checked.length, 'number')} checked` : `${g.rejected.length} of ${plural(g.checked.length, 'number')} not in the data`}
              </StatusLabel>
            )}
          </footer>
          <details>
            <summary>How this was answered</summary>
            <dl className="ai-how">
              {g && g.checked.length > 0 && <div><dt>Numbers checked</dt><dd>{minus(g.checked.join(', '))}</dd></div>}
              {g && g.rejected.length > 0 && <div><dt>Not in the data</dt><dd>{minus(g.rejected.join(', '))}</dd></div>}
              {e.repaired && <div><dt>Rewritten</dt><dd>Once, because the first text had a number that is not in the data.</dd></div>}
              {e.steps && e.steps.length > 0 && (
                <div>
                  <dt>Looked up</dt>
                  <dd>
                    <ol>
                      {e.steps.map((s, i) => (
                        <li key={i}>
                          {words(s.tool)}{!s.ok && ' (failed)'} <span className="muted">{fmtInt(s.latency_ms)} ms, {JSON.stringify(s.args)}</span>
                          <small>{s.result_preview}</small>
                        </li>
                      ))}
                    </ol>
                  </dd>
                </div>
              )}
              {e.engine === 'live' && e.model && <div><dt>Model</dt><dd>{e.model}</dd></div>}
              {e.engine === 'live' && e.latencyMs != null && <div><dt>Time</dt><dd>{fmtInt(e.latencyMs)} ms{e.totalTokens ? `, ${fmtInt(e.totalTokens)} tokens` : ''}</dd></div>}
            </dl>
          </details>
        </>
      )}
    </article>
  );
};
