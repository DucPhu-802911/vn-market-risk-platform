import React, { useCallback, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { GripVertical, Maximize2, Minimize2 } from 'lucide-react';
import { InfoTip } from './Tooltip';
import { useEscape, useFocusTrap } from './hooks';

export interface PanelProps {
  id: string;
  title: string;
  /** `primary`: the one panel that answers the screen's question. `supporting`: everything else. */
  level?: 'primary' | 'supporting';
  icon?: React.ReactNode;
  subtitle?: React.ReactNode;
  /** Quiet text at the right of the header, e.g. the data date. */
  meta?: React.ReactNode;
  /** One or two sentences behind the (i) next to the title. */
  info?: React.ReactNode;
  actions?: React.ReactNode;
  footer?: React.ReactNode;
  children: React.ReactNode;
  /** Adds the standard inner padding. Leave off for tables, which run edge to edge. */
  pad?: boolean;
  /** Panel takes its content's height. Leave off inside a grid cell. */
  autoHeight?: boolean;
  maximizable?: boolean;
  /** Shows the drag handle (`.panel-drag-handle`). */
  editing?: boolean;
  /** Only when the parent needs to know; otherwise the panel keeps this itself. */
  isMaximized?: boolean;
  onToggleMaximize?: (id: string) => void;
}

export const Panel: React.FC<PanelProps> = ({
  id,
  title,
  level,
  icon,
  subtitle,
  meta,
  info,
  actions,
  footer,
  children,
  pad = false,
  autoHeight = false,
  maximizable = true,
  editing = false,
  isMaximized,
  onToggleMaximize,
}) => {
  const [ownMax, setOwnMax] = useState(false);
  const maximized = isMaximized ?? ownMax;
  const toggle = useCallback(() => {
    if (onToggleMaximize) onToggleMaximize(id);
    else setOwnMax((m) => !m);
  }, [id, onToggleMaximize]);

  const slotRef = useRef<HTMLDivElement | null>(null);
  const backdropRef = useRef<HTMLDivElement | null>(null);
  const frameRef = useRef<HTMLElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  // One stable host node: content is moved, never unmounted, so drafts and charts survive maximise.
  const [host] = useState<HTMLDivElement>(() => {
    const el = document.createElement('div');
    el.className = 'grid-panel-portal-host';
    return el;
  });

  const wasMaximized = useRef(maximized);
  useLayoutEffect(() => {
    const target = maximized ? backdropRef.current : slotRef.current;
    if (target && host.parentElement !== target) target.appendChild(host);
    // Moving the node drops focus: put it back on the button that was pressed.
    if (wasMaximized.current !== maximized) buttonRef.current?.focus({ preventScroll: true });
    wasMaximized.current = maximized;
    return () => {
      if (host.parentElement === target) host.remove();
    };
  }, [maximized, host]);

  useFocusTrap(frameRef, maximized);
  useEscape(maximized, toggle);

  const content = (
    <section
      ref={frameRef}
      className={maximized ? 'panel panel-maximized-frame' : 'panel'}
      data-level={level}
      role={maximized ? 'dialog' : undefined}
      aria-modal={maximized ? true : undefined}
      aria-label={title}
    >
      <div className="panel-header">
        <div className="panel-header-left">
          {editing && !maximized && (
            <span className="panel-drag-handle" title="Drag to reposition panel">
              <GripVertical size={16} />
            </span>
          )}
          {icon && <span className="panel-icon">{icon}</span>}
          <div className="panel-titles">
            <h2 className="panel-title" title={title}>{title}</h2>
            {subtitle && <div className="panel-subtitle">{subtitle}</div>}
          </div>
          {info && <InfoTip label={`About ${title}`}>{info}</InfoTip>}
          {meta && !level && <span className="panel-meta">{meta}</span>}
        </div>
        <div className="panel-header-right">
          {meta && level && <span className="panel-meta">{meta}</span>}
          {actions}
          {maximizable && (
            <button
              ref={buttonRef}
              type="button"
              className="panel-icon-btn"
              onClick={toggle}
              title={maximized ? 'Restore panel (Esc)' : 'Maximize panel'}
              aria-label={maximized ? `Restore ${title}` : `Maximize ${title}`}
            >
              {maximized ? <Minimize2 size={16} /> : <Maximize2 size={15} />}
            </button>
          )}
        </div>
      </div>
      <div className={pad ? 'panel-body panel-body-pad' : 'panel-body'}>{children}</div>
      {footer && <div className="panel-footer">{footer}</div>}
    </section>
  );

  return (
    <>
      <div
        ref={slotRef}
        className={`grid-panel-slot${autoHeight ? ' is-auto' : ''}${maximized ? ' is-maximized' : ''}`}
      />
      {maximized &&
        createPortal(
          <div
            ref={backdropRef}
            className="panel-maximized-backdrop"
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) toggle();
            }}
          />,
          document.body
        )}
      {createPortal(content, host)}
    </>
  );
};
