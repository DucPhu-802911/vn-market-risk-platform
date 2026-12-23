import React from 'react';
import { ArrowUpRight, ExternalLink } from 'lucide-react';
import type { BatchDetailResponse, BatchRow, BatchStatus, PolicyVersionRow, ProposalAction, ProposalReason, ProposalRow, ProposalStatus } from '../../types/desk';
import { formatRatioPct, parseDecimalRatio } from '../../types/desk';
import { RatioChange, StatusLabel, Tone } from '../ui';
import { fmtDate, plural } from '../../utils/display';
import { formatProposalReasons } from '../../utils/deskState';

/* Words, colours and small pieces shared by the Risk Desk panels. No hooks here. */

export const PROPOSAL_STATUS: Record<ProposalStatus, { tone: Tone; label: string }> = {
  proposed: { tone: 'warn', label: 'Proposed' },
  decided: { tone: 'info', label: 'Decided' },
  submitted: { tone: 'info', label: 'Submitted' },
  approved: { tone: 'ok', label: 'Approved' },
  exported: { tone: 'ok', label: 'Exported' },
  rejected: { tone: 'danger', label: 'Rejected' },
  superseded: { tone: 'neutral', label: 'Replaced' },
};

export const ACTIONS: Record<ProposalAction, { tone: Tone; label: string }> = {
  cut_ratio: { tone: 'warn', label: 'Cut ratio' },
  remove: { tone: 'danger', label: 'Remove' },
  restore: { tone: 'info', label: 'Restore' },
  no_change: { tone: 'neutral', label: 'No change' },
};

export const BATCH_STATUS: Record<BatchStatus, { tone: Tone; label: string }> = {
  draft: { tone: 'neutral', label: 'Draft' },
  submitted: { tone: 'info', label: 'Submitted' },
  approved: { tone: 'ok', label: 'Approved' },
  exported: { tone: 'ok', label: 'Exported' },
  rejected: { tone: 'danger', label: 'Rejected' },
  invalidated: { tone: 'neutral', label: 'Invalidated' },
};

export const Status: React.FC<{ of: { tone: Tone; label: string } | undefined; fallback: string }> = ({ of, fallback }) => (
  <StatusLabel tone={of?.tone ?? 'neutral'}>{of?.label ?? fallback}</StatusLabel>
);

export const Change: React.FC<{ from: string | number | null; to: string | number | null }> = ({ from, to }) => (
  <RatioChange
    from={from === null ? '—' : formatRatioPct(from)}
    to={to === null ? '—' : formatRatioPct(to)}
    isCut={from !== null && to !== null && parseDecimalRatio(to) < parseDecimalRatio(from)}
  />
);

/** UTC timestamp as Vietnam time: `23 Dec 2026, 01:45`. */
export function fmtStamp(iso: string | null | undefined): string {
  const t = Date.parse(iso ?? '');
  if (!Number.isFinite(t)) return iso || '—';
  const local = new Date(t + 7 * 3_600_000).toISOString();
  return `${fmtDate(local)}, ${local.slice(11, 16)}`;
}

/** `approve_batch` -> `Approve batch`. */
export function words(code: string): string {
  const text = code.replace(/_/g, ' ').trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export const reasonOf = (p: ProposalRow, ...codes: string[]): ProposalReason | undefined =>
  Array.isArray(p.reasons) ? p.reasons.find((r) => codes.includes(String(r?.code ?? ''))) : undefined;

/** Every recorded reason with its date and source link. */
export const Reasons: React.FC<{ reasons: ProposalReason[] }> = ({ reasons }) => (
  <ul className="desk-reasons">
    {formatProposalReasons(reasons).map((r, i) => (
      <li key={i}>
        {r.text}
        {r.date && <span className="muted"> {fmtDate(r.date)}</span>}
        {r.sourceUrl && (
          <a href={r.sourceUrl} target="_blank" rel="noopener noreferrer">
            Source <ExternalLink size={13} aria-hidden="true" />
          </a>
        )}
      </li>
    ))}
  </ul>
);

const STEPS = ['Maker review', 'Checker review', 'Approved policy'];

/** Where a proposal or batch is on its way to a policy. `at` is the step in progress; 3 means finished. */
export const Steps: React.FC<{ at: number; failed?: boolean }> = ({ at, failed = false }) => (
  <ol className="desk-steps" aria-label="Review steps">
    {STEPS.map((label, i) => (
      <li key={label} data-state={i < at ? 'done' : i === at ? (failed ? 'failed' : 'now') : 'next'} aria-current={i === at ? 'step' : undefined}>
        {label}
        {i < at && <span className="sr-only"> done</span>}
        {i === at && failed && <span className="sr-only"> rejected</span>}
      </li>
    ))}
  </ol>
);

export const shortId = (id: string): string => id.slice(0, 8);

export function batchName(b: BatchRow, policies: PolicyVersionRow[]): string {
  const policy = b.policy_version ?? policies.find((p) => p.batch_id === b.id);
  return policy ? `Policy v${policy.version}` : `Batch ${shortId(b.id)}`;
}

/** `No ratio changes vs v1`, counted from the decisions frozen in the batch. */
export function batchChanges(b: BatchRow, detail: BatchDetailResponse, policies: PolicyVersionRow[]): string {
  const n = detail.items.filter((i) => parseDecimalRatio(i.decision.ratio_pct) !== parseDecimalRatio(i.proposal.current_ratio_pct)).length;
  const base = policies.find((p) => p.id === b.base_policy_id);
  return `${n === 0 ? 'No ratio changes' : plural(n, 'ratio change')}${base ? ` vs v${base.version}` : ''}`;
}

/** Ticker that opens its detail page, or plain text when that page does not know it. */
export const TickerLink: React.FC<{ ticker: string; known: boolean; onOpen?: (ticker: string) => void }> = ({ ticker, known, onOpen }) =>
  known && onOpen ? (
    <button type="button" className="desk-ticker-link" onClick={() => onOpen(ticker)}>
      {ticker}
      <ArrowUpRight size={15} aria-hidden="true" />
    </button>
  ) : (
    <span title="This ticker has no detail page">{ticker}</span>
  );
