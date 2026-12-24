import React, { useMemo, useState } from 'react';
import { ArrowUpRight, ChevronRight } from 'lucide-react';
import type { DashboardBundle } from '../../types/market';
import { Button, Panel, Segmented, StateBlock } from '../../components/ui';
import { alertCount, describeAlert } from '../../utils/alertText';
import { fmtDay, plural } from '../../utils/display';

interface AlertsPanelProps {
  bundle: DashboardBundle;
  phone: boolean;
  /** Rows that fit the panel. */
  rows: number;
  maximized: boolean;
  onSelectTicker: (ticker: string) => void;
  onViewAll: () => void;
  frame: { editing: boolean; isMaximized: boolean; onToggleMaximize: (id: string) => void };
}

export const AlertsPanel: React.FC<AlertsPanelProps> = ({ bundle, phone, rows, maximized, onSelectTicker, onViewAll, frame }) => {
  const [scope, setScope] = useState<'today' | 'all'>('today');
  const all = bundle.alerts;
  const sessions = useMemo(() => new Set(all.map((a) => a.date)).size, [all]);
  const today = useMemo(() => all.filter((a) => a.date === bundle.meta.as_of_date), [all, bundle.meta.as_of_date]);
  // Volume alerts say less about lending, so the short list takes them last. Order is otherwise the feed's.
  const list = useMemo(() => {
    const from = phone && scope === 'today' ? today : all;
    return [...from].sort((a, b) => Number(a.alert_type === 'VOLUME_SPIKE') - Number(b.alert_type === 'VOLUME_SPIKE'));
  }, [phone, scope, today, all]);
  const shown = maximized ? list : list.slice(0, rows);
  const rest = list.length - shown.length;

  return (
    <Panel
      id="alerts"
      title="Risk alerts"
      level="supporting"
      autoHeight={phone}
      subtitle={phone ? undefined : `${alertCount(bundle)} in ${plural(sessions, 'session')}`}
      actions={<Button variant="link" iconEnd={<ArrowUpRight size={17} />} onClick={onViewAll}>View all</Button>}
      maximizable={!phone}
      info="A suggested margin comes from the Scorecard. The ratio that applies is decided on the Risk Desk, shown under margin cuts."
      {...frame}
    >
      {phone && (
        <div className="alerts-scope">
          <Segmented
            block
            label="Alert period"
            value={scope}
            onChange={setScope}
            options={[
              { value: 'today', label: <>Today <b>{today.length}</b></> },
              { value: 'all', label: <>{plural(sessions, 'session')} <b>{alertCount(bundle)}</b></> },
            ]}
          />
        </div>
      )}
      {list.length === 0 ? (
        <StateBlock kind="empty" title="No risk alerts">
          Nothing crossed an alert limit on {fmtDay(bundle.meta.as_of_date)}.
        </StateBlock>
      ) : (
        <ul className="list alerts-list">
          {shown.map((a) => {
            const v = describeAlert(a);
            return (
              <li key={a.id}>
                <button type="button" onClick={() => onSelectTicker(a.ticker)} title={a.title}>
                  <span className="alert-icon" data-tone={v.tone}>{v.icon}</span>
                  <span className="ticker">{a.ticker}</span>
                  <span className="alert-text">{v.text}</span>
                  {phone && scope === 'today'
                    ? <ChevronRight size={22} strokeWidth={1.8} />
                    : <time dateTime={a.date}>{fmtDay(a.date)}</time>}
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {rest > 0 && !phone && (
        <div className="list-more">
          <Button variant="link" onClick={onViewAll}>{rest} more in Alerts</Button>
        </div>
      )}
    </Panel>
  );
};
