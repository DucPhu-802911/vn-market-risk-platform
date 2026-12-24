import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDown, RefreshCw } from 'lucide-react';
import {
  type BatchDetailResponse,
  type BatchRow,
  type DecisionRow,
  type DeskSession,
  type ExportReceipt,
  type PolicyVersionRow,
  type ProposalAction,
  type ProposalRow,
  formatRatioPct,
  isRegulatoryProposal,
  parseDecimalRatio,
  parseProbability,
} from '../../types/desk';
import {
  DeskApiError,
  createBatch,
  decideProposal,
  discardBatch,
  fetchBatchDetail,
  fetchBatches,
  fetchDecisions,
  fetchProposals,
  generateIdempotencyKey,
  registerBatchExport,
  reopenProposal,
  reviewBatch,
  submitBatch,
} from '../../utils/deskApi';
import {
  canExportApprovedBatch,
  findCurrentProposal,
  hydrateMissingDecisions,
  newestPerTicker,
  rehydrateCurrentDecisions,
} from '../../utils/deskState';
import { fmtDate, plural } from '../../utils/display';
import { Button, Notice, SearchInput, Select, Skeleton, StateBlock, StatusLabel, Table, Tabs, TierBadge, rowAction } from '../ui';
import { BatchReview } from './BatchReview';
import { BatchTable } from './BatchTable';
import { ALLOWED_RATIOS, type DecisionDraft, ProposalReview } from './ProposalReview';
import { ReviewPane } from './ReviewPane';
import { ACTIONS, Change, PROPOSAL_STATUS, Status, reasonOf, shortId } from './parts';

export interface ProposalsPanelProps {
  workspaceId: string;
  session: DeskSession | null;
  refreshToken?: number;
  latestCallSnapshotId?: string | null;
  latestCallPolicyId?: string | null;
  latestCallStatus?: 'ready' | 'recomputing';
  policyIdByBatchId?: Record<string, string>;
  policies?: PolicyVersionRow[];
  /** Tickers that have a detail page (the Scorecard's tickers). */
  secTickers?: ReadonlySet<string>;
  /** Ticker clicked on Today's Risk: its proposal opens once loaded. */
  focusTicker?: string | null;
  /** Open the first item that needs work by itself. Only where the pane fits beside the list. */
  autoOpen?: boolean;
  onSelectTicker?: (ticker: string) => void;
  onDataChanged?: () => void;
  onBatchApproved?: (info: {
    batchId: string;
    policyId: string | null;
    policyVersion: number | null;
  }) => void;
  onWorkspaceRetired?: (activeWorkspaceId: string | null) => void;
  onExportRegistered?: (receipt: ExportReceipt) => void;
  onDateLoaded?: (asOf: string | null) => void;
}

const MAX_BATCH_PAGES = 20;
const MAX_PROPOSAL_PAGES = 30;
const DECISION_BACKFILL_CHUNK_SIZE = 20;
const MAX_AUTO_BATCH_DETAIL_LOADS = 20;
const MORE_ROWS = 100;

type DeskTab = 'proposals' | 'batches' | 'history';
type Pane =
  | { kind: 'proposal'; proposal: ProposalRow; /** From History: show this row, not the ticker's current one. */ exact?: boolean }
  | { kind: 'batch'; id: string };

const keyOf = (p: Pick<ProposalRow, 'exchange' | 'ticker'>): string => `${p.exchange}:${p.ticker}`;
const isOpen = (p: ProposalRow): boolean => p.status === 'proposed' || p.status === 'decided' || p.status === 'submitted';

/** Open changes, closed changes, rows someone worked on, then the rest by probability. */
function urgency(p: ProposalRow): number {
  if (p.action !== 'no_change') return isOpen(p) ? 0 : 1;
  return p.status === 'proposed' ? 3 : 2;
}
function byUrgency(a: ProposalRow, b: ProposalRow): number {
  const cut = (p: ProposalRow) => Number(p.action === 'cut_ratio' || p.action === 'remove');
  return (
    urgency(a) - urgency(b) ||
    cut(b) - cut(a) ||
    parseDecimalRatio(a.proposed_ratio_pct) - parseDecimalRatio(b.proposed_ratio_pct) ||
    (parseProbability(b.p_ineligible_next) ?? -1) - (parseProbability(a.p_ineligible_next) ?? -1) ||
    a.ticker.localeCompare(b.ticker)
  );
}

function draftFor(p: ProposalRow, decision: DecisionRow | undefined): DecisionDraft {
  const start = String(Math.round(parseDecimalRatio(decision?.ratio_pct ?? p.proposed_ratio_pct)));
  return {
    choice: decision?.action ?? 'approve',
    ratio: ALLOWED_RATIOS.includes(start) ? start : '30',
    reason: decision?.reason ?? '',
  };
}

export const ProposalsPanel: React.FC<ProposalsPanelProps> = ({
  workspaceId,
  session,
  refreshToken = 0,
  latestCallSnapshotId = null,
  latestCallPolicyId = null,
  latestCallStatus = 'ready',
  policyIdByBatchId = {},
  policies = [],
  secTickers,
  focusTicker = null,
  autoOpen = false,
  onSelectTicker,
  onDataChanged,
  onBatchApproved,
  onWorkspaceRetired,
  onExportRegistered,
  onDateLoaded,
}) => {
  const [proposals, setProposals] = useState<ProposalRow[]>([]);
  const [nextProposalCursor, setNextProposalCursor] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState<boolean>(false);
  const [batches, setBatches] = useState<BatchRow[]>([]);
  const [nextBatchCursor, setNextBatchCursor] = useState<string | null>(null);
  const [batchPagesLoaded, setBatchPagesLoaded] = useState<number>(1);
  const [loadingMoreBatches, setLoadingMoreBatches] = useState<boolean>(false);
  const [batchDetails, setBatchDetails] = useState<Record<string, BatchDetailResponse>>({});
  const [batchDetailLoading, setBatchDetailLoading] = useState<Record<string, boolean>>({});
  const [batchDetailErrors, setBatchDetailErrors] = useState<Record<string, string>>({});
  const [decisionsByProposal, setDecisionsByProposal] = useState<Record<string, DecisionRow>>({});
  const [selectedProposalIds, setSelectedProposalIds] = useState<Set<string>>(new Set());

  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [inFlight, setInFlight] = useState<boolean>(false);
  const [isStaleOffline, setIsStaleOffline] = useState<boolean>(false);
  const [loadedFor, setLoadedFor] = useState<string>('');
  const loadedOnce = loadedFor === workspaceId;
  const [loadError, setLoadError] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [conflictBanner, setConflictBanner] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  /** The ticker opened from another page that has no proposal: information, not a success. */
  const [missingTicker, setMissingTicker] = useState<string | null>(null);

  const [tab, setTab] = useState<DeskTab>('proposals');
  const [tickerFilter, setTickerFilter] = useState<string>('');
  const [actionFilter, setActionFilter] = useState<'all' | ProposalAction>('all');
  const [extraRows, setExtraRows] = useState<number>(0);
  const [historyRows, setHistoryRows] = useState<number>(20);
  const [pane, setPane] = useState<Pane | null>(null);

  // Unsaved decisions by ticker: they survive conflicts, new revisions, refreshes and maximising.
  const [drafts, setDrafts] = useState<Record<string, DecisionDraft>>({});
  const [draftError, setDraftError] = useState<string | null>(null);

  const [reviewReasons, setReviewReasons] = useState<Record<string, string>>({});

  // Retain Idempotency-Key across retries of the exact same mutation payload
  const idemKeysRef = useRef<Map<string, string>>(new Map());
  const prevWorkspaceRef = useRef<string>(workspaceId);
  const workspaceGenRef = useRef<string>(workspaceId);
  const loadGenRef = useRef<number>(0);
  const proposalsRef = useRef<ProposalRow[]>(proposals);
  proposalsRef.current = proposals;
  const decisionsRef = useRef<Record<string, DecisionRow>>(decisionsByProposal);
  decisionsRef.current = decisionsByProposal;
  const loadingRef = useRef<boolean>(false);
  const batchDetailsRef = useRef<Record<string, BatchDetailResponse>>(batchDetails);
  batchDetailsRef.current = batchDetails;
  const paneRef = useRef<Pane | null>(pane);
  paneRef.current = pane;
  const autoOpenedRef = useRef<string>('');
  const focusedRef = useRef<string>('');

  const getOrCreateIdemKey = (fingerprint: string): string => {
    const existing = idemKeysRef.current.get(fingerprint);
    if (existing) return existing;
    const created = generateIdempotencyKey();
    idemKeysRef.current.set(fingerprint, created);
    return created;
  };

  const clearIdemKey = (fingerprint: string) => {
    idemKeysRef.current.delete(fingerprint);
  };

  // Clear stale selections & draft state when workspace rotates to a new generation
  useEffect(() => {
    workspaceGenRef.current = workspaceId;
    if (prevWorkspaceRef.current !== workspaceId) {
      prevWorkspaceRef.current = workspaceId;
      loadGenRef.current += 1;
      setProposals([]);
      setNextProposalCursor(null);
      setLoadingOlder(false);
      setBatches([]);
      setNextBatchCursor(null);
      setBatchPagesLoaded(1);
      setLoadingMoreBatches(false);
      setBatchDetails({});
      setBatchDetailLoading({});
      setBatchDetailErrors({});
      setSelectedProposalIds(new Set());
      setDecisionsByProposal({});
      setPane(null);
      setDrafts({});
      setDraftError(null);
      setReviewReasons({});
      setLoadError(null);
      setConflictBanner(null);
      setErrorBanner(null);
      setStatusNotice(null);
      setIsStaleOffline(false);
      autoOpenedRef.current = '';
      idemKeysRef.current.clear();
    }
  }, [workspaceId]);

  const loadBatchDetail = useCallback(
    async (batchId: string, opts?: { force?: boolean }) => {
      if (!workspaceId) return;
      if (!opts?.force && batchDetailsRef.current[batchId]) return;
      const reqWorkspaceId = workspaceId;
      setBatchDetailLoading((prev) => ({ ...prev, [batchId]: true }));
      setBatchDetailErrors((prev) => {
        if (!(batchId in prev)) return prev;
        const next = { ...prev };
        delete next[batchId];
        return next;
      });
      try {
        const detail = await fetchBatchDetail(reqWorkspaceId, batchId, session?.accessToken);
        if (reqWorkspaceId !== workspaceGenRef.current) return;
        setBatchDetails((prev) => ({ ...prev, [batchId]: detail }));
      } catch (err) {
        if (reqWorkspaceId !== workspaceGenRef.current) return;
        const msg =
          err instanceof DeskApiError
            ? `Failed to load frozen batch decisions (${err.status}): ${err.message}`
            : 'Unable to load frozen batch decisions.';
        setBatchDetailErrors((prev) => ({ ...prev, [batchId]: msg }));
        setBatchDetails((prev) => {
          if (!(batchId in prev)) return prev;
          const next = { ...prev };
          delete next[batchId];
          return next;
        });
      } finally {
        if (reqWorkspaceId === workspaceGenRef.current) {
          setBatchDetailLoading((prev) => ({ ...prev, [batchId]: false }));
        }
      }
    },
    [workspaceId, session?.accessToken]
  );

  /** Adds decisions that the first page of decisions did not cover. */
  const backfillDecisions = useCallback(
    async (rows: ProposalRow[], known: Record<string, DecisionRow>, isCancelled: () => boolean) => {
      const hydrated = await hydrateMissingDecisions({
        proposals: rows,
        initialHydrated: known,
        chunkSize: DECISION_BACKFILL_CHUNK_SIZE,
        isCancelled,
        fetchByProposalId: async (proposalId) =>
          (await fetchDecisions(workspaceId, { proposalId, limit: 20 }, session?.accessToken)).items,
        onChunkHydrated: (next) => {
          if (!isCancelled()) setDecisionsByProposal(next);
        },
      });
      if (!isCancelled()) setDecisionsByProposal(hydrated);
    },
    [workspaceId, session?.accessToken]
  );

  const loadData = useCallback(
    async (opts?: { preserveLoadedBatches?: boolean; /** Asked for by hand: wait for the answer before the next change. */ manual?: boolean }) => {
      if (!workspaceId) return;
      const reqGen = ++loadGenRef.current;
      const reqWorkspaceId = workspaceId;
      const isCancelled = () => reqGen !== loadGenRef.current || reqWorkspaceId !== workspaceGenRef.current;
      setLoading(true);
      setRefreshing(Boolean(opts?.manual));
      loadingRef.current = true;
      setLoadingOlder(false);
      try {
        // Every page of the newest date: the list is in no useful order, so a filter over part of it would miss tickers.
        const readProposals = async () => {
          const rows = new Map<string, ProposalRow>();
          let cursor: string | null = null;
          for (let pages = 0; pages < MAX_PROPOSAL_PAGES; pages += 1) {
            const page: Awaited<ReturnType<typeof fetchProposals>> = await fetchProposals(
              reqWorkspaceId,
              { cursor, limit: 200 },
              session?.accessToken
            );
            page.items.forEach((row) => rows.set(row.id, row));
            cursor = page.next_cursor;
            const all = [...rows.values()];
            const last = page.items[page.items.length - 1];
            if (!cursor || !last || isCancelled() || last.as_of < all[0].as_of) break;
          }
          // Work still open on an older date.
          if (cursor && !isCancelled()) {
            for (const status of ['decided', 'submitted'] as const) {
              const page = await fetchProposals(reqWorkspaceId, { status, limit: 200 }, session?.accessToken);
              page.items.forEach((row) => rows.set(row.id, row));
            }
          }
          return { items: [...rows.values()], cursor };
        };
        const [loaded, decisionsPage, batchPage] = await Promise.all([
          readProposals(),
          fetchDecisions(reqWorkspaceId, { limit: 200 }, session?.accessToken),
          fetchBatches(reqWorkspaceId, { limit: 100 }, session?.accessToken),
        ]);
        if (isCancelled()) return;

        const hydrated = rehydrateCurrentDecisions(loaded.items, decisionsPage.items, decisionsRef.current);
        setProposals(loaded.items);
        setNextProposalCursor(loaded.cursor);
        setDecisionsByProposal(hydrated);
        // More than one page of decisions: look up the ones still missing, a few at a time.
        if (decisionsPage.next_cursor) {
          await backfillDecisions(loaded.items, hydrated, isCancelled);
          if (isCancelled()) return;
        }

        if (batchPage) {
          if (opts?.preserveLoadedBatches) {
            setBatches((prev) => {
              const merged = new Map<string, BatchRow>();
              for (const b of batchPage.items) merged.set(b.id, b);
              for (const b of prev) {
                if (!merged.has(b.id)) merged.set(b.id, b);
              }
              return Array.from(merged.values());
            });
          } else {
            setBatches(batchPage.items);
            setNextBatchCursor(batchPage.next_cursor);
            setBatchPagesLoaded(1);
          }

          // Frozen members: again for the open batch and a checker's submitted ones, once for the rest.
          const opened = paneRef.current?.kind === 'batch' ? paneRef.current.id : null;
          const fresh = batchPage.items.filter(
            (b) => b.id === opened || (b.status === 'submitted' && session?.role === 'checker')
          );
          // Open batches first: their members cannot go into another batch.
          const open = (b: BatchRow) => Number(b.status === 'draft' || b.status === 'submitted');
          const rest = batchPage.items.filter((b) => !fresh.includes(b)).sort((a, b) => open(b) - open(a));
          for (const b of [...fresh, ...rest].slice(0, MAX_AUTO_BATCH_DETAIL_LOADS)) {
            void loadBatchDetail(b.id, { force: fresh.includes(b) });
          }
        }
        setIsStaleOffline(false);
        setLoadError(null);
        setLoadedFor(reqWorkspaceId);
      } catch (err) {
        if (isCancelled()) return;
        setLoadError(
          err instanceof DeskApiError
            ? `Proposals did not load (${err.status}): ${err.message}`
            : 'Proposals did not load: the desk service is offline.'
        );
        setIsStaleOffline(true);
      } finally {
        if (!isCancelled()) {
          setLoading(false);
          setRefreshing(false);
          loadingRef.current = false;
        }
      }
    },
    [workspaceId, session?.accessToken, session?.role, loadBatchDetail, backfillDecisions]
  );

  useEffect(() => {
    void loadData();
  }, [loadData, refreshToken]);

  /** Shows a saved change at once. A read that started before the save would bring the old rows back, so it starts again. */
  const applyLocal = (ids: string[], change: Partial<ProposalRow>) => {
    const touched = new Set(ids);
    setProposals((prev) => prev.map((p) => (touched.has(p.id) ? { ...p, ...change } : p)));
    if (loadingRef.current) void loadData({ preserveLoadedBatches: true });
  };
  const applyBatch = (batch: BatchRow) => {
    setBatches((prev) => (prev.some((b) => b.id === batch.id) ? prev.map((b) => (b.id === batch.id ? batch : b)) : [batch, ...prev]));
    setBatchDetails((prev) => (prev[batch.id] ? { ...prev, [batch.id]: { ...prev[batch.id], batch } } : prev));
  };
  const membersOf = (batchId: string): string[] => (batchDetailsRef.current[batchId]?.items ?? []).map((i) => i.proposal_id);

  // History needs the older dates too: one page at a time while that tab is open.
  useEffect(() => {
    if (tab !== 'history' || !nextProposalCursor || loading || loadingOlder || isStaleOffline) return;
    const reqGen = loadGenRef.current;
    const isCancelled = () => reqGen !== loadGenRef.current;
    setLoadingOlder(true);
    void (async () => {
      try {
        const page = await fetchProposals(workspaceId, { cursor: nextProposalCursor, limit: 200 }, session?.accessToken);
        if (isCancelled()) return;
        const merged = [...new Map([...proposalsRef.current, ...page.items].map((row) => [row.id, row])).values()];
        setProposals(merged);
        setNextProposalCursor(page.next_cursor);
        await backfillDecisions(merged, decisionsRef.current, isCancelled);
      } catch (err) {
        if (isCancelled()) return;
        setNextProposalCursor(null);
        setLoadError(`Older proposals did not load${err instanceof DeskApiError ? ` (${err.status})` : ''}. Refresh to try again.`);
      } finally {
        if (!isCancelled()) setLoadingOlder(false);
      }
    })();
  }, [tab, nextProposalCursor, loading, loadingOlder, isStaleOffline, workspaceId, session?.accessToken, backfillDecisions]);

  const handleLoadMoreBatches = async () => {
    if (!workspaceId || !nextBatchCursor || loadingMoreBatches || batchPagesLoaded >= MAX_BATCH_PAGES) {
      return;
    }
    const reqWorkspaceId = workspaceId;
    setLoadingMoreBatches(true);
    setErrorBanner(null);
    try {
      const nextPage = await fetchBatches(
        reqWorkspaceId,
        { cursor: nextBatchCursor, limit: 100 },
        session?.accessToken
      );
      if (reqWorkspaceId !== workspaceGenRef.current) return;
      setBatches((prev) =>
        Array.from(new Map([...prev, ...nextPage.items].map((b) => [b.id, b])).values())
      );
      setNextBatchCursor(nextPage.next_cursor);
      setBatchPagesLoaded((n) => n + 1);
      setIsStaleOffline(false);

      if ((session?.role ?? 'visitor') === 'checker') {
        const submittedIds = nextPage.items
          .filter((b) => b.status === 'submitted')
          .map((b) => b.id)
          .slice(0, MAX_AUTO_BATCH_DETAIL_LOADS);
        for (const id of submittedIds) void loadBatchDetail(id, { force: true });
      }
    } catch (err) {
      if (reqWorkspaceId !== workspaceGenRef.current) return;
      setErrorBanner(
        err instanceof DeskApiError
          ? `Failed to load more batches (${err.status}): ${err.message}`
          : 'Desk API offline — unable to load additional batches.'
      );
      setIsStaleOffline(true);
    } finally {
      if (reqWorkspaceId === workspaceGenRef.current) {
        setLoadingMoreBatches(false);
      }
    }
  };

  const openBatch = (batchId: string) => {
    setPane({ kind: 'batch', id: batchId });
    void loadBatchDetail(batchId, { force: Boolean(batchDetailErrors[batchId]) });
  };

  const handleMutationError = (err: unknown, contextLabel: string) => {
    if (err instanceof DeskApiError) {
      if (err.status === 409 && err.code === 'workspace_retired') {
        setSelectedProposalIds(new Set());
        setDecisionsByProposal({});
        setDrafts({});
        setPane(null);
        onWorkspaceRetired?.(err.activeWorkspaceId);
        return;
      }
      if (err.status === 409) {
        setConflictBanner(
          `Not saved: the data changed while ${contextLabel} (409). ${err.message.replace(/[.\s]*$/, '.')} Review the new evidence, then save again; your note is kept.`
        );
        void loadData();
        return;
      }
      if (err.status === 401) {
        setErrorBanner(`Your session has expired (401). Renew it or sign in again, then save; your note is kept.`);
        return;
      }
      if (err.status === 403) {
        setErrorBanner(`Not allowed (403): ${err.message}`);
        return;
      }
      if (err.status === 422) {
        setErrorBanner(`Not accepted (422): ${err.message}`);
        return;
      }
      if (err.status === 429) {
        setErrorBanner(
          `Too many requests (429): ${err.message}${err.retryAfterSeconds ? ` Try again in ${err.retryAfterSeconds} seconds.` : ''}`
        );
        return;
      }
      setErrorBanner(`Not saved, service error (${err.status}): ${err.message}`);
      if (err.isNetworkError || err.status >= 500) {
        // It may have been saved before the answer got lost: read the desk again, which also gives the buttons back.
        setIsStaleOffline(true);
        void loadData({ preserveLoadedBatches: true });
      }
      return;
    }
    setErrorBanner(`Not saved: something went wrong while ${contextLabel}.`);
  };

  const role = session?.role ?? 'visitor';
  const accessToken = session?.accessToken ?? null;
  const canMakerAct = role === 'maker' && Boolean(accessToken) && !isStaleOffline && loadedOnce && !refreshing;
  const canCheckerAct = role === 'checker' && Boolean(accessToken) && !isStaleOffline;

  // ---------- Rows ----------
  const newestDate = useMemo(
    () => proposals.reduce<string | null>((max, p) => (p.status !== 'superseded' && (!max || p.as_of > max) ? p.as_of : max), null),
    [proposals]
  );
  useEffect(() => onDateLoaded?.(newestDate), [newestDate, onDateLoaded]);
  const current = useMemo(
    () => newestPerTicker(proposals.filter((p) => p.status !== 'superseded' && (p.as_of === newestDate || isOpen(p)))).sort(byUrgency),
    [proposals, newestDate]
  );
  const history = useMemo(() => {
    const now = new Set(current.map((p) => p.id));
    return proposals
      .filter((p) => !now.has(p.id) || (p.status !== 'proposed' && p.status !== 'decided'))
      .sort(
        (a, b) =>
          b.as_of.localeCompare(a.as_of) ||
          Number(a.status === 'superseded') - Number(b.status === 'superseded') ||
          Number(a.action === 'no_change') - Number(b.action === 'no_change') ||
          a.ticker.localeCompare(b.ticker) ||
          b.revision - a.revision
      );
  }, [proposals, current]);
  const matches = (p: ProposalRow): boolean => {
    const q = tickerFilter.trim().toUpperCase();
    return (actionFilter === 'all' || p.action === actionFilter) && (!q || p.ticker.includes(q) || p.exchange === q);
  };

  const decisionOf = (p: ProposalRow): DecisionRow | undefined => {
    const d = decisionsByProposal[p.id];
    return d && d.proposal_revision === p.revision ? d : undefined;
  };

  // ---------- Review pane ----------
  const openProposal = (proposal: ProposalRow, exact = false) => {
    setPane({ kind: 'proposal', proposal, exact });
    setDraftError(null);
    setConflictBanner(null);
    setErrorBanner(null);
    setStatusNotice(null);
    setMissingTicker(null);
  };
  /** Closing the pane or changing the tab puts its messages away; a saved note may stay. */
  const closePane = (keepNotice = true) => {
    setPane(null);
    setDraftError(null);
    setConflictBanner(null);
    setErrorBanner(null);
    if (!keepNotice) setStatusNotice(null);
  };
  /** The open batch each decided proposal is in: one at a time. */
  const batchByProposal = useMemo(() => {
    const map = new Map<string, BatchRow>();
    for (const b of batches) {
      if (b.status !== 'draft' && b.status !== 'submitted') continue;
      for (const item of batchDetails[b.id]?.items ?? []) map.set(item.proposal_id, b);
    }
    return map;
  }, [batches, batchDetails]);
  const paneProposal = useMemo(() => {
    if (pane?.kind !== 'proposal') return null;
    const same = proposals.find((p) => p.id === pane.proposal.id) ?? pane.proposal;
    if (pane.exact) return same;
    return findCurrentProposal(proposals, pane.proposal) ?? same;
  }, [pane, proposals]);
  const paneBatch = pane?.kind === 'batch' ? batches.find((b) => b.id === pane.id) ?? null : null;
  const paneDecision = paneProposal ? decisionOf(paneProposal) : undefined;
  const draft = paneProposal ? drafts[keyOf(paneProposal)] : undefined;
  const form = paneProposal ? draft ?? draftFor(paneProposal, paneDecision) : null;

  // The ticker clicked on Today's Risk wins; otherwise the first thing that needs this person.
  useEffect(() => {
    if (!loadedOnce || loading) return;
    const who = `${workspaceId}:${role}`;
    if (focusTicker && focusedRef.current !== `${workspaceId}:${focusTicker}`) {
      focusedRef.current = `${workspaceId}:${focusTicker}`;
      autoOpenedRef.current = who;
      const row = current.find((p) => p.ticker === focusTicker);
      if (row) openProposal(row);
      else setMissingTicker(focusTicker);
      return;
    }
    if (!autoOpen || autoOpenedRef.current === who) return;
    autoOpenedRef.current = who;
    const waiting = role === 'checker' ? batches.find((b) => b.status === 'submitted' && b.maker_id !== session?.actor?.user_id) : undefined;
    const first = current.find((p) => p.action !== 'no_change' && (p.status === 'proposed' || p.status === 'decided'));
    if (waiting) openBatch(waiting.id);
    else if (first && paneRef.current?.kind !== 'proposal') openProposal(first);
  }, [loadedOnce, loading, focusTicker, autoOpen, workspaceId, role, current, batches]);

  // ---------- Decisions ----------
  const handleSaveDecision = async (proposal: ProposalRow, values: DecisionDraft) => {
    if (!canMakerAct || !accessToken || inFlight) return;
    const override = values.choice === 'override';
    const note = values.reason.trim();
    if (override && !note) {
      setDraftError('An override needs a reason.');
      return;
    }
    const ratio = Number(values.ratio);
    if (override && (!Number.isFinite(ratio) || ratio < 0 || ratio > 50)) {
      setDraftError('The ratio must be between 0% and 50%.');
      return;
    }
    setDraftError(null);
    setErrorBanner(null);
    setConflictBanner(null);
    setStatusNotice(null);

    const fp = `decide:${workspaceId}:${proposal.id}:r${proposal.revision}:${override ? `override:${ratio}` : 'approve'}:${note}`;
    const idemKey = getOrCreateIdemKey(fp);
    setInFlight(true);
    try {
      const decision = await decideProposal(
        workspaceId,
        proposal.id,
        {
          action: override ? 'override' : 'approve',
          ratio_pct: override ? ratio : null,
          reason: note || null,
          expected_revision: proposal.revision,
        },
        accessToken,
        idemKey
      );
      clearIdemKey(fp);
      setDecisionsByProposal((prev) => ({ ...prev, [proposal.id]: decision }));
      setSelectedProposalIds((prev) => new Set(prev).add(proposal.id));
      setDrafts(({ [keyOf(proposal)]: _saved, ...rest }) => rest);
      setStatusNotice(
        `${proposal.ticker} ${override ? 'overridden to' : 'accepted at'} ${formatRatioPct(decision.ratio_pct)}. Create a batch when all decisions are in.`
      );
      applyLocal([proposal.id], { status: 'decided' });
      onDataChanged?.();
    } catch (err) {
      handleMutationError(err, `saving ${proposal.ticker}`);
    } finally {
      setInFlight(false);
    }
  };

  const toggleSelectProposal = (proposalId: string) => {
    setSelectedProposalIds((prev) => {
      const next = new Set(prev);
      if (next.has(proposalId)) next.delete(proposalId);
      else next.add(proposalId);
      return next;
    });
  };

  const selectedDecidedProposals = useMemo(() => {
    return proposals.filter((p) => {
      const dec = decisionsByProposal[p.id];
      return (
        p.status === 'decided' &&
        selectedProposalIds.has(p.id) &&
        Boolean(dec) &&
        dec.proposal_revision === p.revision &&
        !batchByProposal.has(p.id)
      );
    });
  }, [proposals, selectedProposalIds, decisionsByProposal, batchByProposal]);

  const handleCreateBatch = async () => {
    if (!canMakerAct || !accessToken || inFlight || selectedDecidedProposals.length === 0) return;
    const first = selectedDecidedProposals[0];
    const decisionIds = selectedDecidedProposals.map((p) => decisionsByProposal[p.id].id);
    const fp = `create-batch:${workspaceId}:${first.base_policy_id}:${first.run_id}:${decisionIds.join(',')}`;
    const idemKey = getOrCreateIdemKey(fp);
    setInFlight(true);
    setErrorBanner(null);
    setConflictBanner(null);
    setStatusNotice(null);
    try {
      const batch = await createBatch(
        workspaceId,
        {
          decision_ids: decisionIds,
          base_policy_id: first.base_policy_id,
          run_id: first.run_id,
        },
        accessToken,
        idemKey
      );
      clearIdemKey(fp);
      setStatusNotice(`Draft batch ${shortId(batch.id)} created with ${plural(decisionIds.length, 'decision')}. Submit it for the checker.`);
      setSelectedProposalIds(new Set());
      applyBatch(batch);
      setBatchDetails((prev) => ({
        ...prev,
        [batch.id]: {
          batch,
          items: selectedDecidedProposals.map((p) => ({
            proposal_id: p.id, decision_id: decisionsByProposal[p.id].id, decision: decisionsByProposal[p.id], proposal: p,
          })),
        },
      }));
      setPane({ kind: 'batch', id: batch.id });
      if (loadingRef.current) void loadData({ preserveLoadedBatches: true });
      onDataChanged?.();
    } catch (err) {
      handleMutationError(err, 'creating the batch');
    } finally {
      setInFlight(false);
    }
  };

  const handleSubmitBatch = async (batch: BatchRow) => {
    if (!canMakerAct || !accessToken) return;
    const fp = `submit-batch:${workspaceId}:${batch.id}:r${batch.revision}`;
    const idemKey = getOrCreateIdemKey(fp);
    setInFlight(true);
    setErrorBanner(null);
    setConflictBanner(null);
    setStatusNotice(null);
    try {
      const updated = await submitBatch(
        workspaceId,
        batch.id,
        { expected_revision: batch.revision },
        accessToken,
        idemKey
      );
      clearIdemKey(fp);
      applyBatch(updated);
      applyLocal(membersOf(batch.id), { status: 'submitted' });
      setStatusNotice(`Batch ${shortId(batch.id)} submitted. A checker can review it now.`);
      onDataChanged?.();
    } catch (err) {
      handleMutationError(err, 'submitting the batch');
    } finally {
      setInFlight(false);
    }
  };

  const handleDiscardBatch = async (batch: BatchRow) => {
    if (!canMakerAct || !accessToken || inFlight) return;
    const fp = `discard-batch:${workspaceId}:${batch.id}:r${batch.revision}`;
    setInFlight(true);
    setErrorBanner(null);
    setConflictBanner(null);
    setStatusNotice(null);
    try {
      const closed = await discardBatch(workspaceId, batch.id, { expected_revision: batch.revision }, accessToken, getOrCreateIdemKey(fp));
      clearIdemKey(fp);
      applyBatch(closed);
      applyLocal([], {});
      setPane(null);
      setStatusNotice(`Draft batch ${shortId(batch.id)} discarded. Its decisions are kept and can go into another batch.`);
      onDataChanged?.();
    } catch (err) {
      handleMutationError(err, 'discarding the batch');
    } finally {
      setInFlight(false);
    }
  };

  const handleReopen = async (proposal: ProposalRow) => {
    if (!canMakerAct || !accessToken || inFlight) return;
    const fp = `reopen:${workspaceId}:${proposal.id}:r${proposal.revision}`;
    setInFlight(true);
    setErrorBanner(null);
    setConflictBanner(null);
    setStatusNotice(null);
    try {
      const opened = await reopenProposal(workspaceId, proposal.id, { expected_revision: proposal.revision }, accessToken, getOrCreateIdemKey(fp));
      clearIdemKey(fp);
      applyLocal([proposal.id], { status: opened.status, base_policy_id: opened.base_policy_id });
      setPane({ kind: 'proposal', proposal: { ...proposal, status: opened.status } });
      setStatusNotice(`${proposal.ticker} is open again. Save a new decision, then put it in a batch.`);
      onDataChanged?.();
    } catch (err) {
      handleMutationError(err, `reopening ${proposal.ticker}`);
    } finally {
      setInFlight(false);
    }
  };

  const handleReviewBatch = async (batch: BatchRow, action: 'approve' | 'reject') => {
    if (!canCheckerAct || !accessToken) return;
    if (session?.actor.user_id && batch.maker_id === session.actor.user_id) {
      setErrorBanner('You made this batch, so a different reviewer must approve it.');
      return;
    }
    const reason = (reviewReasons[batch.id] ?? '').trim() || null;
    const fp = `review-batch:${workspaceId}:${batch.id}:r${batch.revision}:${action}:${reason ?? ''}`;
    const idemKey = getOrCreateIdemKey(fp);
    setInFlight(true);
    setErrorBanner(null);
    setConflictBanner(null);
    setStatusNotice(null);
    try {
      const reviewed = await reviewBatch(
        workspaceId,
        batch.id,
        { action, reason, expected_revision: batch.revision },
        accessToken,
        idemKey
      );
      clearIdemKey(fp);
      applyBatch(reviewed);
      applyLocal(membersOf(batch.id), { status: action === 'approve' ? 'approved' : 'rejected' });
      if (action === 'approve') {
        onBatchApproved?.({
          batchId: batch.id,
          policyId: reviewed.policy_version?.id ?? null,
          policyVersion: reviewed.policy_version?.version ?? null,
        });
      }
      setStatusNotice(
        action === 'approve'
          ? `Batch ${shortId(batch.id)} approved${reviewed.policy_version ? `: it is now Policy v${reviewed.policy_version.version}` : ''}. The call list is recomputing and opens by itself in a few minutes.`
          : `Batch ${shortId(batch.id)} rejected. The maker can decide its proposals again.`
      );
      // An approval also moves the other open proposals to the new policy and closes batches made on the old one.
      if (action === 'approve') void loadData({ preserveLoadedBatches: true });
      else onDataChanged?.();
    } catch (err) {
      handleMutationError(err, action === 'approve' ? 'approving the batch' : 'rejecting the batch');
    } finally {
      setInFlight(false);
    }
  };

  const handleExportBatch = async (batch: BatchRow) => {
    if (!accessToken || (role !== 'maker' && role !== 'checker') || isStaleOffline) return;
    if (!latestCallSnapshotId) {
      setErrorBanner('The policy cannot be exported yet: the call list for it is still being computed.');
      return;
    }
    const fp = `export-batch:${workspaceId}:${batch.id}:${latestCallSnapshotId}`;
    const idemKey = getOrCreateIdemKey(fp);
    setInFlight(true);
    setErrorBanner(null);
    setConflictBanner(null);
    setStatusNotice(null);
    try {
      const receipt = await registerBatchExport(
        workspaceId,
        batch.id,
        latestCallSnapshotId,
        accessToken,
        idemKey
      );
      clearIdemKey(fp);
      onExportRegistered?.(receipt);
      setStatusNotice(
        `Policy v${receipt.policy_version ?? '?'} exported: ${plural(receipt.files.length, 'file')}, listed under Exports in Audit.`
      );
      void loadData({ preserveLoadedBatches: true });
      onDataChanged?.();
    } catch (err) {
      handleMutationError(err, 'exporting the policy');
    } finally {
      setInFlight(false);
    }
  };

  const handleRefresh = () => {
    setErrorBanner(null);
    setConflictBanner(null);
    void loadData({ manual: true });
  };

  // ---------- View ----------
  const messages = conflictBanner || errorBanner || statusNotice || missingTicker ? (
    <>
      {conflictBanner && <Notice tone="warn">{conflictBanner}</Notice>}
      {errorBanner && <Notice tone="danger">{errorBanner}</Notice>}
      {statusNotice && <Notice tone="ok">{statusNotice}</Notice>}
      {missingTicker && <Notice tone="info">{missingTicker} has no current proposal.</Notice>}
    </>
  ) : null;

  const filtered = current.filter(matches);
  const filtering = Boolean(tickerFilter.trim()) || actionFilter !== 'all';
  const changes = current.filter((p) => p.action !== 'no_change').length;
  const selectedAt = paneProposal ? filtered.findIndex((p) => p.id === paneProposal.id) : -1;
  const shown = Math.max((filtering ? 15 : Math.min(15, Math.max(5, changes))) + extraRows, selectedAt + 1);
  const selectable = role === 'maker' && current.some((p) => p.status === 'decided');
  const clearFilters = () => {
    setTickerFilter('');
    setActionFilter('all');
  };

  const canExport = (b: BatchRow): boolean =>
    canExportApprovedBatch({
      batch: b,
      role,
      isStaleOffline,
      callStatus: latestCallStatus,
      callSnapshotId: latestCallSnapshotId,
      callPolicyId: latestCallPolicyId,
      batchPolicyId: b.policy_version?.id ?? policyIdByBatchId[b.id] ?? null,
    });

  const proposalRow = (p: ProposalRow, past = false) => {
    const prob = parseProbability(p.p_ineligible_next);
    const risk = reasonOf(p, 'risk_factors');
    const decision = decisionOf(p);
    return (
      <tr key={p.id} {...rowAction(() => openProposal(p, past), `Review ${p.ticker}, ${p.exchange}`, p.id === paneProposal?.id)}>
        {selectable && !past && (
          <td className="desk-pick">
            {p.status === 'decided' && !batchByProposal.has(p.id) && (
              <input
                type="checkbox"
                className="plain-check"
                aria-label={`Select ${p.ticker} for batch`}
                checked={selectedProposalIds.has(p.id)}
                disabled={!decision || inFlight}
                onClick={(e) => e.stopPropagation()}
                onChange={() => toggleSelectProposal(p.id)}
              />
            )}
          </td>
        )}
        {past && <td className="nowrap">{fmtDate(p.as_of)}</td>}
        <td className="nowrap"><span className="ticker">{p.ticker}</span> <span className="exchange">{p.exchange}</span></td>
        <td>
          <Status of={ACTIONS[p.action]} fallback={p.action} />
          {isRegulatoryProposal(p) && <span className="desk-reg" title="Official regulatory exclusion: the ratio must be 0%">Regulatory</span>}
        </td>
        <td>
          <Change from={p.current_ratio_pct} to={decision?.ratio_pct ?? p.proposed_ratio_pct} />
          {decision && parseDecimalRatio(decision.ratio_pct) !== parseDecimalRatio(p.proposed_ratio_pct) && (
            <span className="desk-was">proposed {formatRatioPct(p.proposed_ratio_pct)}</span>
          )}
        </td>
        <td><Status of={PROPOSAL_STATUS[p.status]} fallback={p.status} /></td>
        <td className="num wide">{prob === null ? <span className="muted">Unavailable</span> : `${(prob * 100).toFixed(2)}%`}</td>
        <td className="wide nowrap">
          {typeof risk?.risk_score === 'number' ? <>{risk.risk_score.toFixed(1)} {risk.risk_tier && <TierBadge tier={risk.risk_tier} />}</> : <span className="muted">—</span>}
        </td>
        <td className="wide desk-decision">
          {decision
            ? `${decision.action === 'override' ? 'Override' : 'Accepted'} ${formatRatioPct(decision.ratio_pct)}${decision.reason ? `, ${decision.reason}` : ''}`
            : <span className="muted">—</span>}
        </td>
        {!past && <td className="wide nowrap">{fmtDate(p.as_of)}</td>}
      </tr>
    );
  };
  const head = (past = false) => (
    <thead>
      <tr>
        {selectable && !past && <th className="desk-pick"><span className="sr-only">Batch</span></th>}
        {past && <th>Date</th>}
        <th>Ticker</th>
        <th>Action</th>
        <th>Margin</th>
        <th>Status</th>
        <th className="num wide">Ineligibility</th>
        <th className="wide">Risk score</th>
        <th className="wide">Decision</th>
        {!past && <th className="wide">Evidence</th>}
      </tr>
    </thead>
  );
  const filters = (
    <div className="desk-filters">
      <SearchInput label="Filter ticker" value={tickerFilter} onChange={(e) => setTickerFilter(e.target.value)} />
      <Select aria-label="Filter by action" value={actionFilter} onChange={(e) => setActionFilter(e.target.value as 'all' | ProposalAction)}>
        <option value="all">All actions</option>
        <option value="cut_ratio">Cut ratio</option>
        <option value="remove">Remove</option>
        <option value="restore">Restore</option>
        <option value="no_change">No change</option>
      </Select>
    </div>
  );
  const noMatch = (
    <StateBlock kind="empty" title={tickerFilter.trim() ? `No proposal for “${tickerFilter.trim().toUpperCase()}”` : 'No proposal with this action'} action={<Button size="s" onClick={clearFilters}>Clear filters</Button>}>
      {tab === 'proposals' && `All ${plural(current.length, 'proposal')} were searched.`}
    </StateBlock>
  );

  const batchRank = (b: BatchRow) => (b.status === 'submitted' ? 0 : b.status === 'draft' ? 1 : 2);
  const listedBatches = tab === 'batches' ? batches : [...batches].sort((a, b) => batchRank(a) - batchRank(b)).slice(0, 3);
  const batchSection = (
    <section className="panel desk-batches" data-testid="desk-batches-section" aria-label="Policy batches">
      <div className="desk-batches-head">
        <h2>Policy batches</h2>
        {tab === 'proposals' && batches.length > listedBatches.length && (
          <Button variant="link" onClick={() => setTab('batches')}>All {batches.length}{nextBatchCursor ? '+' : ''} batches</Button>
        )}
      </div>
      {batches.length === 0 ? (
        <StateBlock kind="empty" title="No batches yet">The maker decides proposals, then puts them in a batch for the checker.</StateBlock>
      ) : (
        <BatchTable batches={listedBatches} details={batchDetails} policies={policies} openId={paneBatch?.id ?? null} onInspect={(b) => openBatch(b.id)} />
      )}
      {tab === 'batches' && nextBatchCursor && batchPagesLoaded < MAX_BATCH_PAGES && (
        <div className="desk-more">
          <Button variant="link" busy={loadingMoreBatches} disabled={loading || inFlight} iconEnd={<ArrowDown size={18} />} onClick={() => void handleLoadMoreBatches()}>
            Load more batches
          </Button>
        </div>
      )}
    </section>
  );

  const exportHint = (b: BatchRow): string | null => {
    if ((b.status !== 'approved' && b.status !== 'exported') || role === 'visitor' || canExport(b)) return null;
    if (isStaleOffline) return 'Export is off while the desk is offline.';
    if (latestCallStatus !== 'ready' || !latestCallSnapshotId) return 'Export opens when the call list for this policy has been recomputed.';
    return 'Export is only for the policy in force.';
  };

  const canDecidePane = Boolean(
    paneProposal && role === 'maker' && accessToken && (paneProposal.status === 'proposed' || paneProposal.status === 'decided') && !(pane?.kind === 'proposal' && pane.exact) && !batchByProposal.has(paneProposal.id)
  );
  const canReopenPane = Boolean(
    paneProposal && canMakerAct && paneProposal.status === 'rejected' && !proposals.some((p) => p.ticker === paneProposal.ticker && p.revision > paneProposal.revision)
  );
  // Made on a policy that has been replaced: it can only be discarded.
  const outdated = Boolean(paneBatch && paneBatch.status === 'draft' && latestCallPolicyId && paneBatch.base_policy_id !== latestCallPolicyId);
  const ownBatch = Boolean(paneBatch && session?.actor?.user_id && paneBatch.maker_id === session.actor.user_id);
  const detailReady = Boolean(paneBatch && batchDetails[paneBatch.id] && !batchDetailLoading[paneBatch.id] && !batchDetailErrors[paneBatch.id]);
  const canReviewPane = Boolean(paneBatch && canCheckerAct && paneBatch.status === 'submitted' && !ownBatch);
  const isPolicy = paneBatch?.status === 'approved' || paneBatch?.status === 'exported';
  const paneFooter = paneProposal && canDecidePane ? (
    <>
      <Button
        onClick={() => {
          setDrafts(({ [keyOf(paneProposal)]: _dropped, ...rest }) => rest);
          closePane();
        }}
      >
        {paneDecision && !draft ? 'Close' : 'Cancel'}
      </Button>
      <Button variant="primary" busy={inFlight} disabled={!canMakerAct || (Boolean(paneDecision) && !draft)} onClick={() => void handleSaveDecision(paneProposal, form!)}>
        Save decision
      </Button>
    </>
  ) : paneProposal && canReopenPane ? (
    <Button variant="primary" busy={inFlight} onClick={() => void handleReopen(paneProposal)}>Decide again</Button>
  ) : paneBatch && canReviewPane ? (
    <>
      <Button variant="danger" disabled={inFlight} onClick={() => void handleReviewBatch(paneBatch, 'reject')}>Reject batch</Button>
      <Button
        variant="primary"
        disabled={inFlight || !detailReady}
        title={detailReady ? undefined : 'The decisions and evidence must load before approval'}
        onClick={() => void handleReviewBatch(paneBatch, 'approve')}
      >
        Approve batch
      </Button>
    </>
  ) : paneBatch && canMakerAct && paneBatch.status === 'draft' ? (
    <>
      <Button disabled={inFlight} onClick={() => void handleDiscardBatch(paneBatch)}>Discard batch</Button>
      {!outdated && <Button variant="primary" busy={inFlight} onClick={() => void handleSubmitBatch(paneBatch)}>Submit batch</Button>}
    </>
  ) : paneBatch && isPolicy && role !== 'visitor' ? (
    <Button disabled={inFlight || !canExport(paneBatch)} onClick={() => void handleExportBatch(paneBatch)}>Export policy</Button>
  ) : null;

  return (
    <div className="desk-proposals">
      <Tabs<DeskTab>
        id="desk-tabs"
        label="Risk Desk"
        value={tab}
        onChange={(next) => {
          setTab(next);
          closePane(false);
          setMissingTicker(null);
        }}
        tabs={[{ value: 'proposals', label: 'Proposals' }, { value: 'batches', label: 'Batches' }, { value: 'history', label: 'History' }]}
      />
      <div className="desk-tools">
        {isStaleOffline && <span data-testid="proposals-stale-badge"><StatusLabel tone="warn">STALE · OFFLINE</StatusLabel></span>}
        <Button variant="ghost" size="s" icon={<RefreshCw size={16} />} disabled={loading || inFlight} onClick={handleRefresh}>Refresh</Button>
      </div>

      {(loadError && loadedOnce) || (!pane && messages) ? (
        <div className="desk-messages">
          {loadError && loadedOnce && <Notice tone="warn" title="Showing the last loaded data.">{loadError}</Notice>}
          {!pane && messages}
        </div>
      ) : null}

      <div role="tabpanel" id="desk-tabs-panel" aria-labelledby={`desk-tabs-${tab}`}>
        {!loadedOnce ? (
          <div className="panel desk-list">
            {loadError
              ? <StateBlock kind="error" title="Proposals did not load" onRetry={() => void loadData()}>{loadError}</StateBlock>
              : <Skeleton rows={6} label="Loading proposals" />}
          </div>
        ) : tab === 'proposals' ? (
          <>
            {filters}
            <div className="desk-count">
              <span>
                {filtering ? `${filtered.length.toLocaleString('en-US')} of ` : ''}{plural(current.length, 'proposal')}
                {newestDate && <span className="muted"> for {fmtDate(newestDate)}</span>}
              </span>
              {canMakerAct && selectedDecidedProposals.length > 0 && (
                <Button variant="primary" size="s" disabled={inFlight} onClick={() => void handleCreateBatch()}>
                  Create batch ({selectedDecidedProposals.length})
                </Button>
              )}
            </div>
            <div className="panel desk-list">
              {current.length === 0 ? (
                <StateBlock kind="empty" title="No proposals yet">The nightly run adds proposals after the market data is in.</StateBlock>
              ) : filtered.length === 0 ? (
                noMatch
              ) : (
                <Table data-testid="proposals-table" aria-label="Margin proposals">
                  {head()}
                  <tbody>{filtered.slice(0, shown).map((p) => proposalRow(p))}</tbody>
                </Table>
              )}
              {filtered.length > shown && (
                <div className="desk-more">
                  <Button variant="link" iconEnd={<ArrowDown size={18} />} onClick={() => setExtraRows((n) => n + MORE_ROWS)}>Load more</Button>
                </div>
              )}
            </div>
            {batchSection}
          </>
        ) : tab === 'batches' ? (
          batchSection
        ) : (
          <>
            {filters}
            <div className="desk-count">
              <span>
                {plural(history.filter(matches).length, 'past proposal')}
                {loadingOlder && <span className="muted">, loading older dates…</span>}
              </span>
            </div>
            <div className="panel desk-list">
              {history.length === 0 ? (
                loadingOlder ? <Skeleton rows={4} label="Loading history" /> : <StateBlock kind="empty" title="No history yet">Approved, rejected and replaced proposals appear here.</StateBlock>
              ) : history.filter(matches).length === 0 ? (
                noMatch
              ) : (
                <Table data-testid="proposal-history-table" aria-label="Past proposals">
                  {head(true)}
                  <tbody>{history.filter(matches).slice(0, historyRows).map((p) => proposalRow(p, true))}</tbody>
                </Table>
              )}
              {history.filter(matches).length > historyRows && (
                <div className="desk-more">
                  <Button variant="link" iconEnd={<ArrowDown size={18} />} onClick={() => setHistoryRows((n) => n + MORE_ROWS)}>Load more</Button>
                </div>
              )}
            </div>
          </>
        )}
      </div>

      {(paneProposal || paneBatch) && (
        <ReviewPane title={paneProposal ? 'Proposal review' : 'Batch review'} onClose={() => closePane()} message={messages} footer={paneFooter}>
          {paneProposal && form && (
            <ProposalReview
              proposal={paneProposal}
              decision={paneDecision}
              draft={form}
              onDraft={(next) => {
                setDrafts((prev) => ({ ...prev, [keyOf(paneProposal)]: next }));
                setDraftError(null);
              }}
              error={draftError}
              role={role}
              canDecide={canDecidePane}
              inBatch={batchByProposal.get(paneProposal.id) ?? null}
              onOpenBatch={openBatch}
              busy={inFlight}
              peers={current.filter((p) => p.exchange === paneProposal.exchange).length}
              scorecardSize={secTickers?.size ?? 0}
              known={Boolean(secTickers?.has(paneProposal.ticker))}
              onOpenTicker={onSelectTicker}
            />
          )}
          {paneBatch && (
            <BatchReview
              batch={paneBatch}
              detail={batchDetails[paneBatch.id]}
              loading={Boolean(batchDetailLoading[paneBatch.id])}
              error={batchDetailErrors[paneBatch.id] ?? null}
              policies={policies}
              canReview={canReviewPane}
              outdated={outdated}
              ownBatch={ownBatch && paneBatch.status === 'submitted'}
              note={reviewReasons[paneBatch.id] ?? ''}
              onNote={(text) => setReviewReasons((prev) => ({ ...prev, [paneBatch.id]: text }))}
              busy={inFlight}
              exportHint={exportHint(paneBatch)}
              secTickers={secTickers}
              onOpenTicker={onSelectTicker}
              onReload={() => void loadBatchDetail(paneBatch.id, { force: true })}
            />
          )}
        </ReviewPane>
      )}
    </div>
  );
};
