import React from 'react';
import { ArrowRight, CircleAlert, CircleCheck, CloudOff, Inbox, Info, LoaderCircle, RefreshCw, TriangleAlert } from 'lucide-react';
import type { RiskTier } from '../../types/market';
import { Button } from './controls';

export type Tone = 'ok' | 'warn' | 'danger' | 'info' | 'neutral';

/** A state in words: Pending review, Approved, Stale. */
export const StatusLabel: React.FC<{ tone: Tone; outline?: boolean; icon?: React.ReactNode; children: React.ReactNode }> = ({
  tone, outline = false, icon, children,
}) => (
  <span className="status" data-tone={tone} data-outline={outline || undefined}>
    {icon}
    {children}
  </span>
);

/** Risk tier A to E. The letter is always there; colour never stands alone. */
export const TierBadge: React.FC<{ tier: RiskTier | string; size?: 's' | 'm' | 'l' }> = ({ tier, size = 's' }) => (
  <span className={`tier-badge tier-${tier}`} data-size={size} title={`Risk level ${tier} (A lowest, E highest)`}>
    {tier}
  </span>
);

/** `30% → 20%`; the second figure is marked when it is lower. */
export const RatioChange: React.FC<{ from: string; to: string; isCut: boolean }> = ({ from, to, isCut }) => (
  <span className="ratio">
    {from}
    <ArrowRight size={20} strokeWidth={1.8} aria-label="to" />
    <span className={isCut ? 'is-cut' : undefined}>{to}</span>
  </span>
);

/** Table in the house style. Cells use `num` (right) or `mid` (centred); the wrapper scrolls. */
export const Table: React.FC<React.TableHTMLAttributes<HTMLTableElement>> = ({ children, ...rest }) => (
  <div className="table-wrap">
    <table className="table" {...rest}>{children}</table>
  </div>
);

/** Props that make a `<tr>` work by mouse and keyboard. */
export function rowAction(onActivate: () => void, label: string, selected?: boolean): React.HTMLAttributes<HTMLTableRowElement> {
  return {
    className: `is-clickable${selected ? ' is-selected' : ''}`,
    tabIndex: 0,
    'aria-label': label,
    'aria-selected': selected,
    onClick: onActivate,
    onKeyDown: (e) => {
      if (e.target !== e.currentTarget || (e.key !== 'Enter' && e.key !== ' ')) return;
      e.preventDefault();
      onActivate();
    },
  };
}

/** One value on a track. Say what `max` is in the panel's info tip when it is not 100. */
export const Bar: React.FC<{
  value: number;
  max: number;
  label: string;
  tier?: RiskTier | string;
  tone?: 'warn' | 'danger';
  /** Text drawn on the bar (27px tall); it moves outside when the fill is too short for it. */
  text?: string;
}> = ({ value, max, label, tier, tone, text }) => {
  const pct = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0;
  const inside = pct >= 18; // narrower fills cannot hold the text on a phone
  return (
    <span className="bar" role="img" aria-label={label} data-tier={tier} data-tone={tone} data-labelled={text ? true : undefined}>
      <span style={{ width: `${pct}%` }}>{text && inside && <span className="bar-label">{text}</span>}</span>
      {text && !inside && <span className="bar-label is-outside" style={{ left: `${pct}%` }}>{text}</span>}
    </span>
  );
};

/** Parts of a whole: advancing, flat and falling stocks. */
/** `tight`: a short bar, where a narrow part shows its count without the word. The label keeps every word. */
export const SplitBar: React.FC<{ tight?: boolean; parts: { value: number; text: string; fill: 'up' | 'flat' | 'down' }[] }> = ({ tight = false, parts }) => {
  const total = parts.reduce((s, p) => s + p.value, 0);
  return (
    <span className="split-bar" role="img" aria-label={parts.map((p) => p.text).join(', ')}>
      {parts.map((p) => (
        <span key={p.fill} data-fill={p.fill} style={{ flexGrow: p.value, flexBasis: 0 }}>
          {total === 0 || p.value / total < 0.12 ? '' : tight && p.value / total < 0.25 ? p.value : p.text}
        </span>
      ))}
    </span>
  );
};

/** One line of figures split by thin rules. Each child is one figure. */
export const StatStrip: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div className="panel stat-strip" role="group" aria-label={label}>{children}</div>
);

const NOTICE_ICONS: Record<Tone, React.ReactNode> = {
  ok: <CircleCheck size={18} />,
  warn: <TriangleAlert size={18} />,
  danger: <CircleAlert size={18} />,
  info: <Info size={18} />,
  neutral: <Info size={18} />,
};

/** A message about the screen or a panel: what happened, then what to do. */
export const Notice: React.FC<{ tone: Tone; title?: string; children?: React.ReactNode; action?: React.ReactNode; icon?: React.ReactNode }> = ({
  tone, title, children, action, icon,
}) => (
  <div className="notice" data-tone={tone} role={tone === 'danger' ? 'alert' : 'status'}>
    {icon ?? NOTICE_ICONS[tone]}
    <div className="notice-text">
      {title && <strong>{title} </strong>}
      {children}
    </div>
    {action}
  </div>
);

/**
 * What a panel shows when it has no data to show.
 * `empty`: loaded, nothing there. `waiting`: server asleep or recomputing (HTTP 202). `error`: failed.
 */
export const StateBlock: React.FC<{
  kind: 'empty' | 'waiting' | 'error';
  title: string;
  children?: React.ReactNode;
  onRetry?: () => void;
  action?: React.ReactNode;
}> = ({ kind, title, children, onRetry, action }) => (
  <div className="state" role={kind === 'error' ? 'alert' : 'status'}>
    {kind === 'empty' && <Inbox size={26} strokeWidth={1.6} />}
    {kind === 'waiting' && <LoaderCircle size={26} strokeWidth={1.8} className="is-busy" />}
    {kind === 'error' && <CloudOff size={26} strokeWidth={1.6} />}
    <div className="state-text">
      <div className="state-title">{title}</div>
      {children}
    </div>
    {action}
    {onRetry && <Button size="s" icon={<RefreshCw size={15} />} onClick={onRetry}>Try again</Button>}
  </div>
);

/** Placeholder rows for the first load. */
export const Skeleton: React.FC<{ rows?: number; label: string }> = ({ rows = 3, label }) => (
  <div className="skeleton" role="status" aria-label={label}>
    {Array.from({ length: rows }, (_, i) => (
      <div key={i}><i /><i /><i /></div>
    ))}
  </div>
);

/** Colour key for a chart series. `color` is a CSS value such as `seriesVar(0)`. */
export const Swatch: React.FC<{ color: string }> = ({ color }) => (
  <span className="swatch" style={{ '--swatch': color } as React.CSSProperties} />
);

/** Required next to every lightweight-charts chart. */
export const TradingViewCredit: React.FC = () => (
  <a className="tv-credit" href="https://www.tradingview.com/" target="_blank" rel="noreferrer">
    <svg width="19" height="10" viewBox="0 0 36 18" fill="currentColor" aria-hidden="true">
      <path d="M14 18H7V7H0V0h14v18ZM28 18h-8L27.500 0h8L28 18Z" />
      <circle cx="20" cy="3.500" r="3.500" />
    </svg>
    TradingView
  </a>
);
