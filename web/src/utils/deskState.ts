import { fmtScore } from './format';
import { fmtDate } from './display';
import { featureName } from './modelFeatures';
import type {
  BatchRow,
  CallPageResponse,
  CallRow,
  DecisionRow,
  DeskRole,
  ProposalReason,
  ProposalRow,
} from '../types/desk';

export interface FormattedProposalReason {
  text: string;
  date: string | null;
  sourceUrl: string | null;
}

/**
 * One row per stock: its newest proposal. The refresh after an approval writes a new revision beside the one that was
 * decided, so counting rows gave 715 proposals for 711 stocks and listed a rejected stock twice.
 */
export function newestPerTicker(rows: ProposalRow[]): ProposalRow[] {
  const newest = new Map<string, ProposalRow>();
  for (const row of rows) {
    const seen = newest.get(row.ticker);
    if (!seen || row.as_of > seen.as_of || (row.as_of === seen.as_of && row.revision > seen.revision)) newest.set(row.ticker, row);
  }
  return [...newest.values()];
}

export function findCurrentProposal(
  rows: ProposalRow[],
  draft: ProposalRow | null
): ProposalRow | null {
  if (!draft) return null;
  return (
    rows
      .filter(
        (row) =>
          row.ticker === draft.ticker &&
          row.exchange === draft.exchange &&
          (row.status === 'proposed' || row.status === 'decided')
      )
      .sort((a, b) => b.revision - a.revision)[0] ?? null
  );
}

/**
 * Rehydrate the latest persisted decision for each proposal matching its active revision.
 */
export function rehydrateCurrentDecisions(
  proposals: Array<Pick<ProposalRow, 'id' | 'revision'>>,
  decisions: DecisionRow[],
  existing?: Record<string, DecisionRow>
): Record<string, DecisionRow> {
  const revisionByProposal = new Map<string, number>();
  for (const prop of proposals) {
    revisionByProposal.set(prop.id, prop.revision);
  }

  const next: Record<string, DecisionRow> = {};
  if (existing) {
    for (const [propId, dec] of Object.entries(existing)) {
      const rev = revisionByProposal.get(propId);
      if (rev !== undefined && dec.proposal_revision === rev) {
        next[propId] = dec;
      }
    }
  }

  for (const dec of decisions) {
    const rev = revisionByProposal.get(dec.proposal_id);
    if (rev === undefined || dec.proposal_revision !== rev) continue;
    const prev = next[dec.proposal_id];
    if (!prev) {
      next[dec.proposal_id] = dec;
      continue;
    }
    const prevTime = Date.parse(prev.created_at || '');
    const decTime = Date.parse(dec.created_at || '');
    if (
      (Number.isFinite(decTime) && Number.isFinite(prevTime) && decTime > prevTime) ||
      (dec.created_at > prev.created_at && (!Number.isFinite(decTime) || !Number.isFinite(prevTime)))
    ) {
      next[dec.proposal_id] = dec;
    }
  }
  return next;
}

/**
 * Hydrate missing current decisions for all loaded non-proposed/non-superseded proposals
 * using bounded concurrent chunks with continuation until every loaded proposal is checked.
 */
export async function hydrateMissingDecisions(args: {
  proposals: ProposalRow[];
  initialHydrated: Record<string, DecisionRow>;
  chunkSize?: number;
  fetchByProposalId: (proposalId: string) => Promise<DecisionRow[]>;
  isCancelled?: () => boolean;
  onChunkHydrated?: (hydrated: Record<string, DecisionRow>) => void;
}): Promise<Record<string, DecisionRow>> {
  const {
    proposals,
    initialHydrated,
    chunkSize = 20,
    fetchByProposalId,
    isCancelled,
    onChunkHydrated,
  } = args;
  const boundedChunkSize = Math.max(1, Math.floor(chunkSize));
  let hydrated = initialHydrated;
  const missingProps = proposals.filter(
    (p) =>
      p.status !== 'proposed' &&
      p.status !== 'superseded' &&
      !hydrated[p.id]
  );

  for (let offset = 0; offset < missingProps.length; offset += boundedChunkSize) {
    if (isCancelled?.()) return hydrated;
    const chunk = missingProps.slice(offset, offset + boundedChunkSize);
    const chunkResults = await Promise.all(
      chunk.map((p) => fetchByProposalId(p.id).catch(() => []))
    );
    if (isCancelled?.()) return hydrated;
    const extraDecisions = chunkResults.flat();
    if (extraDecisions.length > 0) {
      hydrated = rehydrateCurrentDecisions(proposals, extraDecisions, hydrated);
      onChunkHydrated?.(hydrated);
    }
  }
  return hydrated;
}

export function mergeCallRows(
  previous: CallPageResponse | null,
  rows: CallRow[],
  next: CallPageResponse,
  append: boolean
): CallRow[] {
  if (!append || next.status === 'recomputing') return next.items;
  if (
    !previous ||
    previous.workspace_id !== next.workspace_id ||
    previous.snapshot_id !== next.snapshot_id ||
    previous.policy_id !== next.policy_id
  ) {
    throw new Error('Call snapshot changed while paging. Refresh to load the current policy.');
  }
  return Array.from(
    new Map([...rows, ...next.items].map((row) => [row.account_id, row])).values()
  );
}

export function canExportApprovedBatch(args: {
  batch: Pick<BatchRow, 'id' | 'base_policy_id' | 'status'>;
  role: DeskRole;
  isStaleOffline: boolean;
  callStatus: 'ready' | 'recomputing';
  callSnapshotId: string | null;
  callPolicyId: string | null;
  batchPolicyId: string | null;
}): boolean {
  const {
    batch,
    role,
    isStaleOffline,
    callStatus,
    callSnapshotId,
    callPolicyId,
    batchPolicyId,
  } = args;
  if (batch.status !== 'approved' && batch.status !== 'exported') return false;
  if (role !== 'maker' && role !== 'checker') return false;
  if (isStaleOffline) return false;
  if (callStatus !== 'ready' || !callSnapshotId || !callPolicyId) return false;
  // An approved batch always produces a child policy distinct from its base_policy_id.
  if (callPolicyId === batch.base_policy_id) return false;
  if (batchPolicyId && batchPolicyId !== callPolicyId) return false;
  return true;
}

function isSafeHttpUrl(url: unknown): string | null {
  if (typeof url !== 'string') return null;
  const trimmed = url.trim();
  return trimmed.startsWith('https://') || trimmed.startsWith('http://') ? trimmed : null;
}

export const EVENT_LABELS: Record<string, string> = {
  loss_after_tax: 'Net loss',
  late_filing: 'Late filing',
  warning: 'Exchange warning',
  control: 'Under exchange control',
  restriction: 'Trading restricted',
  suspension: 'Trading suspended',
  audit_qualified: 'Qualified audit opinion',
  audit_disclaimer: 'Auditor gave no opinion',
  audit_opinion: 'Audit opinion not clean',
  delisting_risk: 'May be delisted',
  tax_violation: 'Tax violation',
  listing_lt_6m: 'Listed for less than 6 months',
  cooling_off_6m: 'Waiting 6 months after an earlier exclusion',
  fund_nav_below_par: 'Fund value below its issue price',
};

const LIST_KINDS: Record<string, string> = {
  full_list: 'on the full list of stocks without margin',
  addition: 'added to the list of stocks without margin',
};

/** A disclosure as a sentence: event names and feed fields never reach the page. */
export function disclosureText(eventType: string, detail: string): string {
  const type = eventType.trim().toLowerCase();
  const label = EVENT_LABELS[type] ?? (type ? type.charAt(0).toUpperCase() + type.slice(1).replace(/_/g, ' ') : 'Disclosure');
  const npat = /(\d{4})Q([1-4])\s+NPAT=\s*(-?[\d.]+)B VND/.exec(detail);
  if (npat) {
    const amount = Number(npat[3]);
    return `${amount < 0 ? 'Net loss' : 'Net result'} of ${Math.abs(amount).toFixed(1)} bn VND in Q${npat[2]} ${npat[1]}`;
  }
  if (/adminStatus=|tradingStatus=/.test(detail)) return `${label}, as shown on the SSI price board`;
  const text = detail.replace(/^[A-Z0-9]{3,10}:\s+/, '').trim();
  return text ? `${label}: ${text}` : label;
}

/** An official non-marginable listing in words, from its fields or from the stored message. */
function regulatoryText(reason: ProposalReason): string | null {
  const raw = `${String((reason as Record<string, unknown>).list_type ?? '')} ${String(reason.message ?? '')}`;
  const kind = Object.keys(LIST_KINDS).find((k) => raw.includes(k));
  if (!kind) return null;
  const exchange = String((reason as Record<string, unknown>).exchange ?? '') || /non-marginable on (\w+)/.exec(raw)?.[1] || 'the exchange';
  return `Margin is not allowed: ${LIST_KINDS[kind]} published by ${exchange}`;
}

/** The model rules as sentences with percentages; the stored messages hold raw probabilities. */
function modelRuleText(code: string, reason: ProposalReason): string | null {
  const r = reason as Record<string, unknown>;
  const pct = (key: string) => {
    const v = Number(r[key] ?? NaN);
    return Number.isFinite(v) ? `${Number((v * 100).toFixed(1))}%` : null;
  };
  const p = pct('p_ineligible_next');
  const limit = pct('threshold');
  if (!p || !limit) return null;
  if (code === 'model_remove') return `Ineligibility probability ${p} reaches the ${limit} limit: remove from the marginable list`;
  if (code === 'model_cut_cap' && r.cut_cap_ratio_pct != null) return `Ineligibility probability ${p} reaches the ${limit} limit: margin of ${r.cut_cap_ratio_pct}% at most`;
  if (code === 'restore' && r.suggested_margin_ratio != null) return `Ineligibility probability ${p} is under the ${limit} limit and the level is ${r.risk_tier ?? 'better'}: back to ${r.suggested_margin_ratio}%`;
  return null;
}

/** What an audit event changed, in words. Ids, revisions and hashes stay in the tooltip. */
export function auditSummary(action: string, after: Record<string, unknown> | null): string {
  if (!after) return '—';
  const num = (key: string) => (typeof after[key] === 'number' ? (after[key] as number) : Number(after[key] ?? NaN));
  const count = (key: string, one: string) => {
    const n = num(key);
    return Number.isFinite(n) ? `${n.toLocaleString('en-US')} ${one}${n === 1 ? '' : 's'}` : null;
  };
  switch (action) {
    case 'batch_created': return `Draft with ${count('item_count', 'decision') ?? 'its decisions'}`;
    case 'batch_submitted': return 'Waiting for the checker';
    case 'batch_approved': return `Policy v${after.policy_version ?? '?'} is current; the call list is being rebuilt`;
    case 'batch_rejected': return 'Rejected; the policy did not change';
    case 'batch_discarded': return 'Discarded by its maker; the decisions are kept';
    case 'batch_invalidated': return 'Closed, because newer proposals or a newer policy replaced it';
    case 'open_proposals_moved': return `${count('proposals_moved', 'open proposal') ?? 'Open proposals'} moved to the new policy, ${num('batches_closed') || 0} ${num('batches_closed') === 1 ? 'batch' : 'batches'} closed`;
    case 'proposal_superseded': return 'Replaced by a newer proposal';
    case 'proposal_carried_over': return 'Still open on the new data date';
    case 'proposal_reopened': return 'Open again for a new decision';
    case 'proposal_returned_to_decided': return 'Decided, free for another batch';
    case 'proposal_refresh_completed': return `${count('row_count', 'proposal') ?? 'Proposals'} checked`;
    case 'call_snapshot_published': return `Call list with ${count('row_count', 'account') ?? 'its accounts'}`;
    case 'desk_job_succeeded': return 'Finished';
    case 'desk_run_published': return `Proposals and scores from the ${fmtDate(String(after.as_of ?? ''))} close`;
    case 'batch_exported': return `Policy v${after.policy_version ?? '?'} and its call list exported`;
    case 'calls_exported': return `Call list for policy v${after.policy_version ?? '?'} exported`;
    case 'memo_submitted': return 'Waiting for the checker';
    case 'memo_approved': return 'Approved';
    case 'memo_rejected': return 'Sent back to the maker';
    case 'memo_edited': return 'Text changed by the maker';
    case 'memo_published': return 'New draft';
    case 'memo_superseded': return 'Replaced by a newer memo';
    case 'policy_bootstrapped': return 'Starting policy';
    case 'desk_job_failed': return `Failed after ${count('attempts', 'attempt') ?? 'its attempts'}`;
    case 'workspace_retired': return 'Replaced by a fresh demo workspace';
    default: break;
  }
  if (action.startsWith('decision_') && Number.isFinite(num('ratio_pct'))) return `Margin ratio ${Number(num('ratio_pct').toFixed(2))}%`;
  const facts = Object.entries(after)
    .filter(([key, value]) =>
      !/(^|_)(id|ids|hash|revision|attempts|generation)$/.test(key) &&
      (typeof value === 'number' || (typeof value === 'string' && !/^[0-9a-f]{8}-[0-9a-f-]{27}$/i.test(value))))
    .slice(0, 3)
    .map(([key, value]) => `${key.replace(/_/g, ' ')} ${String(value).replace(/_/g, ' ')}`);
  if (!facts.length) return '—';
  const text = facts.join(', ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function formatProposalReasons(
  reasons: ProposalReason[] | null | undefined
): FormattedProposalReason[] {
  if (!Array.isArray(reasons)) return [];
  const out: FormattedProposalReason[] = [];
  for (const reason of reasons) {
    if (!reason || typeof reason !== 'object') continue;
    const code = String(reason.code ?? '').trim().toLowerCase();

    if (code === 'evidence_coverage') {
      if (reason.complete === true) continue;
      out.push({
        text: 'Incomplete evidence coverage (risk-increasing changes blocked)',
        date: null,
        sourceUrl: null,
      });
      continue;
    }

    const dateStr =
      (typeof reason.announce_date === 'string' && reason.announce_date.trim()) ||
      (typeof reason.event_date === 'string' && reason.event_date.trim()) ||
      null;
    const sourceUrl = isSafeHttpUrl(reason.source_url);

    let text = '';
    const official = code === 'regulatory' ? regulatoryText(reason) : modelRuleText(code, reason);
    if (official) {
      text = official;
    } else if (reason.label && String(reason.label).trim()) {
      text = String(reason.label).trim();
    } else if (reason.message && String(reason.message).trim()) {
      text = String(reason.message).trim();
    } else if (reason.reason_text && String(reason.reason_text).trim()) {
      text = String(reason.reason_text).trim();
    } else if (code === 'disclosure') {
      text = disclosureText(String(reason.event_type ?? ''), String(reason.detail ?? ''));
    } else if (reason.detail && String(reason.detail).trim()) {
      text = String(reason.detail).trim();
    } else if (reason.text && String(reason.text).trim()) {
      text = String(reason.text).trim();
    } else if (code === 'model_factors' && Array.isArray(reason.top_reasons)) {
      const parts = reason.top_reasons
        .slice(0, 3)
        .filter((tr) => tr && typeof tr.feature === 'string' && tr.feature.trim())
        .map((tr) => {
          const contrib =
            typeof tr.contribution === 'number'
              ? ` (${tr.contribution >= 0 ? '+' : ''}${tr.contribution.toFixed(3)})`
              : '';
          return `${featureName(tr.feature as string)}${contrib}`;
        });
      if (parts.length === 0) continue;
      text = `Model factors: ${parts.join(', ')}`;
    } else if (code === 'risk_factors') {
      const bits: string[] = [];
      if (reason.risk_tier) bits.push(`Tier ${reason.risk_tier}`);
      if (typeof reason.risk_score === 'number') bits.push(`Score ${fmtScore(reason.risk_score)}`);
      if (bits.length === 0) continue;
      text = `Risk factors: ${bits.join(' · ')}`;
    } else if (reason.feature) {
      const contrib =
        typeof reason.contribution === 'number'
          ? ` (${reason.contribution >= 0 ? '+' : ''}${reason.contribution.toFixed(3)})`
          : '';
      text = `${featureName(String(reason.feature))}${contrib}`;
    } else {
      text = String(reason.code ?? reason.category ?? 'rule');
    }

    out.push({ text, date: dateStr, sourceUrl });
  }
  return out;
}
