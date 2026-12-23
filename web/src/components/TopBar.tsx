import React from 'react';
import { CircleUser, Lock, Menu as MenuIcon, Moon, RotateCcw, Search, Sun, Unlock } from 'lucide-react';
import type { FunctionCode, ThemeMode } from '../types/market';
import type { DeskRole } from '../types/desk';
import { DataStatus } from './DataStatus';
import { Logo } from './Sidebar';
import { SCREEN_TITLES } from './nav';
import { Menu, MenuItem } from './ui/overlays';
import { IconButton } from './ui/controls';

interface TopBarProps {
  activeFn: FunctionCode;
  menuOpen: boolean;
  onOpenMenu: () => void;
  onOpenPalette: () => void;
  theme: ThemeMode;
  onToggleTheme: () => void;
  /** Lock and reset for the Risk Desk grid. Today's Risk has them under Customize. */
  gridTools: boolean;
  gridLocked: boolean;
  onToggleGridLock: () => void;
  onResetGrid: () => void;
  onNavigateFn: (fn: FunctionCode) => void;
  role: DeskRole | null;
}

const ROLE_LABEL = { maker: 'Maker', checker: 'Checker' } as const;

export const TopBar: React.FC<TopBarProps> = ({
  activeFn, menuOpen, onOpenMenu, onOpenPalette, theme, onToggleTheme, gridTools, gridLocked, onToggleGridLock, onResetGrid, onNavigateFn, role,
}) => {
  const signedIn = role === 'maker' || role === 'checker' ? ROLE_LABEL[role] : null;
  return (
    <header className="topbar">
      <span className="sr-only" aria-live="polite">{SCREEN_TITLES[activeFn]}</span>
      <button type="button" className="topbar-menu" aria-label="Open menu" aria-controls="main-menu" aria-expanded={menuOpen} onClick={onOpenMenu}>
        <MenuIcon size={28} strokeWidth={1.8} />
      </button>
      <button type="button" className="brand topbar-brand" onClick={() => onNavigateFn('RISK')} aria-label="VN Market Risk, go to Today's Risk">
        <Logo />
        <span>VN Market Risk</span>
      </button>

      <button type="button" className="topbar-search" onClick={onOpenPalette} title="Search (/ or Ctrl+K)" aria-label="Search tickers or commands">
        <Search size={22} strokeWidth={1.8} />
        <span>Search tickers or commands</span>
        <kbd>/</kbd>
      </button>

      <div className="topbar-right">
        {gridTools && (
          <div className="topbar-tools">
            <button
              type="button"
              className="icon-btn"
              aria-pressed={!gridLocked}
              aria-label={gridLocked ? 'Layout Locked' : 'Editing Grid'}
              title={gridLocked ? 'Unlock panel drag and resize' : 'Lock panel positions'}
              onClick={onToggleGridLock}
            >
              {gridLocked ? <Lock size={18} /> : <Unlock size={18} />}
            </button>
            <button type="button" className="icon-btn" title="Reset dashboard layout to default" onClick={onResetGrid}>
              <RotateCcw size={18} />
            </button>
          </div>
        )}
        <DataStatus />
        <span className="topbar-rule" />
        <IconButton label={theme === 'classic' ? 'Switch to dark theme' : 'Switch to light theme'} onClick={onToggleTheme}>
          {theme === 'classic' ? <Moon size={23} strokeWidth={1.7} /> : <Sun size={23} strokeWidth={1.7} />}
        </IconButton>
        <Menu
          className="account-menu"
          label="Account"
          trigger={(p) => (
            <button
              type="button"
              className="account"
              data-role={signedIn ?? undefined}
              aria-label={signedIn ? `Account: demo ${signedIn.toLowerCase()}` : 'Sign in'}
              {...p}
            >
              {signedIn ? <span className="account-badge">{signedIn[0]}</span> : <CircleUser size={19} strokeWidth={1.8} />}
              {signedIn ?? 'Sign in'}
            </button>
          )}
        >
          <div className="menu-heading">
            {signedIn ? `Demo ${signedIn.toLowerCase()} account` : 'You are viewing as a visitor.'}
          </div>
          <MenuItem onSelect={() => onNavigateFn('DESK')}>
            {signedIn ? 'Switch or leave account on Risk Desk' : 'Choose a demo account on Risk Desk'}
          </MenuItem>
        </Menu>
      </div>
    </header>
  );
};
