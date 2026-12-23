import React from 'react';
import { ArrowDown, ArrowUp, Move, RotateCcw } from 'lucide-react';
import type { WorkspacePreset } from '../../types/market';
import { Button, Choice, Drawer, IconButton } from '../../components/ui';
import { PRESETS } from '../../components/Sidebar';
import { PANEL_IDS, PANEL_NAMES, PanelId, SavedLayout, inOrder } from './layout';

export const CustomizeDrawer: React.FC<{
  open: boolean;
  onClose: () => void;
  saved: SavedLayout;
  available: (id: PanelId) => boolean;
  phone: boolean;
  onToggle: (id: PanelId) => void;
  onMove: (id: PanelId, step: -1 | 1) => void;
  preset: WorkspacePreset;
  onSelectPreset: (preset: WorkspacePreset) => void;
  onEdit: () => void;
}> = ({ open, onClose, saved, available, phone, onToggle, onMove, preset, onSelectPreset, onEdit }) => {
  const shown = inOrder(saved);
  const hidden = PANEL_IDS.filter((id) => !shown.includes(id) && available(id));
  const row = (id: PanelId, at: number) => (
    <li key={id}>
      <Choice
        type="checkbox"
        checked={at >= 0}
        // The answer to "what do I do today" always stays on the page.
        disabled={id === 'cuts'}
        onChange={() => onToggle(id)}
        label={<>{PANEL_NAMES[id].title}<small>{PANEL_NAMES[id].about}</small></>}
      />
      {at >= 0 && !phone && (
        <span>
          <IconButton label={`Move ${PANEL_NAMES[id].title} earlier`} disabled={at === 0} onClick={() => onMove(id, -1)}><ArrowUp size={17} /></IconButton>
          <IconButton label={`Move ${PANEL_NAMES[id].title} later`} disabled={at === shown.length - 1} onClick={() => onMove(id, 1)}><ArrowDown size={17} /></IconButton>
        </span>
      )}
    </li>
  );
  return (
    <Drawer
      open={open}
      onClose={onClose}
      title="Customize"
      footer={
        <>
          {!phone && <Button icon={<Move size={17} />} onClick={onEdit}>Drag and resize</Button>}
          <Button variant="primary" onClick={onClose}>Done</Button>
        </>
      }
    >
      <div className="customize">
        <h3>On this page</h3>
        <ul>{shown.map(row)}</ul>
        {hidden.length > 0 && <h3>More panels</h3>}
        <ul>{hidden.map((id) => row(id, -1))}</ul>
        <h3>Start from a layout</h3>
        <div className="customize-presets">
          {PRESETS.map((p) => (
            <Button key={p.id} size="s" icon={p.id === preset ? <RotateCcw size={15} /> : undefined} onClick={() => onSelectPreset(p.id)}>
              {p.id === preset ? `Reset ${p.label}` : p.label}
            </Button>
          ))}
        </div>
      </div>
    </Drawer>
  );
};
