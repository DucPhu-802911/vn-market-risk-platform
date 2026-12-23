import React from 'react';
import { ArrowUpRight } from 'lucide-react';
import type { BatchDetailResponse, BatchRow, PolicyVersionRow } from '../../types/desk';
import { plural } from '../../utils/display';
import { Table, rowAction } from '../ui';
import { BATCH_STATUS, Status, batchChanges, batchName, fmtStamp, shortId } from './parts';

export const BatchTable: React.FC<{
  batches: BatchRow[];
  details: Record<string, BatchDetailResponse>;
  policies: PolicyVersionRow[];
  openId: string | null;
  onInspect: (batch: BatchRow) => void;
}> = ({ batches, details, policies, openId, onInspect }) => (
  <Table aria-label="Policy batches">
    <thead>
      <tr><th>Batch</th><th>Tickers</th><th>Status</th><th><span className="sr-only">Open</span></th></tr>
    </thead>
    <tbody>
      {batches.map((b) => {
        const detail = details[b.id];
        const when = b.reviewed_at ?? b.submitted_at ?? b.created_at;
        return (
          <tr key={b.id} {...rowAction(() => onInspect(b), `Inspect ${batchName(b, policies)}, batch ${shortId(b.id)}`, b.id === openId)}>
            <td>
              <span className="desk-batch-name">{batchName(b, policies)}</span>
              <span className="desk-batch-sub" title={b.id}>
                {detail ? batchChanges(b, detail, policies) : fmtStamp(when)}
              </span>
            </td>
            <td className="nowrap">{detail ? plural(detail.items.length, 'ticker') : <span className="muted" title="Open the batch to load its tickers">—</span>}</td>
            <td><Status of={BATCH_STATUS[b.status]} fallback={b.status} /></td>
            <td className="desk-inspect"><span>Inspect <ArrowUpRight size={18} aria-hidden="true" /></span></td>
          </tr>
        );
      })}
    </tbody>
  </Table>
);
