import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { IconButton } from './controls';
import { useEscape, useFocusTrap } from './hooks';

/**
 * Side sheet from the right. Modal by default. `modal={false}` docks it under the top bar and leaves
 * the page usable (reviewing one row of a list); on phones it still covers the screen.
 */
export const Drawer: React.FC<{
  open: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
  modal?: boolean;
  /** CSS length, default 420px. */
  width?: string;
}> = ({ open, onClose, title, children, footer, modal = true, width }) => {
  const ref = useRef<HTMLElement>(null);
  useFocusTrap(ref, open && modal);
  useEscape(open, onClose);
  if (!open) return null;
  return createPortal(
    <>
      {modal && <div className="drawer-scrim" onMouseDown={onClose} />}
      <aside
        ref={ref}
        className="drawer"
        data-modal={modal}
        role={modal ? 'dialog' : 'region'}
        aria-modal={modal || undefined}
        aria-label={title}
        style={width ? ({ '--drawer-w': width } as React.CSSProperties) : undefined}
      >
        <div className="drawer-header">
          <h2>{title}</h2>
          <IconButton label={`Close ${title}`} onClick={onClose}><X size={22} /></IconButton>
        </div>
        <div className="drawer-body">{children}</div>
        {footer && <div className="drawer-footer">{footer}</div>}
      </aside>
    </>,
    document.body
  );
};

/**
 * Button plus a short list. `trigger` gets the props for the button; `children` are `<MenuItem>`s,
 * `<div className="menu-heading">` and `<div className="menu-sep">`.
 */
export const Menu: React.FC<{
  label: string;
  trigger: (props: { onClick: () => void; 'aria-haspopup': 'menu'; 'aria-expanded': boolean }) => React.ReactNode;
  children: React.ReactNode;
  side?: 'top' | 'bottom';
  align?: 'left' | 'right';
  className?: string;
}> = ({ label, trigger, children, side = 'bottom', align = 'right', className = '' }) => {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const close = useCallback(() => {
    setOpen(false);
    ref.current?.querySelector<HTMLElement>('[aria-haspopup]')?.focus();
  }, []);
  useEscape(open, close);
  useEffect(() => {
    if (!open) return;
    ref.current?.querySelector<HTMLElement>('.menu-item')?.focus();
    const away = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', away);
    return () => document.removeEventListener('mousedown', away);
  }, [open]);
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Tab') setOpen(false);
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    e.preventDefault();
    const items = [...(ref.current?.querySelectorAll<HTMLElement>('.menu-item:not(:disabled)') ?? [])];
    const at = items.indexOf(document.activeElement as HTMLElement);
    items[(at + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus();
  };
  return (
    <div ref={ref} className={`menu ${className}`}>
      {trigger({ onClick: () => setOpen((o) => !o), 'aria-haspopup': 'menu', 'aria-expanded': open })}
      {open && (
        <div className="menu-list" role="menu" aria-label={label} data-side={side} data-align={align} onKeyDown={onKeyDown} onClick={close}>
          {children}
        </div>
      )}
    </div>
  );
};

export const MenuItem: React.FC<{ icon?: React.ReactNode; checked?: boolean; onSelect: () => void; title?: string; children: React.ReactNode }> = ({
  icon, checked, onSelect, title, children,
}) => (
  <button
    type="button"
    className="menu-item"
    role={checked === undefined ? 'menuitem' : 'menuitemradio'}
    aria-checked={checked}
    title={title}
    onClick={onSelect}
  >
    {icon}
    {children}
  </button>
);
