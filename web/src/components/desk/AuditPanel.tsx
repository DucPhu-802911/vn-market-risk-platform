import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDown, Download, RefreshCw } from 'lucide-react';
import {
  type AuditEventRow,
  type DeskSession,
  type ExportReceipt,
  type PolicySnapshotResponse,
  type PolicyVersionRow,
  formatRatioPct,
  parseDecimalRatio,
} from '../../types/desk';
import {
  DeskApiError,
  downloadExportFile,
  fetchAuditEvents,
  fetchPolicies,
  fetchPolicySnapshot,
} from '../../utils/deskApi';

import { fmtDate, plural } from '../../utils/display';
import { Button, Notice, Segmented, Skeleton, StateBlock, StatusLabel, Table } from '../ui';
import { Change, fmtStamp, shortId, words } from './parts';

export interface AuditPanelProps {
  workspaceId: string;
  session: DeskSession | null;
  refreshToken?: number;
  sessionExports?: ExportReceipt[];
  onPoliciesLoaded?: (policies: PolicyVersionRow[]) => void;
}

const DIFF_ROWS = 50;

type AuditSubTab = 'audit' | 'policies' | 'exports';

interface PolicyDiffRow {
  ticker: string;
  exchange: string;
  oldRatio: number | null;
  newRatio: number | null;
}

/** Ids are shortened and timestamps made readable; the full text is in the cell's tooltip. */
function showValue(value: unknown): string {
  if (value === null || value === undefined) return 'none';
  if (typeof value === 'object') return JSON.stringify(value);
  const text = String(value);
  if (/^[0-9a-f]{8}-[0-9a-f-]{27}$/i.test(text)) return shortId(text);
  if (/^\d{4}-\d{2}-\d{2}T/.test(text)) return fmtStamp(text);
  if (/^[0-9a-f]{32,}$/i.test(text)) return `${text.slice(0, 12)}…`;
  return /^\d{4}-\d{2}-\d{2}$/.test(text) ? fmtDate(text) : text.replace(/_/g, ' ');
}

function summarizeState(state: Record<string, unknown> | null): string {
  if (!state) return '—';
  const entries = Object.entries(state).slice(0, 3);
  return entries.length ? entries.map(([k, v]) => `${words(k).toLowerCase()} ${showValue(v)}`).join(', ') : '—';
}

const ROLES: Record<string, string> = { maker: 'Maker', checker: 'Checker', system: 'System', maintenance: 'Maintenance', visitor: 'Visitor' };
const SOURCES: Record<string, string> = { bootstrap: 'Starting policy', approved_batch: 'Approved batch', cloned_system: 'Copied from the system policy' };

/** The nightly run writes hundreds of identical events at once; they share one line until opened. */
function groupEvents(events: AuditEventRow[]): AuditEventRow[][] {
  const groups: AuditEventRow[][] = [];
  for (const ev of events) {
    const last = groups[groups.length - 1];
    const same = last && last[0].action === ev.action && last[0].created_at === ev.created_at && last[0].actor_id === ev.actor_id;
    if (same) last.push(ev);
    else groups.push([ev]);
  }
  return groups;
}

export const AuditPanel: React.FC<AuditPanelProps> = ({
  workspaceId,
  session,
  refreshToken = 0,
  sessionExports = [],
  onPoliciesLoaded,
}) => {
  const onPoliciesLoadedRef = useRef(onPoliciesLoaded);
  onPoliciesLoadedRef.current = onPoliciesLoaded;
  const prevWorkspaceRef = useRef<string>(workspaceId);
  const workspaceGenRef = useRef<string>(workspaceId);
  workspaceGenRef.current = workspaceId;
  const isMountedRef = useRef<boolean>(true);
  const loadGenRef = useRef<number>(0);
  const diffGenRef = useRef<number>(0);
  const downloadGenRef = useRef<number>(0);
  const [subTab, setSubTab] = useState<AuditSubTab>('audit');
  const [events, setEvents] = useState<AuditEventRow[]>([]);
  const [nextAuditCursor, setNextAuditCursor] = useState<string | null>(null);
  const [policies, setPolicies] = useState<PolicyVersionRow[]>([]);
  const [nextPolicyCursor, setNextPolicyCursor] = useState<string | null>(null);

  const [diffLoading, setDiffLoading] = useState<boolean>(false);
  const [diffTitle, setDiffTitle] = useState<string | null>(null);
  const [diffRows, setDiffRows] = useState<PolicyDiffRow[]>([]);
  const [snapshotCache, setSnapshotCache] = useState<Record<string, PolicySnapshotResponse>>({});

  const policiesRef = useRef<PolicyVersionRow[]>(policies);
  policiesRef.current = policies;
  const snapshotCacheRef = useRef<Record<string, PolicySnapshotResponse>>(snapshotCache);
  snapshotCacheRef.current = snapshotCache;

  const [loading, setLoading] = useState<boolean>(true);
  const [isStaleOffline, setIsStaleOffline] = useState<boolean>(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [downloadingKey, setDownloadingKey] = useState<string | null>(null);
  const [openGroup, setOpenGroup] = useState<string | null>(null);
  const [diffShown, setDiffShown] = useState<number>(DIFF_ROWS);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const isCurrentLoad = (reqWorkspaceId: string, reqGen: number): boolean =>
    isMountedRef.current &&
    reqWorkspaceId === workspaceGenRef.current &&
    reqGen === loadGenRef.current;

  const loadAuditAndPolicies = useCallback(async () => {
    if (!workspaceId) return;
    const reqWorkspaceId = workspaceId;
    const reqGen = ++loadGenRef.current;
    setLoading(true);
    try {
      const [auditPage, polPage] = await Promise.all([
        fetchAuditEvents(reqWorkspaceId, { limit: 100 }, session?.accessToken),
        fetchPolicies(reqWorkspaceId, { limit: 100 }, session?.accessToken),
      ]);
      if (!isCurrentLoad(reqWorkspaceId, reqGen)) return;
      setEvents(auditPage.items);
      setNextAuditCursor(auditPage.next_cursor);
      policiesRef.current = polPage.items;
      setPolicies(polPage.items);
      setNextPolicyCursor(polPage.next_cursor);
      onPoliciesLoadedRef.current?.(polPage.items);
      setIsStaleOffline(false);
      setErrorBanner(null);
    } catch (err) {
      if (!isCurrentLoad(reqWorkspaceId, reqGen)) return;
      const msg =
        err instanceof DeskApiError
          ? `The audit trail did not load (${err.status}): ${err.message}`
          : 'The audit trail did not load: the desk service is offline.';
      setErrorBanner(msg);
      setIsStaleOffline(true);
    } finally {
      if (isCurrentLoad(reqWorkspaceId, reqGen)) {
        setLoading(false);
      }
    }
  }, [workspaceId, session?.accessToken]);

  useEffect(() => {
    workspaceGenRef.current = workspaceId;
    if (prevWorkspaceRef.current !== workspaceId) {
      prevWorkspaceRef.current = workspaceId;
      loadGenRef.current += 1;
      diffGenRef.current += 1;
      downloadGenRef.current += 1;
      policiesRef.current = [];
      snapshotCacheRef.current = {};
      setEvents([]);
      setNextAuditCursor(null);
      setPolicies([]);
      setNextPolicyCursor(null);
      setDiffTitle(null);
      setDiffRows([]);
      setSnapshotCache({});
      setDiffLoading(false);
      setDownloadingKey(null);
      setErrorBanner(null);
      setIsStaleOffline(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    void loadAuditAndPolicies();
  }, [loadAuditAndPolicies, refreshToken]);

  const handleLoadMoreAudit = async () => {
    if (!workspaceId || !nextAuditCursor) return;
    const reqWorkspaceId = workspaceId;
    const reqGen = ++loadGenRef.current;
    const cursor = nextAuditCursor;
    setLoading(true);
    try {
      const page = await fetchAuditEvents(
        reqWorkspaceId,
        { cursor, limit: 100 },
        session?.accessToken
      );
      if (!isCurrentLoad(reqWorkspaceId, reqGen)) return;
      setEvents((prev) =>
        Array.from(new Map([...prev, ...page.items].map((ev) => [ev.event_id, ev])).values())
      );
      setNextAuditCursor(page.next_cursor);
      setIsStaleOffline(false);
    } catch (err) {
      if (!isCurrentLoad(reqWorkspaceId, reqGen)) return;
      setErrorBanner(err instanceof DeskApiError ? err.message : 'Failed to load next audit page.');
      setIsStaleOffline(true);
    } finally {
      if (isCurrentLoad(reqWorkspaceId, reqGen)) {
        setLoading(false);
      }
    }
  };

  const handleLoadMorePolicies = async () => {
    if (!workspaceId || !nextPolicyCursor) return;
    const reqWorkspaceId = workspaceId;
    const reqGen = ++loadGenRef.current;
    const cursor = nextPolicyCursor;
    setLoading(true);
    try {
      const page = await fetchPolicies(
        reqWorkspaceId,
        { cursor, limit: 100 },
        session?.accessToken
      );
      if (!isCurrentLoad(reqWorkspaceId, reqGen)) return;
      const merged = Array.from(
        new Map([...policiesRef.current, ...page.items].map((p) => [p.id, p])).values()
      );
      policiesRef.current = merged;
      setPolicies(merged);
      onPoliciesLoadedRef.current?.(merged);
      setNextPolicyCursor(page.next_cursor);
      setIsStaleOffline(false);
    } catch (err) {
      if (!isCurrentLoad(reqWorkspaceId, reqGen)) return;
      setErrorBanner(err instanceof DeskApiError ? err.message : 'Failed to load policy history.');
      setIsStaleOffline(true);
    } finally {
      if (isCurrentLoad(reqWorkspaceId, reqGen)) {
        setLoading(false);
      }
    }
  };

  const ensurePolicySnapshot = async (
    reqWorkspaceId: string,
    policyId: string,
    reqDiffGen: number
  ): Promise<PolicySnapshotResponse> => {
    const cached = snapshotCacheRef.current[policyId];
    if (cached && cached.version.workspace_id === reqWorkspaceId) return cached;
    const snap = await fetchPolicySnapshot(reqWorkspaceId, policyId, session?.accessToken);
    if (isMountedRef.current && reqWorkspaceId === workspaceGenRef.current &&
        reqDiffGen === diffGenRef.current) {
      snapshotCacheRef.current = { ...snapshotCacheRef.current, [policyId]: snap };
      setSnapshotCache((prev) => ({ ...prev, [policyId]: snap }));
    }
    return snap;
  };

  const handleDiffPolicy = async (policy: PolicyVersionRow) => {
    if (!workspaceId) return;
    const reqWorkspaceId = workspaceId;
    const reqDiffGen = ++diffGenRef.current;
    const isCurrentDiff = () =>
      isMountedRef.current &&
      reqWorkspaceId === workspaceGenRef.current &&
      reqDiffGen === diffGenRef.current;

    setDiffLoading(true);
    setDiffShown(DIFF_ROWS);
    setErrorBanner(null);
    try {
      const currentSnap = await ensurePolicySnapshot(reqWorkspaceId, policy.id, reqDiffGen);
      if (!isCurrentDiff()) return;
      if (!policy.parent_id) {
        setDiffTitle(`Policy v${policy.version}, ${plural(currentSnap.items.length, 'ticker')}`);
        setDiffRows(
          currentSnap.items.map((item) => ({
            ticker: item.ticker,
            exchange: item.exchange,
            oldRatio: null,
            newRatio: parseDecimalRatio(item.ratio_pct),
          }))
        );
        return;
      }

      const parentSnap = await ensurePolicySnapshot(reqWorkspaceId, policy.parent_id, reqDiffGen);
      if (!isCurrentDiff()) return;
      const oldMap = new Map(
        parentSnap.items.map((it) => [it.ticker, { exchange: it.exchange, ratio: parseDecimalRatio(it.ratio_pct) }])
      );
      const newMap = new Map(
        currentSnap.items.map((it) => [it.ticker, { exchange: it.exchange, ratio: parseDecimalRatio(it.ratio_pct) }])
      );
      const allTickers = Array.from(new Set([...oldMap.keys(), ...newMap.keys()])).sort();
      const changes: PolicyDiffRow[] = [];
      for (const tk of allTickers) {
        const oldEntry = oldMap.get(tk);
        const newEntry = newMap.get(tk);
        const oldR = oldEntry ? oldEntry.ratio : null;
        const newR = newEntry ? newEntry.ratio : null;
        if (oldR !== newR) {
          changes.push({
            ticker: tk,
            exchange: newEntry?.exchange ?? oldEntry?.exchange ?? '—',
            oldRatio: oldR,
            newRatio: newR,
          });
        }
      }
      setDiffTitle(`Policy v${policy.version} compared with v${parentSnap.version.version}, ${plural(changes.length, 'change')}`);
      setDiffRows(changes);
    } catch (err) {
      if (!isCurrentDiff()) return;
      setErrorBanner(
        err instanceof DeskApiError ? err.message : 'Unable to load policy snapshot diff.'
      );
    } finally {
      if (isCurrentDiff()) {
        setDiffLoading(false);
      }
    }
  };

  const handleDownload = async (exportId: string, filename: string) => {
    if (!workspaceId) return;
    const reqWorkspaceId = workspaceId;
    const reqDownloadGen = ++downloadGenRef.current;
    const isCurrentDownload = () =>
      isMountedRef.current &&
      reqWorkspaceId === workspaceGenRef.current &&
      reqDownloadGen === downloadGenRef.current;

    const key = `${exportId}:${filename}`;
    setDownloadingKey(key);
    setErrorBanner(null);
    try {
      await downloadExportFile(reqWorkspaceId, exportId, filename, session?.accessToken);
    } catch (err) {
      if (!isCurrentDownload()) return;
      setErrorBanner(
        err instanceof DeskApiError ? err.message : `Failed to download ${filename}.`
      );
    } finally {
      if (isCurrentDownload()) {
        setDownloadingKey(null);
      }
    }
  };

  const policiesById = useMemo(
    () => new Map(policies.map((p) => [p.id, p])),
    [policies]
  );

  const eventRow = (ev: AuditEventRow, count = 1) => (
    <tr key={ev.event_id}>
      <td className="desk-time" title={ev.created_at}>{fmtStamp(ev.created_at)}</td>
      <td title={ev.action}><b>{words(ev.action)}</b></td>
      <td>
        {count > 1 ? (
          <Button variant="link" aria-expanded={false} onClick={() => setOpenGroup(ev.event_id)}>{count} events, show all</Button>
        ) : (
          <span title={ev.entity_id}>{words(ev.entity_type)} {shortId(ev.entity_id)}</span>
        )}
      </td>
      <td className="mid-w" title={ev.actor_id}>{ROLES[ev.actor_role] ?? ev.actor_role}</td>
      <td className="desk-long mid-w">{ev.reason ? ev.reason : <span className="muted">—</span>}</td>
      <td className="desk-long mid-w muted" title={count > 1 ? undefined : JSON.stringify(ev.after_state)}>{count > 1 ? 'Same change for each' : summarizeState(ev.after_state)}</td>
    </tr>
  );

  return (
    <div className="desk-section">
      <div className="desk-bar">
        <Segmented<AuditSubTab>
          label="Audit view"
          value={subTab}
          onChange={setSubTab}
          options={[
            { value: 'audit', label: 'Audit log' },
            { value: 'policies', label: `Policy history (${policies.length})` },
            { value: 'exports', label: `Exports (${sessionExports.length})` },
          ]}
        />
        <div className="desk-buttons">
          {isStaleOffline && <span data-testid="audit-stale-badge"><StatusLabel tone="warn">STALE · OFFLINE</StatusLabel></span>}
          <Button variant="ghost" size="s" icon={<RefreshCw size={16} />} disabled={loading} onClick={() => void loadAuditAndPolicies()}>Refresh</Button>
        </div>
      </div>

      {errorBanner && (events.length > 0 || policies.length > 0) && (
        <div className="desk-messages"><Notice tone="warn" title={isStaleOffline ? 'Showing the last loaded data.' : undefined}>{errorBanner}</Notice></div>
      )}

      {subTab === 'audit' && (
        events.length === 0 ? (
          loading ? <Skeleton rows={6} label="Loading the audit trail" />
          : errorBanner ? <StateBlock kind="error" title="The audit trail did not load" onRetry={() => void loadAuditAndPolicies()}>{errorBanner}</StateBlock>
          : <StateBlock kind="empty" title="No events yet">Decisions, approvals, exports and nightly changes appear here.</StateBlock>
        ) : (
          <>
            <Table data-testid="audit-log-table">
              <thead>
                <tr><th>Time (Vietnam)</th><th>Action</th><th>Item</th><th className="mid-w">By</th><th className="mid-w">Reason</th><th className="mid-w">New state</th></tr>
              </thead>
              <tbody>
                {groupEvents(events).map((group) =>
                  group.length > 1 && openGroup !== group[0].event_id ? eventRow(group[0], group.length) : group.map((ev) => eventRow(ev))
                )}
              </tbody>
            </Table>
            <div className="desk-more">
              <span className="muted">{plural(events.length, 'event')} loaded, newest first. Events are never changed or deleted.</span>
              {nextAuditCursor && (
                <Button variant="link" busy={loading} iconEnd={<ArrowDown size={18} />} onClick={() => void handleLoadMoreAudit()}>Load more</Button>
              )}
            </div>
          </>
        )
      )}

      {subTab === 'policies' && (
        policies.length === 0 ? (
          <StateBlock kind="empty" title="No policy versions" />
        ) : (
          <>
            <Table data-testid="policy-history-table">
              <thead>
                <tr><th>Version</th><th>Source</th><th>Data date</th><th>Approved (Vietnam)</th><th>Batch</th><th><span className="sr-only">Compare</span></th></tr>
              </thead>
              <tbody>
                {policies.map((pol) => {
                  const parentPol = pol.parent_id ? policiesById.get(pol.parent_id) : null;
                  return (
                    <tr key={pol.id}>
                      <td><b>v{pol.version}</b></td>
                      <td title={pol.source_kind}>{SOURCES[pol.source_kind] ?? pol.source_kind}</td>
                      <td className="nowrap">{fmtDate(pol.as_of)}</td>
                      <td className="nowrap" title={pol.approved_at}>{fmtStamp(pol.approved_at)}</td>
                      <td title={pol.batch_id ?? undefined}>{pol.batch_id ? shortId(pol.batch_id) : <span className="muted">None</span>}</td>
                      <td className="num">
                        <Button size="s" disabled={diffLoading} onClick={() => void handleDiffPolicy(pol)}>
                          {parentPol ? `Diff vs v${parentPol.version}` : 'View ratios'}
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
            {nextPolicyCursor && (
              <div className="desk-more">
                <Button variant="link" busy={loading} iconEnd={<ArrowDown size={18} />} onClick={() => void handleLoadMorePolicies()}>Load more versions</Button>
              </div>
            )}
            {diffLoading && <Skeleton rows={3} label="Loading the policy ratios" />}
            {diffTitle && !diffLoading && (
              <div data-testid="policy-diff-table">
                <h3 className="desk-sub">{diffTitle}</h3>
                {diffRows.length === 0 ? (
                  <StateBlock kind="empty" title="Every ratio is the same" />
                ) : (
                  <Table>
                    <thead><tr><th>Ticker</th><th>Ratio</th></tr></thead>
                    <tbody>
                      {diffRows.slice(0, diffShown).map((d) => (
                        <tr key={d.ticker}>
                          <td><span className="ticker">{d.ticker}</span> <span className="exchange">{d.exchange}</span></td>
                          <td>{d.oldRatio === null && d.newRatio !== null ? formatRatioPct(d.newRatio) : <Change from={d.oldRatio} to={d.newRatio} />}</td>
                        </tr>
                      ))}
                    </tbody>
                  </Table>
                )}
                {diffRows.length > diffShown && (
                  <div className="desk-more">
                    <span className="muted">{diffShown} of {diffRows.length} shown</span>
                    <Button variant="link" iconEnd={<ArrowDown size={18} />} onClick={() => setDiffShown((n) => n + 200)}>Show more</Button>
                  </div>
                )}
              </div>
            )}
          </>
        )
      )}

      {subTab === 'exports' && (
        <div data-testid="audit-exports-view">
          {sessionExports.length === 0 ? (
            <StateBlock kind="empty" title="No exports in this session">
              Export the call list from Call List, or an approved policy from its batch on the Risk Desk.
            </StateBlock>
          ) : (
            sessionExports.map((exp) => (
              <div key={exp.export_id} className="desk-receipt">
                <div className="desk-bar">
                  <strong title={exp.schema_version}>
                    {exp.package_kind === 'approved_batch' ? 'Approved policy and call list' : 'Call list'}, Policy v{exp.policy_version ?? '?'}
                    {exp.historical_policy && <> <StatusLabel tone="warn">Older policy</StatusLabel></>}
                  </strong>
                  <span className="muted" title={exp.created_at}>{fmtStamp(exp.created_at)}</span>
                </div>
                <Table>
                  <thead><tr><th>File</th><th className="num">Bytes</th><th>SHA-256</th><th><span className="sr-only">Download</span></th></tr></thead>
                  <tbody>
                    {exp.files.map((fname) => {
                      const mf = exp.manifest?.files?.find((f) => f.filename === fname);
                      return (
                        <tr key={fname}>
                          <td><b>{fname}</b></td>
                          <td className="num">{mf ? mf.byte_count.toLocaleString('en-US') : '—'}</td>
                          <td className="desk-hash">{mf?.sha256 ?? '—'}</td>
                          <td className="num">
                            <Button size="s" icon={<Download size={15} />} aria-label={`Download ${fname}`} disabled={downloadingKey === `${exp.export_id}:${fname}`} onClick={() => void handleDownload(exp.export_id, fname)}>Download</Button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </Table>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
};
