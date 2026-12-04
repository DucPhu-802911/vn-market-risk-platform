import React from 'react';
import { AlertSeverity, RiskTier } from '../types/market';
import { fmtPct, signClass, tierColor } from '../utils/format';

export const TierBadge: React.FC<{ tier: RiskTier | string }> = ({ tier }) => (
  <span className={`tier-badge tier-${tier}`}>{tier}</span>
);

export const SeverityBadge: React.FC<{ severity: AlertSeverity | string }> = ({ severity }) => (
  <span className={`sev-badge sev-${severity}`}>{severity}</span>
);

export const SignedPct: React.FC<{
  value: number | null | undefined;
  digits?: number;
  className?: string;
}> = ({ value, digits = 2, className = '' }) => (
  <span className={`tabular mono ${signClass(value)} ${className}`}>
    {fmtPct(value, digits, true)}
  </span>
);

export const RiskScoreBar: React.FC<{ score: number; tier: RiskTier | string }> = ({ score, tier }) => {
  const clamped = Math.max(0, Math.min(100, score));
  return (
    <span className="risk-bar-wrap">
      <span className="risk-bar-track">
        <span
          className="risk-bar-fill"
          style={{
            width: `${clamped}%`,
            backgroundColor: tierColor(tier),
          }}
        />
      </span>
      <span className="mono tabular" style={{ minWidth: 34, textAlign: 'right', fontWeight: 600 }}>
        {score.toFixed(1)}
      </span>
    </span>
  );
};
