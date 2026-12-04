import React, { useEffect } from 'react';
import { createPortal } from 'react-dom';
import { GripVertical, Maximize2, Minimize2 } from 'lucide-react';

interface GridPanelProps {
  id: string;
  title: string;
  meta?: React.ReactNode;
  headerActions?: React.ReactNode;
  isLocked?: boolean;
  isMaximized?: boolean;
  onToggleMaximize?: (id: string) => void;
  noPad?: boolean;
  children: React.ReactNode;
}

export const GridPanel: React.FC<GridPanelProps> = ({
  id,
  title,
  meta,
  headerActions,
  isLocked = false,
  isMaximized = false,
  onToggleMaximize,
  noPad = true,
  children,
}) => {
  useEffect(() => {
    if (!isMaximized || !onToggleMaximize) return;
    const onKey = (e: KeyboardEvent) => {
      // The command palette consumes Escape first (capture phase) when it is open.
      if (e.key === 'Escape' && !e.defaultPrevented) {
        onToggleMaximize(id);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [id, isMaximized, onToggleMaximize]);

  const panelContent = (
    <div
      className={isMaximized ? 'panel panel-maximized-frame' : 'panel'}
      role={isMaximized ? 'dialog' : undefined}
      aria-modal={isMaximized ? true : undefined}
      aria-label={isMaximized ? title : undefined}
    >
      <div className="panel-header">
        <div className="panel-header-left">
          {!isLocked && !isMaximized && (
            <span className="panel-drag-handle" title="Drag to reposition panel">
              <GripVertical size={12} />
            </span>
          )}
          <span className="panel-title">{title}</span>
          {meta && <span className="panel-meta">{meta}</span>}
        </div>
        <div className="panel-header-right">
          {headerActions}
          {onToggleMaximize && (
            <button
              type="button"
              className="panel-icon-btn"
              onClick={() => onToggleMaximize(id)}
              title={isMaximized ? 'Restore panel (Esc)' : 'Maximize panel'}
              aria-label={isMaximized ? `Restore ${title}` : `Maximize ${title}`}
            >
              {isMaximized ? <Minimize2 size={12} /> : <Maximize2 size={12} />}
            </button>
          )}
        </div>
      </div>
      <div className={noPad ? 'panel-body' : 'panel-body panel-body-pad'}>{children}</div>
    </div>
  );

  if (isMaximized) {
    // Portal to <body> so the overlay is never clipped by the scrolling workspace
    // or trapped inside a CSS-transformed react-grid-layout item.
    return createPortal(
      <div
        className="panel-maximized-backdrop"
        onMouseDown={(e) => {
          if (e.target === e.currentTarget && onToggleMaximize) {
            onToggleMaximize(id);
          }
        }}
      >
        {panelContent}
      </div>,
      document.body
    );
  }

  return panelContent;
};
