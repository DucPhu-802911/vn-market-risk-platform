import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ExternalLink, FilePlus2, Loader2, RefreshCw, Save, Send, ShieldAlert, ShieldCheck } from 'lucide-react';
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

export interface MemoPanelProps {
  workspaceId: string;
  session: DeskSession | null;
  refreshToken?: number;
  onDataChanged?: () => void;
  onWorkspaceRetired?: (activeWorkspaceId: string | null) => void;
}

const SOURCE_LABELS: Record<string, string> = {
  deterministic_template: 'Deterministic template',
  gemini: 'Gemini draft',
  maker_edit: 'Maker edit',
};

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
          'loadable). Your unsaved text is kept below (read-only) to copy; press "Chỉnh sửa" to edit the current draft.'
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
            : 'Desk API offline — showing the last loaded memo (stale).'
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
            : 'Desk API offline — memo list is stale; no writes are possible offline.'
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
          : 'Desk API offline — older memos could not be loaded.'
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
      if (err.status === 409) {
        setConflictBanner(
          `Conflict (409) during ${label}: ${err.message} The memo was reloaded; your unsaved text is kept.`
        );
        void loadList(selectedId);
        return;
      }
      const prefix: Record<number, string> = {
        401: 'Session expired (401)',
        403: 'Permission denied (403)',
        422: 'Rejected by the grounding guard (422)',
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
  const writable = Boolean(accessToken) && !isStaleOffline;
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
          ? `No new draft: the existing memo was kept (${res.skip_reason ?? 'protected'}).`
          : res.replayed
            ? 'Draft request replayed: no new draft was created.'
            : null
      );
      return res.memo_id;
    });

  const onSaveEdit = () => {
    if (!memo) return;
    if (!editBase || editBase.memoId !== memo.id) {
      // Never a silent no-op: an edit without its starting revision cannot be checked for conflicts.
      setEditingId(null);
      setConflictBanner('This edit session is no longer valid. Press "Chỉnh sửa" to start again from the current revision.');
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

  return (
    <div className="desk-panel-stack memo-panel" data-testid="memo-panel">
      <div className="desk-panel-toolbar">
        <div className="desk-toolbar-left">
          <select
            className="k-select"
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
              <option key={m.id} value={m.id}>
                {m.as_of} · rev {m.revision} · {m.status}
              </option>
            ))}
          </select>
          {memo && (
            <>
              <span className={`desk-status-pill status-${memo.status}`} data-testid="memo-status">
                {memo.status}
              </span>
              <span
                className={`memo-guard-badge ${memo.guard_meta.guard_passed ? 'ok' : 'bad'}`}
                data-testid="memo-guard-badge"
                title={`retrieval: ${memo.guard_meta.mode_used}`}
              >
                {memo.guard_meta.guard_passed ? <ShieldCheck size={11} /> : <ShieldAlert size={11} />}
                {SOURCE_LABELS[memo.source_kind] ?? memo.source_kind}
                {memo.guard_meta.repaired ? ' · repaired' : ''}
                {memo.guard_meta.guard_passed ? ' · guard passed' : ' · guard failed'}
              </span>
            </>
          )}
          {isStaleOffline && <span className="desk-readonly-note">Stale · offline</span>}
        </div>
        <div className="desk-toolbar-right">
          {canDraft && (
            <button
              type="button"
              className="btn btn-xs"
              disabled={busy !== null || !draftReady}
              title={draftReady ? undefined : 'Waiting for the selected memo to load'}
              onClick={() => void onDraft()}
            >
              <FilePlus2 size={11} /> Tạo / Làm mới nháp
            </button>
          )}
          {olderCursor && (
            <button
              type="button"
              className="btn btn-xs"
              disabled={loading || loadingOlder}
              onClick={() => void loadOlder()}
            >
              Older sessions
            </button>
          )}
          <button type="button" className="btn btn-xs" disabled={loading} onClick={() => void loadList(selectedId)}>
            <RefreshCw size={11} /> Refresh
          </button>
        </div>
      </div>

      {conflictBanner && (
        <div className="desk-alert-banner desk-alert-warn" role="status" data-testid="memo-conflict-banner">
          <ShieldAlert size={13} />
          <span>{conflictBanner}</span>
          {conflictSections.length > 0 && (
            <button type="button" className="btn btn-xs" onClick={acceptServerForConflicts}>
              Dùng bản mới cho phần xung đột
            </button>
          )}
        </div>
      )}
      {notice && (
        <div className="desk-alert-banner desk-alert-warn" role="status" data-testid="memo-notice">
          <span>{notice}</span>
        </div>
      )}
      {errorBanner && (
        <div className="desk-alert-banner desk-alert-error" role="alert">
          <ShieldAlert size={13} />
          <span>{errorBanner}</span>
        </div>
      )}
      {role === 'visitor' && <div className="desk-readonly-note">Read-only: sign in as maker or checker to act.</div>}
      {orphans.map((o) => (
        <div key={o.key} className="memo-orphan" data-testid="memo-orphan-draft" data-memo-id={o.memoId}>
          <div className="memo-orphan-head">
            <span>Unsaved text from a draft that is no longer editable (read-only, rev {o.revision})</span>
            <button type="button" className="btn btn-xs" onClick={() => discardOrphan(o.key)}>
              Bỏ bản cũ
            </button>
          </div>
          {o.sections.map(([sid, text]) => (
            <label key={sid} className="memo-orphan-section">
              <span className="mono">{sid}</span>
              <textarea readOnly className="memo-orphan-text" data-testid={`memo-orphan-${sid}`} value={text} />
            </label>
          ))}
          {o.note && (
            <label className="memo-orphan-section">
              <span className="mono">edit_note</span>
              <textarea readOnly className="memo-orphan-text" data-testid="memo-orphan-note" value={o.note} />
            </label>
          )}
        </div>
      ))}

      {loading && !memo ? (
        <div className="desk-empty-inline">
          <Loader2 size={14} className="desk-spin" /> Loading memo…
        </div>
      ) : !memo ? (
        <div className="desk-empty-inline">No memo for this workspace yet.</div>
      ) : (
        <div className="memo-body">
          <div className="memo-title">{memo.title}</div>
          {memo.status === 'rejected' && memo.checker_reason && (
            <div className="desk-alert-banner desk-alert-warn">Checker rejected: {memo.checker_reason}</div>
          )}
          {memo.sections.map((s) => (
            <section key={s.id} className="memo-section" data-testid={`memo-section-${s.id}`}>
              <h4>
                {s.title}
                {editing && conflictSections.includes(s.id) && (
                  <span className="desk-status-pill status-submitted memo-conflict-pill" data-testid={`memo-conflict-${s.id}`}>
                    conflict
                  </span>
                )}
              </h4>
              {editing && role === 'maker' && editable && detailReady ? (
                <textarea
                  className={`memo-editor${conflictSections.includes(s.id) ? ' memo-editor-conflict' : ''}`}
                  aria-label={`Edit ${s.title}`}
                  disabled={busy !== null}
                  value={editBuffer[`${memo.id}:${s.id}`] ?? s.body}
                  onChange={(e) => {
                    const v = e.target.value;
                    setEditBuffer((prev) => ({ ...prev, [`${memo.id}:${s.id}`]: v }));
                  }}
                />
              ) : (
                <div className="memo-prose">{renderWithCitations(s.body, refs, setActiveRef, activeRef)}</div>
              )}
            </section>
          ))}

          {activeCitation && (
            <div className="memo-citation-card" data-testid="memo-citation-card">
              <div className="memo-citation-head">
                [{activeCitation.ref}] {activeCitation.citation}
                <button type="button" className="btn btn-xs" onClick={() => setActiveRef(null)}>
                  Close
                </button>
              </div>
              {activeCitation.doc_title && <div>{activeCitation.doc_title}</div>}
              {activeCitation.doc_number && <div className="mono">{activeCitation.doc_number}</div>}
              {activeCitation.status_note && <div className="desk-meta-note">{activeCitation.status_note}</div>}
              {activeCitation.url && (
                <a className="desk-source-link" href={activeCitation.url} target="_blank" rel="noopener noreferrer">
                  <ExternalLink size={10} /> Source
                </a>
              )}
            </div>
          )}

          {isMaker && editable && (
            <div className="memo-actions">
              {editing ? (
                <>
                  <input
                    className="k-input"
                    placeholder="Ghi chú chỉnh sửa (tuỳ chọn)"
                    disabled={busy !== null}
                    value={editNote}
                    onChange={(e) => setEditNote(e.target.value)}
                  />
                  <button type="button" className="btn btn-xs" disabled={busy !== null} onClick={() => void onSaveEdit()}>
                    <Save size={11} /> Lưu chỉnh sửa
                  </button>
                  <button type="button" className="btn btn-xs" onClick={() => setEditingId(null)}>
                    Đóng
                  </button>
                </>
              ) : (
                <>
                  <button type="button" className="btn btn-xs" onClick={startEdit}>
                    Chỉnh sửa
                  </button>
                  <button type="button" className="btn btn-xs" disabled={busy !== null} onClick={() => void onSubmit()}>
                    <Send size={11} /> Trình duyệt
                  </button>
                </>
              )}
            </div>
          )}

          {isChecker && memo.status === 'submitted' && (
            <div className="memo-actions">
              {ownDraft ? (
                <span className="desk-readonly-note">You edited this memo: another checker must review it.</span>
              ) : (
                <>
                  <button type="button" className="btn btn-xs" disabled={busy !== null} onClick={() => void onReview('approve')}>
                    Phê duyệt
                  </button>
                  <input
                    className="k-input"
                    placeholder="Lý do từ chối (bắt buộc)"
                    disabled={busy !== null}
                    value={rejectReason}
                    onChange={(e) => setRejectReason(e.target.value)}
                  />
                  <button
                    type="button"
                    className="btn btn-xs"
                    disabled={busy !== null || rejectReason.trim() === ''}
                    onClick={() => void onReview('reject')}
                  >
                    Từ chối
                  </button>
                </>
              )}
            </div>
          )}

          {revisions.length > 0 && (
            <div className="memo-timeline" data-testid="memo-timeline">
              {revisions
                .slice()
                .sort((a, b) => b.revision - a.revision)
                .map((r) => (
                  <div key={r.id} className="memo-timeline-row mono">
                    <span>rev {r.revision}</span>
                    <span>{r.editor_role}</span>
                    <span>{SOURCE_LABELS[r.source_kind] ?? r.source_kind}</span>
                    <span>{r.created_at.slice(0, 16).replace('T', ' ')}</span>
                    {r.edit_note && <span className="desk-meta-note">{r.edit_note}</span>}
                  </div>
                ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
