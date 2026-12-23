import React, { useEffect, useRef } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { LineStyle, Time, createChart } from 'lightweight-charts';
import type { DashboardBundle, FunctionCode, MarginabilityModelMetric, ThemeMode } from '../types/market';
import { StaleNotice } from '../components/StaleNotice';
import { Bar, Button, PageHeader, Panel, StatStrip, StatusLabel, Swatch, Table, Term, TradingViewCredit } from '../components/ui';
import { chartOptions, seriesColor, seriesVar } from '../utils/chartTheme';
import { fmtDate, minus } from '../utils/display';
import { fmtInt, fmtNum, fmtPct } from '../utils/format';
import { PHONE, useMediaQuery } from '../utils/useMediaQuery';

type Monthly = DashboardBundle['validation']['monthly_series'];

const MonthlyChart: React.FC<{ points: Monthly; theme: ThemeMode }> = ({ points, theme }) => {
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || !points.length) return;
    const chart = createChart(el, {
      ...chartOptions(),
      localization: { priceFormatter: (v: number) => `${v.toFixed(1)}%` },
      width: el.clientWidth,
      height: el.clientHeight,
    });
    const quiet = { lastValueVisible: false, priceLineVisible: false } as const;
    const base = chart.addAreaSeries({ ...quiet, lineColor: seriesColor(5), topColor: `${seriesColor(5)}38`, bottomColor: `${seriesColor(5)}03`, lineWidth: 1 });
    const vol = chart.addLineSeries({ ...quiet, color: seriesColor(2), lineWidth: 2, lineStyle: LineStyle.Dashed });
    const score = chart.addLineSeries({ ...quiet, color: seriesColor(0), lineWidth: 2 });
    base.setData(points.map((p) => ({ time: p.time as Time, value: p.bad_event_rate })));
    vol.setData(points.map((p) => ({ time: p.time as Time, value: p.vol_precision })));
    score.setData(points.map((p) => ({ time: p.time as Time, value: p.scorecard_precision })));
    chart.timeScale().fitContent();
    const ro = new ResizeObserver(() => {
      if (el.clientWidth > 20) {
        chart.applyOptions({ width: el.clientWidth, height: el.clientHeight });
        chart.timeScale().fitContent();
      }
    });
    ro.observe(el);
    return () => {
      ro.disconnect();
      chart.remove();
    };
  }, [points, theme]);
  return (
    <div className="val-chart">
      <div className="val-legend">
        <span><Swatch color={seriesVar(0)} /> Scorecard</span>
        <span><Swatch color={seriesVar(2)} /> Volatility only (dashed)</span>
        <span><Swatch color={seriesVar(5)} /> All stocks</span>
      </div>
      <div ref={ref} className="val-canvas" role="img" aria-label={`Share of flagged stocks that had a bad event, ${points.length} months`} />
      <TradingViewCredit />
    </div>
  );
};

/** The marginability model against its baselines, from the same bundle block as the Marginability screen. */
const MarginabilityPanel: React.FC<{ models: MarginabilityModelMetric[]; k: number; note: string; phone: boolean; onOpen: () => void }> = ({ models, k, note, phone, onOpen }) => {
  const max = Math.max(...models.map((m) => m.macro_pr_auc ?? 0));
  const chosen = models.find((m) => m.model === 'selected_procedure');
  const better = models.filter((m) => m !== chosen && (m.macro_pr_auc ?? 0) > (chosen?.macro_pr_auc ?? Infinity));
  const num = (v: number | null | undefined, d: number) => (v == null ? '—' : v.toFixed(d));
  return (
    <Panel
      id="val_mlst"
      title="Marginability model"
      level="supporting"
      autoHeight
      maximizable={!phone}
      info={
        <>
          <p>A second model: the chance that an exchange adds a stock to its next official non-marginable list.</p>
          <p>PR-AUC runs from 0 to 1 and rewards finding rare cases without false alarms. Bars share one scale: full length is the best model here.</p>
        </>
      }
      actions={<Button variant="link" iconEnd={<ArrowUpRight size={17} />} onClick={onOpen}>Marginability</Button>}
    >
      <p className="val-finding">
        {chosen && better.length > 0
          ? `${better[0].display_name.replace(/^[^:]*: /, '')} scores slightly higher than the procedure in use, ${num(better[0].macro_pr_auc, 4)} against ${num(chosen.macro_pr_auc, 4)}. `
          : ''}
        {note}
      </p>
      <Table>
        <thead>
          <tr>
            <th>Method</th><th className="num">PR-AUC</th>{!phone && <th className="val-bar"><span className="sr-only">Size</span></th>}
            <th className="num"><Term plain tip={`Of the ${k} stocks ranked highest each time, the share that was added to the next list.`}>Top {k} right</Term></th>
            <th className="num"><Term plain tip="How many times better than picking stocks at random.">Lift</Term></th>
          </tr>
        </thead>
        <tbody>
          {models.map((m) => (
            <tr key={m.model} className={m === chosen ? 'is-selected' : undefined}>
              <td>{m.display_name.replace(/^(Baseline \([a-z]\)|Model): /, '')}{m === chosen && <> <StatusLabel tone="info">In use</StatusLabel></>}</td>
              <td className="num">{num(m.macro_pr_auc, 3)}</td>
              {!phone && <td className="val-bar"><Bar value={m.macro_pr_auc ?? 0} max={max} label={`PR-AUC ${num(m.macro_pr_auc, 3)}`} /></td>}
              <td className="num">{m.macro_precision_at_k == null ? '—' : `${(m.macro_precision_at_k * 100).toFixed(1)}%`}</td>
              <td className="num">{m.lift_precision_at_k_vs_base == null ? '—' : `${m.lift_precision_at_k_vs_base.toFixed(2)}×`}</td>
            </tr>
          ))}
        </tbody>
      </Table>
    </Panel>
  );
};

export const ValidationView: React.FC<{ bundle: DashboardBundle; theme: ThemeMode; onNavigateFn: (fn: FunctionCode) => void }> = ({ bundle, theme, onNavigateFn }) => {
  const phone = useMediaQuery(PHONE);
  const { methodology: m, summary, monthly_series, legacy_walkforward: strategies, by_exchange: byExchange = [] } = bundle.validation;
  const own = summary[0];
  const best = summary.reduce((top, r) => (r.precision_at_k_pct > top.precision_at_k_pct ? r : top), own);
  const beaten = Boolean(own && best.model !== own.model);
  const max = Math.max(...summary.map((r) => r.precision_at_k_pct));
  const base = m.total_stock_months ? (m.total_bad_events / m.total_stock_months) * 100 : 0;
  const name = (model: string) => model.replace(/^Baseline \d+: /, '');
  const illiquidity = ((bundle.meta.weights.adtv_20d_inv ?? 0) + (bundle.meta.weights.amihud_20d ?? 0)) * 100;
  const thin = (strategies.low_beta_top_holdings ?? []).filter((h) => h.median_value_bn_vnd < 1 || h.zero_volume_session_pct > 20);
  const ev = bundle.marginability?.eval_summary;
  const { book_summary: book } = bundle.stress_test;

  return (
    <div className="screen val">
      <PageHeader title="Validation" />
      <div className="screen-stack">
        <StaleNotice meta={bundle.meta} what="This test uses prices" />

        <div data-panel-id="val_models">
          <Panel
            id="val_models"
            title={!own ? 'No test results yet' : beaten ? 'A simpler method does slightly better than our score' : 'The score beats the simpler methods'}
            level="primary"
            autoHeight
            maximizable={!phone}
            meta={phone ? undefined : `${m.evaluation_periods} months, ${fmtInt(m.total_stock_months)} stock-months`}
            info={
              <>
                <p>Every month each method flags the riskiest {m.top_k_pct}% of stocks using only data up to that day. We then look {m.horizon_days} sessions ahead.</p>
                <p>A flag is right when the stock has a bad event: a deep fall or several floor closes in a row. Bars share one scale: full length is the best method.</p>
              </>
            }
          >
            {own && (
              <p className="val-finding">
                {beaten ? (
                  <>
                    <b>{name(best.model)}</b> was right {best.precision_at_k_pct.toFixed(2)}% of the time, our six-factor score {own.precision_at_k_pct.toFixed(2)}%. The score puts{' '}
                    {fmtInt(illiquidity)}% of its weight on how hard a stock is to sell. That protects a lender, but this test, which only counts price falls, does not reward it.
                  </>
                ) : (
                  <>Our six-factor score was right {own.precision_at_k_pct.toFixed(2)}% of the time, more than any simpler method tested.</>
                )}
              </p>
            )}
            <Table>
              <thead>
                <tr>
                  <th>Method</th>
                  <th className="num"><Term plain tip="Of the stocks flagged, the share that had a bad event. Also called precision.">Flags right</Term></th>
                  {!phone && <th className="val-bar"><span className="sr-only">Size</span></th>}
                  <th className="num"><Term plain tip="How many times better than flagging every stock.">Lift</Term></th>
                  <th className="num"><Term plain tip="Bad events that were flagged, out of all bad events. Also called recall.">{phone ? 'Caught' : 'Bad events caught'}</Term></th>
                  {!phone && <th className="num">Flagged</th>}
                </tr>
              </thead>
              <tbody>
                {summary.map((r) => (
                  <tr key={r.model} className={r === own ? 'is-selected' : undefined}>
                    <td>{name(r.model)}</td>
                    <td className="num"><b>{r.precision_at_k_pct.toFixed(2)}%</b></td>
                    {!phone && <td className="val-bar"><Bar value={r.precision_at_k_pct} max={max} label={`${r.precision_at_k_pct.toFixed(2)}% of flags right`} /></td>}
                    <td className="num">{r.lift_vs_random.toFixed(2)}×</td>
                    <td className="num">{fmtInt(r.bad_events_caught)}{!phone && ` of ${fmtInt(m.total_bad_events)}`} <span className="muted">({r.recall_pct.toFixed(2)}%)</span></td>
                    {!phone && <td className="num">{fmtInt(r.flagged_count)}</td>}
                  </tr>
                ))}
              </tbody>
            </Table>
          </Panel>
        </div>

        <StatStrip label="Test set">
          <span>Stock-months <b>{fmtInt(m.total_stock_months)}</b></span>
          <span>Bad events <b>{fmtInt(m.total_bad_events)}</b></span>
          <span><Term plain tip="How often a stock had a bad event in any month, flagged or not.">Base rate</Term> <b>{base.toFixed(2)}%</b></span>
          <span>Sessions ahead <b>{m.horizon_days}</b></span>
        </StatStrip>

        <div data-panel-id="val_monthly">
          <Panel id="val_monthly" title="Flags right, month by month" level="supporting" autoHeight maximizable={false} info="Each point is one month of flags. A month without any bad event is 0% for every method.">
            <MonthlyChart points={monthly_series} theme={theme} />
          </Panel>
        </div>

        <div className="screen-pair">
          {byExchange.length > 0 && (
            <div data-panel-id="val_exchange">
              <Panel id="val_exchange" title="Our score by exchange" level="supporting" maximizable={false} autoHeight={phone} info="A floor close is about 7% down on HOSE and 10% on HNX, so each exchange has its own rule for a bad event.">
                <Table>
                  <thead>
                    <tr><th>Exchange</th>{!phone && <th className="num">Stock-months</th>}<th className="num">Base rate</th><th className="num">Flags right</th><th className="num">Lift</th><th className="num">Caught</th></tr>
                  </thead>
                  <tbody>
                    {byExchange.map((r) => (
                      <tr key={r.exchange}>
                        <td>{r.exchange}</td>
                        {!phone && <td className="num">{fmtInt(r.stock_months)}</td>}
                        <td className="num">{r.base_rate_pct.toFixed(2)}%</td>
                        <td className="num" title={`${fmtInt(r.scorecard_caught)} of ${fmtInt(r.scorecard_flagged)} flags`}><b>{r.scorecard_precision_pct.toFixed(2)}%</b></td>
                        <td className="num">{r.base_rate_pct > 0 ? `${(r.scorecard_precision_pct / r.base_rate_pct).toFixed(2)}×` : '—'}</td>
                        <td className="num">{fmtInt(r.scorecard_caught)} of {fmtInt(r.bad_events)}</td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
                <p className="val-note">
                  Flagged: {byExchange.map((r) => `${fmtInt(r.scorecard_flagged)} on ${r.exchange}`).join(', ')}.
                </p>
              </Panel>
            </div>
          )}
          <div data-panel-id="val_strategies">
            <Panel id="val_strategies" title="Trading strategies, for reference" level="supporting" maximizable={false} autoHeight={phone} info={`An earlier study, kept for comparison. Returns are after ${strategies.transaction_cost_bps} basis points of cost for each trade.`}>
              <Table>
                <thead>
                  <tr><th>Strategy</th><th className="num"><Term plain tip="Compound return per year.">Yearly</Term></th><th className="num"><Term plain tip="Return for each unit of risk. Higher is better.">Sharpe</Term></th><th className="num">Worst fall</th></tr>
                </thead>
                <tbody>
                  {strategies.strategies.map((s) => (
                    <tr key={s.name}>
                      <td>{s.name}</td><td className="num">{minus(fmtPct(s.cagr_pct, 2))}</td><td className="num">{minus(fmtNum(s.sharpe, 2))}</td><td className="num">{minus(fmtPct(s.max_drawdown_pct, 1, false))}</td>
                    </tr>
                  ))}
                </tbody>
              </Table>
              {thin.length > 0 && (
                <p className="val-note">
                  The low-beta result could not be traded at size. It leans on thinly traded stocks whose stale prices look calm:{' '}
                  {thin.map((h) => `${h.ticker} (median ${fmtNum(h.median_value_bn_vnd, 2)} bn VND a day, ${fmtNum(h.zero_volume_session_pct, 1)}% of sessions without a trade)`).join(', ')}.
                </p>
              )}
            </Panel>
          </div>
        </div>

        {ev?.models?.length ? (
          <div data-panel-id="val_mlst">
            <MarginabilityPanel
              models={ev.models}
              k={ev.review_budget_top_k}
              note={`Tested on ${ev.folds_included} of ${ev.folds_evaluated} past list dates; ${(ev.base_rate * 100).toFixed(2)}% of stocks were added to the next list.`}
              phone={phone}
              onOpen={() => onNavigateFn('MLST')}
            />
          </div>
        ) : null}

        <div data-panel-id="val_method">
          <Panel id="val_method" title="Method and limits" level="supporting" autoHeight maximizable={false}>
            <dl className="val-method">
              <div><dt>Bad event</dt><dd>{m.bad_event_rule}.</dd></div>
              <div><dt>No look-ahead</dt><dd>Ranks and levels on a date use only market data up to that date.</dd></div>
              <div><dt>Data</dt><dd>{bundle.meta.data_mode_note} Prices run to {fmtDate(bundle.meta.date_range.end)}.</dd></div>
              <div><dt>Loan book</dt><dd>The {fmtInt(book.total_accounts)} accounts in the stress test are simulated (seed {book.seed}). Real client balances are private.</dd></div>
            </dl>
          </Panel>
        </div>
      </div>
    </div>
  );
};
