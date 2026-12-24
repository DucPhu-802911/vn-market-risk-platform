import React, { useMemo, useRef, useState } from 'react';
import { Download, FileSpreadsheet, FlaskConical, Lock, Play, Upload } from 'lucide-react';
import type { DashboardBundle } from '../types/market';
import { useFreshness, useTopBarStatus } from '../components/DataStatus';
import {
  Button, Notice, PageHeader, Panel, rowAction, SearchInput, Select, StateBlock, StatStrip, StatusLabel, Table, Term, TierBadge, Tone,
} from '../components/ui';
import { analyzeLoanBook, BookAccountRow, BookAnalysisResponse, BookValidationRowError } from '../utils/apiEngine';
import { BOOK_TEMPLATE_CSV, buildSafeCsv, downloadCsvFile } from '../utils/csvSafety';
import { fmtDate, listText, minus, plural } from '../utils/display';
import { fmtInt, fmtNum } from '../utils/format';
import { scenarioLabel, scopeLabel, sessions } from '../utils/stressText';
import { useApiHealth } from '../utils/useApiHealth';
import { OfficialLabel } from './stress/TopImpactedPanel';

interface BookUploadViewProps {
  bundle: DashboardBundle;
  onSelectTicker: (ticker: string) => void;
}

type AccountStatus = BookAccountRow['status'];

const MAX_FILE_BYTES = 5 * 1024 * 1024;
const SAMPLE_NAME = 'synthetic_template.csv';
const SAMPLE_ACCOUNTS = new Set(BOOK_TEMPLATE_CSV.trim().split('\n').slice(1).map((l) => l.split(',')[0])).size;
const FIRST_ROWS = 50;
const MAX_ROWS = 500;

const COLUMNS: { name: string; text: string; example: string }[] = [
  { name: 'account_id', text: 'Your account code. Repeat it once per stock held.', example: 'DEMO-0001' },
  { name: 'ticker', text: 'Stock code. It must be in the Scorecard, which has the prices and scores.', example: 'HPG' },
  { name: 'quantity', text: 'Number of shares.', example: '20000' },
  { name: 'loan_vnd', text: 'Margin loan in VND for this row.', example: '180000000' },
  { name: 'cash_vnd', text: 'Cash held, in VND. Optional.', example: '25000000' },
];

const STATUS: Record<AccountStatus, { label: string; tone: Tone }> = {
  FORCE_SELL: { label: 'Force-sell', tone: 'danger' },
  MARGIN_CALL: { label: 'Margin call', tone: 'warn' },
  OK: { label: 'OK', tone: 'ok' },
};

/** Accounts that hold a stock without a score are left out whole; the API says which. */
type Analysis = BookAnalysisResponse & { left_out?: { accounts: number; rows: number; tickers: string[] } };

// The last result, so visiting another page does not lose it. Memory of this tab only: a reload clears it.
let kept: { fileName: string; result: Analysis } | null = null;

const bn = (vnd: number) => fmtNum(vnd / 1e9, 2);
const mn = (vnd: number) => minus(fmtNum(vnd / 1e6, 1));

export const BookUploadView: React.FC<BookUploadViewProps> = ({ bundle, onSelectTicker }) => {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { state: apiState, retry } = useApiHealth();
  const freshness = useFreshness(bundle.meta);
  const [busy, setBusy] = useState<boolean>(false);
  const [fileName, setFileName] = useState<string | null>(kept?.fileName ?? null);
  const [result, setResult] = useState<Analysis | null>(kept?.result ?? null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [rowErrors, setRowErrors] = useState<BookValidationRowError[]>([]);
  const [errorCount, setErrorCount] = useState<number>(0);
  const [exportErr, setExportErr] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<'ALL' | AccountStatus>('ALL');
  const [searchAcc, setSearchAcc] = useState<string>('');
  const [showAll, setShowAll] = useState(false);

  const live = apiState === 'live';
  useTopBarStatus(live ? 'Live API' : null, 'live', 'Uploaded books are analysed by the live API.');
  const official = useMemo(
    () => new Set(bundle.scorecard.filter((r) => r.regulatory_ineligible).map((r) => r.ticker)),
    [bundle.scorecard]
  );

  const runAnalysis = async (csvText: string, label: string) => {
    setBusy(true);
    setErrorMsg(null);
    setRowErrors([]);
    setErrorCount(0);
    setExportErr(null);
    setFileName(label);
    setShowAll(false);
    const res = await analyzeLoanBook(csvText);
    setBusy(false);
    kept = res.ok ? { fileName: label, result: res.data } : null;
    if (!res.ok) {
      setResult(null);
      setErrorMsg(res.error);
      setRowErrors(res.rowErrors ?? []);
      setErrorCount(res.errorCount ?? (res.rowErrors?.length ?? 0));
      return;
    }
    setResult(res.data);
  };

  const handleFileSelected = async (file: File | null) => {
    if (!file) return;
    if (file.size > MAX_FILE_BYTES) {
      setResult(null);
      setFileName(file.name);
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

  const isSample = fileName === SAMPLE_NAME;
  const s = result?.summary;
  const c = result?.concentration;
  const shownAccounts = filteredAccounts.slice(0, showAll ? MAX_ROWS : FIRST_ROWS);

  return (
    <div className="screen stress">
      <PageHeader
        title="Loan Book"
        actions={result && <Button icon={<Download size={17} />} onClick={handleExportResults}>Export results</Button>}
      >
        {s && (
          <span>{isSample ? (
            <StatusLabel tone="warn" outline icon={<FlaskConical size={18} strokeWidth={1.8} />}>
              Synthetic sample · {plural(s.total_accounts, 'account')}
            </StatusLabel>
          ) : (
            <StatusLabel tone="neutral" outline>{fileName} · {plural(s.total_accounts, 'account')}</StatusLabel>
          )}</span>
        )}
      </PageHeader>

      <div className="stress-stack">
        {freshness.stale && (
          <Notice tone="warn" title="Market data is not up to date.">
            Books are priced at {fmtDate(bundle.meta.as_of_date)}. The last finished session is {fmtDate(freshness.expected)}.
          </Notice>
        )}
        {apiState === 'waking' && <Notice tone="info" title="The live API is starting.">This can take a minute. Upload opens as soon as it answers.</Notice>}
        {(apiState === 'offline' || apiState === 'static') && (
          <Notice tone="warn" title={apiState === 'offline' ? 'The live API did not answer.' : 'The live API is not available here.'} action={<Button size="s" onClick={retry}>Try again</Button>}>
            A book can only be analysed by the live API. The template still downloads.
          </Notice>
        )}
        {exportErr && <Notice tone="danger" title="The file was not created.">{exportErr}</Notice>}

        <div data-panel-id="book_upload">
          <Panel
            id="book_upload"
            title="Analyse a margin loan book"
            level="supporting"
            autoHeight
            subtitle={`Prices from ${fmtDate(bundle.meta.as_of_date)}`}
            pad
          >
            <div className="book-upload">
              <p>Upload a CSV to see LTV, collateral after margin ratios, concentration and three stress scenarios for every account.</p>
              <input
                ref={fileInputRef}
                type="file"
                accept=".csv,text/csv"
                hidden
                onChange={(e) => {
                  const f = e.target.files?.[0] ?? null;
                  void handleFileSelected(f);
                  e.target.value = '';
                }}
              />
              <div className="book-actions">
                <Button variant="primary" icon={<Upload size={17} />} busy={busy} disabled={!live} onClick={() => fileInputRef.current?.click()}>
                  {busy ? 'Analysing' : apiState === 'checking' ? 'Contacting the API' : 'Upload CSV'}
                </Button>
                <Button icon={<Play size={16} />} disabled={busy || !live} onClick={() => void runAnalysis(BOOK_TEMPLATE_CSV, SAMPLE_NAME)}>
                  Try the synthetic sample ({SAMPLE_ACCOUNTS} accounts)
                </Button>
                <Button variant="link" icon={<FileSpreadsheet size={17} />} onClick={handleDownloadTemplate}>Download template</Button>
              </div>
              <p className="book-privacy">
                <Lock size={17} />
                <span>
                  The file is never stored. It is read in memory, not written to disk or a database, and not logged. Limits: 5 MB and
                  20,000 rows. The result stays in this tab until you reload the page. Exports refuse cells that a spreadsheet could run as a formula.
                </span>
              </p>
            </div>
          </Panel>
        </div>

        {errorMsg && (
          <Panel id="book_errors" title="The book was not analysed" level="supporting" autoHeight meta={fileName ?? undefined}>
            <div className="book-note" role="alert">
              {errorMsg} {errorCount > 0 && `${plural(errorCount, 'problem')} to fix${errorCount > rowErrors.length ? `, first ${fmtInt(rowErrors.length)} shown` : ''}.`}
            </div>
            {rowErrors.length > 0 && (
              <div className="book-errors">
                <Table>
                  <thead><tr><th className="num">CSV row</th><th>Column</th><th>Problem</th></tr></thead>
                  <tbody>
                    {rowErrors.map((e, i) => (
                      <tr key={`${e.row}-${e.field}-${i}`}><td className="num">{e.row}</td><td>{e.field}</td><td>{e.message}</td></tr>
                    ))}
                  </tbody>
                </Table>
              </div>
            )}
          </Panel>
        )}

        {busy && !result && (
          <Panel id="book_busy" title="Results" level="supporting" autoHeight maximizable={false}>
            <StateBlock kind="waiting" title="Analysing the book">Pricing every position and running three scenarios.</StateBlock>
          </Panel>
        )}

        {!result && !busy && (
          <Panel id="book_format" title="File format" level="supporting" autoHeight info="One row per stock held. The first line must hold the column names.">
            <Table className="table stacked">
              <thead><tr><th>Column</th><th>Meaning</th><th>Example</th></tr></thead>
              <tbody>
                {COLUMNS.map((col) => (
                  <tr key={col.name}><td><b>{col.name}</b></td><td>{col.text}</td><td data-label="Example">{col.example}</td></tr>
                ))}
              </tbody>
            </Table>
          </Panel>
        )}

        {result && s && c && (
          <>
            {result.left_out && result.left_out.accounts > 0 && (
              <Notice tone="warn" title={`${plural(result.left_out.accounts, 'account')} left out.`}>
                {result.left_out.accounts === 1 ? 'It holds' : 'They hold'} {listText(result.left_out.tickers.length > 10 ? [...result.left_out.tickers.slice(0, 9), `${result.left_out.tickers.length - 9} more stocks`] : result.left_out.tickers)}, which {result.left_out.tickers.length === 1 ? 'has' : 'have'} no price and score here.
                Only the {bundle.scorecard.length} stocks in the Scorecard do. Every other account is below.
              </Notice>
            )}
            <StatStrip label="Book summary">
              <span><Term plain tip={`Shares and cash. Cash is ${bn(s.total_cash_vnd)} bn VND. After each stock's margin ratio the collateral counts as ${bn(s.total_haircut_collateral_vnd)} bn VND.`}>Collateral</Term> <b>{bn(s.total_collateral_vnd)} bn VND</b></span>
              <span>Margin loans <b>{bn(s.total_loan_vnd)} bn VND</b></span>
              <span><Term plain tip={`Loans divided by collateral. Margin call at ${s.call_threshold_ltv_pct}%, force-sell at ${s.force_sell_threshold_ltv_pct}%.`}>LTV</Term> <b>{fmtNum(s.avg_ltv_pct, 2)}%</b></span>
              <span>Positions <b>{fmtInt(s.total_rows)}</b></span>
            </StatStrip>

            <div data-panel-id="book_accounts"><Panel
              id="book_accounts"
              title="Accounts"
              level="supporting"
              autoHeight
              subtitle={`${fmtInt(s.force_sell_accounts)} force-sell, ${fmtInt(s.margin_call_accounts)} margin call, ${fmtInt(s.ok_accounts)} OK`}
              info={`Status today, before any shock. Room is the collateral after margin ratios minus the loan; ${plural(s.haircut_breach_accounts, 'account')} ${s.haircut_breach_accounts === 1 ? 'has' : 'have'} borrowed more than the ratios allow.`}
            >
              <div className="book-filters">
                <SearchInput label="Account or ticker" value={searchAcc} onChange={(e) => setSearchAcc(e.target.value)} />
                <Select aria-label="Status" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value as 'ALL' | AccountStatus)}>
                  <option value="ALL">All statuses</option>
                  {(Object.keys(STATUS) as AccountStatus[]).map((k) => <option key={k} value={k}>{STATUS[k].label}</option>)}
                </Select>
              </div>
              {filteredAccounts.length === 0 ? (
                <StateBlock kind="empty" title="No account matches" action={<Button size="s" onClick={() => { setSearchAcc(''); setStatusFilter('ALL'); }}>Clear filters</Button>} />
              ) : (
                <Table className="table stacked">
                  <thead>
                    <tr>
                      <th>Account</th><th>Status</th><th className="num">LTV</th><th className="num">Loan (mn VND)</th><th className="num">Collateral (mn VND)</th>
                      <th className="num">Cash (mn VND)</th><th className="num">After ratios (mn VND)</th><th className="num">Room (mn VND)</th><th className="num">Positions</th><th>Largest</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shownAccounts.map((a) => (
                      <tr key={a.account_id}>
                        <td><b>{a.account_id}</b></td>
                        <td data-label="Status"><StatusLabel tone={STATUS[a.status].tone}>{STATUS[a.status].label}</StatusLabel></td>
                        <td className="num" data-label="LTV">{fmtNum(a.ltv_pct, 2)}%</td>
                        <td className="num" data-label="Loan (mn VND)">{mn(a.loan_vnd)}</td>
                        <td className="num" data-label="Collateral (mn VND)">{mn(a.collateral_vnd)}</td>
                        <td className="num" data-label="Cash (mn VND)">{mn(a.cash_vnd)}</td>
                        <td className="num" data-label="After ratios (mn VND)">{mn(a.haircut_collateral_vnd)}</td>
                        <td className="num" data-label="Room (mn VND)">{mn(a.excess_margin_vnd)}</td>
                        <td className="num" data-label="Positions">{a.positions_count}</td>
                        <td data-label="Largest"><Button variant="link" onClick={() => onSelectTicker(a.top_ticker)}>{a.top_ticker}</Button></td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              )}
              {filteredAccounts.length > shownAccounts.length && (
                <div className="book-note">
                  Showing {fmtInt(shownAccounts.length)} of {fmtInt(filteredAccounts.length)} accounts.{' '}
                  {showAll ? 'Export the results for all of them.' : <Button variant="link" onClick={() => setShowAll(true)}>Show up to {fmtInt(MAX_ROWS)}</Button>}
                </div>
              )}
            </Panel></div>

            <Panel id="book_scenarios" title="Stress scenarios" level="supporting" autoHeight info="The scenarios of the Stress Test screen, applied to this book.">
              <Table className="table stacked">
                <thead>
                  <tr>
                    <th>Scenario</th><th className="num">Shock</th><th className="num">Floor lock</th><th className="num">Calls</th><th className="num">Force-sells</th>
                    <th className="num">Stressed LTV</th><th className="num">Locked (bn VND)</th><th className="num">Shortfall (bn VND)</th>
                  </tr>
                </thead>
                <tbody>
                  {result.scenarios.map((sc) => (
                    <tr key={sc.id}>
                      <td title={sc.name}><span>{scenarioLabel(bundle.stress_test.scenarios.find((b) => b.id === sc.id) ?? sc)}<span className="book-sub">{scopeLabel(sc.target_sector)}</span></span></td>
                      <td className="num" data-label="Shock">{minus(fmtNum(sc.shock_pct, 1))}%</td>
                      <td className="num" data-label="Floor lock">{sessions(sc.floor_lock_days)}</td>
                      <td className="num" data-label="Calls">{fmtInt(sc.accounts_called)}</td>
                      <td className="num" data-label="Force-sells">{fmtInt(sc.accounts_force_sell)}</td>
                      <td className="num" data-label="Stressed LTV">{sc.stressed_avg_ltv_pct != null ? `${fmtNum(sc.stressed_avg_ltv_pct, 2)}%` : '—'}</td>
                      <td className="num" data-label="Locked (bn VND)">{fmtNum(sc.locked_collateral_bn_vnd, 2)}</td>
                      <td className="num" data-label="Shortfall (bn VND)">{fmtNum(sc.shortfall_bn_vnd, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            </Panel>

            <Panel
              id="book_tickers"
              title="Collateral by stock"
              level="supporting"
              autoHeight
              subtitle={`Top 1 ${fmtNum(c.top_1_ticker_pct, 1)}%, top 5 ${fmtNum(c.top_5_tickers_pct, 1)}%, HHI ${fmtInt(c.hhi_ticker)}`}
              info="HHI measures concentration, up to 10,000 for a single stock. Days to sell is the time to liquidate the holding at the pace used in the risk score."
            >
              <Table className="table stacked">
                <thead>
                  <tr>
                    <th>Ticker</th><th className="mid">Risk level</th><th className="num">Margin ratio</th><th className="num">Accounts</th><th className="num">Market value (mn VND)</th>
                    <th className="num">After ratio (mn VND)</th><th className="num">Share</th><th className="num">Days to sell</th>
                  </tr>
                </thead>
                <tbody>
                  {c.by_ticker.slice(0, 15).map((r) => (
                    <tr key={r.ticker} {...rowAction(() => onSelectTicker(r.ticker), `Open ${r.ticker}`)}>
                      <td><span className="ticker">{r.ticker}</span> {official.has(r.ticker) && <OfficialLabel />}</td>
                      <td className="mid" data-label="Risk level"><TierBadge tier={r.risk_tier} /></td>
                      <td className="num" data-label="Margin ratio">{r.suggested_margin_ratio}%</td>
                      <td className="num" data-label="Accounts">{fmtInt(r.accounts_holding)}</td>
                      <td className="num" data-label="Market value (mn VND)">{mn(r.market_value_vnd)}</td>
                      <td className="num" data-label="After ratio (mn VND)">{mn(r.haircut_value_vnd)}</td>
                      <td className="num" data-label="Share">{fmtNum(r.share_of_collateral_pct, 1)}%</td>
                      <td className="num" data-label="Days to sell">{r.days_to_liquidate != null ? fmtNum(r.days_to_liquidate, 2) : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </Table>
              {c.by_ticker.length > 15 && <div className="book-note">The 15 largest of {fmtInt(c.by_ticker.length)} stocks.</div>}
            </Panel>

            <div className="book-pair">
              <Panel
                id="book_sectors"
                title="By sector"
                level="supporting"
                autoHeight
                info={`The largest account holds ${fmtNum(c.top_1_account_loan_pct, 1)}% of all loans, the five largest ${fmtNum(c.top_5_accounts_loan_pct, 1)}%.`}
              >
                <Table className="table stacked">
                  <thead><tr><th>Sector</th><th className="num">Market value (mn VND)</th><th className="num">Loan (mn VND)</th><th className="num">Share</th></tr></thead>
                  <tbody>
                    {c.by_sector.map((r) => (
                      <tr key={r.sector}>
                        <td><b>{r.sector}</b></td>
                        <td className="num" data-label="Market value (mn VND)">{mn(r.market_value_vnd)}</td>
                        <td className="num" data-label="Loan (mn VND)">{mn(r.attributed_loan_vnd)}</td>
                        <td className="num" data-label="Share">{fmtNum(r.share_of_collateral_pct, 1)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              </Panel>
              <Panel id="book_tiers" title="By risk level" level="supporting" autoHeight>
                <Table className="table stacked">
                  <thead><tr><th>Level</th><th className="num">Positions</th><th className="num">Market value (mn VND)</th><th className="num">After ratio (mn VND)</th><th className="num">Share</th></tr></thead>
                  <tbody>
                    {c.by_tier.map((t) => (
                      <tr key={t.tier}>
                        <td><TierBadge tier={t.tier} /></td>
                        <td className="num" data-label="Positions">{fmtInt(t.positions)}</td>
                        <td className="num" data-label="Market value (mn VND)">{mn(t.market_value_vnd)}</td>
                        <td className="num" data-label="After ratio (mn VND)">{mn(t.haircut_value_vnd)}</td>
                        <td className="num" data-label="Share">{fmtNum(t.share_of_collateral_pct, 1)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              </Panel>
            </div>
          </>
        )}
      </div>
    </div>
  );
};
