import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ColumnDef,
  SortingState,
  VisibilityState,
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  useReactTable,
} from '@tanstack/react-table';
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  Columns3,
  Download,
  Search,
} from 'lucide-react';
import { DashboardBundle, ExchangeFilter, RiskTier, ScorecardRow } from '../types/market';
import { RiskScoreBar, SignedPct, TierBadge } from '../components/TickerBadges';
import { exportToCsv, fmtNum, fmtPct } from '../utils/format';

interface ScorecardViewProps {
  bundle: DashboardBundle;
  initialSectorFilter: string;
  onSelectTicker: (ticker: string) => void;
}

type GroupByMode = 'none' | 'sector' | 'risk_tier' | 'exchange';

const TIERS: ('ALL' | RiskTier)[] = ['ALL', 'A', 'B', 'C', 'D', 'E'];

const colAlign = (def: ColumnDef<ScorecardRow>): string =>
  (def.meta as { align?: string } | undefined)?.align ?? '';

export const ScorecardView: React.FC<ScorecardViewProps> = ({
  bundle,
  initialSectorFilter,
  onSelectTicker,
}) => {
  const [search, setSearch] = useState('');
  const [tierFilter, setTierFilter] = useState<'ALL' | RiskTier>('ALL');
  const [sectorFilter, setSectorFilter] = useState<string>(initialSectorFilter || 'ALL');
  const [exchangeFilter, setExchangeFilter] = useState<ExchangeFilter>('ALL');
  const [groupBy, setGroupBy] = useState<GroupByMode>('none');
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});
  const [sorting, setSorting] = useState<SortingState>([{ id: 'risk_score', desc: true }]);
  const [columnVisibility, setColumnVisibility] = useState<VisibilityState>({});
  const [showColPicker, setShowColPicker] = useState(false);
  const colPickerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setSectorFilter(initialSectorFilter || 'ALL');
  }, [initialSectorFilter]);

  // Close the column picker on outside click / Escape.
  useEffect(() => {
    if (!showColPicker) return;
    const onDown = (e: MouseEvent) => {
      if (colPickerRef.current && !colPickerRef.current.contains(e.target as Node)) {
        setShowColPicker(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setShowColPicker(false);
    };
    document.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [showColPicker]);

  const sectorOptions = useMemo(() => {
    const s = new Set(bundle.scorecard.map((r) => r.sector));
    return ['ALL', ...Array.from(s).sort()];
  }, [bundle.scorecard]);

  const exchangeCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    bundle.scorecard.forEach((r) => {
      counts[r.exchange] = (counts[r.exchange] ?? 0) + 1;
    });
    return counts;
  }, [bundle.scorecard]);
  const exchangeOptions: ExchangeFilter[] = (['ALL', 'HOSE', 'HNX'] as ExchangeFilter[]).filter(
    (ex) => ex === 'ALL' || exchangeCounts[ex]
  );

  const filteredData = useMemo(() => {
    const q = search.trim().toLowerCase();
    return bundle.scorecard.filter((r) => {
      if (exchangeFilter !== 'ALL' && r.exchange !== exchangeFilter) return false;
      if (tierFilter !== 'ALL' && r.risk_tier !== tierFilter) return false;
      if (sectorFilter !== 'ALL' && r.sector !== sectorFilter) return false;
      if (q) {
        const hay = `${r.ticker} ${r.company_name} ${r.exchange} ${r.index_group ?? ''} ${r.sector} ${r.reasons.join(' ')}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [bundle.scorecard, search, tierFilter, sectorFilter, exchangeFilter]);

  const columns = useMemo<ColumnDef<ScorecardRow>[]>(
    () => [
      {
        accessorKey: 'ticker',
        header: 'Ticker',
        cell: (info) => (
          <span style={{ whiteSpace: 'nowrap' }}>
            <span className="ticker-sym">{info.getValue<string>()}</span>{' '}
            <span className="exch-tag">{info.row.original.exchange}</span>
          </span>
        ),
      },
      {
        accessorKey: 'company_name',
        header: 'Company',
        cell: (info) => (
          <span className="ticker-sub" title={info.getValue<string>()}>
            {info.getValue<string>()}
          </span>
        ),
      },
      {
        accessorKey: 'sector',
        header: 'Sector',
        cell: (info) => (
          <span className="cell-clip" style={{ color: 'var(--text-secondary)', maxWidth: 80 }} title={info.getValue<string>()}>
            {info.getValue<string>()}
          </span>
        ),
      },
      {
        accessorKey: 'close',
        header: 'Close',
        meta: { align: 'right' },
        cell: (info) => <span className="mono">{fmtNum(info.getValue<number>(), 2)}</span>,
      },
      {
        accessorKey: 'change_1d_pct',
        header: '1D %',
        meta: { align: 'right' },
        cell: (info) => <SignedPct value={info.getValue<number>()} />,
      },
      {
        accessorKey: 'change_5d_pct',
        header: '5D %',
        meta: { align: 'right' },
        cell: (info) => <SignedPct value={info.getValue<number>()} />,
      },
      {
        accessorKey: 'vol_20d',
        header: 'Vol 20D',
        meta: { align: 'right' },
        cell: (info) => <span className="mono">{fmtNum(info.getValue<number>(), 1)}%</span>,
      },
      {
        accessorKey: 'beta_120d',
        header: 'Beta 120D',
        meta: { align: 'right' },
        cell: (info) => <span className="mono">{fmtNum(info.getValue<number>(), 2)}</span>,
      },
      {
        accessorKey: 'adtv_20d_bn_vnd',
        header: 'ADTV (Bn)',
        meta: { align: 'right' },
        cell: (info) => <span className="mono">{fmtNum(info.getValue<number>(), 1)}</span>,
      },
      {
        id: 'vol_ratio_20d',
        accessorFn: (r) => r.vol_ratio_20d ?? null,
        header: 'Vol / 20D',
        meta: { align: 'right' },
        sortUndefined: 'last',
        cell: (info) => {
          const v = info.getValue<number | null>();
          if (v === null || v === undefined) return <span className="mono num-flat">—</span>;
          return (
            <span
              className="mono"
              style={{ color: v >= 3 ? 'var(--warn)' : undefined, fontWeight: v >= 3 ? 700 : 400 }}
              title="Today's order-matched volume / 20-session average (>= 3.0x = volume spike)"
            >
              {fmtNum(v, 2)}x
            </span>
          );
        },
      },
      {
        accessorKey: 'max_drawdown_250d',
        header: 'MaxDD 250D',
        meta: { align: 'right' },
        cell: (info) => (
          <span className="mono num-neg">{fmtPct(info.getValue<number>(), 1, false)}</span>
        ),
      },
      {
        accessorKey: 'floor_streak',
        header: 'Floor Strk',
        meta: { align: 'right' },
        cell: (info) => {
          const v = info.getValue<number>();
          return (
            <span className={`mono ${v > 0 ? 'num-neg' : 'num-flat'}`} style={{ fontWeight: v > 0 ? 700 : 400 }}>
              {v}
            </span>
          );
        },
      },
      {
        accessorKey: 'risk_score',
        header: 'Risk Score',
        meta: { align: 'right' },
        cell: (info) => (
          <RiskScoreBar score={info.getValue<number>()} tier={info.row.original.risk_tier} />
        ),
      },
      {
        accessorKey: 'score_change_5d',
        header: '5D Δ',
        meta: { align: 'right' },
        cell: (info) => {
          const v = info.getValue<number>();
          const cls = v > 0 ? 'num-neg' : v < 0 ? 'num-pos' : 'num-flat';
          return (
            <span className={`mono ${cls}`}>
              {v > 0 ? '+' : ''}
              {v.toFixed(1)}
            </span>
          );
        },
      },
      {
        accessorKey: 'risk_tier',
        header: 'Tier',
        meta: { align: 'center' },
        cell: (info) => <TierBadge tier={info.getValue<RiskTier>()} />,
      },
      {
        accessorKey: 'suggested_margin_ratio',
        header: 'Margin %',
        meta: { align: 'right' },
        cell: (info) => (
          <span className="mono" style={{ fontWeight: 600 }}>
            {info.getValue<number>()}%
          </span>
        ),
      },
      {
        accessorKey: 'reasons',
        header: 'Top Risk Driver',
        enableSorting: false,
        cell: (info) => {
          const reasons = info.getValue<string[]>();
          // Lead driver only, so all 17 columns fit a 1440px desk without horizontal scroll;
          // the full driver list stays one hover away.
          return (
            <span
              style={{
                fontSize: 10.5,
                color: 'var(--text-secondary)',
                maxWidth: 114,
                display: 'inline-block',
                verticalAlign: 'bottom',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
              }}
              title={reasons.join(' | ')}
            >
              {reasons[0] || '—'}
            </span>
          );
        },
      },
    ],
    []
  );

  const table = useReactTable({
    data: filteredData,
    columns,
    state: { sorting, columnVisibility },
    onSortingChange: setSorting,
    onColumnVisibilityChange: setColumnVisibility,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  const sortedRows = table.getRowModel().rows;

  const groupedRows = useMemo(() => {
    if (groupBy === 'none') return null;
    const map = new Map<string, typeof sortedRows>();
    sortedRows.forEach((row) => {
      const key =
        groupBy === 'sector'
          ? row.original.sector
          : groupBy === 'exchange'
            ? row.original.exchange
            : `Tier ${row.original.risk_tier}`;
      const list = map.get(key) || [];
      list.push(row);
      map.set(key, list);
    });
    return Array.from(map.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [groupBy, sortedRows]);

  const handleExport = () => {
    const headers = [
      'Ticker',
      'Exchange',
      'Index Group',
      'Company',
      'Sector',
      'Close',
      '1D %',
      '5D %',
      'Vol 20D %',
      'Beta 120D',
      'ADTV Bn VND',
      'Volume / 20D Avg',
      'MaxDD 250D %',
      'Floor Streak',
      'Risk Score',
      '5D Delta',
      'Risk Tier',
      'Suggested Margin %',
      'Drivers',
    ];
    const rows = sortedRows.map((r) => {
      const d = r.original;
      return [
        d.ticker,
        d.exchange,
        d.index_group ?? '',
        d.company_name,
        d.sector,
        d.close,
        d.change_1d_pct,
        d.change_5d_pct,
        d.vol_20d,
        d.beta_120d,
        d.adtv_20d_bn_vnd,
        d.vol_ratio_20d ?? '',
        d.max_drawdown_250d,
        d.floor_streak,
        d.risk_score,
        d.score_change_5d,
        d.risk_tier,
        d.suggested_margin_ratio,
        d.reasons.join('; '),
      ];
    });
    exportToCsv(`vn_risk_scorecard_${bundle.meta.as_of_date}.csv`, headers, rows);
  };

  const toggleGroup = (key: string) => {
    setCollapsedGroups((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const renderRow = (row: (typeof sortedRows)[number]) => (
    <tr
      key={row.id}
      className="clickable"
      onClick={() => onSelectTicker(row.original.ticker)}
      title={`${row.original.company_name} — open [SEC]`}
    >
      {row.getVisibleCells().map((cell) => (
        <td key={cell.id} className={colAlign(cell.column.columnDef)}>
          {flexRender(cell.column.columnDef.cell, cell.getContext())}
        </td>
      ))}
    </tr>
  );

  return (
    <div className="view-container view-fill">
      <div className="view-header-bar">
        <div className="view-title-group">
          <span className="view-title">Margin Risk Scorecard</span>
          <span className="view-code-badge">SCR</span>
          <span className="view-subtitle">
            Showing {filteredData.length} of {bundle.scorecard.length} securities · As of {bundle.meta.as_of_date}
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <div style={{ position: 'relative' }}>
            <Search
              size={12}
              style={{
                position: 'absolute',
                left: 7,
                top: '50%',
                transform: 'translateY(-50%)',
                color: 'var(--text-muted)',
              }}
            />
            <input
              type="text"
              className="k-input"
              style={{ paddingLeft: 24, width: 170 }}
              placeholder="Filter ticker, driver..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>

          {exchangeOptions.length > 2 && (
            <div className="segmented" title="Filter by exchange" role="group" aria-label="Exchange filter">
              {exchangeOptions.map((ex) => (
                <button
                  key={ex}
                  type="button"
                  className={exchangeFilter === ex ? 'active' : ''}
                  aria-pressed={exchangeFilter === ex}
                  onClick={() => setExchangeFilter(ex)}
                >
                  {ex === 'ALL' ? `All (${bundle.scorecard.length})` : `${ex} (${exchangeCounts[ex]})`}
                </button>
              ))}
            </div>
          )}

          <div className="segmented" title="Filter by Risk Tier">
            {TIERS.map((t) => (
              <button
                key={t}
                type="button"
                className={tierFilter === t ? 'active' : ''}
                onClick={() => setTierFilter(t)}
              >
                {t === 'ALL' ? 'All Tiers' : t}
              </button>
            ))}
          </div>

          <select
            className="k-select"
            value={sectorFilter}
            onChange={(e) => setSectorFilter(e.target.value)}
            aria-label="Sector filter"
          >
            {sectorOptions.map((sec) => (
              <option key={sec} value={sec}>
                {sec === 'ALL' ? 'All Sectors' : sec}
              </option>
            ))}
          </select>

          <div className="segmented" title="Group rows (Perspective style)">
            <button
              type="button"
              className={groupBy === 'none' ? 'active' : ''}
              onClick={() => setGroupBy('none')}
            >
              Flat
            </button>
            <button
              type="button"
              className={groupBy === 'sector' ? 'active' : ''}
              onClick={() => setGroupBy('sector')}
            >
              By Sector
            </button>
            <button
              type="button"
              className={groupBy === 'risk_tier' ? 'active' : ''}
              onClick={() => setGroupBy('risk_tier')}
            >
              By Tier
            </button>
            {exchangeOptions.length > 2 && (
              <button
                type="button"
                className={groupBy === 'exchange' ? 'active' : ''}
                onClick={() => setGroupBy('exchange')}
              >
                By Exchange
              </button>
            )}
          </div>

          <div style={{ position: 'relative' }} ref={colPickerRef}>
            <button
              type="button"
              className={`btn ${showColPicker ? 'active' : ''}`}
              onClick={() => setShowColPicker((p) => !p)}
              aria-expanded={showColPicker}
            >
              <Columns3 size={12} /> Columns
            </button>
            {showColPicker && (
              <div className="popover-menu">
                <div
                  style={{
                    fontSize: 10,
                    fontWeight: 700,
                    textTransform: 'uppercase',
                    color: 'var(--text-muted)',
                    marginBottom: 5,
                  }}
                >
                  Visible Columns
                </div>
                {table.getAllLeafColumns().map((col) => (
                  <label
                    key={col.id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 6,
                      fontSize: 11,
                      padding: '2px 0',
                      cursor: 'pointer',
                    }}
                  >
                    <input
                      type="checkbox"
                      checked={col.getIsVisible()}
                      onChange={col.getToggleVisibilityHandler()}
                    />
                    <span>{String(col.columnDef.header)}</span>
                  </label>
                ))}
              </div>
            )}
          </div>

          <button type="button" className="btn" onClick={handleExport}>
            <Download size={12} /> Export CSV
          </button>
        </div>
      </div>

      <div className="panel panel-fill">
        <div className="panel-body">
          <table className="k-table k-table-pinned k-table-dense">
            <thead>
              {table.getHeaderGroups().map((hg) => (
                <tr key={hg.id}>
                  {hg.headers.map((header) => {
                    const align = colAlign(header.column.columnDef);
                    const sorted = header.column.getIsSorted();
                    const canSort = header.column.getCanSort();
                    const arrow =
                      sorted === 'asc' ? (
                        <ArrowUp size={10} />
                      ) : sorted === 'desc' ? (
                        <ArrowDown size={10} />
                      ) : null;
                    return (
                      <th
                        key={header.id}
                        className={`${align} ${canSort ? 'sortable' : ''} ${sorted ? 'sorted' : ''}`}
                        onClick={header.column.getToggleSortingHandler()}
                        aria-sort={
                          sorted === 'asc' ? 'ascending' : sorted === 'desc' ? 'descending' : undefined
                        }
                      >
                        {/* Right-aligned numeric columns get the arrow on the left so labels stay flush. */}
                        <span className="th-inner">
                          {align === 'right' && arrow}
                          {flexRender(header.column.columnDef.header, header.getContext())}
                          {align !== 'right' && arrow}
                        </span>
                      </th>
                    );
                  })}
                </tr>
              ))}
            </thead>
            <tbody>
              {groupedRows
                ? groupedRows.map(([groupKey, rows]) => {
                    const collapsed = Boolean(collapsedGroups[groupKey]);
                    const avg1d =
                      rows.reduce((acc, r) => acc + r.original.change_1d_pct, 0) / rows.length;
                    const avgScore =
                      rows.reduce((acc, r) => acc + r.original.risk_score, 0) / rows.length;
                    const avgMargin =
                      rows.reduce((acc, r) => acc + r.original.suggested_margin_ratio, 0) / rows.length;
                    const visibleCols = table.getVisibleLeafColumns().length;

                    return (
                      <React.Fragment key={groupKey}>
                        <tr className="group-row" onClick={() => toggleGroup(groupKey)}>
                          <td colSpan={visibleCols}>
                            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                                {collapsed ? <ChevronRight size={13} /> : <ChevronDown size={13} />}
                                <span>{groupKey}</span>
                                <span className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                                  ({rows.length} securities)
                                </span>
                              </span>
                              <span className="mono" style={{ fontSize: 10.5, display: 'inline-flex', gap: 14 }}>
                                <span>
                                  Avg 1D: <SignedPct value={avg1d} />
                                </span>
                                <span>Avg Risk: {avgScore.toFixed(1)}</span>
                                <span>Avg Margin: {avgMargin.toFixed(0)}%</span>
                              </span>
                            </div>
                          </td>
                        </tr>
                        {!collapsed && rows.map(renderRow)}
                      </React.Fragment>
                    );
                  })
                : sortedRows.map(renderRow)}
              {sortedRows.length === 0 && (
                <tr>
                  <td colSpan={table.getVisibleLeafColumns().length} className="empty-cell">
                    No securities match the current filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
