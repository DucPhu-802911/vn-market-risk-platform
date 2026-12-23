import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import {
  DashboardBundle,
  FunctionCode,
  SecuritySubTab,
  ThemeMode,
  WorkspacePreset,
} from './types/market';
import { TopBar } from './components/TopBar';
import { Sidebar } from './components/Sidebar';
import { BottomBar } from './components/BottomBar';
import { ShellProvider } from './components/DataStatus';
import { SCREEN_TITLES } from './components/nav';
import { Button, PageHeader } from './components/ui';
import { publishDeskSession, markDeskOverviewDirty, useDeskOverview } from './utils/deskOverview';
import { PHONE, useMediaQuery } from './utils/useMediaQuery';
import { CommandPalette } from './components/CommandPalette';
import { TodayRiskView } from './views/TodayRiskView';
import { ScorecardView } from './views/ScorecardView';
import { AlertsView } from './views/AlertsView';
import { StressTestView } from './views/StressTestView';
import { BookUploadView } from './views/BookUploadView';
import { BriefView } from './views/BriefView';
import { ValidationView } from './views/ValidationView';
import { PipelineView } from './views/PipelineView';
import { SecurityView } from './views/SecurityView';
import { AiAnalystView } from './views/AiAnalystView';
import { DeskWorkspaceView } from './views/DeskWorkspaceView';

const THEME_STORAGE_KEY = 'vn_risk_theme_v1';

export const App: React.FC = () => {
  const [bundle, setBundle] = useState<DashboardBundle | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [activeFn, setActiveFn] = useState<FunctionCode>('RISK');
  const [selectedTicker, setSelectedTicker] = useState<string>('SHS');
  const [secSubTab, setSecSubTab] = useState<SecuritySubTab>('snapshot');
  const [scorecardSectorFilter, setScorecardSectorFilter] = useState<string>('ALL');
  const [stressPresetId, setStressPresetId] = useState<string | null>(null);

  // `null` follows the window width until the user chooses.
  const [collapseChoice, setCollapseChoice] = useState<boolean | null>(null);
  const narrow = useMediaQuery('(max-width: 1180px)');
  const sidebarCollapsed = collapseChoice ?? narrow;
  const phone = useMediaQuery(PHONE);
  const [menuOpen, setMenuOpen] = useState<boolean>(false);
  const [deskTicker, setDeskTicker] = useState<string | null>(null);
  const deskRole = useDeskOverview().role;
  const [paletteOpen, setPaletteOpen] = useState<boolean>(false);
  const [gridLocked, setGridLocked] = useState<boolean>(true);
  const [workspacePreset, setWorkspacePreset] = useState<WorkspacePreset>('default');
  const [riskResetSignal, setRiskResetSignal] = useState<number>(0);
  const [deskResetSignal, setDeskResetSignal] = useState<number>(0);

  const [theme, setTheme] = useState<ThemeMode>(() => {
    try {
      const saved = localStorage.getItem(THEME_STORAGE_KEY);
      if (saved === 'dark' || saved === 'classic') return saved;
    } catch {
      // ignore
    }
    return 'classic';
  });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // ignore
    }
  }, [theme]);

  const fetchBundle = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      // Resolve against Vite's base (not the current URL) so deep links like /risk/BVS still find the bundle.
      const bundleUrl = `${import.meta.env.BASE_URL}data/dashboard_bundle.json`;
      const res = await fetch(bundleUrl, { cache: 'no-cache' });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status} while loading ${bundleUrl}`);
      }
      const data = (await res.json()) as DashboardBundle;
      setBundle(data);
      if (data.scorecard?.length > 0) {
        const sorted = [...data.scorecard].sort((a, b) => b.risk_score - a.risk_score);
        setSelectedTicker((prev) =>
          data.scorecard.some((r) => r.ticker === prev) ? prev : sorted[0].ticker
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load dashboard data bundle.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchBundle();
  }, [fetchBundle]);

  // Global keyboard shortcuts: '/' or 'Ctrl+K' / 'Cmd+K' opens Command Palette
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((open) => !open);
        return;
      }
      if (e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey) {
        const tag = (e.target as HTMLElement | null)?.tagName;
        const isEditable =
          tag === 'INPUT' ||
          tag === 'TEXTAREA' ||
          tag === 'SELECT' ||
          (e.target as HTMLElement | null)?.isContentEditable;
        if (!isEditable) {
          e.preventDefault();
          setPaletteOpen(true);
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const handleNavigateFn = (fn: FunctionCode) => {
    if (fn === 'SCR') {
      setScorecardSectorFilter('ALL');
    }
    setDeskTicker(null);
    setActiveFn(fn);
  };

  const handleOpenDesk = (ticker?: string) => {
    setDeskTicker(ticker ?? null);
    setActiveFn('DESK');
  };

  const handleSelectTicker = (ticker: string, subTab: SecuritySubTab = 'snapshot') => {
    setSelectedTicker(ticker);
    setSecSubTab(subTab);
    setActiveFn('SEC');
  };

  const handleFilterSectorInScorecard = (sector: string) => {
    setScorecardSectorFilter(sector);
    setActiveFn('SCR');
  };

  const secTickers = useMemo(() => new Set((bundle?.scorecard ?? []).map((r) => r.ticker)), [bundle]);

  const isDeskView =
    activeFn === 'DESK' || activeFn === 'CALL' || activeFn === 'AUDIT' || activeFn === 'MEMO' || activeFn === 'MLST';

  // Decisions may have been taken on the Risk Desk: Today's Risk reads them again.
  useEffect(() => {
    if (isDeskView) markDeskOverviewDirty();
  }, [isDeskView]);

  // Each screen starts at its top.
  const mainRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (!isDeskView) mainRef.current?.scrollTo(0, 0);
  }, [activeFn, isDeskView]);

  const handleSelectPreset = (preset: WorkspacePreset) => {
    setWorkspacePreset(preset);
    setRiskResetSignal((n) => n + 1);
    setActiveFn('RISK');
  };

  const handleResetGrid = () => {
    if (isDeskView) {
      setDeskResetSignal((n) => n + 1);
    } else {
      setRiskResetSignal((n) => n + 1);
    }
  };

  const closeMenu = useCallback(() => setMenuOpen(false), []);

  const handleToggleTheme = () => {
    setTheme((prev) => (prev === 'classic' ? 'dark' : 'classic'));
  };

  const handleRunQuickStress = () => {
    setStressPresetId(bundle?.stress_test.scenarios[0]?.id ?? null);
    setActiveFn('STRS');
  };

  if (loading) {
    return (
      <div className="center-screen" role="status">
        <h1>VN Market Risk</h1>
        <p>Loading scores, prices and the stress book…</p>
      </div>
    );
  }

  if (error || !bundle) {
    return (
      <div className="center-screen" role="alert">
        <h1>Market data did not load</h1>
        <p>{error || 'The data file is missing.'} Check the connection and try again.</p>
        <p>
          Running locally? Build the file with <code>python scripts/build_dashboard_data.py</code>.
        </p>
        <Button variant="primary" icon={<RefreshCw size={16} />} onClick={fetchBundle}>Try again</Button>
      </div>
    );
  }

  return (
    <ShellProvider meta={bundle.meta}>
    <a className="skip-link" href="#content">Skip to content</a>
    <div className="app-shell">
      <Sidebar
        collapsed={sidebarCollapsed}
        onToggleCollapsed={() => setCollapseChoice(!sidebarCollapsed)}
        phone={phone}
        open={menuOpen}
        onClose={closeMenu}
        activeFn={activeFn}
        onNavigateFn={handleNavigateFn}
        activePreset={workspacePreset}
        onSelectPreset={handleSelectPreset}
        onResetGrid={handleResetGrid}
        selectedTicker={selectedTicker}
        onSelectTicker={handleSelectTicker}
      />

      <div className="app-main">
        <TopBar
          activeFn={activeFn}
          menuOpen={menuOpen}
          onOpenMenu={() => setMenuOpen(true)}
          onOpenPalette={() => setPaletteOpen(true)}
          theme={theme}
          onToggleTheme={handleToggleTheme}
          gridTools={isDeskView}
          gridLocked={gridLocked}
          onToggleGridLock={() => setGridLocked((l) => !l)}
          onResetGrid={handleResetGrid}
          onNavigateFn={handleNavigateFn}
          role={deskRole}
        />

        <main className="workspace-main" id="content" tabIndex={-1} ref={mainRef}>
          {/* For screens without their own PageHeader; shell.css hides it as soon as one renders. */}
          <div className="shell-header">
            <PageHeader className="is-shell" title={SCREEN_TITLES[activeFn]} />
          </div>

          {activeFn === 'RISK' && (
            <TodayRiskView
              bundle={bundle}
              theme={theme}
              gridLocked={gridLocked}
              onToggleGridLock={setGridLocked}
              preset={workspacePreset}
              onSelectPreset={handleSelectPreset}
              resetSignal={riskResetSignal}
              onNavigateFn={handleNavigateFn}
              onOpenDesk={handleOpenDesk}
              onSelectTicker={handleSelectTicker}
              onFilterSectorInScorecard={handleFilterSectorInScorecard}
            />
          )}

          {activeFn === 'SCR' && (
            <ScorecardView
              bundle={bundle}
              initialSectorFilter={scorecardSectorFilter}
              onSelectTicker={handleSelectTicker}
            />
          )}

          {activeFn === 'ALRT' && (
            <AlertsView bundle={bundle} onSelectTicker={handleSelectTicker} />
          )}

          {activeFn === 'STRS' && (
            <StressTestView
              bundle={bundle}
              presetScenarioId={stressPresetId}
              onSelectTicker={handleSelectTicker}
            />
          )}

          {activeFn === 'BOOK' && (
            <BookUploadView bundle={bundle} onSelectTicker={handleSelectTicker} />
          )}

          {isDeskView && (
            <DeskWorkspaceView
              activePanel={activeFn}
              gridLocked={gridLocked}
              resetSignal={deskResetSignal}
              onSelectTicker={handleSelectTicker}
              marginability={bundle?.marginability ?? null}
              secTickers={secTickers}
              focusTicker={deskTicker}
              onSessionPublished={publishDeskSession}
            />
          )}

          {activeFn === 'BRF' && (
            <BriefView bundle={bundle} onSelectTicker={handleSelectTicker} />
          )}

          {activeFn === 'VAL' && <ValidationView bundle={bundle} theme={theme} />}

          {activeFn === 'PIPE' && <PipelineView bundle={bundle} />}

          {activeFn === 'AI' && <AiAnalystView bundle={bundle} onSelectTicker={handleSelectTicker} />}

          {activeFn === 'SEC' && (
            <SecurityView
              bundle={bundle}
              ticker={selectedTicker}
              subTab={secSubTab}
              theme={theme}
              onSelectTicker={handleSelectTicker}
              onChangeSubTab={setSecSubTab}
              onOpenScorecard={() => handleNavigateFn('SCR')}
            />
          )}
        </main>

        <BottomBar activeFn={activeFn} onNavigateFn={handleNavigateFn} menuOpen={menuOpen} onOpenMenu={() => setMenuOpen(true)} />
      </div>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        bundle={bundle}
        theme={theme}
        onNavigateFn={handleNavigateFn}
        onSelectTicker={handleSelectTicker}
        onSelectSector={handleFilterSectorInScorecard}
        onToggleTheme={handleToggleTheme}
        onResetGrid={handleResetGrid}
        onRunQuickStress={handleRunQuickStress}
      />
    </div>
    </ShellProvider>
  );
};

export default App;
