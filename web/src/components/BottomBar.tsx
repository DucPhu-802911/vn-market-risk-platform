import React from 'react';
import { Bell, Ellipsis, House, Layers } from 'lucide-react';
import type { FunctionCode } from '../types/market';

const ITEMS: { code: FunctionCode; label: string; icon: React.ReactNode }[] = [
  { code: 'RISK', label: 'Today', icon: <House size={24} strokeWidth={1.8} /> },
  { code: 'ALRT', label: 'Alerts', icon: <Bell size={24} strokeWidth={1.8} /> },
  { code: 'DESK', label: 'Risk Desk', icon: <Layers size={24} strokeWidth={1.8} /> },
];

/** Phone navigation. Hidden from 900px up. */
export const BottomBar: React.FC<{ activeFn: FunctionCode; onNavigateFn: (fn: FunctionCode) => void; menuOpen: boolean; onOpenMenu: () => void }> = ({
  activeFn, onNavigateFn, menuOpen, onOpenMenu,
}) => (
  <nav className="bottom-bar" aria-label="Main screens">
    {ITEMS.map((it) => (
      <button key={it.code} type="button" aria-current={activeFn === it.code ? 'page' : undefined} onClick={() => onNavigateFn(it.code)}>
        {it.icon}
        {it.label}
      </button>
    ))}
    <button type="button" aria-controls="main-menu" aria-expanded={menuOpen} onClick={onOpenMenu}>
      <Ellipsis size={24} strokeWidth={2.4} />
      More
    </button>
  </nav>
);
