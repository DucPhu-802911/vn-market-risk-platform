import React from 'react';
import { Panel } from './ui/Panel';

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

/** Older name of `ui/Panel`, kept for screens that still use it. New code imports `Panel`. */
export const GridPanel: React.FC<GridPanelProps> = ({
  headerActions,
  isLocked = false,
  isMaximized = false,
  noPad = true,
  onToggleMaximize,
  ...rest
}) => (
  <Panel
    {...rest}
    actions={headerActions}
    editing={!isLocked}
    isMaximized={isMaximized}
    maximizable={Boolean(onToggleMaximize)}
    onToggleMaximize={onToggleMaximize}
    pad={!noPad}
  />
);
