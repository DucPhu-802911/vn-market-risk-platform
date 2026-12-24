import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDown, ArrowRight, Download, RefreshCw } from 'lucide-react';
import {
  type CallPageResponse,
  type CallRow,
  type CallStatus,
  type DeskSession,
  type ExportReceipt,
  formatLtvExact,
} from '../../types/desk';
import {
  DeskApiError,
  downloadExportFile,
  fetchCalls,
  generateIdempotencyKey,
  registerCallExport,
} from '../../utils/deskApi';
import { mergeCallRows } from '../../utils/deskState';
import { fmtDate, plural } from '../../utils/display';
import { Button, Notice, Skeleton, StateBlock, StatusLabel, Table, Term, Tone } from '../ui';
import { shortId, words } from './parts';

export interface CallListPanelProps {
  workspaceId: string;
  session: DeskSession | null;
  refreshToken?: number;
  /** Version just approved: its list is on the way, whatever the last answer was. */
  awaitingVersion?: number | null;
  onSnapshotLoaded?: (info: {
    snapshotId: string | null;
    policyId: string | null;
    policyVersion: number | null;
    status: 'ready' | 'recomputing';
    asOf: string | null;
  }) => void;
  onExportRegistered?: (receipt: ExportReceipt) => void;
  onWorkspaceRetired?: (activeWorkspaceId: string | null) => void;
}

const FIRST_ROWS = 15;
const MORE_ROWS = 50;

const CALL_STATUS: Record<CallStatus, { tone: Tone; label: string }> = {
  OK: { tone: 'ok', label: 'OK' },
  MARGIN_CALL: { tone: 'warn', label: 'Margin call' },
  FORCE_SELL: { tone: 'danger', label: 'Force sell' },
  DATA_MISSING: { tone: 'neutral', label: 'Missing prices' },
};

/** What the server divided the loan by. The status follows this figure. */
const BASIS: Record<string, { label: string; tip: string }> = {
  approved_collateral: {
    label: 'loan ÷ approved lending value',
    tip: 'Approved lending value is the market value of each holding times its approved margin ratio. The status follows this LTV.',
  },
  market_collateral: {
    label: 'loan ÷ market value',
    tip: 'Market value of all holdings, before any margin ratio. The status follows this LTV.',
  },
};

const DATA_MODES: Record<string, string> = {
  full_market_live: 'Real prices and volumes',
  eod_close_proxy: 'Closing prices, volume estimated',
};

const statusCounts = (c: Partial<Record<CallStatus, number>>): string =>
  (['FORCE_SELL', 'MARGIN_CALL', 'DATA_MISSING', 'OK'] as const)
    .filter((s) => s !== 'DATA_MISSING' || c[s])
    .map((s) => `${(c[s] ?? 0).toLocaleString('en-US')} ${s === 'OK' ? 'OK' : CALL_STATUS[s].label.toLowerCase()}`)
    .join(', ');

/** `one session at the daily price limit (HOSE −7%, HNX −10%)`, from the figures the list was made with. */
const stressText = (page: CallPageResponse | null): string | null => {
  const drops = Object.entries(page?.stress_drop_pct ?? {}).filter(([ex]) => ex === 'HOSE' || ex === 'HNX');
  if (!page?.stress_sessions || drops.length === 0) return null;
  const sessions = page.stress_sessions === 1 ? 'one session' : `${page.stress_sessions} sessions in a row`;
  return `${sessions} at the daily price limit (${drops.map(([ex, pct]) => `${ex} −${pct}%`).join(', ')})`;
};

const vnd = (n: number): string => Math.round(n).toLocaleString('en-US');

/** Loan above the approved lending value. Separate from the call status, which follows the LTV. */
const overLimit = (row: CallRow): number => Math.max(0, row.loan_vnd - row.approved_collateral_now_vnd);
const OVER_TIP = 'Loan minus approved lending value (market value times the approved margin ratio of each holding, plus cash). It does not trigger a call by itself.';

const Ltv: React.FC<{ value: number | null }> = ({ value }) => (
  <span title={value === null ? undefined : `Exact ratio ${formatLtvExact(value)}`}>
    {value === null || !Number.isFinite(value) ? '—' : `${(value * 100).toFixed(1)}%`}
  </span>
);

const Arrow = () => <ArrowRight size={16} strokeWidth={1.8} aria-label="to" className="desk-arrow" />;

function statusSeverityRank(row: CallRow): number {
  if (row.status_stress === 'FORCE_SELL' || row.status_now === 'FORCE_SELL') return 0;
  if (row.status_stress === 'MARGIN_CALL' || row.status_now === 'MARGIN_CALL') return 1;
  return 2;
}

export const CallListPanel: React.FC<CallListPanelProps> = ({
  workspaceId,
  session,
  refreshToken = 0,
  awaitingVersion = null,
  onSnapshotLoaded,
  onExportRegistered,
  onWorkspaceRetired,
}) => {
  const [callPage, setCallPage] = useState<CallPageResponse | null>(null);
  const [rows, setRows] = useState<CallRow[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [exporting, setExporting] = useState<boolean>(false);
  const [downloadingFile, setDownloadingFile] = useState<string | null>(null);
  const [isStaleOffline, setIsStaleOffline] = useState<boolean>(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [shown, setShown] = useState<number>(FIRST_ROWS);
  const [latestCallExport, setLatestCallExport] = useState<ExportReceipt | null>(null);

  const idemKeyRef = useRef<Map<string, string>>(new Map());
  const onSnapshotLoadedRef = useRef(onSnapshotLoaded);
  onSnapshotLoadedRef.current = onSnapshotLoaded;
  const callPageRef = useRef<CallPageResponse | null>(callPage);
  callPageRef.current = callPage;
  const rowsRef = useRef<CallRow[]>(rows);
  rowsRef.current = rows;
  const prevWorkspaceRef = useRef<string>(workspaceId);
  const workspaceGenRef = useRef<string>(workspaceId);
  const requestGenRef = useRef<number>(0);
  const abortControllerRef = useRef<AbortController | null>(null);

  const loadCalls = useCallback(
    async (opts?: { append?: boolean; cursor?: string | null }) => {
      if (!workspaceId) return;
      abortControllerRef.current?.abort();
      const controller = new AbortController();
      abortControllerRef.current = controller;
      const reqGen = ++requestGenRef.current;
      const reqWorkspaceId = workspaceId;

      if (!opts?.append) setLoading(true);
      try {
        const data = await fetchCalls(
          reqWorkspaceId,
          { cursor: opts?.cursor ?? null, limit: 100 },
          session?.accessToken,
          controller.signal
        );
        if (
          controller.signal.aborted ||
          reqGen !== requestGenRef.current ||
          reqWorkspaceId !== workspaceGenRef.current ||
          data.workspace_id !== reqWorkspaceId
        ) {
          return;
        }
        let mergedRows: CallRow[];
        try {
          mergedRows = mergeCallRows(
            callPageRef.current,
            rowsRef.current,
            data,
            Boolean(opts?.append)
          );
        } catch (mergeErr) {
          if (reqGen !== requestGenRef.current || reqWorkspaceId !== workspaceGenRef.current) {
            return;
          }
          setErrorBanner(
            mergeErr instanceof Error
              ? mergeErr.message
              : 'Call snapshot changed while paging. Refresh to load the current policy.'
          );
          return;
        }
        setCallPage(data);
        setRows(mergedRows);
        setIsStaleOffline(false);
        setErrorBanner(null);
        onSnapshotLoadedRef.current?.({
          snapshotId: data.snapshot_id,
          policyId: data.policy_id,
          policyVersion: data.policy_version,
          status: data.status,
          asOf: data.as_of,
        });
      } catch (err) {
        if (
          controller.signal.aborted ||
          reqGen !== requestGenRef.current ||
          reqWorkspaceId !== workspaceGenRef.current
        ) {
          return;
        }
        const msg =
          err instanceof DeskApiError
            ? `The call list did not load (${err.status}): ${err.message}`
            : 'The call list did not load: the desk service is offline.';
        setErrorBanner(msg);
        setIsStaleOffline(true);
      } finally {
        if (reqGen === requestGenRef.current && reqWorkspaceId === workspaceGenRef.current) {
          setLoading(false);
        }
      }
    },
    [workspaceId, session?.accessToken]
  );

  useEffect(() => {
    workspaceGenRef.current = workspaceId;
    if (prevWorkspaceRef.current !== workspaceId) {
      prevWorkspaceRef.current = workspaceId;
      requestGenRef.current += 1;
      abortControllerRef.current?.abort();
      abortControllerRef.current = null;
      callPageRef.current = null;
      rowsRef.current = [];
      setLatestCallExport(null);
      setCallPage(null);
      setRows([]);
      setShown(FIRST_ROWS);
      setErrorBanner(null);
      setIsStaleOffline(false);
      idemKeyRef.current.clear();
    }
  }, [workspaceId]);

  useEffect(() => {
    return () => {
      requestGenRef.current += 1;
      abortControllerRef.current?.abort();
      abortControllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    void loadCalls();
  }, [loadCalls, refreshToken]);

  // Poll gently until the list of the new policy is there. A failed check does not stop the next one.
  const isRecomputing = callPage?.status === 'recomputing' || awaitingVersion !== null;
  useEffect(() => {
    if (!isRecomputing) return;
    const timer = window.setInterval(() => {
      void loadCalls();
    }, 5000);
    return () => window.clearInterval(timer);
  }, [isRecomputing, loadCalls]);

  const { pricedRows, missingRows } = useMemo(() => {
    const ok: CallRow[] = [];
    const missing: CallRow[] = [];
    for (const r of rows) {
      if (r.data_quality === 'DATA_MISSING' || r.status_stress === 'DATA_MISSING') {
        missing.push(r);
      } else {
        ok.push(r);
      }
    }
    ok.sort((a, b) => {
      if (b.shortfall_vnd !== a.shortfall_vnd) return b.shortfall_vnd - a.shortfall_vnd;
      const rankDiff = statusSeverityRank(a) - statusSeverityRank(b);
      if (rankDiff !== 0) return rankDiff;
      return a.account_id.localeCompare(b.account_id);
    });
    missing.sort((a, b) => a.account_id.localeCompare(b.account_id));
    return { pricedRows: ok, missingRows: missing };
  }, [rows]);

  const handleExportCallList = async () => {
    if (!callPage || callPage.status !== 'ready' || !callPage.snapshot_id || isStaleOffline) return;
    const fp = `call-export:${workspaceId}:${callPage.snapshot_id}`;
    const existing = idemKeyRef.current.get(fp);
    const idemKey = existing ?? generateIdempotencyKey();
    idemKeyRef.current.set(fp, idemKey);

    setExporting(true);
    setErrorBanner(null);
    try {
      const receipt = await registerCallExport(
        workspaceId,
        callPage.snapshot_id,
        session?.accessToken ?? null,
        idemKey
      );
      idemKeyRef.current.delete(fp);
      setLatestCallExport(receipt);
      onExportRegistered?.(receipt);
    } catch (err) {
      if (err instanceof DeskApiError) {
        if (err.status === 409 && err.code === 'workspace_retired') {
          onWorkspaceRetired?.(err.activeWorkspaceId);
          return;
        }
        setErrorBanner(`The export failed (${err.status}): ${err.message}`);
      } else {
        setErrorBanner('The export failed.');
      }
    } finally {
      setExporting(false);
    }
  };

  const handleDownloadFile = async (exportId: string, filename: string) => {
    setDownloadingFile(filename);
    setErrorBanner(null);
    try {
      await downloadExportFile(workspaceId, exportId, filename, session?.accessToken);
    } catch (err) {
      setErrorBanner(
        err instanceof DeskApiError ? err.message : `Failed to download ${filename}.`
      );
    } finally {
      setDownloadingFile(null);
    }
  };

  const basis = callPage?.ltv_basis ? BASIS[callPage.ltv_basis] ?? { label: words(callPage.ltv_basis).toLowerCase(), tip: 'As reported by the desk service.' } : null;
  const onMarket = callPage?.ltv_basis === 'market_collateral';
  const overCount = pricedRows.filter((r) => overLimit(r) > 0).length;
  const allLoaded = !callPage?.next_cursor;
  const counts = callPage?.status_counts;
  const limits = callPage?.call_ltv_pct && callPage.force_sell_ltv_pct
    ? ` Margin call from ${callPage.call_ltv_pct}%, force sell from ${callPage.force_sell_ltv_pct}%.`
    : '';
  const stress = stressText(callPage);
  const loadMore = () => {
    if (shown + MORE_ROWS > pricedRows.length && callPage?.next_cursor) void loadCalls({ append: true, cursor: callPage.next_cursor });
    setShown((n) => n + MORE_ROWS);
  };

  return (
    <div className="desk-section">
      <div className="desk-bar">
        <div className="desk-bar-facts">
          <span>{callPage?.synthetic === false ? 'Loan book' : 'Synthetic book (simulated accounts)'}</span>
          <span data-testid="call-policy-version">{callPage?.policy_version ? `Policy v${callPage.policy_version}` : 'Approved policy'}</span>
          {callPage?.as_of && <span>Prices {fmtDate(callPage.as_of)}</span>}
          {basis && <span>LTV is <Term tip={basis.tip + limits}>{basis.label}</Term></span>}
          {!isRecomputing && (['now', 'stress'] as const).map((when) => counts?.[when] && (
            <span key={when} data-testid={`calls-count-${when}`}>
              {when === 'now' ? 'Now' : stress ? <Term tip={`Every stock falls by ${stress}.`}>After the stress</Term> : 'After the stress'}: {statusCounts(counts[when])}
            </span>
          ))}
          {!isRecomputing && pricedRows.length > 0 && (
            <span data-testid="calls-over-limit">
              <Term tip={OVER_TIP}>Over approved limit</Term>: <b>{overCount.toLocaleString('en-US')}</b> of {allLoaded ? '' : 'the first '}{plural(pricedRows.length, 'account')}
            </span>
          )}
          {callPage?.data_mode && <span className="muted">{DATA_MODES[callPage.data_mode] ?? words(callPage.data_mode)}</span>}
        </div>
        <div className="desk-buttons">
          {isStaleOffline && <span data-testid="calls-stale-badge"><StatusLabel tone="warn">STALE · OFFLINE</StatusLabel></span>}
          <Button variant="ghost" size="s" icon={<RefreshCw size={16} />} disabled={loading || exporting} onClick={() => void loadCalls()}>Refresh</Button>
          <Button
            size="s"
            icon={<Download size={16} />}
            busy={exporting}
            disabled={loading || isRecomputing || isStaleOffline || !callPage?.snapshot_id}
            onClick={() => void handleExportCallList()}
            title="Needs no checker approval. The file names the approved policy it was made with."
          >
            Export call list
          </Button>
        </div>
      </div>

      {!isRecomputing && stress && (
        <p className="desk-sub-note" data-testid="calls-stress-note">
          <b>The stress</b> is {stress}. This list has its own simulated book: the shares were fixed when it was made and cover both exchanges.
          The Stress Test page builds another one from the Scorecard stocks each day, so its loans and call counts are different.
        </p>
      )}

      {errorBanner && callPage && (
        <div className="desk-messages"><Notice tone="warn" title={isStaleOffline ? 'Showing the last loaded data.' : undefined}>{errorBanner}</Notice></div>
      )}

      {latestCallExport && (
        <div className="desk-receipt" data-testid="call-export-receipt">
          <div className="desk-bar">
            <strong>Call list exported, Policy v{latestCallExport.policy_version ?? '?'}</strong>
            <div className="desk-buttons">
              {latestCallExport.files.map((fname) => (
                <Button key={fname} size="s" icon={<Download size={15} />} disabled={downloadingFile === fname} onClick={() => void handleDownloadFile(latestCallExport.export_id, fname)}>
                  {fname}
                </Button>
              ))}
            </div>
          </div>
          {Array.isArray(latestCallExport.manifest?.files) && (
            <ul className="desk-hashes">
              {latestCallExport.manifest.files.map((f) => (
                <li key={f.filename} title={f.sha256}>{f.filename}, {f.byte_count.toLocaleString('en-US')} bytes, SHA-256 {f.sha256.slice(0, 16)}…</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {isRecomputing ? (
        <div data-testid="call-recomputing-banner">
          <StateBlock kind="waiting" title={`Recomputing the call list for Policy v${awaitingVersion ?? callPage?.policy_version ?? '?'}`}>
            {callPage?.job_status === 'failed'
              ? 'The last attempt failed. It is tried again within the hour; the page keeps checking.'
              : 'This usually takes about three minutes. The new list opens here by itself, with new proposals and a new memo draft.'}{' '}
            Rows of the previous policy are hidden until then.
            {callPage?.job_id && <span className="muted"> Job {callPage.job_status ?? 'queued'}, {shortId(callPage.job_id)}.</span>}
          </StateBlock>
        </div>
      ) : !callPage ? (
        errorBanner
          ? <StateBlock kind="error" title="The call list did not load" onRetry={() => void loadCalls()}>{errorBanner}</StateBlock>
          : <Skeleton rows={6} label="Loading the call list" />
      ) : (
        <>
          {pricedRows.length === 0 ? (
            <StateBlock kind="empty" title="No accounts to call">No account of this book needs a call under the approved policy.</StateBlock>
          ) : (
            <Table data-testid="calls-table" className="table desk-calls">
              <thead>
                <tr>
                  <th>Account</th>
                  <th className="num mid-w">Loan (VND)</th>
                  <th className="num wide">{onMarket ? 'Market value (VND)' : 'Lending value now → stress (VND)'}</th>
                  <th>LTV now → stress</th>
                  {!onMarket && <th className="mid-w">Market LTV</th>}
                  <th>Status now → stress</th>
                  <th className="num">Shortfall (VND)</th>
                  {onMarket && <th className="num mid-w"><Term tip={OVER_TIP}>Over approved limit (VND)</Term></th>}
                </tr>
              </thead>
              <tbody>
                {pricedRows.slice(0, shown).map((row) => (
                  <tr key={row.account_id}>
                    <td className="mono nowrap"><b>{row.account_id}</b>{row.newly_crossing && <span className="desk-new">New</span>}</td>
                    <td className="num mid-w">{vnd(row.loan_vnd)}</td>
                    <td className="num wide">
                      {onMarket ? vnd(row.market_collateral_now_vnd) : <>{vnd(row.approved_collateral_now_vnd)}<Arrow />{vnd(row.approved_collateral_stress_vnd)}</>}
                    </td>
                    <td className="desk-pair">
                      {row.zero_capacity && !onMarket ? (
                        <span title="Every holding has an approved ratio of 0%, so there is nothing to divide by">No lending value</span>
                      ) : (
                        <><Ltv value={row.ltv_now} /><Arrow /><b><Ltv value={row.ltv_stress} /></b></>
                      )}
                    </td>
                    {!onMarket && <td className="mid-w desk-pair"><Ltv value={row.market_ltv_now} /><Arrow /><Ltv value={row.market_ltv_stress} /></td>}
                    <td className="desk-pair">
                      <StatusLabel tone={CALL_STATUS[row.status_now]?.tone ?? 'neutral'}>{CALL_STATUS[row.status_now]?.label ?? row.status_now}</StatusLabel>
                      <Arrow />
                      <StatusLabel tone={CALL_STATUS[row.status_stress]?.tone ?? 'neutral'}>{CALL_STATUS[row.status_stress]?.label ?? row.status_stress}</StatusLabel>
                    </td>
                    <td className="num"><b>{vnd(row.shortfall_vnd)}</b></td>
                    {onMarket && <td className="num mid-w">{overLimit(row) > 0 ? vnd(overLimit(row)) : <span className="muted">Within limit</span>}</td>}
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
          <div className="desk-more">
            {pricedRows.length > 0 && (
              <span className="muted">
                {Math.min(shown, pricedRows.length).toLocaleString('en-US')} of {plural(callPage.total_rows, 'account')} shown, largest shortfall first
              </span>
            )}
            {(pricedRows.length > shown || callPage.next_cursor) && (
              <Button variant="link" busy={loading} iconEnd={<ArrowDown size={18} />} onClick={loadMore}>Load more</Button>
            )}
          </div>

          {missingRows.length > 0 && (
            <div data-testid="calls-data-missing-group">
              <h3 className="desk-sub">Missing prices (DATA_MISSING), {plural(missingRows.length, 'account')}</h3>
              <p className="desk-sub-note">These accounts are not counted as OK. Missing prices are never filled in.</p>
              <Table>
                <thead><tr><th>Account</th><th className="num">Loan (VND)</th><th>Tickers without a price</th></tr></thead>
                <tbody>
                  {missingRows.map((row) => (
                    <tr key={row.account_id}>
                      <td className="mono"><b>{row.account_id}</b></td>
                      <td className="num">{vnd(row.loan_vnd)}</td>
                      <td>{row.missing_tickers.join(', ') || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            </div>
          )}
        </>
      )}
    </div>
  );
};
