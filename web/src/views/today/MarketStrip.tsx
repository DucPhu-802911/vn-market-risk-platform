import React from 'react';
import type { DashboardBundle, MarketBreadth } from '../../types/market';
import { moveInProgress } from '../../components/VenueChangeNotice';
import { SplitBar, StatStrip } from '../../components/ui';
import { fmtNum, fmtPct, signClass } from '../../utils/format';
import { fmtDay, minus } from '../../utils/display';

const Breadth: React.FC<{ b: MarketBreadth; tight?: boolean }> = ({ b, tight }) => (
  <SplitBar
    tight={tight}
    parts={[
      { value: b.advances, text: `${b.advances} up`, fill: 'up' },
      { value: b.unchanged, text: `${b.unchanged} flat`, fill: 'flat' },
      { value: b.declines, text: `${b.declines} down`, fill: 'down' },
    ]}
  />
);

const SHORT: Record<string, string> = { HNXINDEX: 'HNX' };

/** Market context in one line; phones show VN-Index and breadth. */
export const MarketStrip: React.FC<{ bundle: DashboardBundle; phone: boolean }> = ({ bundle, phone }) => {
  const { indices, breadth } = bundle.market_overview;
  const listed = (bundle.meta.index_codes ?? []).map((c) => indices.find((i) => i.code === c)).filter((i) => i !== undefined);
  const shown = (listed.length > 0 ? listed : indices.slice(0, 3)).filter((i) => !i.ended_on || moveInProgress(bundle.meta));

  if (phone) {
    const main = shown[0];
    return (
      <section className="panel market-card" aria-label="Market">
        {main && (
          <div>
            <b>{main.name}</b>
            <span>{fmtNum(main.close, 2)}</span>
            <span className={signClass(main.change_1d_pct)}>{minus(fmtPct(main.change_1d_pct))}</span>
          </div>
        )}
        <Breadth b={breadth} />
      </section>
    );
  }
  return (
    <StatStrip label="Market">
      <span className="market-date"><b>Market</b>· {fmtDay(bundle.meta.as_of_date)}</span>
      {shown.map((i) => (
        <span key={i.code} title={i.name}>
          <b>{SHORT[i.code] ?? i.name}</b>
          <span>{fmtNum(i.close, 2)}</span>
          {i.ended_on ? <span>({fmtDay(i.ended_on)})</span> : <span className={signClass(i.change_1d_pct)}>{minus(fmtPct(i.change_1d_pct))}</span>}
        </span>
      ))}
      <span className="market-breadth" title={`${breadth.advances} up, ${breadth.unchanged} flat, ${breadth.declines} down among the ${bundle.meta.total_tickers} tracked${breadth.suspended ? `. ${breadth.suspended} are not trading` : ''}`}>
        <b>Breadth</b>
        <Breadth b={breadth} tight />
      </span>
    </StatStrip>
  );
};
