import React from 'react';
import { ArrowUpRight, ChevronRight, ClipboardList, RefreshCw } from 'lucide-react';
import type { RiskAlert } from '../../types/market';
import type { ProposalRow, ProposalStatus } from '../../types/desk';
import { formatRatioPct, parseDecimalRatio } from '../../types/desk';
import { Button, Notice, Panel, RatioChange, Skeleton, StateBlock, StatusLabel, Table, Term, Tone, rowAction } from '../../components/ui';
import { fmtDate, fmtDay, listText, plural } from '../../utils/display';
import { sessionsBetween } from '../../utils/freshness';
import { DeskOverview, cutReason, isOpenProposal, loadDeskOverview } from '../../utils/deskOverview';

const MAX_ROWS = 6;

const STATUS: Record<ProposalStatus, { tone: Tone; label: string }> = {
  proposed: { tone: 'warn', label: 'Pending review' },
  decided: { tone: 'info', label: 'Maker decided' },
  submitted: { tone: 'info', label: 'With checker' },
  approved: { tone: 'ok', label: 'Approved' },
  exported: { tone: 'ok', label: 'Approved' },
  rejected: { tone: 'neutral', label: 'Rejected' },
  superseded: { tone: 'neutral', label: 'Replaced' },
};

interface CutsPanelProps {
  desk: DeskOverview;
  alerts: RiskAlert[];
  marketDate: string;
  holidays?: string[];
  phone: boolean;
  maximized: boolean;
  onOpenDesk: (ticker?: string) => void;
  frame: { editing: boolean; isMaximized: boolean; onToggleMaximize: (id: string) => void };
}

const Change: React.FC<{ p: ProposalRow }> = ({ p }) => (
  <RatioChange
    from={formatRatioPct(p.current_ratio_pct)}
    to={formatRatioPct(p.proposed_ratio_pct)}
    isCut={parseDecimalRatio(p.proposed_ratio_pct) < parseDecimalRatio(p.current_ratio_pct)}
  />
);

const retry = () => void loadDeskOverview(true);

export const CutsPanel: React.FC<CutsPanelProps> = ({ desk, alerts, marketDate, holidays, phone, maximized, onOpenDesk, frame }) => {
  const ready = desk.phase === 'ready';
  const open = desk.cuts.filter(isOpenProposal).length;
  const closed = desk.cuts.length - open;
  const noun = phone ? 'cut' : 'margin cut';
  const title = !ready
    ? 'Margin cuts to review'
    : open > 0
      ? `${plural(open, noun)} to review`
      : `No ${phone ? '' : 'margin '}cuts to review`;

  const rows = maximized ? desk.cuts : desk.cuts.slice(0, MAX_ROWS);
  const more = desk.cuts.length - rows.length;
  // One session behind is normal: the desk works on the previous close.
  const behind = desk.asOf ? sessionsBetween(desk.asOf, marketDate, holidays) : 0;

  // The Scorecard may suggest less for a stock the desk leaves alone; both are on this page, so say it.
  const onlySuggested = ready
    ? [...new Set(alerts.filter((a) => a.alert_type === 'TIER_DOWNGRADE' && a.date === desk.asOf?.slice(0, 10)).map((a) => a.ticker))]
        .filter((t) => !desk.cuts.some((p) => p.ticker === t))
    : [];

  const date = desk.asOf && (
    <Term
      plain
      tip={
        desk.asOf.slice(0, 10) === marketDate
          ? 'Proposals and market data are from the same close.'
          : `Proposals are built from the ${fmtDay(desk.asOf)} close. Market data on this page is from ${fmtDay(marketDate)}.`
      }
    >
      Proposals · {fmtDate(desk.asOf)}
    </Term>
  );
  const openDesk = (
    <Button variant="primary" block={phone} iconEnd={<ArrowUpRight size={20} />} onClick={() => onOpenDesk()}>
      Open Risk Desk
    </Button>
  );

  return (
    <Panel
      id="cuts"
      title={title}
      level="primary"
      autoHeight
      icon={<ClipboardList size={phone ? 26 : 29} strokeWidth={1.6} />}
      meta={date}
      actions={phone ? undefined : openDesk}
      footer={phone && (ready || desk.phase === 'offline') ? openDesk : undefined}
      maximizable={!phone && desk.cuts.length > MAX_ROWS}
      {...frame}
    >
      {ready && desk.refreshFailed && desk.loadedAt && (
        <div className="cuts-notice">
          <Notice tone="warn" title="Not refreshed." action={<Button size="s" icon={<RefreshCw size={15} />} onClick={retry}>Try again</Button>}>
            The Risk Desk did not answer. This list was loaded at{' '}
            {new Date(desk.loadedAt).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}.
          </Notice>
        </div>
      )}
      {ready && behind > 1 && (
        <div className="cuts-notice">
          <Notice tone="warn" title="Older proposals.">
            The newest proposals are from {fmtDate(desk.asOf)}, {behind} sessions before the market data.
          </Notice>
        </div>
      )}

      {(desk.phase === 'idle' || desk.phase === 'loading') && <Skeleton rows={2} label="Loading proposals from the Risk Desk" />}
      {desk.phase === 'waking' && (
        <StateBlock kind="waiting" title="The Risk Desk is starting up">
          It sleeps when nobody uses it and can take up to a minute. The cuts appear here by themselves; the rest of this page is ready.
        </StateBlock>
      )}
      {desk.phase === 'offline' && (
        <StateBlock kind="error" title="Proposals could not be loaded" onRetry={retry}>
          The Risk Desk service did not answer, so today's cuts are unknown. Risk alerts below still show ratios lowered by the scorecard.
        </StateBlock>
      )}
      {ready && desk.cuts.length === 0 && (
        <StateBlock kind="empty" title={desk.total > 0 ? 'Every ratio stays as it is' : 'No proposals yet'}>
          {desk.total > 0
            ? `The Risk Desk checked ${plural(desk.total, 'ticker')} and proposes no lower ratio.`
            : 'The Risk Desk has not published proposals for this session.'}
        </StateBlock>
      )}

      {rows.length > 0 && !phone && (
        <Table>
          <thead>
            <tr>
              <th>Ticker</th>
              <th>Current → Proposed</th>
              <th>Reason</th>
              <th>Status</th>
              <th><span className="sr-only">Open</span></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((p) => {
              const reason = cutReason(p);
              return (
                <tr key={p.id} {...rowAction(() => onOpenDesk(p.ticker), `Review ${p.ticker} on the Risk Desk`)}>
                  <td><span className="cuts-ticker"><span className="ticker">{p.ticker}</span><span className="exchange">{p.exchange}</span></span></td>
                  <td className="cuts-ratio"><Change p={p} /></td>
                  <td>{reason.short}{reason.rest}</td>
                  <td><StatusLabel tone={STATUS[p.status].tone}>{STATUS[p.status].label}</StatusLabel></td>
                  <td className="chevron"><ChevronRight size={20} strokeWidth={1.8} /></td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      )}
      {rows.length > 0 && phone && (
        <ul className="list">
          {rows.map((p) => (
            <li key={p.id}>
              <button type="button" className="cuts-card" onClick={() => onOpenDesk(p.ticker)}>
                <span className="cuts-ticker"><span className="ticker">{p.ticker}</span><span className="exchange">{p.exchange}</span></span>
                <span className="cuts-ratio"><Change p={p} /></span>
                <ChevronRight size={22} strokeWidth={1.8} />
                <span className="cuts-why">
                  {p.status === 'proposed' ? cutReason(p).short : cutReason(p).short.replace(/\.$/, '')}
                  {p.status !== 'proposed' && `, ${STATUS[p.status].label.toLowerCase()}`}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {ready && (more > 0 || (open === 0 && closed > 0)) && (
        <p className="cuts-more">
          {open === 0 && closed > 0 && `${plural(closed, 'cut')} for this session already decided. `}
          {more > 0 && <Button variant="link" onClick={() => onOpenDesk()}>{plural(more, 'more cut')} on the Risk Desk</Button>}
        </p>
      )}
      {onlySuggested.length > 0 && (
        <p className="cuts-more" data-testid="cuts-suggested">
          Risk alerts also show a lower <Term plain tip="The Scorecard compares the stocks on its own list. The Risk Desk rates it against every listed stock and adds the exchanges’ lists, so the two can differ.">Scorecard suggestion</Term>{' '}
          for {listText(onlySuggested)}. The Risk Desk decides, and proposes no cut there.
        </p>
      )}
    </Panel>
  );
};
