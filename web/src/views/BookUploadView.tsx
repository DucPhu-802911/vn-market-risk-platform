import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Download,
  FileSpreadsheet,
  Lock,
  Play,
  ShieldAlert,
  Upload,
} from 'lucide-react';
import { DashboardBundle, RiskTier } from '../types/market';
import {
  analyzeLoanBook,
  API_BASE_URL,
  BookAnalysisResponse,
  BookValidationRowError,
  probeApiHealth,
  wakeApi,
} from '../utils/apiEngine';
import {
  BOOK_TEMPLATE_CSV,
  buildSafeCsv,
  downloadCsvFile,
} from '../utils/csvSafety';
import { fmtInt, fmtNum } from '../utils/format';
import { TierBadge } from '../components/TickerBadges';

interface BookUploadViewProps {
  bundle: DashboardBundle;
  onSelectTicker: (ticker: string) => void;
}

const MAX_FILE_BYTES = 5 * 1024 * 1024;

function fmtBnVnd(vnd: number): string {
  return `${fmtNum(vnd / 1e9, 2)}B`;
}

function fmtMnVnd(vnd: number): string {
  return `${fmtNum(vnd / 1e6, 1)}M`;
}

export const BookUploadView: React.FC<BookUploadViewProps> = ({ bundle, onSelectTicker }) => {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [apiReady, setApiReady] = useState<'checking' | 'live' | 'offline' | 'static'>('checking');
  const [busy, setBusy] = useState<boolean>(false);
  const [fileName, setFileName] = useState<string | null>(null);
  const [result, setResult] = useState<BookAnalysisResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [rowErrors, setRowErrors] = useState<BookValidationRowError[]>([]);
  const [errorCount, setErrorCount] = useState<number>(0);
  const [exportErr, setExportErr] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'FORCE_SELL' | 'MARGIN_CALL' | 'OK'>('ALL');
  const [searchAcc, setSearchAcc] = useState<string>('');

  useEffect(() => {
    let alive = true;
    probeApiHealth().then((h) => {
      if (!alive) return;
      if (h) {
        setApiReady('live');
      } else if (!API_BASE_URL) {
        setApiReady('static');
      } else {
        setApiReady('offline');
        wakeApi().then((w) => {
          if (alive && w) setApiReady('live');
        });
      }
    });
    return () => {
      alive = false;
    };
  }, []);

  const runAnalysis = async (csvText: string, label: string) => {
    setBusy(true);
    setErrorMsg(null);
    setRowErrors([]);
    setErrorCount(0);
    setExportErr(null);
    setFileName(label);
    const res = await analyzeLoanBook(csvText);
    setBusy(false);
    if (!res.ok) {
      setResult(null);
      setErrorMsg(res.error);
      setRowErrors(res.rowErrors ?? []);
      setErrorCount(res.errorCount ?? (res.rowErrors?.length ?? 0));
      return;
    }
    setApiReady('live');
    setResult(res.data);
  };

  const handleFileSelected = async (file: File | null) => {
    if (!file) return;
    if (file.size > MAX_FILE_BYTES) {
      setResult(null);
      setErrorMsg('File exceeds the 5 MB upload limit.');
      setRowErrors([{ row: 0, field: 'file', message: `File size ${(file.size / (1024 * 1024)).toFixed(2)} MB > 5.00 MB limit.` }]);
      setErrorCount(1);
      return;
    }
    const text = await file.text();
    await runAnalysis(text, file.name);
  };

  const handleDownloadTemplate = () => {
    setExportErr(null);
    try {
      downloadCsvFile('vn_margin_book_template.csv', BOOK_TEMPLATE_CSV);
    } catch (err) {
      setExportErr(err instanceof Error ? err.message : 'Template download failed.');
    }
  };

  const handleExportResults = () => {
    if (!result) return;
    setExportErr(null);
    try {
      const headers = [
        'account_id',
        'positions_count',
        'top_ticker',
        'equity_collateral_vnd',
        'cash_vnd',
        'collateral_vnd',
        'haircut_collateral_vnd',
        'loan_vnd',
        'ltv_pct',
        'status',
        'haircut_breach',
        'excess_margin_vnd',
      ];
      const stringCols = new Set([0, 2, 9]);
      const rows = result.accounts.map((a) => [
        a.account_id,
        a.positions_count,
        a.top_ticker,
        a.equity_collateral_vnd,
        a.cash_vnd,
        a.collateral_vnd,
        a.haircut_collateral_vnd,
        a.loan_vnd,
        a.ltv_pct,
        a.status,
        a.haircut_breach,
        a.excess_margin_vnd,
      ]);
      const csv = buildSafeCsv(headers, rows, stringCols);
      downloadCsvFile(`loan_book_risk_${result.as_of_date ?? bundle.meta.as_of_date}.csv`, csv);
    } catch (err) {
      setExportErr(err instanceof Error ? err.message : 'CSV export blocked.');
    }
  };

  const filteredAccounts = useMemo(() => {
    if (!result) return [];
    const q = searchAcc.trim().toUpperCase();
    return result.accounts.filter((a) => {
      if (statusFilter !== 'ALL' && a.status !== statusFilter) return false;
      if (q && !a.account_id.toUpperCase().includes(q) && !a.top_ticker.toUpperCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [result, statusFilter, searchAcc]);

  return (
    <div className="view-container">
      <div className="view-header-bar">
        <div className="view-title-group">
          <span className="view-title">Real Margin Loan Book Analyzer</span>
          <span className="view-code-badge">BOOK</span>
          <span className="view-subtitle">
            Upload broker CSV · Haircut-adjusted collateral, LTV, concentration &amp; 3-scenario stress engine
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <span className={`tag-pill ${apiReady === 'live' ? 'pass' : 'fail'}`}>
            {apiReady === 'live'
              ? 'API: Live (/api/book/analyze)'
              : apiReady === 'checking'
                ? 'API: Probing…'
                : apiReady === 'static'
                  ? 'API: Static (unavailable)'
                  : 'API: Offline / Waking'}
          </span>
        </div>
      </div>

      {/* Mandatory Privacy / Non-Storage Notice */}
      <div
        className="honest-note"
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          border: '1px solid var(--panel-border)',
          borderRadius: 3,
          padding: '8px 10px',
        }}
      >
        <Lock size={13} style={{ flexShrink: 0 }} />
        <span>
          <strong>Privacy notice — file is never stored:</strong> Uploaded CSV books are processed strictly in
          memory (RAM) by <code>POST /api/book/analyze</code>, never written to disk, never saved to any database,
          and never logged. Caps: 5 MB / 20,000 rows. Exports reject spreadsheet formula-injection prefixes.
        </span>
      </div>

      {/* Upload Controls Panel */}
      <div className="panel">
        <div className="panel-header">
          <span className="panel-title">Upload Margin Loan Book CSV</span>
          <span className="panel-meta">
            Columns: account_id, ticker, quantity, loan_vnd [, cash_vnd] · EOD {bundle.meta.as_of_date}
          </span>
        </div>
        <div style={{ padding: 12, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
          <input
            ref={fileInputRef}
            type="file"
            accept=".csv,text/csv"
            style={{ display: 'none' }}
            onChange={(e) => {
              const f = e.target.files?.[0] ?? null;
              void handleFileSelected(f);
              e.target.value = '';
            }}
          />
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload size={12} /> {busy ? 'Analyzing…' : 'Upload CSV File'}
          </button>
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => void runAnalysis(BOOK_TEMPLATE_CSV, 'synthetic_template.csv')}
          >
            <Play size={12} /> Run Synthetic Sample (5 Accounts)
          </button>
          <button type="button" className="btn" onClick={handleDownloadTemplate}>
            <FileSpreadsheet size={12} /> Download CSV Template
          </button>
          {result && (
            <button type="button" className="btn" onClick={handleExportResults}>
              <Download size={12} /> Export Results CSV
            </button>
          )}
          {fileName && (
            <span className="mono" style={{ fontSize: 11, color: 'var(--text-secondary)', marginLeft: 4 }}>
              Loaded: {fileName}
            </span>
          )}
        </div>
        {exportErr && (
          <div style={{ padding: '0 12px 10px', color: 'var(--neg)', fontSize: 11.5 }}>
            {exportErr}
          </div>
        )}
      </div>

      {/* Validation / API Errors */}
      {errorMsg && (
        <div className="panel" style={{ borderColor: 'var(--neg)' }}>
          <div className="panel-header">
            <span className="panel-title" style={{ color: 'var(--neg)', display: 'flex', alignItems: 'center', gap: 6 }}>
              <AlertTriangle size={13} /> {errorMsg}
            </span>
            {errorCount > 0 && <span className="panel-meta">{fmtInt(errorCount)} error(s)</span>}
          </div>
          {rowErrors.length > 0 && (
            <div className="panel-body">
              <table className="k-table">
                <thead>
                  <tr>
                    <th className="right">CSV Row</th>
                    <th>Field</th>
                    <th>Validation Error</th>
                  </tr>
                </thead>
                <tbody>
                  {rowErrors.map((e, i) => (
                    <tr key={`${e.row}-${e.field}-${i}`}>
                      <td className="right mono">{e.row}</td>
                      <td className="mono" style={{ fontWeight: 600 }}>{e.field}</td>
                      <td className="num-neg">{e.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Analysis Output */}
      {result && (
        <>
          <div className="kpi-strip">
            <div className="kpi-card">
              <span className="kpi-label">Accounts / Positions</span>
              <span className="kpi-value">{fmtInt(result.summary.total_accounts)}</span>
              <span className="kpi-sub">{fmtInt(result.summary.total_rows)} CSV rows analyzed</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Total Collateral (Eq + Cash)</span>
              <span className="kpi-value">{fmtBnVnd(result.summary.total_collateral_vnd)}</span>
              <span className="kpi-sub">
                Haircut-adj: {fmtBnVnd(result.summary.total_haircut_collateral_vnd)} · Cash {fmtBnVnd(result.summary.total_cash_vnd)}
              </span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Total Margin Loan / Avg LTV</span>
              <span className="kpi-value">{fmtBnVnd(result.summary.total_loan_vnd)}</span>
              <span className="kpi-sub">
                Book LTV {fmtNum(result.summary.avg_ltv_pct, 2)}% (Call {result.summary.call_threshold_ltv_pct}% / Force {result.summary.force_sell_threshold_ltv_pct}%)
              </span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Actionable Accounts</span>
              <span
                className={`kpi-value ${
                  result.summary.force_sell_accounts > 0 || result.summary.margin_call_accounts > 0
                    ? 'num-neg'
                    : 'num-pos'
                }`}
              >
                {fmtInt(result.summary.force_sell_accounts)} FS / {fmtInt(result.summary.margin_call_accounts)} Call
              </span>
              <span className="kpi-sub">
                {fmtInt(result.summary.ok_accounts)} OK · {fmtInt(result.summary.haircut_breach_accounts)} over tier haircut cap
              </span>
            </div>
          </div>

          {/* 3 Canonical Stress Scenarios (reused from existing risk/stress_test.py engine) */}
          <div className="panel">
            <div className="panel-header">
              <span className="panel-title">Canonical 3-Scenario Stress Test (Uploaded Book)</span>
              <span className="panel-meta">Reuses core exchange-aware stress engine</span>
            </div>
            <div className="panel-body">
              <table className="k-table">
                <thead>
                  <tr>
                    <th>Scenario</th>
                    <th className="right">Shock</th>
                    <th className="right">Floor Lock</th>
                    <th className="right">Accounts Called</th>
                    <th className="right">Force-Sell</th>
                    <th className="right">Stressed Avg LTV</th>
                    <th className="right">Locked Collateral</th>
                    <th className="right">Est. Shortfall</th>
                  </tr>
                </thead>
                <tbody>
                  {result.scenarios.map((sc) => (
                    <tr key={sc.id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{sc.name}</div>
                        <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>{sc.target_sector}</div>
                      </td>
                      <td className="right mono num-neg">{fmtNum(sc.shock_pct, 1)}%</td>
                      <td className="right mono">{sc.floor_lock_days}d</td>
                      <td className={`right mono ${sc.accounts_called > 0 ? 'num-neg' : ''}`}>
                        {fmtInt(sc.accounts_called)}
                      </td>
                      <td className={`right mono ${sc.accounts_force_sell > 0 ? 'num-neg' : ''}`}>
                        {fmtInt(sc.accounts_force_sell)}
                      </td>
                      <td className="right mono">
                        {sc.stressed_avg_ltv_pct != null ? `${fmtNum(sc.stressed_avg_ltv_pct, 2)}%` : '—'}
                      </td>
                      <td className="right mono">{fmtNum(sc.locked_collateral_bn_vnd, 2)}B</td>
                      <td className={`right mono ${sc.shortfall_bn_vnd > 0 ? 'num-neg' : 'num-pos'}`}>
                        {fmtNum(sc.shortfall_bn_vnd, 2)}B
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Concentration & Tier Breakdown */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(360px, 1fr))', gap: 8 }}>
            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">Collateral Concentration by Ticker</span>
                <span className="panel-meta">
                  Top 1: {fmtNum(result.concentration.top_1_ticker_pct, 1)}% · Top 5: {fmtNum(result.concentration.top_5_tickers_pct, 1)}% · HHI {fmtInt(result.concentration.hhi_ticker)}
                </span>
              </div>
              <div className="panel-body">
                <table className="k-table">
                  <thead>
                    <tr>
                      <th>Ticker</th>
                      <th className="center">Tier</th>
                      <th className="right">Margin %</th>
                      <th className="right">Accts</th>
                      <th className="right">Market Val</th>
                      <th className="right">Haircut Val</th>
                      <th className="right">Share</th>
                      <th className="right">DTL</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.concentration.by_ticker.slice(0, 15).map((r) => (
                      <tr key={r.ticker} className="clickable" onClick={() => onSelectTicker(r.ticker)}>
                        <td className="mono" style={{ fontWeight: 700 }}>{r.ticker}</td>
                        <td className="center"><TierBadge tier={r.risk_tier as RiskTier} /></td>
                        <td className="right mono">{r.suggested_margin_ratio}%</td>
                        <td className="right mono">{fmtInt(r.accounts_holding)}</td>
                        <td className="right mono">{fmtMnVnd(r.market_value_vnd)}</td>
                        <td className="right mono">{fmtMnVnd(r.haircut_value_vnd)}</td>
                        <td className="right mono">{fmtNum(r.share_of_collateral_pct, 1)}%</td>
                        <td className="right mono">{r.days_to_liquidate != null ? `${fmtNum(r.days_to_liquidate, 2)}d` : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="panel">
              <div className="panel-header">
                <span className="panel-title">Sector &amp; Tier Concentration</span>
                <span className="panel-meta">
                  Top-1 Acc Loan: {fmtNum(result.concentration.top_1_account_loan_pct, 1)}% · Top-5: {fmtNum(result.concentration.top_5_accounts_loan_pct, 1)}%
                </span>
              </div>
              <div className="panel-body">
                <table className="k-table">
                  <thead>
                    <tr>
                      <th>Sector</th>
                      <th className="right">Market Val</th>
                      <th className="right">Attr. Loan</th>
                      <th className="right">Share</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.concentration.by_sector.map((s) => (
                      <tr key={s.sector}>
                        <td style={{ fontWeight: 600 }}>{s.sector}</td>
                        <td className="right mono">{fmtMnVnd(s.market_value_vnd)}</td>
                        <td className="right mono">{fmtMnVnd(s.attributed_loan_vnd)}</td>
                        <td className="right mono">{fmtNum(s.share_of_collateral_pct, 1)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div style={{ borderTop: '1px solid var(--panel-border-subtle)', marginTop: 8, paddingTop: 6 }}>
                  <table className="k-table">
                    <thead>
                      <tr>
                        <th>Risk Tier</th>
                        <th className="right">Positions</th>
                        <th className="right">Market Val</th>
                        <th className="right">Haircut Val</th>
                        <th className="right">Share</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.concentration.by_tier.map((t) => (
                        <tr key={t.tier}>
                          <td><TierBadge tier={t.tier as RiskTier} /></td>
                          <td className="right mono">{fmtInt(t.positions)}</td>
                          <td className="right mono">{fmtMnVnd(t.market_value_vnd)}</td>
                          <td className="right mono">{fmtMnVnd(t.haircut_value_vnd)}</td>
                          <td className="right mono">{fmtNum(t.share_of_collateral_pct, 1)}%</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </div>

          {/* Per-Account Table */}
          <div className="panel">
            <div className="panel-header">
              <span className="panel-title">Per-Account Margin Status ({fmtInt(filteredAccounts.length)})</span>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <input
                  type="text"
                  className="k-input"
                  style={{ height: 21, fontSize: 11, width: 150 }}
                  placeholder="Filter account or ticker…"
                  value={searchAcc}
                  onChange={(e) => setSearchAcc(e.target.value)}
                />
                <select
                  className="k-select"
                  style={{ height: 21, fontSize: 10.5 }}
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value as 'ALL' | 'FORCE_SELL' | 'MARGIN_CALL' | 'OK')}
                >
                  <option value="ALL">All Statuses</option>
                  <option value="FORCE_SELL">Force-Sell</option>
                  <option value="MARGIN_CALL">Margin Call</option>
                  <option value="OK">OK</option>
                </select>
              </div>
            </div>
            <div className="panel-body">
              <table className="k-table">
                <thead>
                  <tr>
                    <th>Account ID</th>
                    <th className="right">Pos</th>
                    <th>Top Ticker</th>
                    <th className="right">Collateral</th>
                    <th className="right">Cash</th>
                    <th className="right">Haircut Val</th>
                    <th className="right">Loan</th>
                    <th className="right">LTV %</th>
                    <th className="right">Excess Margin</th>
                    <th className="center">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredAccounts.slice(0, 500).map((a) => (
                    <tr key={a.account_id}>
                      <td className="mono" style={{ fontWeight: 600 }}>{a.account_id}</td>
                      <td className="right mono">{a.positions_count}</td>
                      <td
                        className="mono clickable"
                        style={{ fontWeight: 600 }}
                        onClick={() => onSelectTicker(a.top_ticker)}
                      >
                        {a.top_ticker}
                      </td>
                      <td className="right mono">{fmtMnVnd(a.collateral_vnd)}</td>
                      <td className="right mono">{fmtMnVnd(a.cash_vnd)}</td>
                      <td className="right mono">{fmtMnVnd(a.haircut_collateral_vnd)}</td>
                      <td className="right mono">{fmtMnVnd(a.loan_vnd)}</td>
                      <td className={`right mono ${a.status !== 'OK' ? 'num-neg' : ''}`}>
                        {fmtNum(a.ltv_pct, 2)}%
                      </td>
                      <td className={`right mono ${a.excess_margin_vnd < 0 ? 'num-neg' : 'num-pos'}`}>
                        {fmtMnVnd(a.excess_margin_vnd)}
                      </td>
                      <td className="center">
                        <span
                          className={`tag-pill ${a.status === 'OK' ? 'pass' : 'fail'}`}
                          style={
                            a.status === 'MARGIN_CALL'
                              ? { background: 'rgba(245,158,11,0.16)', color: 'var(--warn)', borderColor: 'var(--warn)' }
                              : undefined
                          }
                        >
                          {a.status === 'FORCE_SELL' && <ShieldAlert size={10} />}
                          {a.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {filteredAccounts.length > 500 && (
                <div className="honest-note" style={{ borderBottom: 'none' }}>
                  Showing first 500 of {fmtInt(filteredAccounts.length)} accounts in table. Use Export Results CSV for all accounts.
                </div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
};
