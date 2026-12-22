import React from 'react';
import {
  Bell, SquareCheck, Calendar, Cpu, Database, FileText, FlaskConical, Layers, Grid2x2, List, Network, ShieldCheck, TrendingUp, Users,
} from 'lucide-react';
import type { FunctionCode } from '../types/market';

export interface NavItem {
  code: FunctionCode;
  label: string;
  /** Full name for the tooltip when it differs from the label. */
  title?: string;
  icon: React.ReactNode;
}

const size = { size: 20, strokeWidth: 1.8 } as const;

export const NAV_GROUPS: { title: string; items: NavItem[] }[] = [
  {
    title: 'Monitor',
    items: [
      { code: 'RISK', label: "Today's Risk", icon: <TrendingUp {...size} /> },
      { code: 'SCR', label: 'Scorecard', icon: <Grid2x2 {...size} /> },
      { code: 'ALRT', label: 'Alerts', icon: <Bell {...size} /> },
      { code: 'MLST', label: 'Marginability', icon: <Layers {...size} /> },
    ],
  },
  {
    title: 'Simulate',
    items: [
      { code: 'STRS', label: 'Stress Test', icon: <FlaskConical {...size} /> },
      { code: 'BOOK', label: 'Loan Book', icon: <Database {...size} /> },
    ],
  },
  {
    title: 'Review',
    items: [
      { code: 'DESK', label: 'Risk Desk', icon: <Users {...size} /> },
      { code: 'CALL', label: 'Call List', icon: <List {...size} /> },
      { code: 'MEMO', label: 'Risk Memo', icon: <FileText {...size} /> },
      { code: 'AUDIT', label: 'Audit', icon: <ShieldCheck {...size} /> },
    ],
  },
  {
    title: 'System',
    items: [
      { code: 'BRF', label: 'Morning Brief', icon: <Calendar {...size} /> },
      { code: 'VAL', label: 'Validation', icon: <SquareCheck {...size} /> },
      { code: 'PIPE', label: 'Pipeline', icon: <Network {...size} /> },
      { code: 'AI', label: 'AI Analyst', icon: <Cpu {...size} /> },
    ],
  },
];

export const SCREEN_TITLES: Record<FunctionCode, string> = {
  RISK: "Today's Risk",
  SCR: 'Scorecard',
  ALRT: 'Alerts',
  STRS: 'Stress Test',
  BOOK: 'Loan Book',
  DESK: 'Risk Desk',
  CALL: 'Call List',
  AUDIT: 'Audit',
  MEMO: 'Risk Memo',
  MLST: 'Marginability',
  BRF: 'Morning Brief',
  VAL: 'Validation',
  PIPE: 'Pipeline',
  AI: 'AI Analyst',
  SEC: 'Security Analysis',
};
