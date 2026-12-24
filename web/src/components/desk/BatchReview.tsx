import React from 'react';
import { Lock } from 'lucide-react';
import type { BatchDetailResponse, BatchRow, PolicyVersionRow } from '../../types/desk';
import { formatRatioPct, isRegulatoryProposal, parseDecimalRatio, parseProbability } from '../../types/desk';
import { Notice, Skeleton, StateBlock, Textarea } from '../ui';
import { fmtDate, plural } from '../../utils/display';
import { BATCH_STATUS, Change, Reasons, Status, Steps, TickerLink, batchName, fmtStamp, shortId } from './parts';

const STEP: Record<BatchRow['status'], number> = { draft: 0, submitted: 1, rejected: 1, approved: 3, exported: 3, invalidated: 0 };

/** One batch with the decisions and evidence that were frozen when it was made. */
export const BatchReview: React.FC<{
  batch: BatchRow;
  detail?: BatchDetailResponse;
  loading: boolean;
  error: string | null;
  policies: PolicyVersionRow[];
  /** Signed in as checker, submitted, and made by someone else. */
  canReview: boolean;
  /** A draft made on a policy that has been replaced since. */
  outdated: boolean;
  /** Signed in as checker but the batch is their own. */
  ownBatch: boolean;
  note: string;
  onNote: (text: string) => void;
  busy: boolean;
  /** Why the policy cannot be exported yet. */
  exportHint: string | null;
  secTickers?: ReadonlySet<string>;
  onOpenTicker?: (ticker: string) => void;
  onReload: () => void;
}> = ({ batch: b, detail, loading, error, policies, canReview, outdated, ownBatch, note, onNote, busy, exportHint, secTickers, onOpenTicker, onReload }) => {
  const name = batchName(b, policies);
  const base = policies.find((p) => p.id === b.base_policy_id);
  return (
    <>
      <div className="desk-pane-head">
        <span className="desk-pane-name">{name}</span>
        {!name.includes(shortId(b.id)) && <span className="desk-chip" title={`Batch ${b.id}, revision ${b.revision}`}>{shortId(b.id)}</span>}
        <Status of={BATCH_STATUS[b.status]} fallback={b.status} />
      </div>
      {b.status === 'invalidated'
        ? <Notice tone="neutral">This batch is closed: its maker discarded it, or newer proposals or a newer policy replaced it. It is kept for the record.</Notice>
        : <Steps at={STEP[b.status]} failed={b.status === 'rejected'} />}
      {outdated && (
        <Notice tone="warn" title="This draft can no longer be submitted.">
          A newer policy was approved after it was made. Discard it; the decisions are kept and can go into a new batch.
        </Notice>
      )}

      <dl className="desk-facts">
        <div><dt>Changes policy</dt><dd>{base ? `v${base.version}` : shortId(b.base_policy_id)}</dd></div>
        <div><dt>Created</dt><dd title={b.created_at}>{fmtStamp(b.created_at)}</dd></div>
        {b.submitted_at && <div><dt>Submitted</dt><dd title={b.submitted_at}>{fmtStamp(b.submitted_at)}</dd></div>}
        {b.reviewed_at && <div><dt>Reviewed</dt><dd title={b.reviewed_at}>{fmtStamp(b.reviewed_at)}</dd></div>}
      </dl>
      {b.checker_reason && <p className="desk-evidence-note">Checker note: “{b.checker_reason}”</p>}

      <h3 className="desk-h">
        Decisions in this batch {detail && <span className="desk-h-note">· {plural(detail.items.length, 'ticker')}</span>}
      </h3>
      <div data-testid={`batch-detail-${b.id}`}>
        {error ? (
          <StateBlock kind="error" title="The decisions did not load" onRetry={onReload}>{error} The batch cannot be approved until they do.</StateBlock>
        ) : !detail ? (
          loading ? <Skeleton rows={3} label="Loading decisions and evidence" /> : null
        ) : detail.items.length === 0 ? (
          <StateBlock kind="empty" title="No decisions recorded for this batch" />
        ) : (
          <ul className="desk-members">
            {detail.items.map(({ decision_id, proposal: p, decision: d }) => {
              const prob = parseProbability(p.p_ineligible_next);
              const changed = parseDecimalRatio(d.ratio_pct) !== parseDecimalRatio(p.proposed_ratio_pct);
              return (
                <li key={decision_id}>
                  <div className="desk-member-top">
                    <span className="ticker"><TickerLink ticker={p.ticker} known={Boolean(secTickers?.has(p.ticker))} onOpen={onOpenTicker} /></span>
                    <span className="exchange">{p.exchange}</span>
                    <Change from={p.current_ratio_pct} to={d.ratio_pct} />
                  </div>
                  <p>
                    {d.action === 'override' ? 'Maker override' : 'Accepted proposal'}
                    {changed && `, the proposal was ${formatRatioPct(p.proposed_ratio_pct)}`}
                    {d.reason && `: “${d.reason}”`}
                  </p>
                  <p className="muted">
                    Evidence {fmtDate(p.as_of)}, revision {d.proposal_revision}, ineligibility probability{' '}
                    {prob === null ? 'unavailable' : `${(prob * 100).toFixed(2)}%`}
                    {isRegulatoryProposal(p) && ', regulatory exclusion (must be 0%)'}
                  </p>
                  <Reasons reasons={p.reasons} />
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {canReview && (
        <div className="field desk-check-note">
          <label htmlFor="desk-check-note">Checker note</label>
          <Textarea id="desk-check-note" placeholder="Add a note for the maker (optional)" value={note} disabled={busy} onChange={(e) => onNote(e.target.value)} />
        </div>
      )}
      {ownBatch && <p className="desk-lock"><Lock size={20} strokeWidth={1.8} aria-hidden="true" /> You made this batch, so a different reviewer must approve it.</p>}
      {exportHint && <p className="desk-fine">{exportHint}</p>}
    </>
  );
};
