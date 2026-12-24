import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Layout, Layouts, Responsive } from 'react-grid-layout';
import { DeskLogin, type DeskPhase } from '../components/DeskLogin';
import { SCREEN_TITLES } from '../components/nav';
import { ProposalsPanel } from '../components/desk/ProposalsPanel';
import { CallListPanel } from '../components/desk/CallListPanel';
import { AuditPanel } from '../components/desk/AuditPanel';
import { MemoPanel } from '../components/desk/MemoPanel';
import { MlstPanel } from '../components/desk/MlstPanel';
import { Notice, PageHeader, Panel, Skeleton, StateBlock } from '../components/ui';
import type { MarginabilityBundle } from '../types/market';
import type {
  DeskFunctionCode,
  DeskPanelId,
  DeskSession,
  ExportReceipt,
  PolicyVersionRow,
} from '../types/desk';
import { fetchDeskSession } from '../utils/deskApi';
import { markDeskOverviewDirty } from '../utils/deskOverview';
import { fmtDate } from '../utils/display';
import { PHONE, useMediaQuery } from '../utils/useMediaQuery';

/** Wide enough for the review pane beside the list; same width as in styles/screens/desk.css. */
const PANE_FITS = '(min-width: 1360px)';

const BREAKPOINTS = { lg: 960, md: 0 };
const COLS = { lg: 16, md: 10 };
const ROW_PX = 4;
/** Saved layouts count rows of 40px. */
const ROWS_PER_UNIT = 10;
const GAP = 16;

export const DESK_LAYOUT_STORAGE_KEY = 'vn_desk_layout_v2';
/** Pre-MEMO/MLST layout key: ignored (it has no slots for the new panels) and removed on first save. */
export const LEGACY_DESK_LAYOUT_STORAGE_KEY = 'vn_desk_layout_v1';

// Module-scoped tracker matching TodayRiskView so view re-mounts do not clobber persisted layouts.
let lastAppliedDeskResetSignal = 0;

export const DEFAULT_DESK_LAYOUTS: Layouts = {
  lg: [
    { i: 'proposals', x: 0, y: 0, w: 16, h: 12, minW: 6, minH: 6 },
    { i: 'calls', x: 0, y: 12, w: 9, h: 11, minW: 5, minH: 6 },
    { i: 'audit', x: 9, y: 12, w: 7, h: 11, minW: 5, minH: 6 },
    { i: 'memo', x: 0, y: 23, w: 9, h: 14, minW: 5, minH: 6 },
    { i: 'mlst', x: 9, y: 23, w: 7, h: 14, minW: 5, minH: 6 },
  ],
  md: [
    { i: 'proposals', x: 0, y: 0, w: 10, h: 12, minW: 5, minH: 6 },
    { i: 'calls', x: 0, y: 12, w: 10, h: 10, minW: 5, minH: 6 },
    { i: 'audit', x: 0, y: 22, w: 10, h: 10, minW: 5, minH: 6 },
    { i: 'memo', x: 0, y: 32, w: 10, h: 14, minW: 5, minH: 6 },
    { i: 'mlst', x: 0, y: 46, w: 10, h: 14, minW: 5, minH: 6 },
  ],
  sm: [
    { i: 'proposals', x: 0, y: 0, w: 6, h: 12, minW: 4, minH: 6 },
    { i: 'calls', x: 0, y: 12, w: 6, h: 10, minW: 4, minH: 6 },
    { i: 'audit', x: 0, y: 22, w: 6, h: 10, minW: 4, minH: 6 },
    { i: 'memo', x: 0, y: 32, w: 6, h: 14, minW: 4, minH: 6 },
    { i: 'mlst', x: 0, y: 46, w: 6, h: 14, minW: 4, minH: 6 },
  ],
  xs: [
    { i: 'proposals', x: 0, y: 0, w: 4, h: 12, minW: 4, minH: 6 },
    { i: 'calls', x: 0, y: 12, w: 4, h: 10, minW: 4, minH: 6 },
    { i: 'audit', x: 0, y: 22, w: 4, h: 10, minW: 4, minH: 6 },
    { i: 'memo', x: 0, y: 32, w: 4, h: 14, minW: 4, minH: 6 },
    { i: 'mlst', x: 0, y: 46, w: 4, h: 14, minW: 4, minH: 6 },
  ],
};

const DESK_PANEL_IDS = ['proposals', 'calls', 'audit', 'memo', 'mlst'];

/** A saved layout is used only if every breakpoint it has places all five panels. */
export function loadDeskLayouts(storage: Pick<Storage, 'getItem'> | null): Layouts {
  try {
    const saved = storage?.getItem(DESK_LAYOUT_STORAGE_KEY);
    if (!saved) return DEFAULT_DESK_LAYOUTS;
    const parsed = JSON.parse(saved) as Layouts;
    const ok =
      parsed &&
      typeof parsed === 'object' &&
      Object.values(parsed).every(
        (items) => Array.isArray(items) && DESK_PANEL_IDS.every((id) => items.some((it) => it && it.i === id))
      );
    return ok ? parsed : DEFAULT_DESK_LAYOUTS;
  } catch {
    return DEFAULT_DESK_LAYOUTS;
  }
}

function fnToPanelId(activePanel: DeskFunctionCode): DeskPanelId {
  if (activePanel === 'CALL') return 'calls';
  if (activePanel === 'AUDIT') return 'audit';
  if (activePanel === 'MEMO') return 'memo';
  if (activePanel === 'MLST') return 'mlst';
  return 'proposals';
}

export interface DeskWorkspaceViewProps {
  activePanel: DeskFunctionCode;
  gridLocked: boolean;
  resetSignal: number;
  onSelectTicker: (ticker: string) => void;
  marginability?: MarginabilityBundle | null;
  secTickers?: ReadonlySet<string>;
  /** Ticker clicked on Today's Risk; the desk should open its proposal. */
  focusTicker?: string | null;
  /** Tells the shell who is signed in. */
  onSessionPublished?: (session: DeskSession | null) => void;
}

export const DeskWorkspaceView: React.FC<DeskWorkspaceViewProps> = ({
  activePanel,
  gridLocked,
  resetSignal,
  onSelectTicker,
  marginability = null,
  secTickers,
  focusTicker = null,
  onSessionPublished,
}) => {
  const [layouts, setLayouts] = useState<Layouts>(() => {
    try {
      return loadDeskLayouts(localStorage);
    } catch {
      return DEFAULT_DESK_LAYOUTS;
    }
  });

  const phone = useMediaQuery(PHONE);
  const paneFits = useMediaQuery(PANE_FITS);
  const editing = !gridLocked && !phone;
  const lead = fnToPanelId(activePanel);

  const [grid, setGrid] = useState<HTMLDivElement | null>(null);
  const [width, setWidth] = useState<number>(0);
  useLayoutEffect(() => {
    if (!grid) return;
    const measure = () => grid.clientWidth > 0 && setWidth(grid.clientWidth);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(grid);
    return () => ro.disconnect();
  }, [grid]);
  const bp = width >= BREAKPOINTS.lg ? 'lg' : 'md';

  // The lead panel is as tall as its content.
  const [leadCell, setLeadCell] = useState<HTMLDivElement | null>(null);
  const [leadPx, setLeadPx] = useState<number>(600);
  useLayoutEffect(() => {
    if (!leadCell) return;
    const measure = () => leadCell.offsetHeight > 0 && setLeadPx(leadCell.offsetHeight);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(leadCell);
    return () => ro.disconnect();
  }, [leadCell]);
  const leadRows = Math.ceil(leadPx / ROW_PX);

  const shownLayouts = useMemo<Layouts>(() => {
    const place = (list: Layout[], cols: number): Layout[] =>
      list.map((it) =>
        it.i === lead
          ? { i: it.i, x: 0, y: 0, w: cols, h: leadRows, static: true }
          : { ...it, y: leadRows + it.y * ROWS_PER_UNIT, h: it.h * ROWS_PER_UNIT, minH: (it.minH ?? 6) * ROWS_PER_UNIT }
      );
    return {
      lg: place(layouts.lg ?? DEFAULT_DESK_LAYOUTS.lg, COLS.lg),
      md: place(layouts.md ?? DEFAULT_DESK_LAYOUTS.md, COLS.md),
    };
  }, [layouts, lead, leadRows]);

  // Apply grid reset ONLY when the user explicitly triggers resetSignal
  useEffect(() => {
    if (resetSignal === lastAppliedDeskResetSignal) return;
    lastAppliedDeskResetSignal = resetSignal;
    setLayouts(DEFAULT_DESK_LAYOUTS);
    setMaximizedId(null);
    try {
      localStorage.setItem(DESK_LAYOUT_STORAGE_KEY, JSON.stringify(DEFAULT_DESK_LAYOUTS));
    } catch {
      // ignore
    }
  }, [resetSignal]);

  const [maximizedId, setMaximizedId] = useState<string | null>(null);
  const [session, setSession] = useState<DeskSession | null>(null);
  const [refreshToken, setRefreshToken] = useState<number>(0);
  const [callRefreshToken, setCallRefreshToken] = useState<number>(0);
  const [auditRefreshToken, setAuditRefreshToken] = useState<number>(0);
  /** Goes up when the list of a new policy arrives: proposals, memo and audit changed with it. */
  const [recomputedToken, setRecomputedToken] = useState<number>(0);
  const [sessionRetrySignal, setSessionRetrySignal] = useState<number>(0);
  const [rotationNotice, setRotationNotice] = useState<string | null>(null);
  const [sessionExports, setSessionExports] = useState<ExportReceipt[]>([]);
  const [proposalsAsOf, setProposalsAsOf] = useState<string | null>(null);
  const [policies, setPolicies] = useState<PolicyVersionRow[]>([]);
  const [phase, setPhase] = useState<{ name: DeskPhase; message?: string }>({ name: 'loading' });
  const [accountSlot, setAccountSlot] = useState<HTMLDivElement | null>(null);
  const [policyIdByBatchId, setPolicyIdByBatchId] = useState<Record<string, string>>({});
  const [callMeta, setCallMeta] = useState<{
    snapshotId: string | null;
    policyId: string | null;
    policyVersion: number | null;
    status: 'ready' | 'recomputing';
    asOf: string | null;
  }>({
    snapshotId: null,
    policyId: null,
    policyVersion: null,
    status: 'ready',
    asOf: null,
  });

  const callStatusRef = useRef(callMeta.status);
  useEffect(() => {
    if (callStatusRef.current === 'recomputing' && callMeta.status === 'ready' && callMeta.snapshotId) {
      markDeskOverviewDirty();
      setRecomputedToken((n) => n + 1);
    }
    callStatusRef.current = callMeta.status;
  }, [callMeta.status, callMeta.snapshotId]);

  useEffect(() => {
    if (session) onSessionPublished?.(session);
  }, [session, onSessionPublished]);

  /** Runs only after a drag or resize; the lead panel's own place stays as it was. */
  const storeGrid = (list: Layout[]) => {
    const before = layouts[bp] ?? DEFAULT_DESK_LAYOUTS[bp];
    const next: Layouts = {
      ...layouts,
      [bp]: before.map((old) => {
        const it = list.find((l) => l.i === old.i);
        if (!it || old.i === lead) return old;
        return { ...old, x: it.x, w: it.w, y: Math.max(0, it.y - leadRows) / ROWS_PER_UNIT, h: it.h / ROWS_PER_UNIT };
      }),
    };
    setLayouts(next);
    try {
      localStorage.setItem(DESK_LAYOUT_STORAGE_KEY, JSON.stringify(next));
      localStorage.removeItem(LEGACY_DESK_LAYOUT_STORAGE_KEY);
    } catch {
      // storage blocked
    }
  };

  const toggleMaximize = useCallback((id: string) => {
    setMaximizedId((prev) => (prev === id ? null : id));
  }, []);

  const handleSessionChange = useCallback((next: DeskSession | null) => {
    setSession((prev) => {
      if (prev && next && prev.workspaceId !== next.workspaceId) {
        setSessionExports([]);
        setPolicyIdByBatchId({});
        setPolicies([]);
        setCallMeta({
          snapshotId: null,
          policyId: next.currentPolicyId,
          policyVersion: null,
          status: 'ready',
          asOf: null,
        });
        setRotationNotice(
          `The demo workspace rotated to generation ${next.generation ?? '?'}. Unsaved drafts and selections were cleared.`
        );
      }
      return next;
    });
    setRefreshToken((n) => n + 1);
  }, []);

  const handlePhase = useCallback((name: DeskPhase, message?: string) => setPhase({ name, message }), []);

  // Decisions, batches and memos leave the call list as it is; only an approval changes it.
  const handleDataChanged = useCallback(() => {
    markDeskOverviewDirty();
    setAuditRefreshToken((n) => n + 1);
  }, []);

  const handleBatchApproved = useCallback(
    (info: { batchId: string; policyId: string | null; policyVersion: number | null }) => {
      markDeskOverviewDirty();
      if (info.policyId) {
        setPolicyIdByBatchId((prev) => ({ ...prev, [info.batchId]: info.policyId! }));
      }
      setCallMeta((prev) => ({
        snapshotId: null,
        policyId: info.policyId ?? prev.policyId,
        policyVersion: info.policyVersion ?? prev.policyVersion,
        status: 'recomputing',
        asOf: prev.asOf,
      }));
      // Immediately cancel any in-flight pre-approval /calls read before proposals reload completes.
      setCallRefreshToken((n) => n + 1);
      setAuditRefreshToken((n) => n + 1);
    },
    []
  );

  const handlePoliciesLoaded = useCallback((loaded: PolicyVersionRow[]) => {
    setPolicies(loaded);
    setPolicyIdByBatchId((prev) => {
      const next = { ...prev };
      for (const p of loaded) {
        if (p.batch_id) next[p.batch_id] = p.id;
      }
      return next;
    });
  }, []);

  const handleWorkspaceRetired = useCallback(
    async (activeWorkspaceId: string | null) => {
      try {
        const refreshed = await fetchDeskSession(session?.accessToken ?? null);
        const nextSession: DeskSession = {
          accessToken: session?.accessToken ?? null,
          refreshToken: session?.refreshToken ?? null,
          expiresAt: session?.expiresAt ?? null,
          actor: refreshed.actor,
          role: refreshed.role,
          workspaceId: refreshed.workspace_id || activeWorkspaceId || '',
          generation: refreshed.generation,
          currentPolicyId: refreshed.current_policy_id,
          demoLogin: refreshed.demo_login,
        };
        setSession(nextSession);
        setSessionExports([]);
        setPolicyIdByBatchId({});
        setPolicies([]);
        setCallMeta({
          snapshotId: null,
          policyId: nextSession.currentPolicyId,
          policyVersion: null,
          status: 'ready',
          asOf: null,
        });
        setRotationNotice(
          `The demo workspace rotated to generation ${nextSession.generation ?? '?'}. Unsaved drafts and selections were cleared.`
        );
        setRefreshToken((n) => n + 1);
      } catch {
        setRotationNotice(
          'This demo workspace was reset. Reload the page to open the new one.'
        );
      }
    },
    [session?.accessToken, session?.refreshToken, session?.expiresAt]
  );

  const handleExportRegistered = useCallback((receipt: ExportReceipt) => {
    markDeskOverviewDirty();
    setSessionExports((prev) => {
      const exists = prev.some((e) => e.export_id === receipt.export_id);
      return exists ? prev : [receipt, ...prev];
    });
  }, []);

  const workspaceId = session?.workspaceId ?? '';

  const panels: { id: DeskPanelId; title: string; info: string; content: React.ReactNode }[] = [
    {
      id: 'proposals',
      title: 'Margin proposals',
      info: 'Ratio changes proposed by the nightly run. The maker decides each one, and a checker approves them in a batch.',
      content: (
        <ProposalsPanel
          workspaceId={workspaceId}
          session={session}
          refreshToken={refreshToken + recomputedToken}
          latestCallSnapshotId={callMeta.snapshotId}
          latestCallPolicyId={callMeta.policyId}
          latestCallStatus={callMeta.status}
          policyIdByBatchId={policyIdByBatchId}
          policies={policies}
          secTickers={secTickers}
          focusTicker={focusTicker}
          onDateLoaded={setProposalsAsOf}
          autoOpen={lead === 'proposals' && paneFits}
          onSelectTicker={onSelectTicker}
          onDataChanged={handleDataChanged}
          onBatchApproved={handleBatchApproved}
          onWorkspaceRetired={(activeId) => void handleWorkspaceRetired(activeId)}
          onExportRegistered={handleExportRegistered}
        />
      ),
    },
    {
      id: 'calls',
      title: 'Accounts to call',
      info: 'Accounts of the simulated loan book under the approved policy, largest shortfall first.',
      content: (
        <CallListPanel
          workspaceId={workspaceId}
          session={session}
          refreshToken={refreshToken + callRefreshToken}
          awaitingVersion={callMeta.status === 'recomputing' ? callMeta.policyVersion : null}
          onSnapshotLoaded={setCallMeta}
          onExportRegistered={handleExportRegistered}
          onWorkspaceRetired={(activeId) => void handleWorkspaceRetired(activeId)}
        />
      ),
    },
    {
      id: 'audit',
      title: 'Changes and approvals',
      info: 'Every action on the desk. The database only adds rows here; it never changes or deletes them.',
      content: (
        <AuditPanel
          workspaceId={workspaceId}
          session={session}
          refreshToken={refreshToken + auditRefreshToken + recomputedToken}
          sessionExports={sessionExports}
          onPoliciesLoaded={handlePoliciesLoaded}
        />
      ),
    },
    {
      id: 'memo',
      title: 'Daily memo',
      info: 'One memo per session. Every figure is checked against the data, and rules are cited.',
      content: (
        <MemoPanel
          workspaceId={workspaceId}
          session={session}
          refreshToken={refreshToken + recomputedToken}
          proposalsAsOf={proposalsAsOf}
          callsAsOf={callMeta.asOf}
          onDataChanged={handleDataChanged}
          onWorkspaceRetired={(activeId) => void handleWorkspaceRetired(activeId)}
        />
      ),
    },
    {
      id: 'mlst',
      title: 'Marginability model',
      info: 'How well the model predicts which stocks lose margin eligibility, compared with simple rules.',
      content: <MlstPanel marginability={marginability} onSelectTicker={onSelectTicker} secTickers={secTickers} />,
    },
  ];

  const policy = policies.reduce<PolicyVersionRow | null>((max, p) => (!max || p.version > max.version ? p : max), null);

  return (
    <div className="screen desk" data-testid="desk-workspace-view" data-phone={phone || undefined}>
      <PageHeader
        title={SCREEN_TITLES[activePanel]}
        actions={workspaceId && policy && lead !== 'mlst' ? <span>Policy v{policy.version} · {fmtDate(policy.as_of)}</span> : undefined}
      />

      <DeskLogin
        onSession={handleSessionChange}
        session={session}
        retrySignal={sessionRetrySignal}
        onPhase={handlePhase}
        accountSlot={accountSlot}
        signInLast={lead !== 'proposals' && lead !== 'memo'}
      />

      {rotationNotice && <div className="desk-messages"><Notice tone="warn">{rotationNotice}</Notice></div>}
      {editing && workspaceId && (
        <div className="desk-messages">
          <Notice tone="info" title="Editing the layout.">
            Drag the panels under “Also on the desk” by their handles, or pull their lower right corner. Changes are saved in this browser.
          </Notice>
        </div>
      )}

      {!workspaceId && (
        <div className="desk-gate" data-lead={lead}>
          <div className="panel">
            {phase.name === 'offline' ? (
              <StateBlock kind="error" title="Desk workflow backend unavailable" onRetry={() => setSessionRetrySignal((n) => n + 1)}>
                Proposals, calls, memos and the audit trail cannot be read or changed right now. {phase.message}
              </StateBlock>
            ) : phase.name === 'waking' ? (
              <StateBlock kind="waiting" title="The desk service is starting">
                It sleeps when nobody uses it. This takes up to a minute, then the desk opens by itself.
              </StateBlock>
            ) : (
              <Skeleton rows={6} label="Opening the desk" />
            )}
          </div>
          {phase.name === 'offline' && marginability && (
            // Reads only the dashboard bundle, so it stays available while the desk service is down.
            <div data-panel-id="mlst" data-testid="desk-offline-mlst">
              <Panel
                id="mlst"
                title="Marginability model"
                level="supporting"
                meta={`Data to ${fmtDate(marginability.as_of)}`}
                autoHeight
                isMaximized={maximizedId === 'mlst'}
                onToggleMaximize={toggleMaximize}
              >
                <MlstPanel marginability={marginability} onSelectTicker={onSelectTicker} secTickers={secTickers} />
              </Panel>
            </div>
          )}
        </div>
      )}

      {workspaceId && (
        <div ref={setGrid} className={editing ? 'is-editing' : undefined}>
          {width > 0 && (
            <Responsive
              width={width}
              layouts={shownLayouts}
              breakpoint={bp}
              breakpoints={BREAKPOINTS}
              cols={COLS}
              rowHeight={ROW_PX}
              margin={[GAP, 0]}
              containerPadding={[0, 0]}
              useCSSTransforms={false}
              isDraggable={editing}
              isResizable={editing}
              draggableHandle=".panel-drag-handle"
              onDragStop={storeGrid}
              onResizeStop={storeGrid}
            >
              {panels.map((p) => {
                const isLead = p.id === lead;
                const maximized = maximizedId === p.id;
                return (
                  // Every panel stays mounted when another entry leads, so drafts and loaded rows survive.
                  <div key={p.id} data-panel-id={p.id} data-focused-panel={isLead ? 'true' : 'false'} className="desk-cell">
                    <div ref={isLead ? setLeadCell : undefined} className="desk-fit">
                      <Panel
                        id={p.id}
                        title={p.title}
                        level="supporting"
                        info={p.info}
                        autoHeight={isLead}
                        editing={editing && !isLead}
                        isMaximized={maximized}
                        onToggleMaximize={toggleMaximize}
                      >
                        {p.content}
                      </Panel>
                      {maximized && <div className="panel-placeholder panel">Open in full view. Press Esc to return.</div>}
                      {isLead && <div ref={setAccountSlot} />}
                      {isLead && !phone && <h2 className="desk-also">Also on the desk</h2>}
                    </div>
                  </div>
                );
              })}
            </Responsive>
          )}
        </div>
      )}
    </div>
  );
};
