import React from 'react';
import { ArrowRight, Lock } from 'lucide-react';
import type { BatchRow, DecisionRow, DeskRole, ProposalRow } from '../../types/desk';
import { formatRatioPct, isRegulatoryProposal, parseDecimalRatio, parseProbability } from '../../types/desk';
import { Button, Choice, Notice, Select, Textarea, TierBadge } from '../ui';
import { fmtDate } from '../../utils/display';
import { PROPOSAL_STATUS, Reasons, Status, Steps, TickerLink, reasonOf, shortId } from './parts';

export interface DecisionDraft {
  choice: 'approve' | 'override';
  ratio: string;
  reason: string;
}

// The note sits at the end of a scrolling pane: bring a new error above the buttons.
const intoView = (el: HTMLElement | null) => el?.scrollIntoView({ block: 'nearest' });

export const ALLOWED_RATIOS = ['0', '20', '30', '40', '50'];

/** The same two rules as the database: 0% for an official exclusion, no increase without complete evidence. */
export function allowedRatios(p: ProposalRow): string[] {
  if (isRegulatoryProposal(p)) return ['0'];
  const complete = parseProbability(p.p_ineligible_next) !== null && reasonOf(p, 'evidence_coverage')?.complete === true;
  return complete ? ALLOWED_RATIOS : ALLOWED_RATIOS.filter((r) => Number(r) <= parseDecimalRatio(p.current_ratio_pct));
}

const STEP: Record<ProposalRow['status'], number> = {
  proposed: 0, decided: 0, submitted: 1, rejected: 1, approved: 3, exported: 3, superseded: 0,
};

const pct = (v: number): string => `${Number((v * 100).toFixed(2))}%`;

/** Evidence of one proposal: the model rule, the score, then every other recorded reason. */
const Evidence: React.FC<{ proposal: ProposalRow; peers: number; scorecardSize: number }> = ({ proposal: p, peers, scorecardSize }) => {
  const prob = parseProbability(p.p_ineligible_next);
  const rule = reasonOf(p, 'model_cut_cap', 'model_remove', 'restore');
  const limit = parseProbability(rule?.threshold as string | number | null | undefined);
  const risk = reasonOf(p, 'risk_factors');
  const cap = parseProbability(rule?.cut_cap_ratio_pct as string | number | null | undefined);
  const text =
    rule?.code === 'model_cut_cap' && prob !== null && limit !== null && cap !== null
      ? `${prob > limit ? 'Above' : 'At'} the threshold: cap margin at ${formatRatioPct(cap)}.`
      : rule?.message;
  const others = (Array.isArray(p.reasons) ? p.reasons : []).filter((r) => r !== rule && r !== risk);
  return (
    <>
      <h3 className="desk-h">
        Evidence <span className="desk-h-note">· {fmtDate(p.as_of)}</span>
        {p.revision > 1 && <span className="desk-h-note">, revision {p.revision}</span>}
      </h3>
      <dl className="desk-facts">
        <div><dt>Ineligibility probability</dt><dd>{prob === null ? 'Unavailable' : `${(prob * 100).toFixed(2)}%`}</dd></div>
        {limit !== null && <div><dt>Threshold</dt><dd>{pct(limit)}</dd></div>}
        {typeof risk?.risk_score === 'number' && (
          <div>
            <dt>Risk score</dt>
            <dd>{risk.risk_score.toFixed(1)}{risk.risk_tier && <TierBadge tier={risk.risk_tier} size="m" />}</dd>
          </div>
        )}
      </dl>
      {text && <p className="desk-evidence-note">{text}</p>}
      {risk?.risk_tier && scorecardSize > 0 && (
        <p className="desk-fine">
          Ranked within {p.exchange}{peers > 1 && ` (${peers} tickers on the desk)`}. The Scorecard ranks its own {scorecardSize}.
        </p>
      )}
      {others.length > 0 && (text
        ? <details className="desk-details"><summary>Model factors and sources</summary><Reasons reasons={others} /></details>
        : <Reasons reasons={others} />)}
    </>
  );
};

export const ProposalReview: React.FC<{
  proposal: ProposalRow;
  decision?: DecisionRow;
  draft: DecisionDraft;
  onDraft: (next: DecisionDraft) => void;
  error: string | null;
  role: DeskRole;
  /** Signed in as maker and the proposal can still be decided. */
  canDecide: boolean;
  /** The draft or submitted batch this proposal is in. */
  inBatch: BatchRow | null;
  onOpenBatch: (id: string) => void;
  busy: boolean;
  /** Tickers of the same exchange on the desk, and tickers in the Scorecard. */
  peers: number;
  scorecardSize: number;
  known: boolean;
  onOpenTicker?: (ticker: string) => void;
}> = ({ proposal: p, decision, draft, onDraft, error, role, canDecide, inBatch, onOpenBatch, busy, peers, scorecardSize, known, onOpenTicker }) => {
  const isCut = parseDecimalRatio(p.proposed_ratio_pct) < parseDecimalRatio(p.current_ratio_pct);
  const ratios = allowedRatios(p);
  const official = isRegulatoryProposal(p);
  const override = draft.choice === 'override' && ratios.length > 0;
  return (
    <>
      <div className="desk-pane-head">
        <span className="desk-pane-name"><TickerLink ticker={p.ticker} known={known} onOpen={onOpenTicker} /></span>
        <span className="desk-chip">{p.exchange}</span>
        <Status of={PROPOSAL_STATUS[p.status]} fallback={p.status} />
      </div>

      {p.status === 'superseded'
        ? <Notice tone="neutral">A newer proposal replaced this one. It is kept for the record.</Notice>
        : <Steps at={STEP[p.status]} failed={p.status === 'rejected'} />}

      <div className="desk-compare">
        <div><span>Current</span><b>{formatRatioPct(p.current_ratio_pct)}</b></div>
        <ArrowRight size={30} strokeWidth={1.7} aria-label="to" />
        <div><span>Proposed</span><b className={isCut ? 'is-cut' : undefined}>{formatRatioPct(p.proposed_ratio_pct)}</b></div>
      </div>

      <Evidence proposal={p} peers={peers} scorecardSize={scorecardSize} />

      <hr />
      <h3 className="desk-h">Maker decision</h3>
      {decision && (
        <p className="desk-saved">
          Saved: {decision.action === 'override' ? 'overridden to' : 'accepted at'} <b>{formatRatioPct(decision.ratio_pct)}</b>
          {decision.reason ? `, “${decision.reason}”` : ''}
        </p>
      )}
      {canDecide ? (
        <div className="desk-form" data-testid="override-editor">
          {official && (
            <Notice tone="danger" icon={<Lock size={18} />}>
              Official regulatory exclusion: the exchange does not allow margin on this stock, so the only possible ratio is 0%.
            </Notice>
          )}
          {!official && ratios.length < ALLOWED_RATIOS.length && (
            <Notice tone="warn">The evidence is incomplete, so the ratio cannot go above the current {formatRatioPct(p.current_ratio_pct)}.</Notice>
          )}
          <div role="radiogroup" aria-label="Maker decision">
            <Choice type="radio" name="desk-decision" checked={!override} disabled={busy} label="Accept proposal" onChange={() => onDraft({ ...draft, choice: 'approve' })} />
            <Choice type="radio" name="desk-decision" checked={override} disabled={busy} label="Override ratio" onChange={() => onDraft({ ...draft, choice: 'override' })} />
          </div>
          {override && (
            <div className="field desk-ratio">
              <label htmlFor="desk-new-ratio">New margin ratio</label>
              <Select id="desk-new-ratio" value={draft.ratio} disabled={busy} onChange={(e) => onDraft({ ...draft, ratio: e.target.value })}>
                {ratios.map((r) => <option key={r} value={r}>{r}%</option>)}
              </Select>
            </div>
          )}
          <div className="field">
            <label htmlFor="desk-reason">Reason for decision{override ? ' (required)' : ''}</label>
            <Textarea
              id="desk-reason"
              placeholder="Add a note for the checker…"
              value={draft.reason}
              disabled={busy}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? 'desk-reason-error' : undefined}
              onChange={(e) => onDraft({ ...draft, reason: e.target.value })}
            />
            {error && <div id="desk-reason-error" ref={intoView} className="field-error" role="alert">{error}</div>}
          </div>
          <p className="desk-lock"><Lock size={20} strokeWidth={1.8} aria-hidden="true" /> A different reviewer must approve this batch.</p>
        </div>
      ) : inBatch && role === 'maker' ? (
        <p className="desk-saved">
          In {inBatch.status} batch {shortId(inBatch.id)}. {inBatch.status === 'draft' ? 'Discard that batch to change this decision.' : 'The checker decides next.'}{' '}
          <Button variant="link" onClick={() => onOpenBatch(inBatch.id)}>Open batch</Button>
        </p>
      ) : (
        !decision && (
          <p className="desk-saved">
            {p.status !== 'proposed' && p.status !== 'decided'
              ? 'No decision is recorded for this proposal.'
              : role === 'visitor'
                ? 'Read-only visitor: sign in as the maker to decide.'
                : 'Waiting for the maker. Checkers review it once it is in a submitted batch.'}
          </p>
        )
      )}
    </>
  );
};
