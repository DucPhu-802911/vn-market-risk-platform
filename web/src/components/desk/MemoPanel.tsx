import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ExternalLink, FilePlus2, RefreshCw } from 'lucide-react';
import type {
  DeskSession,
  MemoCitation,
  MemoRevisionRow,
  MemoRow,
  MemoSectionId,
} from '../../types/desk';
import {
  DeskApiError,
  draftMemo,
  editMemo,
  fetchMemoDetail,
  fetchMemos,
  generateIdempotencyKey,
  reviewMemo,
  submitMemo,
} from '../../utils/deskApi';

import { fmtDate } from '../../utils/display';
import { Button, Input, Notice, Select, Skeleton, StateBlock, StatusLabel, Textarea, Tone } from '../ui';
import { fmtStamp, words } from './parts';

export interface MemoPanelProps {
  workspaceId: string;
  session: DeskSession | null;
  refreshToken?: number;
  /** Date of the newest proposals, to say when the memo is behind them. */
  proposalsAsOf?: string | null;
  /** Price date of the loaded call list. */
  callsAsOf?: string | null;
  onDataChanged?: () => void;
  onWorkspaceRetired?: (activeWorkspaceId: string | null) => void;
}

const SOURCE_LABELS: Record<string, string> = {
  deterministic_template: 'Standard template',
  gemini: 'Gemini draft',
  maker_edit: 'Maker edit',
};

const STATUS_TONE: Record<string, Tone> = {
  draft: 'neutral', submitted: 'info', approved: 'ok', rejected: 'danger', superseded: 'neutral',
};
/** Notes written by the database name records by their id, which says nothing to a reader. */
const withoutIds = (note: string) => note.replace(/\s*\b(?:memo|run|batch|policy)?\s*[0-9a-f]{8}-[0-9a-f-]{27}/gi, '').trim();

/** Why the server kept the memo of this session instead of writing a new draft. */
const keptBecause = (status: string): string =>
  status === 'approved' ? 'the memo of this session is already approved'
    : status === 'submitted' ? 'the memo of this session is waiting for the checker'
      : 'someone already worked on the memo of this session';

/** Splits prose into text runs and clickable `[n]` citation pills (only refs that exist are pills). */
function renderWithCitations(
  body: string,
  refs: Set<number>,
  onCite: (ref: number) => void,
  activeRef: number | null
): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  const re = /\[(\d+)\]/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(body)) !== null) {
    const ref = Number(m[1]);
    if (m.index > last) out.push(body.slice(last, m.index));
    if (refs.has(ref)) {
      out.push(
        <button
          key={`c${m.index}`}
          type="button"
          className={`memo-cite-pill${activeRef === ref ? ' active' : ''}`}
          data-testid={`memo-cite-${ref}`}
          onClick={() => onCite(ref)}
        >
          [{ref}]
        </button>
      );
    } else {
      out.push(m[0]);
    }
    last = m.index + m[0].length;
  }
  if (last < body.length) out.push(body.slice(last));
  return out;
}

export const MemoPanel: React.FC<MemoPanelProps> = ({
  workspaceId,
  session,
  refreshToken = 0,
  proposalsAsOf = null,
  callsAsOf = null,
  onDataChanged,
  onWorkspaceRetired,
}) => {
  const [memos, setMemos] = useState<MemoRow[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [memo, setMemo] = useState<MemoRow | null>(null);
  const [revisions, setRevisions] = useState<MemoRevisionRow[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [conflictBanner, setConflictBanner] = useState<string | null>(null);
  const [isStaleOffline, setIsStaleOffline] = useState<boolean>(false);
  const [activeRef, setActiveRef] = useState<number | null>(null);
  // Unsaved edit text survives maximize/Escape (single GridPanel instance) and 409 reloads.
  // The memo an edit session belongs to: editing never carries over to another memo.
  const [editingId, setEditingId] = useState<string | null>(null);
  const editingIdRef = useRef<string | null>(null);
  editingIdRef.current = editingId;
  const editing = editingId !== null && memo !== null && memo.id === editingId;
  // Unsaved text of an edit session whose memo stopped being an editable draft: an immutable copy
  // (taken when the session ended) stays viewable read-only, independent of any later edit session.
  type OrphanCopy = { key: string; memoId: string; revision: number; sections: Array<[string, string]>; note: string };
  const [orphans, setOrphans] = useState<OrphanCopy[]>([]);
  const [editBuffer, setEditBuffer] = useState<Record<string, string>>({});
  // Edit notes belong to one memo: a replaced draft's note never travels to the next draft.
  const [editNotes, setEditNotes] = useState<Record<string, string>>({});
  const editNote = memo ? editNotes[memo.id] ?? '' : '';
  const editNotesRef = useRef(editNotes);
  editNotesRef.current = editNotes;
  const setEditNote = (value: string) => {
    if (memo) setEditNotes((prev) => ({ ...prev, [memo.id]: value }));
  };
  // Reject reasons belong to one memo too: a reason typed for memo A never pre-fills memo B.
  const [rejectReasons, setRejectReasons] = useState<Record<string, string>>({});
  const rejectReason = memo ? rejectReasons[memo.id] ?? '' : '';
  const setRejectReason = (value: string) => {
    if (memo) setRejectReasons((prev) => ({ ...prev, [memo.id]: value }));
  };
  // Whether the latest list load succeeded (an empty list is then a confirmed "no memo yet").
  const [listOk, setListOk] = useState<boolean>(false);
  // Cursor of the next page of older memos beyond what loadList followed; null when all are loaded.
  const [olderCursor, setOlderCursor] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState<boolean>(false);
  const [notice, setNotice] = useState<string | null>(null);
  // The revision the maker started editing from: a save on a newer revision must not overwrite
  // sections someone else changed meanwhile.
  // Kept per memo (with its buffer) so switching sessions and coming back still detects conflicts.
  // ``reviewedAt`` is the checker review the session started after: a later review ends the session.
  const [editBases, setEditBases] = useState<
    Record<string, { revision: number; reviewedAt: string | null; bodies: Record<string, string> }>
  >({});
  const editBase = memo && editBases[memo.id] ? { memoId: memo.id, ...editBases[memo.id] } : null;
  const editBasesRef = useRef(editBases);
  editBasesRef.current = editBases;
  const editBufferRef = useRef(editBuffer);
  editBufferRef.current = editBuffer;
  const [conflictSections, setConflictSections] = useState<string[]>([]);

  /** End the edit sessions of memos that are no longer editable drafts. ``rows`` are the memos just
   *  loaded; with ``complete`` a session whose memo is missing from them ended too (replaced). */
  const endStaleSessions = (
    rows: Array<Pick<MemoRow, 'id' | 'status' | 'reviewed_at'>>,
    complete: boolean,
    revs: Array<Pick<MemoRevisionRow, 'memo_id' | 'revision' | 'editor_role'>> = []
  ) => {
    const bases = editBasesRef.current;
    const ended = Object.keys(bases).filter((id) => {
      const row = rows.find((m) => m.id === id);
      if (!row) return complete;
      if (row.status !== 'draft' && row.status !== 'rejected') return true;
      // The revision history records every checker review: one after the session's base revision means
      // that review round is over, even if the memo was edited back to a draft (reviewed_at cleared) since.
      if (revs.some((r) => r.memo_id === id && r.revision > bases[id].revision && r.editor_role === 'checker')) {
        return true;
      }
      // A checker reviewed the memo after the session started (it was submitted and rejected between
      // two loads, even if "submitted" was never seen here): that review round is over.
      return !!row.reviewed_at && row.reviewed_at !== bases[id].reviewedAt;
    });
    if (!ended.length) return;
    const buffer = editBufferRef.current;
    const notes = editNotesRef.current;
    const copies: OrphanCopy[] = [];
    for (const id of ended) {
      const sections = Object.entries(bases[id].bodies).map(
        ([sid, body]) => [sid, buffer[`${id}:${sid}`] ?? body] as [string, string]
      );
      // Sessions with nothing unsaved simply end; only real unsaved text or notes are kept.
      if (notes[id] || sections.some(([sid, text]) => text !== bases[id].bodies[sid])) {
        copies.push({ key: `${id}:${bases[id].revision}:${Date.now()}`, memoId: id, revision: bases[id].revision,
          sections, note: notes[id] ?? '' });
      }
    }
    // The session itself (base, buffer, note) is cleared: a later session starts from the current revision.
    // The ref is updated at once so a detail load resolving before React re-renders cannot end it twice.
    editBasesRef.current = Object.fromEntries(Object.entries(bases).filter(([id]) => !ended.includes(id)));
    setEditBases((prev) => Object.fromEntries(Object.entries(prev).filter(([id]) => !ended.includes(id))));
    setEditBuffer((prev) => Object.fromEntries(Object.entries(prev).filter(([k]) => !ended.includes(k.split(':')[0]))));
    setEditNotes((prev) => Object.fromEntries(Object.entries(prev).filter(([id]) => !ended.includes(id))));
    if (editingIdRef.current && ended.includes(editingIdRef.current)) {
      setEditingId(null);
      setConflictSections([]);
    }
    if (copies.length) {
      setOrphans((prev) => [...prev, ...copies]);
      setNotice(
        'A draft you were editing is no longer an editable live draft (replaced, submitted, approved or not ' +
          'loadable). Your unsaved text is kept below (read-only) to copy; press "Edit" to edit the current draft.'
      );
    }
  };
  const endStaleSessionsRef = useRef(endStaleSessions);
  endStaleSessionsRef.current = endStaleSessions;

  const idemKeys = useRef<Map<string, string>>(new Map());
  const workspaceGenRef = useRef<string>(workspaceId);
  const requestGenRef = useRef<number>(0);
  // Bumped when the signed-in person changes: responses to the previous person's requests are dropped.
  const actorGenRef = useRef<number>(0);

  const role = session?.role ?? 'visitor';
  const accessToken = session?.accessToken ?? null;
  const actorId = session?.actor?.user_id ?? null;

  const idemFor = (fp: string): string => {
    const existing = idemKeys.current.get(fp);
    if (existing) return existing;
    const key = generateIdempotencyKey();
    idemKeys.current.set(fp, key);
    return key;
  };

  const loadDetail = useCallback(
    async (memoId: string) => {
      const reqWs = workspaceId;
      const gen = ++requestGenRef.current;
      const actorGen = actorGenRef.current;
      try {
        const detail = await fetchMemoDetail(reqWs, memoId, accessToken);
        if (gen !== requestGenRef.current || reqWs !== workspaceGenRef.current || actorGen !== actorGenRef.current) return;
        setMemo(detail.memo);
        setRevisions(detail.revisions);
        endStaleSessionsRef.current([detail.memo], false, detail.revisions);
      } catch (err) {
        if (gen !== requestGenRef.current || reqWs !== workspaceGenRef.current || actorGen !== actorGenRef.current) return;
        // Never leave another session's memo on screen (and actionable) after a failed load.
        if (err instanceof DeskApiError && !err.isNetworkError) {
          setMemo(null);
          setRevisions([]);
        }
        setErrorBanner(
          err instanceof DeskApiError && !err.isNetworkError
            ? `Unable to load memo (${err.status}): ${err.message}`
            : 'The memo did not load: the desk service is offline.'
        );
        if (!(err instanceof DeskApiError) || err.isNetworkError || err.status >= 500) setIsStaleOffline(true);
      }
    },
    [workspaceId, accessToken]
  );

  const loadList = useCallback(
    async (preferId?: string | null) => {
      if (!workspaceId) return;
      const reqWs = workspaceId;
      const actorGen = actorGenRef.current;
      const stale = () => reqWs !== workspaceGenRef.current || actorGen !== actorGenRef.current;
      setLoading(true);
      try {
        // Superseded drafts are filtered client-side: follow the cursor so they cannot hide live memos.
        const live: MemoRow[] = [];
        let cursor: string | null = null;
        for (let i = 0; i < 10; i += 1) {
          const page = await fetchMemos(reqWs, { limit: 50, cursor }, accessToken);
          if (stale()) return;
          live.push(...page.items.filter((m) => m.status !== 'superseded'));
          cursor = page.next_cursor ?? null;
          if (!cursor || live.length >= 30) break;
        }
        setMemos(live);
        setOlderCursor(cursor);
        setListOk(true);
        setIsStaleOffline(false);
        setErrorBanner(null);
        // Every memo with an unsaved edit session (the open one or one left for another memo) whose
        // memo is no longer an editable live draft (replaced, submitted, approved, or not loadable).
        endStaleSessionsRef.current(live, true);
        const pick = (preferId && live.find((m) => m.id === preferId)) || live[0] || null;
        setSelectedId(pick?.id ?? null);
        if (pick) {
          await loadDetail(pick.id);
        } else {
          setMemo(null);
          setRevisions([]);
        }
      } catch (err) {
        if (stale()) return;
        setListOk(false);
        setErrorBanner(
          err instanceof DeskApiError && !err.isNetworkError
            ? `Unable to load memos (${err.status}): ${err.message}`
            : 'The memos did not load: the desk service is offline. Nothing can be saved until it is back.'
        );
        setIsStaleOffline(true);
      } finally {
        if (!stale()) setLoading(false);
      }
    },
    [workspaceId, accessToken, loadDetail]
  );

  const loadListRef = useRef(loadList);
  loadListRef.current = loadList;

  /** Append the next page of older memos (sessions beyond those loadList followed). */
  const loadOlder = async () => {
    if (!olderCursor || !workspaceId) return;
    const reqWs = workspaceId;
    const actorGen = actorGenRef.current;
    setLoadingOlder(true);
    try {
      const page = await fetchMemos(reqWs, { limit: 50, cursor: olderCursor }, accessToken);
      if (reqWs !== workspaceGenRef.current || actorGen !== actorGenRef.current) return;
      const older = page.items.filter((m) => m.status !== 'superseded');
      setMemos((prev) => [...prev, ...older.filter((m) => !prev.some((p) => p.id === m.id))]);
      setOlderCursor(page.next_cursor ?? null);
    } catch (err) {
      if (reqWs !== workspaceGenRef.current || actorGen !== actorGenRef.current) return;
      setErrorBanner(
        err instanceof DeskApiError && !err.isNetworkError
          ? `Unable to load older memos (${err.status}): ${err.message}`
          : 'Older memos did not load: the desk service is offline.'
      );
    } finally {
      if (reqWs === workspaceGenRef.current && actorGen === actorGenRef.current) setLoadingOlder(false);
    }
  };

  // Workspace rotation: drop every selection, buffer and pending key from the old generation.
  useEffect(() => {
    if (workspaceGenRef.current !== workspaceId) {
      workspaceGenRef.current = workspaceId;
      requestGenRef.current += 1;
      idemKeys.current.clear();
      setMemos([]);
      setSelectedId(null);
      setMemo(null);
      setRevisions([]);
      setEditingId(null);
      setEditBuffer({});
      setEditBases({});
      setOrphans([]);
      setConflictSections([]);
      setEditNotes({});
      setRejectReasons({});
      setListOk(false);
      setOlderCursor(null);
      setActiveRef(null);
      setConflictBanner(null);
      setErrorBanner(null);
      setNotice(null);
    }
  }, [workspaceId]);

  // A different signed-in person never inherits the previous person's unsaved text or retry keys.
  const actorKey = `${session?.role ?? 'visitor'}:${session?.actor?.user_id ?? ''}`;
  const prevActorKey = useRef<string>(actorKey);
  useEffect(() => {
    if (prevActorKey.current === actorKey) return;
    prevActorKey.current = actorKey;
    // Pending responses of the previous person's requests (list, detail, writes) are ignored from now on.
    actorGenRef.current += 1;
    requestGenRef.current += 1;
    idemKeys.current.clear();
    setEditingId(null);
    setEditBuffer({});
    setEditBases({});
    setOrphans([]);
    setConflictSections([]);
    setEditNotes({});
    setRejectReasons({});
    setConflictBanner(null);
    setNotice(null);
    setBusy(null);
  }, [actorKey]);

  useEffect(() => {
    void loadList(selectedId);
    // selectedId deliberately omitted: selection changes load detail directly.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadList, refreshToken]);

  const handleError = (err: unknown, label: string) => {
    if (err instanceof DeskApiError) {
      if (err.status === 409 && err.code === 'workspace_retired') {
        setEditingId(null);
        setEditBuffer({});
        onWorkspaceRetired?.(err.activeWorkspaceId);
        return;
      }
      if (label === 'draft' && err.code?.startsWith('policy_')) {
        setNotice(`No memo was made: ${err.message}`);
        return;
      }
      if (label === 'draft' && err.status === 409) {
        // Nothing was being edited, so there is nothing "unsaved" to speak of.
        setNotice(
          err.code === 'calls_recomputing'
            ? 'No draft yet: the call list is being rebuilt for the new policy. A new draft comes with it in a few minutes.'
            : `No draft was made (409): ${err.message}`
        );
        void loadList(selectedId);
        return;
      }
      if (err.status === 409) {
        setConflictBanner(
          `Not saved: the memo changed meanwhile (409). ${err.message} It was reloaded${label === 'edit' ? '; your unsaved text is kept' : ''}.`
        );
        void loadList(selectedId);
        return;
      }
      if (label === 'edit' && err.status === 422 && err.message.startsWith('Not saved')) {
        setErrorBanner(err.message);
        return;
      }
      const prefix: Record<number, string> = {
        401: 'Session expired (401)',
        403: 'Not allowed (403)',
        422: 'Not accepted, a figure or citation does not match the data (422)',
        503: 'Desk service unavailable (503)',
      };
      setErrorBanner(`${prefix[err.status] ?? `Service error (${err.status})`}: ${err.message}`);
      if (err.isNetworkError || err.status >= 500) setIsStaleOffline(true);
      return;
    }
    setErrorBanner(`Unexpected error during ${label}.`);
  };

  const run = async (label: string, fn: () => Promise<string | null>) => {
    const actorGen = actorGenRef.current;
    const reqWs = workspaceId;
    const current = () => actorGen === actorGenRef.current && reqWs === workspaceGenRef.current;
    setBusy(label);
    setErrorBanner(null);
    setConflictBanner(null);
    try {
      const memoId = await fn();
      onDataChanged?.();
      // The person signed out (or the workspace rotated) while the write was in flight: nothing of the
      // old session is applied; the current session just reloads with its own credentials.
      if (!current()) {
        if (reqWs === workspaceGenRef.current) void loadListRef.current(null);
        return;
      }
      await loadList(memoId ?? selectedId);
    } catch (err) {
      if (current()) handleError(err, label);
    } finally {
      if (current()) setBusy(null);
    }
  };

  // Actions apply only to the memo whose detail is loaded for the current selection.
  const detailReady = memo !== null && memo.id === selectedId;
  // A timeout does not take the buttons away: a second try is safe (same idempotency key) and the server decides.
  const writable = Boolean(accessToken);
  const canDraft = writable && (role === 'maker' || role === 'checker');
  // The draft request has no session in its body (the API picks the latest): only allow it once the
  // selection is known — its detail is loaded, or the list loaded successfully and is empty.
  const draftReady = !loading && (detailReady || (listOk && memos.length === 0 && selectedId === null));
  const isMaker = role === 'maker' && writable && detailReady;
  const isChecker = role === 'checker' && writable && detailReady;
  const editable = memo !== null && (memo.status === 'draft' || memo.status === 'rejected');
  // Mirrors the SQL self-check: the publisher of revision 1 and every maker who edited may not review.
  const ownDraft =
    memo !== null &&
    actorId !== null &&
    (memo.maker_id === actorId ||
      revisions.some((r) => r.editor_id === actorId && (r.revision === 1 || r.editor_role === 'maker')));

  const startEdit = () => {
    if (!memo) return;
    // Keep an existing buffer for this memo (e.g. after a 409); seed only missing sections.
    setEditBuffer((prev) => {
      const keyed: Record<string, string> = { ...prev };
      for (const s of memo.sections) keyed[`${memo.id}:${s.id}`] = prev[`${memo.id}:${s.id}`] ?? s.body;
      return keyed;
    });
    setEditBases((prev) =>
      prev[memo.id]
        ? prev
        : {
            ...prev,
            [memo.id]: {
              revision: memo.revision,
              reviewedAt: memo.reviewed_at ?? null,
              bodies: Object.fromEntries(memo.sections.map((s) => [s.id, s.body])),
            },
          }
    );
    setConflictSections([]);
    setEditingId(memo.id);
  };

  // Discarding a kept copy never touches any edit session (the copy is independent of them).
  const discardOrphan = (key: string) => {
    setOrphans((prev) => prev.filter((o) => o.key !== key));
    setNotice(null);
  };

  /** Take the server's text for conflicting sections and rebase the edit on the current revision. */
  const acceptServerForConflicts = () => {
    if (!memo || !editBase) return;
    // Recompute from the buffer as it is NOW: the maker may have edited more sections while the
    // warning was open. A conflict the maker has not been shown is surfaced first, never discarded.
    const current = (id: string) => editBuffer[`${memo.id}:${id}`] ?? editBase.bodies[id];
    const conflictsNow = memo.sections
      .filter((s) => current(s.id) !== editBase.bodies[s.id] && s.body !== editBase.bodies[s.id])
      .map((s) => s.id);
    const unseen = conflictsNow.filter((id) => !conflictSections.includes(id));
    if (unseen.length) {
      setConflictSections(conflictsNow);
      setConflictBanner(
        `New conflict in ${unseen.join(', ')}: another edit changed it too. Review it, then choose again.`
      );
      return;
    }
    setEditBuffer((prev) => {
      const next = { ...prev };
      for (const s of memo.sections) {
        const key = `${memo.id}:${s.id}`;
        const mine = prev[key] ?? editBase.bodies[s.id];
        // Conflicting sections and sections I never touched both take the server's current text,
        // so rebasing never turns someone else's newer text back into "my change".
        if (conflictsNow.includes(s.id) || mine === editBase.bodies[s.id]) next[key] = s.body;
      }
      return next;
    });
    setEditBases((prev) => ({
      ...prev,
      [memo.id]: {
        revision: memo.revision,
        reviewedAt: memo.reviewed_at ?? null,
        bodies: Object.fromEntries(memo.sections.map((s) => [s.id, s.body])),
      },
    }));
    setConflictSections([]);
    setConflictBanner(null);
  };

  const onDraft = () =>
    run('draft', async () => {
      const res = await draftMemo(workspaceId, {}, accessToken as string, idemFor(`draft:${workspaceId}`));
      idemKeys.current.delete(`draft:${workspaceId}`);
      setNotice(
        res.skipped
          ? `No new draft: ${keptBecause(res.memo.status)}, so it was kept. The next session gets a new memo.`
          : res.replayed
            ? 'This request was already handled, so no new draft was made.'
            : null
      );
      return res.memo_id;
    });

  const onSaveEdit = () => {
    if (!memo) return;
    if (!editBase || editBase.memoId !== memo.id) {
      // Never a silent no-op: an edit without its starting revision cannot be checked for conflicts.
      setEditingId(null);
      setConflictBanner('This edit session is no longer valid. Press "Edit" to start again from the current revision.');
      return;
    }
    const changedByMe = memo.sections
      .filter((s) => (editBuffer[`${memo.id}:${s.id}`] ?? editBase.bodies[s.id]) !== editBase.bodies[s.id])
      .map((s) => s.id);
    if (memo.revision !== editBase.revision) {
      // The memo moved on since editing started: keep others' changes, refuse silent overwrites.
      const conflicts = changedByMe.filter((id) => memo.sections.find((s) => s.id === id)?.body !== editBase.bodies[id]);
      if (conflicts.length) {
        setConflictSections(conflicts);
        setConflictBanner(
          `Revision ${editBase.revision} → ${memo.revision}: another edit changed the same section(s). Your text is kept; ` +
            'review it against the new version or take the new version for those sections.'
        );
        return;
      }
    }
    return run('edit', async () => {
      const sections = memo.sections.map((s) => ({
        id: s.id as MemoSectionId,
        body: changedByMe.includes(s.id) ? editBuffer[`${memo.id}:${s.id}`] ?? s.body : s.body,
      }));
      const fp = `edit:${memo.id}:${memo.revision}:${JSON.stringify(sections)}:${editNote}`;
      const actorGen = actorGenRef.current;
      await editMemo(
        workspaceId,
        memo.id,
        { sections, edit_note: editNote.trim() || null, expected_revision: memo.revision },
        accessToken as string,
        idemFor(fp)
      );
      // Signed out meanwhile: the session state was already reset; never touch the next person's edit.
      if (actorGen !== actorGenRef.current) return memo.id;
      idemKeys.current.delete(fp);
      setEditingId(null);
      setEditNotes((prev) => {
        const next = { ...prev };
        delete next[memo.id];
        return next;
      });
      setEditBuffer((prev) => {
        const next = { ...prev };
        for (const s of memo.sections) delete next[`${memo.id}:${s.id}`];
        return next;
      });
      setEditBases((prev) => {
        const next = { ...prev };
        delete next[memo.id];
        return next;
      });
      setConflictSections([]);
      return memo.id;
    });
  };

  const onSubmit = () =>
    memo &&
    run('submit', async () => {
      const fp = `submit:${memo.id}:${memo.revision}`;
      await submitMemo(workspaceId, memo.id, { expected_revision: memo.revision }, accessToken as string, idemFor(fp));
      idemKeys.current.delete(fp);
      return memo.id;
    });

  const onReview = (action: 'approve' | 'reject') =>
    memo &&
    run(action, async () => {
      const reason = action === 'reject' ? rejectReason.trim() : null;
      const fp = `review:${memo.id}:${memo.revision}:${action}:${reason ?? ''}`;
      await reviewMemo(
        workspaceId,
        memo.id,
        { action, reason, expected_revision: memo.revision },
        accessToken as string,
        idemFor(fp)
      );
      idemKeys.current.delete(fp);
      setRejectReasons((prev) => {
        const next = { ...prev };
        delete next[memo.id];
        return next;
      });
      return memo.id;
    });

  const refs = useMemo(() => new Set((memo?.citations ?? []).map((c) => c.ref)), [memo]);
  const activeCitation: MemoCitation | null =
    (memo?.citations ?? []).find((c) => c.ref === activeRef) ?? null;

  if (!workspaceId) return null;

  /** Lines starting with "- " are bullets. */
  const prose = (body: string) => {
    const blocks: { list: boolean; lines: string[] }[] = [];
    for (const raw of body.split('\n')) {
      if (!raw.trim()) continue;
      const list = /^\s*[-*•]\s+/.test(raw);
      const line = list ? raw.replace(/^\s*[-*•]\s+/, '') : raw;
      const last = blocks[blocks.length - 1];
      if (last && last.list && list) last.lines.push(line);
      else blocks.push({ list, lines: [line] });
    }
    const text = (line: string) => renderWithCitations(line, refs, setActiveRef, activeRef);
    return blocks.map((b, i) => (b.list ? <ul key={i}>{b.lines.map((l, j) => <li key={j}>{text(l)}</li>)}</ul> : <p key={i}>{text(b.lines[0])}</p>));
  };

  const newest = memos.reduce<string | null>((max, m) => (!max || m.as_of > max ? m.as_of : max), null);
  const newer = !newest ? [] : [
    proposalsAsOf && newest < proposalsAsOf ? `the proposals are for ${fmtDate(proposalsAsOf)}` : null,
    callsAsOf && newest < callsAsOf ? `the call list is for ${fmtDate(callsAsOf)}` : null,
  ].filter(Boolean);
  const behind = Boolean(listOk && newer.length);

  return (
    <div className="desk-section memo-panel" data-testid="memo-panel">
      <div className="desk-bar">
        <div className="desk-bar-facts">
          <span className="memo-pick">
            <Select
              aria-label="Memo session"
              value={selectedId ?? ''}
              disabled={memos.length === 0}
              onChange={(e) => {
                // Drop the previous memo at once: nothing may act on it while the new one loads.
                setSelectedId(e.target.value);
                setMemo(null);
                setRevisions([]);
                setEditingId(null);
                setConflictSections([]);
                setActiveRef(null);
                setNotice(null);
                void loadDetail(e.target.value);
              }}
            >
              {memos.length === 0 && <option value="">No memo yet</option>}
              {memos.map((m) => (
                <option key={m.id} value={m.id}>{fmtDate(m.as_of)}, {m.status}</option>
              ))}
            </Select>
          </span>
          {memo && (
            <>
              <span data-testid="memo-status" className="memo-status"><StatusLabel tone={STATUS_TONE[memo.status] ?? 'neutral'}>{memo.status}</StatusLabel></span>
              <span data-testid="memo-guard-badge" title={`The guard compares every number and citation with the data. Rule search: ${memo.guard_meta.mode_used}`}>
                <StatusLabel tone={memo.guard_meta.guard_passed ? 'neutral' : 'danger'}>
                  {SOURCE_LABELS[memo.source_kind] ?? memo.source_kind}, {memo.guard_meta.guard_passed ? 'number guard passed' : 'number guard failed'}
                  {memo.guard_meta.repaired ? ' after a repair' : ''}
                </StatusLabel>
              </span>
              <span className="muted">Revision {memo.revision}</span>
            </>
          )}
          {isStaleOffline && <StatusLabel tone="warn">STALE · OFFLINE</StatusLabel>}
        </div>
        <div className="desk-buttons">
          {olderCursor && (
            <Button variant="ghost" size="s" disabled={loading || loadingOlder} onClick={() => void loadOlder()}>Older sessions</Button>
          )}
          <Button variant="ghost" size="s" icon={<RefreshCw size={16} />} disabled={loading} onClick={() => void loadList(selectedId)}>Refresh</Button>
          {canDraft && (
            <Button
              size="s"
              icon={<FilePlus2 size={16} />}
              busy={busy === 'draft'}
              disabled={busy !== null || !draftReady}
              title={draftReady ? undefined : 'Waiting for the selected memo to load'}
              onClick={() => void onDraft()}
            >
              Create or refresh draft
            </Button>
          )}
        </div>
      </div>

      {(conflictBanner || notice || behind || (errorBanner && memo)) && (
        <div className="desk-messages">
          {conflictBanner && (
            <div data-testid="memo-conflict-banner">
              <Notice tone="warn" action={conflictSections.length > 0 ? <Button size="s" onClick={acceptServerForConflicts}>Use the new version for conflicts</Button> : undefined}>
                {conflictBanner}
              </Notice>
            </div>
          )}
          {notice && <div data-testid="memo-notice"><Notice tone="warn">{notice}</Notice></div>}
          {behind && (
            <Notice tone="info" title={`The newest memo is for ${fmtDate(newest)}, ${newer.join(' and ')}.`}>
              No memo was made for the later date{canDraft ? '. Create a draft to make one, or to see why it is refused.' : '. The nightly run does not report why.'}
            </Notice>
          )}
          {errorBanner && memo && <Notice tone="danger">{errorBanner}</Notice>}
        </div>
      )}
      {orphans.map((o) => (
        <div key={o.key} className="desk-receipt memo-orphan" data-testid="memo-orphan-draft" data-memo-id={o.memoId}>
          <div className="desk-bar">
            <strong>Unsaved text from a draft that can no longer be edited (revision {o.revision}, read only)</strong>
            <Button size="s" onClick={() => discardOrphan(o.key)}>Discard copy</Button>
          </div>
          {o.sections.map(([sid, text]) => (
            <label key={sid}>
              <span>{words(sid)}</span>
              <Textarea readOnly data-testid={`memo-orphan-${sid}`} value={text} />
            </label>
          ))}
          {o.note && (
            <label>
              <span>Edit note</span>
              <Textarea readOnly data-testid="memo-orphan-note" value={o.note} />
            </label>
          )}
        </div>
      ))}

      {!memo ? (
        loading ? <Skeleton rows={6} label="Loading the memo" />
        : errorBanner ? <StateBlock kind="error" title="The memo did not load" onRetry={() => void loadList(selectedId)}>{errorBanner}</StateBlock>
        : <StateBlock kind="empty" title="No memo for this workspace yet.">The nightly run makes one from the proposals. The maker or checker can also create a draft.</StateBlock>
      ) : (
        <div className="memo-layout">
          <article className="memo-body" lang="vi">
            <h3>{memo.title}</h3>
            <p lang="en" className="muted">This memo is written in Vietnamese.</p>
            {memo.status === 'rejected' && memo.checker_reason && (
              <div lang="en"><Notice tone="warn" title="The checker rejected this memo:">{memo.checker_reason}</Notice></div>
            )}
            {memo.sections.map((s) => (
              <section key={s.id} data-testid={`memo-section-${s.id}`}>
                <h4>
                  {s.title}
                  {editing && conflictSections.includes(s.id) && (
                    <span lang="en" data-testid={`memo-conflict-${s.id}`}><StatusLabel tone="warn">Conflict</StatusLabel></span>
                  )}
                </h4>
                {editing && role === 'maker' && editable && detailReady ? (
                  <Textarea
                    className="input memo-editor"
                    aria-label={`Edit ${s.title}`}
                    aria-invalid={conflictSections.includes(s.id) || undefined}
                    disabled={busy !== null}
                    value={editBuffer[`${memo.id}:${s.id}`] ?? s.body}
                    onChange={(e) => {
                      const v = e.target.value;
                      setEditBuffer((prev) => ({ ...prev, [`${memo.id}:${s.id}`]: v }));
                    }}
                  />
                ) : (
                  prose(s.body)
                )}
              </section>
            ))}
          </article>

          <aside className="memo-side">
            {activeCitation && (
              <div className="memo-citation" data-testid="memo-citation-card">
                <h4>Source [{activeCitation.ref}]</h4>
                <div lang="vi">
                  <p><b>{activeCitation.citation}</b></p>
                  {activeCitation.doc_title && <p>{activeCitation.doc_title}</p>}
                  {activeCitation.doc_number && <p>{activeCitation.doc_number}</p>}
                  {activeCitation.status_note && <p className="muted">{activeCitation.status_note}</p>}
                </div>
                <div className="desk-buttons">
                  {activeCitation.url && (
                    <a href={activeCitation.url} target="_blank" rel="noopener noreferrer">Open document <ExternalLink size={14} aria-hidden="true" /></a>
                  )}
                  <Button variant="link" onClick={() => setActiveRef(null)}>Close</Button>
                </div>
              </div>
            )}

            <h4>Review</h4>
            {role === 'visitor' && <p>Read-only: sign in as the maker to edit, or as the checker to approve.</p>}
            {isMaker && editable && (
              editing ? (
                <div className="desk-form">
                  <p>Type your comment on a new line. It is saved as a note (“Ghi chú”) below the lines the system wrote. Comments cannot contain figures or totals.</p>
                  <Input placeholder="Edit note (optional)" aria-label="Edit note" disabled={busy !== null} value={editNote} onChange={(e) => setEditNote(e.target.value)} />
                  <div className="desk-buttons">
                    <Button variant="primary" busy={busy === 'edit'} disabled={busy !== null} onClick={() => void onSaveEdit()}>Save changes</Button>
                    <Button onClick={() => setEditingId(null)}>Stop editing</Button>
                  </div>
                </div>
              ) : (
                <>
                  <p>Edit the text if needed, then send it to the checker.</p>
                  <div className="desk-buttons">
                    <Button variant="primary" busy={busy === 'submit'} disabled={busy !== null} onClick={() => void onSubmit()}>Submit for review</Button>
                    <Button onClick={startEdit}>Edit</Button>
                  </div>
                </>
              )
            )}
            {isMaker && memo.status === 'submitted' && <p>Waiting for a checker. A different reviewer must approve this memo.</p>}
            {isChecker && memo.status === 'submitted' && (
              ownDraft ? (
                <p>You edited this memo, so another checker must review it.</p>
              ) : (
                <div className="desk-form">
                  <Button variant="primary" busy={busy === 'approve'} disabled={busy !== null} onClick={() => void onReview('approve')}>Approve memo</Button>
                  <Input placeholder="Reason for rejection (required)" aria-label="Reason for rejection" disabled={busy !== null} value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} />
                  <Button variant="danger" busy={busy === 'reject'} disabled={busy !== null || rejectReason.trim() === ''} onClick={() => void onReview('reject')}>Reject memo</Button>
                </div>
              )
            )}
            {isChecker && editable && <p>Waiting for the maker to submit this memo.</p>}
            {memo.status === 'approved' && <p>Approved{memo.reviewed_at ? ` on ${fmtStamp(memo.reviewed_at)}` : ''}.</p>}

            {revisions.length > 0 && (
              <>
                <h4>Revisions</h4>
                <ol className="memo-timeline" data-testid="memo-timeline">
                  {revisions
                    .slice()
                    .sort((a, b) => b.revision - a.revision)
                    .map((r) => (
                      <li key={r.id}>
                        <b>{r.revision}</b>
                        <span>
                          {SOURCE_LABELS[r.source_kind] ?? r.source_kind} by {r.editor_role}
                          <small title={r.created_at}>{fmtStamp(r.created_at)}</small>
                          {r.edit_note && <small>“{withoutIds(r.edit_note)}”</small>}
                        </span>
                      </li>
                    ))}
                </ol>
              </>
            )}
          </aside>
        </div>
      )}
    </div>
  );
};
