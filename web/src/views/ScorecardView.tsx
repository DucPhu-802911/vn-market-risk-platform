import React, { useMemo, useState } from 'react';
import { ColumnDef, Row, SortingState, VisibilityState, flexRender, getCoreRowModel, getSortedRowModel, useReactTable } from '@tanstack/react-table';
import { ArrowDown, ArrowUp, ChevronDown, ChevronRight, Columns3, Download } from 'lucide-react';
import type { DashboardBundle, ExchangeFilter, RiskTier, ScorecardRow } from '../types/market';
import { StaleNotice } from '../components/StaleNotice';
import { SuspendedLabel, VenueChangeNotice, isSuspended } from '../components/VenueChangeNotice';
import {
  Bar, Button, Choice, Drawer, InfoTip, PageHeader, Panel, SearchInput, Segmented, Select, StateBlock, StatusLabel, Term, TierBadge, rowAction,
} from '../components/ui';
import { EVENT_LABELS } from '../utils/deskState';
import { useDeskOverview } from '../utils/deskOverview';
import { fmtDate, foldText, minus, plural } from '../utils/display';
import { exportToCsv, fmtInt, fmtNum, fmtPct, fmtScore } from '../utils/format';
import { useQueryParam } from '../utils/route';
import { PHONE, useMediaQuery } from '../utils/useMediaQuery';
import { Signed } from './security/Signed';
import { marginText } from './security/explain';

type GroupBy = 'none' | 'sector' | 'risk_tier' | 'exchange';

const TIERS: RiskTier[] = ['A', 'B', 'C', 'D', 'E'];
const GROUPS: GroupBy[] = ['none', 'sector', 'risk_tier', 'exchange'];
const COLUMNS_KEY = 'vn_scorecard_columns_v1';
/** Off until switched on under Columns, so the default table fits a laptop. */
const OFF_BY_DEFAULT: VisibilityState = {
  company_name: false, change_5d_pct: false, beta_120d: false, vol_ratio_20d: false, floor_streak: false,
};
/** Also off on a laptop next to the menu, where the last columns would be cut. Sector has its own filter. */
const OFF_ON_LAPTOP: VisibilityState = { sector: false, vol_20d: false };

function loadColumns(): VisibilityState {
  try {
    const saved = JSON.parse(localStorage.getItem(COLUMNS_KEY) ?? 'null') as unknown;
    if (saved && typeof saved === 'object') return saved as VisibilityState;
  } catch {
    // storage blocked or not JSON
  }
  return window.innerWidth < 1400 ? { ...OFF_BY_DEFAULT, ...OFF_ON_LAPTOP } : OFF_BY_DEFAULT;
}

const signedScore = (v: number) => minus(`${v > 0 ? '+' : ''}${fmtScore(v)}`);
/** The bundle's first reason, short enough for one line. Its full text stays in the tooltip. */
const driver = (r: ScorecardRow) =>
  (r.reasons[0] ?? '—')
    .replace(/\s*\(Pct [\d.]+\)$/, '')
    .replace(/^Officially non-marginable.*/, 'Official list')
    .replace(/^Low Liquidity ADTV ([\d.]+)B VND$/, 'Low turnover, $1 bn')
    .replace(/^Liquid ADTV ([\d.]+)B VND$/, 'High turnover, $1 bn')
    .replace(/^High 20D Volatility /, 'High volatility, ')
    .replace(/^Contained 20D Volatility /, 'Low volatility, ')
    .replace(/^120D Beta /, 'Beta ')
    .replace(/^Floor Streak: (\d+)D \| Floor 60D: (\d+)$/, (_, s: string, n: string) =>
      Number(s) > 1 ? `${s} floor closes in a row` : `At floor, ${plural(Number(n), 'floor close')} in 60 days`)
    .replace(/^Floor-Limit Hits 60D: (\d+)$/, (_, n: string) => `${plural(Number(n), 'floor close')} in 60 days`);

const ScoreCell: React.FC<{ row: ScorecardRow }> = ({ row }) => (
  <span className="scr-score">
    <span>{fmtScore(row.risk_score)}</span>
    <Bar value={row.risk_score} max={100} tier={row.risk_tier} label={`Risk score ${fmtScore(row.risk_score)} of 100`} />
  </span>
);

const Official: React.FC<{ row: ScorecardRow }> = ({ row }) => {
  const reasons = (row.regulatory?.reason_code ?? '').split('|').flatMap((c) => EVENT_LABELS[c]?.toLowerCase() ?? []);
  return (
  <Term
    plain
    tip={
      <>
        <p>
          On the official non-marginable list{row.regulatory ? ` of ${row.regulatory.exchange}, announced ${fmtDate(row.regulatory.announce_date)}` : ''}. No margin may be lent
          against it, whatever its score.
        </p>
        {reasons.length > 0 && <p>Reason: {reasons.join(', ')}.</p>}
        {row.regulatory?.reason_text && <p>In the exchange’s words: <span lang="vi">{row.regulatory.reason_text}</span></p>}
      </>
    }
  >
    <StatusLabel tone="danger">Not marginable</StatusLabel>
  </Term>
  );
};

interface ColumnMeta {
  align?: 'num' | 'mid';
  tip?: string;
}
const meta = (def: ColumnDef<ScorecardRow>) => (def.meta ?? {}) as ColumnMeta;

const COLUMNS: ColumnDef<ScorecardRow>[] = [
  {
    accessorKey: 'ticker', header: 'Ticker', enableHiding: false,
    cell: ({ row: { original: r } }) => <span className="nowrap"><span className="ticker">{r.ticker}</span> <span className="exchange">{r.exchange}</span></span>,
  },
  { accessorKey: 'company_name', header: 'Company', cell: ({ row: { original: r } }) => <span className="scr-clip" title={r.company_name}>{r.company_name}</span> },
  { accessorKey: 'sector', header: 'Sector', cell: ({ row: { original: r } }) => <span className="scr-clip" title={r.sector}>{r.sector}</span> },
  {
    accessorKey: 'risk_score', header: 'Risk score', sortDescFirst: true, meta: { tip: '0 to 100, higher is riskier. Bars share that scale.' },
    cell: ({ row: { original: r } }) => <ScoreCell row={r} />,
  },
  {
    accessorKey: 'score_change_5d', header: 'Score change', meta: { align: 'num', tip: 'Change in the risk score over five sessions. A plus sign means riskier.' },
    cell: ({ row: { original: r } }) => signedScore(r.score_change_5d),
  },
  { accessorKey: 'risk_tier', header: 'Level', meta: { align: 'mid', tip: 'A is the lowest risk, E the highest.' }, cell: ({ row: { original: r } }) => <TierBadge tier={r.risk_tier} size="m" /> },
  {
    id: 'suggested_margin_ratio', accessorFn: (r) => (r.regulatory_ineligible ? 0 : r.suggested_margin_ratio), header: 'Margin',
    meta: { tip: 'Share of the stock’s value the scorecard would lend. The approved policy is on the Risk Desk.' },
    cell: ({ row: { original: r } }) => r.regulatory_ineligible ? <Official row={r} /> : <b>{marginText(r)}</b>,
  },
  {
    accessorKey: 'reasons', header: 'Main driver', enableSorting: false,
    cell: ({ row: { original: r } }) => <span className="scr-clip" title={r.reasons.join('\n')}>{driver(r)}</span>,
  },
  { accessorKey: 'close', header: 'Close', meta: { align: 'num', tip: 'Thousand VND.' }, cell: ({ row: { original: r } }) => fmtNum(r.close, 2) },
  { accessorKey: 'change_1d_pct', header: '1 day', meta: { align: 'num' }, cell: ({ row: { original: r } }) => isSuspended(r) ? <Term plain tip={`Not trading while it moves exchange. Prices are from ${fmtDate(r.last_trade_date)}.`}>Halted</Term> : <Signed value={r.change_1d_pct} /> },
  { accessorKey: 'change_5d_pct', header: '5 days', meta: { align: 'num' }, cell: ({ row: { original: r } }) => <Signed value={r.change_5d_pct} /> },
  {
    accessorKey: 'vol_20d', header: 'Volatility', meta: { align: 'num', tip: 'Price swings over 20 sessions, stated as a yearly rate.' },
    cell: ({ row: { original: r } }) => `${fmtNum(r.vol_20d, 1)}%`,
  },
  {
    accessorKey: 'adtv_20d_bn_vnd', header: 'Turnover', meta: { align: 'num', tip: 'Average value traded per day over 20 sessions, billion VND.' },
    cell: ({ row: { original: r } }) => fmtNum(r.adtv_20d_bn_vnd, 1),
  },
  {
    accessorKey: 'max_drawdown_250d', header: 'Drawdown', meta: { align: 'num', tip: 'Largest fall from a peak within 250 sessions.' },
    cell: ({ row: { original: r } }) => minus(fmtPct(r.max_drawdown_250d, 1, false)),
  },
  {
    accessorKey: 'beta_120d', header: 'Beta', meta: { align: 'num', tip: 'How strongly the stock moves with its index over 120 sessions.' },
    cell: ({ row: { original: r } }) => minus(fmtNum(r.beta_120d, 2)),
  },
  {
    accessorKey: 'floor_streak', header: 'Floor closes', meta: { align: 'num', tip: 'Sessions in a row that closed at the lowest price allowed, up to today.' },
    cell: ({ row: { original: r } }) => (r.floor_streak > 0 ? <b>{r.floor_streak}</b> : 0),
  },
  {
    id: 'vol_ratio_20d', accessorFn: (r) => r.vol_ratio_20d ?? undefined, sortUndefined: 'last', header: 'Volume ratio',
    meta: { align: 'num', tip: 'Today’s volume divided by its 20-session average. From 3 it counts as a spike.' },
    cell: ({ row: { original: r } }) => {
      if (r.vol_ratio_20d == null) return '—';
      const text = `${fmtNum(r.vol_ratio_20d, 2)}×`;
      return r.vol_ratio_20d >= 3 ? <b>{text}</b> : text;
    },
  },
];

const average = (rows: Row<ScorecardRow>[], pick: (r: ScorecardRow) => number | null) => {
  const values = rows.map((r) => pick(r.original)).filter((v): v is number => v !== null); // a stock not trading has no move
  return values.length > 0 ? values.reduce((sum, v) => sum + v, 0) / values.length : NaN;
};

export const ScorecardView: React.FC<{ bundle: DashboardBundle; onSelectTicker: (ticker: string) => void }> = ({ bundle, onSelectTicker }) => {
  const phone = useMediaQuery(PHONE);
  const listed = useDeskOverview().total;
  const { scorecard } = bundle;
  const [query, setQuery] = useQueryParam<string>('q', '');
  const [exchange, setExchange] = useQueryParam<ExchangeFilter>('exchange', 'ALL', ['ALL', 'HOSE', 'HNX']);
  const [tier, setTier] = useQueryParam<'ALL' | RiskTier>('level', 'ALL', ['ALL', ...TIERS]);
  const [sector, setSector] = useQueryParam<string>('sector', 'ALL');
  const [groupBy, setGroupBy] = useQueryParam<GroupBy>('group', 'none', GROUPS);
  const [sort, setSort] = useQueryParam<string>('sort', '-risk_score');
  const [closed, setClosed] = useState<Record<string, boolean>>({});
  const [columnVisibility, setColumns] = useState<VisibilityState>(loadColumns);
  const [choosing, setChoosing] = useState(false);

  const saveColumns = (next: VisibilityState) => {
    setColumns(next);
    try {
      localStorage.setItem(COLUMNS_KEY, JSON.stringify(next));
    } catch {
      // storage blocked
    }
  };

  const sectors = useMemo(() => [...new Set(scorecard.map((r) => r.sector))].sort(), [scorecard]);
  const perExchange = useMemo(() => {
    const n: Record<string, number> = {};
    scorecard.forEach((r) => { n[r.exchange] = (n[r.exchange] ?? 0) + 1; });
    return n;
  }, [scorecard]);
  const bothExchanges = Object.keys(perExchange).length > 1;

  const rows = useMemo(() => {
    const q = foldText(query.trim());
    return scorecard.filter(
      (r) =>
        (exchange === 'ALL' || r.exchange === exchange) &&
        (tier === 'ALL' || r.risk_tier === tier) &&
        (sector === 'ALL' || r.sector === sector) &&
        (!q || foldText(`${r.ticker} ${r.company_name} ${r.exchange} ${r.index_group ?? ''} ${r.sector} ${r.reasons.join(' ')}`).includes(q))
    );
  }, [scorecard, query, exchange, tier, sector]);

  const sorting = useMemo<SortingState>(() => {
    const id = sort.replace(/^-/, '');
    return COLUMNS.some((c) => (c.id ?? (c as { accessorKey?: string }).accessorKey) === id) ? [{ id, desc: sort.startsWith('-') }] : [];
  }, [sort]);

  const table = useReactTable({
    data: rows,
    columns: COLUMNS,
    state: { sorting, columnVisibility },
    onSortingChange: (update) => {
      const [first] = typeof update === 'function' ? update(sorting) : update;
      setSort(first ? `${first.desc ? '-' : ''}${first.id}` : '-risk_score');
    },
    onColumnVisibilityChange: (update) => saveColumns(typeof update === 'function' ? update(columnVisibility) : update),
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });
  const sorted = table.getRowModel().rows;
  const all = table.getAllLeafColumns();
  const visible = table.getVisibleLeafColumns();

  const groups = useMemo(() => {
    if (groupBy === 'none') return null;
    const by = new Map<string, typeof sorted>();
    sorted.forEach((r) => {
      const key = groupBy === 'risk_tier' ? `Level ${r.original.risk_tier}` : r.original[groupBy];
      by.set(key, [...(by.get(key) ?? []), r]);
    });
    return [...by].sort(([a], [b]) => a.localeCompare(b));
  }, [groupBy, sorted]);

  const filtered = rows.length !== scorecard.length;
  const clear = () => {
    setQuery('');
    setExchange('ALL');
    setTier('ALL');
    setSector('ALL');
  };

  const download = () =>
    exportToCsv(
      `vn_risk_scorecard_${bundle.meta.as_of_date}.csv`,
      [
        'Ticker', 'Exchange', 'Index Group', 'Company', 'Sector', 'Close', '1D %', '5D %', 'Vol 20D %', 'Beta 120D', 'ADTV Bn VND', 'Volume / 20D Avg', 'MaxDD 250D %',
        'Floor Streak', 'Risk Score', '5D Delta', 'Risk Tier', 'Suggested Margin %', 'Officially Non-Marginable', 'Drivers',
      ],
      sorted.map(({ original: d }) => [
        d.ticker, d.exchange, d.index_group ?? '', d.company_name, d.sector, d.close, d.change_1d_pct, d.change_5d_pct, d.vol_20d, d.beta_120d, d.adtv_20d_bn_vnd,
        d.vol_ratio_20d ?? '', d.max_drawdown_250d, d.floor_streak, d.risk_score, d.score_change_5d, d.risk_tier, d.regulatory_ineligible ? 0 : d.suggested_margin_ratio,
        d.regulatory_ineligible ? 'yes' : '', d.reasons.join('; '),
      ])
    );

  const groupHead = (key: string, list: typeof sorted) => (
    <button type="button" className="scr-group" aria-expanded={!closed[key]} onClick={() => setClosed((c) => ({ ...c, [key]: !c[key] }))}>
      {closed[key] ? <ChevronRight size={18} /> : <ChevronDown size={18} />}
      <b>{key}</b>
      <span>{plural(list.length, 'stock')}</span>
      <span className="scr-group-avg">
        <span>Average score {fmtScore(average(list, (r) => r.risk_score))}</span>
        <span>margin {average(list, (r) => (r.regulatory_ineligible ? 0 : r.suggested_margin_ratio)).toFixed(0)}%</span>
        <span>1 day <Signed value={average(list, (r) => r.change_1d_pct)} /></span>
      </span>
    </button>
  );

  const tableRow = (row: Row<ScorecardRow>) => (
    <tr key={row.id} title={row.original.company_name} {...rowAction(() => onSelectTicker(row.original.ticker), `Open ${row.original.ticker}, ${row.original.company_name}`)}>
      {row.getVisibleCells().map((cell) => (
        <td key={cell.id} className={meta(cell.column.columnDef).align}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>
      ))}
    </tr>
  );

  const listItem = ({ original: r }: Row<ScorecardRow>) => (
    <li key={r.ticker}>
      <button type="button" onClick={() => onSelectTicker(r.ticker)}>
        <span><span className="ticker">{r.ticker}</span> <span className="exchange">{r.exchange}</span></span>
        <ScoreCell row={r} />
        <TierBadge tier={r.risk_tier} size="m" />
        <span className="scr-detail">
          <span>margin {marginText(r)}</span>
          <span>{fmtNum(r.close, 2)} <Signed value={r.change_1d_pct} /></span>
          <span>{r.sector}</span>
          <SuspendedLabel row={r} />
          {r.regulatory_ineligible && <StatusLabel tone="danger">Not marginable</StatusLabel>}
        </span>
      </button>
    </li>
  );

  const empty = sorted.length === 0 && (
    <StateBlock kind="empty" title={scorecard.length ? 'No stocks match these filters' : 'The scorecard is empty'} action={filtered ? <Button size="s" onClick={clear}>Clear filters</Button> : undefined} />
  );

  return (
    <div className="screen scr" data-fill={!phone || undefined}>
      <PageHeader
        title="Scorecard"
        actions={
          <>
            {!phone && (
              <Button icon={<Columns3 size={18} strokeWidth={1.8} />} onClick={() => setChoosing(true)}>
                Columns <span className="muted">{visible.length} of {all.length}</span>
              </Button>
            )}
            <Button icon={<Download size={18} strokeWidth={1.8} />} onClick={download} aria-label="Export CSV">{phone ? 'CSV' : 'Export CSV'}</Button>
          </>
        }
      />
      <div className="screen-stack">
        <StaleNotice meta={bundle.meta} what="Prices and scores are" />
        <VenueChangeNotice meta={bundle.meta} />

        <div className="filters" role="search">
          <SearchInput label="Filter ticker, company or driver" value={query} onChange={(e) => setQuery(e.target.value)} />
          <Select aria-label="Sector" value={sector} onChange={(e) => setSector(e.target.value)}>
            <option value="ALL">All sectors</option>
            {sectors.map((s) => <option key={s} value={s}>{s}</option>)}
          </Select>
          <Select aria-label="Group rows" value={groupBy} onChange={(e) => setGroupBy(e.target.value as GroupBy)}>
            <option value="none">No grouping</option>
            <option value="sector">Group by sector</option>
            <option value="risk_tier">Group by level</option>
            {bothExchanges && <option value="exchange">Group by exchange</option>}
          </Select>
          {phone && (
            <Select aria-label="Sort by" value={sort} onChange={(e) => setSort(e.target.value)}>
              <option value="-risk_score">Highest score first</option>
              <option value="risk_score">Lowest score first</option>
              <option value="-score_change_5d">Score rising fastest</option>
              <option value="change_1d_pct">Largest fall today</option>
              <option value="adtv_20d_bn_vnd">Lowest turnover</option>
              <option value="ticker">Ticker A to Z</option>
            </Select>
          )}
          {bothExchanges && (
            <Segmented
              label="Exchange"
              value={exchange}
              onChange={setExchange}
              options={[{ value: 'ALL', label: 'Both' }, { value: 'HOSE', label: phone ? 'HOSE' : `HOSE ${perExchange.HOSE ?? 0}` }, { value: 'HNX', label: phone ? 'HNX' : `HNX ${perExchange.HNX ?? 0}` }]}
            />
          )}
          <span className="scr-levels">
            <Segmented label="Risk level" value={tier} onChange={setTier} options={[{ value: 'ALL', label: phone ? 'All' : 'All levels' }, ...TIERS.map((t) => ({ value: t, label: t }))]} />
          </span>
        </div>

        <p className="scr-count">
          <span>{filtered ? `${rows.length} of ${plural(scorecard.length, 'stock')}` : plural(scorecard.length, 'stock')}.</span>
          <span>
            Levels here rank a stock within {bundle.meta.universe_name}. The Risk Desk ranks {listed > 0 ? `all ${fmtInt(listed)} listed stocks` : 'every listed stock'}, so its level can differ.
          </span>
          <InfoTip label="Why levels differ from the Risk Desk">
            <p>Each factor is a rank among the stocks compared. A thinly traded stock looks risky among {bundle.meta.total_tickers} large names and ordinary among all listed ones.</p>
            <p>Lending decisions use the Risk Desk.</p>
          </InfoTip>
          {filtered && <Button variant="link" onClick={clear}>Clear filters</Button>}
        </p>

        {phone ? (
          <section className="panel" aria-label="Stocks">
            {empty}
            {groups
              ? groups.map(([key, list]) => (
                  <div key={key}>
                    {groupHead(key, list)}
                    {!closed[key] && <ul className="list scr-list">{list.map(listItem)}</ul>}
                  </div>
                ))
              : <ul className="list scr-list">{sorted.map(listItem)}</ul>}
          </section>
        ) : (
          <div className="scr-table" data-panel-id="scorecard">
            <Panel id="scorecard" title="All stocks" level="supporting" meta={fmtDate(bundle.meta.as_of_date)}>
              <div className="table-wrap" data-scroll="">
                <table className="table">
                  <thead>
                    <tr>
                      {table.getFlatHeaders().map(({ column, id }) => {
                        const state = column.getIsSorted();
                        const label = String(column.columnDef.header);
                        const { align, tip } = meta(column.columnDef);
                        return (
                          <th key={id} className={align} aria-sort={state === 'asc' ? 'ascending' : state === 'desc' ? 'descending' : undefined}>
                            {column.getCanSort() ? (
                              <button type="button" className="th-sort" title={tip} onClick={column.getToggleSortingHandler()}>
                                {label}
                                {state && (state === 'asc' ? <ArrowUp size={15} /> : <ArrowDown size={15} />)}
                              </button>
                            ) : label}
                          </th>
                        );
                      })}
                    </tr>
                  </thead>
                  {groups
                    ? groups.map(([key, list]) => (
                        <tbody key={key}>
                          <tr className="table-group"><th colSpan={visible.length} scope="rowgroup">{groupHead(key, list)}</th></tr>
                          {!closed[key] && list.map(tableRow)}
                        </tbody>
                      ))
                    : <tbody>{sorted.map(tableRow)}</tbody>}
                </table>
                {empty}
              </div>
            </Panel>
          </div>
        )}
      </div>

      <Drawer
        open={choosing}
        onClose={() => setChoosing(false)}
        title="Columns"
        width="340px"
        footer={<Button onClick={() => saveColumns(OFF_BY_DEFAULT)}>Use default columns</Button>}
      >
        {all.map((c) => (
          <Choice key={c.id} type="checkbox" label={String(c.columnDef.header)} checked={c.getIsVisible()} disabled={!c.getCanHide()} onChange={c.getToggleVisibilityHandler()} />
        ))}
      </Drawer>
    </div>
  );
};
