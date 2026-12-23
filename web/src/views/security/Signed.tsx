import React from 'react';
import { minus } from '../../utils/display';
import { fmtPct, signClass } from '../../utils/format';

/** Price change: the sign carries the meaning, colour repeats it. */
export const Signed: React.FC<{ value: number | null | undefined; digits?: number; className?: string }> = ({ value, digits = 2, className = '' }) => (
  <span className={`${signClass(value)} ${className}`}>{minus(fmtPct(value, digits))}</span>
);
