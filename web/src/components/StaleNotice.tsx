import React from 'react';
import type { BundleMeta } from '../types/market';
import { fmtDate } from '../utils/display';
import { useFreshness } from './DataStatus';
import { Notice } from './ui';

/** Shown under the page header when the bundle is older than the last finished session. `what` starts the sentence. */
export const StaleNotice: React.FC<{ meta: BundleMeta; what: string }> = ({ meta, what }) => {
  const { stale, expected } = useFreshness(meta);
  if (!stale) return null;
  return (
    <Notice tone="warn" title="Market data is not up to date.">
      {what} from {fmtDate(meta.as_of_date)}. The last finished session is {fmtDate(expected)}.
    </Notice>
  );
};
