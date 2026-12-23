import React, { useRef } from 'react';
import { ChartCandlestick, Maximize, PanelLeftClose, PanelLeftOpen, RotateCcw, Settings, SquareStack, X } from 'lucide-react';
import type { FunctionCode, WorkspacePreset } from '../types/market';
import { Menu, MenuItem } from './ui/overlays';
import { IconButton } from './ui/controls';
import { useEscape, useFocusTrap } from './ui/hooks';
import { NAV_GROUPS } from './nav';

export const Logo: React.FC = () => (
  <svg width="35" height="21" viewBox="0 0 35 21" fill="currentColor" aria-hidden="true">
    <path d="M0 20 9 3h7L7 20H0ZM9.5 20l9-17h7l-9 17h-7ZM19 20l9-17h7l-9 17h-7Z" />
  </svg>
);

export const PRESETS: { id: WorkspacePreset; label: string }[] = [
  { id: 'default', label: 'Risk Desk Default' },
  { id: 'broker', label: 'Morning Broker View' },
  { id: 'compact', label: 'Compact Monitor' },
];

interface SidebarProps {
  collapsed: boolean;
  onToggleCollapsed: () => void;
  /** Phone only: the same rail slides in over the page. */
  phone: boolean;
  open: boolean;
  onClose: () => void;
  activeFn: FunctionCode;
  onNavigateFn: (fn: FunctionCode) => void;
  activePreset: WorkspacePreset;
  onSelectPreset: (preset: WorkspacePreset) => void;
  onResetGrid: () => void;
  selectedTicker: string;
  onSelectTicker: (ticker: string) => void;
}

function toggleFullscreen(): void {
  if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
  else document.documentElement.requestFullscreen?.().catch(() => {});
}

export const Sidebar: React.FC<SidebarProps> = ({
  collapsed, onToggleCollapsed, phone, open, onClose, activeFn, onNavigateFn, activePreset, onSelectPreset, onResetGrid,
  selectedTicker, onSelectTicker,
}) => {
  const ref = useRef<HTMLElement>(null);
  useFocusTrap(ref, phone && open);
  useEscape(phone && open, onClose);
  const go = (action: () => void) => () => {
    action();
    onClose();
  };
  // A ticker page belongs to the Scorecard.
  const current = activeFn === 'SEC' ? 'SCR' : activeFn;

  return (
    <>
      {phone && open && <div className="sidebar-scrim" onMouseDown={onClose} />}
      <nav
        ref={ref}
        id="main-menu"
        className={`sidebar${collapsed && !phone ? ' collapsed' : ''}${open ? ' is-open' : ''}`}
        aria-label="Main"
      >
        <button type="button" className="brand" onClick={go(() => onNavigateFn('RISK'))} aria-label="VN Market Risk, go to Today's Risk">
          <Logo />
          <span>VN Market Risk</span>
        </button>
        <span className="sidebar-close">
          <IconButton label="Close menu" onClick={onClose}><X size={22} /></IconButton>
        </span>

        {NAV_GROUPS.map((group) => (
          <div key={group.title} className="nav-group">
            <h2>{group.title}</h2>
            {group.items.map((item) => (
              <button
                key={item.code}
                type="button"
                className="nav-item"
                onClick={go(() => onNavigateFn(item.code))}
                title={`${item.label} [${item.code}]`}
                aria-label={item.label}
                aria-current={current === item.code ? 'page' : undefined}
              >
                {item.icon}
                <span>{item.label}</span>
              </button>
            ))}
          </div>
        ))}

        <div className="sidebar-foot">
          <Menu
            label="Workspace"
            side="top"
            align="left"
            trigger={(p) => (
              <button type="button" className="workspace-button" title="Workspace menu" aria-label="Demo workspace" {...p}>
                <span>Demo workspace</span>
                <Settings size={20} strokeWidth={1.8} />
              </button>
            )}
          >
            <div className="menu-heading">Today's Risk layout</div>
            {PRESETS.map((p) => (
              <MenuItem key={p.id} checked={activePreset === p.id} icon={<SquareStack size={16} />} onSelect={go(() => onSelectPreset(p.id))}>
                {p.label}
              </MenuItem>
            ))}
            <MenuItem icon={<RotateCcw size={16} />} onSelect={go(onResetGrid)}>Reset layout</MenuItem>
            <div className="menu-sep" />
            <MenuItem icon={<ChartCandlestick size={16} />} title="Security Analysis [SEC]" onSelect={go(() => onSelectTicker(selectedTicker))}>
              Security analysis: {selectedTicker}
            </MenuItem>
            {!phone && (
              <>
                <MenuItem icon={<Maximize size={16} />} onSelect={toggleFullscreen}>Full screen</MenuItem>
                <MenuItem icon={collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />} onSelect={onToggleCollapsed}>
                  {collapsed ? 'Expand menu' : 'Collapse menu'}
                </MenuItem>
              </>
            )}
          </Menu>
        </div>
      </nav>
    </>
  );
};
