import React, { useEffect, useRef, useState } from 'react';
import { Command, defaultFilter } from 'cmdk';
import {
  Flame,
  Layers,
  Moon,
  RotateCcw,
  Search,
  Sun,
} from 'lucide-react';
import {
  DashboardBundle,
  FunctionCode,
  ThemeMode,
} from '../types/market';
import { SignedPct, TierBadge } from './TickerBadges';

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  bundle: DashboardBundle;
  theme: ThemeMode;
  onNavigateFn: (fn: FunctionCode) => void;
  onSelectTicker: (ticker: string) => void;
  onSelectSector: (sector: string) => void;
  onToggleTheme: () => void;
  onResetGrid: () => void;
  onRunQuickStress: () => void;
}

const FUNCTIONS: { code: FunctionCode; title: string; desc: string }[] = [
  { code: 'RISK', title: "Today's Risk", desc: 'Margin cuts to review, alerts and market context' },
  { code: 'SCR', title: 'Risk Scorecard', desc: 'Sortable and groupable table of all tickers' },
  { code: 'ALRT', title: 'Risk Alerts Center', desc: 'Tier downgrades, floor streaks, score spikes' },
  { code: 'STRS', title: 'Margin Stress Test', desc: 'Interactive 5,000-account margin shock simulator (HOSE ±7% / HNX ±10% bands)' },
  { code: 'BOOK', title: 'Loan Book Upload', desc: 'In-memory CSV margin book analyzer, LTV, concentration & 3-scenario stress test' },
  { code: 'DESK', title: 'Risk Desk Proposals', desc: 'Full-market ticker proposals, maker/checker decisions & batch approvals' },
  { code: 'CALL', title: 'Account Call List', desc: 'Approved-policy early-warning margin call & force-sell accounts' },
  { code: 'AUDIT', title: 'Desk Audit & History', desc: 'Immutable audit trail, versioned policy diffs & SHA-256 exports' },
  { code: 'MEMO', title: 'Daily Risk Memo', desc: 'Grounded Vietnamese daily memo with cited regulations, maker edit & checker approval' },
  { code: 'MLST', title: 'Marginability Model', desc: 'Phase 2 ineligibility model vs baselines, HOSE/HNX breakdown & top-50 watchlist' },
  { code: 'BRF', title: 'Morning Market Brief', desc: '7:30 AM daily brief archive & HTML email preview' },
  { code: 'VAL', title: 'Walk-Forward Validation', desc: 'Out-of-sample Precision@K, Lift & baseline comparison' },
  { code: 'PIPE', title: 'Pipeline Health & DQ', desc: 'Medallion runs & data quality quarantine log' },
  { code: 'SEC', title: 'Security Analysis', desc: 'OHLC candles + volume, 6-factor breakdown, drawdown & peer metrics' },
  { code: 'AI', title: 'AI Risk Analyst', desc: 'Grounded Gemini risk Q&A with numeric guard (offline synthesis on static hosts)' },
];

const FN_CODES = new Set<string>(FUNCTIONS.map((f) => f.code));

/**
 * Ranking on top of cmdk's fuzzy scorer:
 *   1. exact function code (`STRS`, `SEC`)   -> pinned to the top, Enter jumps instantly
 *   2. exact ticker symbol (`SHS`)
 *   3. function-code / ticker prefix (`ST` -> STRS)
 *   4. cmdk default fuzzy score over the full item text
 * Item `value` strings start with "<CODE> " and carry `keywords` for descriptions.
 */
const terminalFilter = (value: string, search: string, keywords?: string[]): number => {
  const q = search.trim().toUpperCase();
  if (!q) return 1;
  const head = value.split(' ')[0].toUpperCase();
  if (head === q) return FN_CODES.has(head) ? 1 : 0.99;
  if (head.startsWith(q)) return FN_CODES.has(head) ? 0.97 : 0.95;
  // Drop cmdk's long tail of scattered-letter matches (`PDR` -> "DXP Doan Xa Port"): below 0.1 the
  // characters only line up across unrelated words.
  const fuzzy = defaultFilter(value, search, keywords);
  return fuzzy >= 0.1 ? fuzzy * 0.9 : 0;
};

export const CommandPalette: React.FC<CommandPaletteProps> = ({
  open,
  onClose,
  bundle,
  theme,
  onNavigateFn,
  onSelectTicker,
  onSelectSector,
  onToggleTheme,
  onResetGrid,
  onRunQuickStress,
}) => {
  const [search, setSearch] = useState('');
  const listRef = useRef<HTMLDivElement>(null);
  // Groups are re-ordered on every keystroke; start each result list at the top.
  useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = 0;
  }, [search]);
  useEffect(() => {
    if (open) setSearch('');
  }, [open]);
  useEffect(() => {
    if (!open) return;
    // Capture phase + stopPropagation: Escape closes ONLY the palette, and does not also
    // restore a maximized grid panel listening on window in the bubble phase.
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, onClose]);

  if (!open) return null;

  const quickScenario = bundle.stress_test.scenarios[0];
  // cmdk 1.1 does not reliably reorder groups by best item score, so rank groups ourselves:
  // a query that is a ticker prefix (and not a function-code prefix) lists Securities first,
  // which also makes the ticker the default Enter target (`PDR` + Enter -> [SEC] PDR).
  const q = search.trim().toUpperCase();
  const tickerFirst =
    q.length > 0 &&
    !FUNCTIONS.some((f) => f.code.startsWith(q)) &&
    bundle.scorecard.some((r) => r.ticker.startsWith(q));

  const securities = (
    <Command.Group key="securities" value="securities" heading={`Tickers (${bundle.scorecard.length}, ${bundle.meta.universe_name})`}>
      {bundle.scorecard.map((row) => (
        <Command.Item
          key={row.ticker}
          value={`${row.ticker} ${row.company_name} ${row.exchange} ${row.sector} Tier ${row.risk_tier}`}
          onSelect={() => {
            onSelectTicker(row.ticker);
            onClose();
          }}
        >
          <div className="cmdk-row">
            <span className="ticker">{row.ticker}</span>
            <span className="cmdk-name">{row.company_name}</span>
            <span className="cmdk-sub nowrap">{row.sector}</span>
          </div>
          <div className="cmdk-row">
            <TierBadge tier={row.risk_tier} />
            <SignedPct value={row.change_1d_pct} />
          </div>
        </Command.Item>
      ))}
    </Command.Group>
  );

  const functions = (
    <Command.Group key="functions" heading="Screens" value="functions">
      {FUNCTIONS.map((f) => (
        <Command.Item
          key={f.code}
          value={`${f.code} ${f.title} ${f.desc}`}
          onSelect={() => {
            onNavigateFn(f.code);
            onClose();
          }}
        >
          <div>
            <div>{f.title}</div>
            <div className="cmdk-sub">{f.desc}</div>
          </div>
          <span className="fn-code">{f.code}</span>
        </Command.Item>
      ))}
    </Command.Group>
  );

  return (
    <div
      className="cmdk-overlay"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="cmdk-dialog" role="dialog" aria-modal="true" aria-label="Command palette">
        <Command label="Command Palette" filter={terminalFilter} loop>
          <div className="cmdk-input-wrap">
            <Search size={20} />
            <Command.Input
              autoFocus
              value={search}
              onValueChange={setSearch}
              className="cmdk-input"
              placeholder="Ticker, screen, function code or sector"
            />
            <span className="kbd-cap">Esc</span>
          </div>

          <Command.List ref={listRef}>
            <Command.Empty>No ticker, screen or sector matches that. Try a symbol such as SHS.</Command.Empty>

            {tickerFirst ? [securities, functions] : [functions, securities]}

            <Command.Group heading="Sectors" value="sectors">
              {bundle.sectors.map((sec) => (
                <Command.Item
                  key={sec.sector}
                  value={`${sec.sector} ICB sector`}
                  keywords={['sector', sec.top_risk_ticker]}
                  onSelect={() => {
                    onSelectSector(sec.sector);
                    onClose();
                  }}
                >
                  <div className="cmdk-row">
                    <Layers size={16} />
                    <span>{sec.sector}</span>
                    <span className="cmdk-sub">
                      ({sec.ticker_count} tickers, top risk: {sec.top_risk_ticker})
                    </span>
                  </div>
                  <SignedPct value={sec.change_1d_pct} />
                </Command.Item>
              ))}
            </Command.Group>

            <Command.Group heading="Actions" value="actions">
              <Command.Item
                value="THEME toggle dark terminal classic light"
                onSelect={() => {
                  onToggleTheme();
                  onClose();
                }}
              >
                <div className="cmdk-row">
                  {theme === 'classic' ? <Moon size={16} /> : <Sun size={16} />}
                  <span>
                    Switch to {theme === 'classic' ? 'dark' : 'light'} theme
                  </span>
                </div>
                <span className="fn-code">THEME</span>
              </Command.Item>

              <Command.Item
                value="RESET layout grid default workspace"
                onSelect={() => {
                  onResetGrid();
                  onClose();
                }}
              >
                <div className="cmdk-row">
                  <RotateCcw size={16} />
                  <span>Reset panel layout</span>
                </div>
                <span className="fn-code">RESET</span>
              </Command.Item>

              {quickScenario && (
                <Command.Item
                  value={`SHOCK run stress test ${quickScenario.name}`}
                  onSelect={() => {
                    onRunQuickStress();
                    onClose();
                  }}
                >
                  <div className="cmdk-row">
                    <Flame size={16} />
                    <span>Run stress test: {quickScenario.name}</span>
                  </div>
                  <span className="fn-code">SHOCK</span>
                </Command.Item>
              )}
            </Command.Group>
          </Command.List>

          <div className="cmdk-footer">
            Up and Down to move, Enter to open, Esc to close
          </div>
        </Command>
      </div>
    </div>
  );
};
