import React from 'react';
import {
  Activity,
  Lock,
  Maximize,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  RotateCcw,
  Search,
  Sun,
  Unlock,
} from 'lucide-react';
import { BundleMeta, FunctionCode, ThemeMode } from '../types/market';

interface TopBarProps {
  meta: BundleMeta;
  activeFn: FunctionCode;
  sidebarCollapsed: boolean;
  onToggleSidebar: () => void;
  onOpenPalette: () => void;
  theme: ThemeMode;
  onToggleTheme: () => void;
  gridLocked: boolean;
  onToggleGridLock: () => void;
  onResetGrid: () => void;
  onNavigateFn: (fn: FunctionCode) => void;
}

const FN_TITLES: Record<FunctionCode, string> = {
  RISK: "Today's Risk",
  SCR: 'Risk Scorecard',
  ALRT: 'Risk Alerts',
  STRS: 'Margin Stress Test',
  BRF: 'Morning Brief',
  VAL: 'Walk-Forward Validation',
  PIPE: 'Pipeline Health',
  SEC: 'Security Analysis',
  AI: 'AI Risk Analyst',
};

export const TopBar: React.FC<TopBarProps> = ({
  meta,
  activeFn,
  sidebarCollapsed,
  onToggleSidebar,
  onOpenPalette,
  theme,
  onToggleTheme,
  gridLocked,
  onToggleGridLock,
  onResetGrid,
  onNavigateFn,
}) => {
  const toggleFullscreen = () => {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen?.().catch(() => {});
    } else {
      document.exitFullscreen?.().catch(() => {});
    }
  };

  return (
    <header className="topbar">
      <div className="topbar-left">
        <button
          type="button"
          className="shell-icon-btn"
          onClick={onToggleSidebar}
          title={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          {sidebarCollapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
        </button>

        <button
          type="button"
          className="brand-mark"
          onClick={() => onNavigateFn('RISK')}
          title="Return to Today's Risk [RISK]"
        >
          <span className="brand-icon">
            <Activity size={13} strokeWidth={2.3} />
          </span>
          <span>VN MARKET RISK</span>
          <span className="brand-tag">
            {meta.exchanges && meta.exchanges.length > 0 ? meta.exchanges.join(' + ') : 'HNX30'}
          </span>
        </button>

        <span className="topbar-crumb" aria-live="polite">
          <span className="fn-code">{activeFn}</span>
          <span className="topbar-crumb-label">{FN_TITLES[activeFn]}</span>
        </span>

        <button
          type="button"
          className="topbar-search-trigger"
          onClick={onOpenPalette}
          title="Open Command Palette (/ or Ctrl+K)"
        >
          <span className="topbar-search-left">
            <Search size={13} />
            <span>Search ticker, sector, or function code…</span>
          </span>
          <span className="kbd-cap">/</span>
        </button>
      </div>

      <div className="topbar-right">
        <div
          className="freshness-pill"
          tabIndex={0}
          aria-label={`Data as of ${meta.as_of_date}, mode ${meta.data_mode}`}
        >
          <span className={`status-dot ${meta.is_stale ? 'stale' : ''}`} />
          <span>EOD {meta.as_of_date}</span>
          <span className="hide-narrow" style={{ color: '#64748b' }}>·</span>
          <span className="hide-narrow" style={{ color: '#a5b4cf' }}>{meta.total_tickers} TICKERS</span>
          {meta.data_mode === 'eod_close_proxy' && (
            <span className="mode-flag hide-narrow" title={meta.data_mode_note}>
              PROXY LIQ
            </span>
          )}
          {meta.data_mode === 'ohlcv_live' && (
            <span className="mode-flag live hide-narrow" title={meta.data_mode_note}>
              LIVE OHLCV
            </span>
          )}
          <div className="freshness-tooltip" role="tooltip">
            <div style={{ fontWeight: 700, color: '#ffffff', marginBottom: 4 }}>
              Data Freshness &amp; Mode ({meta.data_mode})
            </div>
            <div style={{ marginBottom: 5 }}>{meta.data_mode_note}</div>
            <div className="mono" style={{ fontSize: 10, color: '#94a3b8' }}>
              Window: {meta.date_range.start} → {meta.date_range.end} ({meta.date_range.trading_days} sessions)
            </div>
            {meta.tickers_by_exchange && (
              <div className="mono" style={{ fontSize: 10, color: '#94a3b8', marginTop: 2 }}>
                Universe: {meta.universe_name} ·{' '}
                {Object.entries(meta.tickers_by_exchange)
                  .map(([ex, n]) => `${ex} ${n}`)
                  .join(' / ')}
                {meta.index_codes?.length ? ` · Indices ${meta.index_codes.join(', ')}` : ''}
              </div>
            )}
          </div>
        </div>

        {activeFn === 'RISK' && (
          <>
            <button
              type="button"
              className={`shell-icon-btn ${!gridLocked ? 'active' : ''}`}
              onClick={onToggleGridLock}
              title={gridLocked ? 'Unlock panel drag & resize' : 'Lock panel positions'}
            >
              {gridLocked ? <Lock size={13} /> : <Unlock size={13} />}
              <span className="btn-label">{gridLocked ? 'Locked' : 'Editing Grid'}</span>
            </button>
            <button
              type="button"
              className="shell-icon-btn"
              onClick={onResetGrid}
              title="Reset dashboard layout to default"
            >
              <RotateCcw size={13} />
            </button>
          </>
        )}

        <button
          type="button"
          className={`shell-icon-btn ${activeFn === 'AI' ? 'active' : ''}`}
          onClick={() => onNavigateFn('AI')}
          title="AI Risk Analyst [AI]"
          aria-label="Open AI Risk Analyst"
        >
          <span className="mono" style={{ fontSize: 10.5, fontWeight: 700 }}>[AI]</span>
        </button>

        <button
          type="button"
          className="shell-icon-btn"
          onClick={onToggleTheme}
          title={theme === 'classic' ? 'Switch to Dark Terminal theme' : 'Switch to Koyfin Classic light canvas'}
        >
          {theme === 'classic' ? <Moon size={13} /> : <Sun size={13} />}
          <span className="btn-label">{theme === 'classic' ? 'Dark' : 'Classic'}</span>
        </button>

        <button
          type="button"
          className="shell-icon-btn"
          onClick={toggleFullscreen}
          title="Toggle Fullscreen"
          aria-label="Toggle fullscreen"
        >
          <Maximize size={13} />
        </button>
      </div>
    </header>
  );
};
