import React from 'react';
import type { BundleMeta, ScorecardRow, VenueChange } from '../types/market';
import { fmtDate, fmtDay } from '../utils/display';
import { Notice, StatusLabel } from './ui';

/** The exchange move in progress on the data's date: from the last session on the old exchange until the first on the new one. */
export const moveInProgress = (meta: BundleMeta): VenueChange | undefined =>
  meta.venue_changes?.find((c) => meta.as_of_date >= c.last_session && meta.as_of_date < c.effective);

export const VenueChangeNotice: React.FC<{ meta: BundleMeta }> = ({ meta }) => {
  const c = moveInProgress(meta);
  if (!c) return null;
  const closed = c.suspended_sessions.map(fmtDay).join(' and ');
  return (
    <Notice tone="info" title={`${c.from} stocks are moving to ${c.to}.`}>
      Their last {c.from} session is {fmtDay(c.last_session)}. {closed && `They do not trade on ${closed}. `}
      They open on {c.to} on {fmtDate(c.effective)}. Until then their prices and scores stay at the last session.
    </Notice>
  );
};

export const isSuspended = (row: ScorecardRow) => row.trading_status === 'suspended_transfer';

export const SuspendedLabel: React.FC<{ row: ScorecardRow }> = ({ row }) =>
  isSuspended(row) ? <StatusLabel tone="warn">Not trading, last {fmtDay(row.last_trade_date)}</StatusLabel> : null;
