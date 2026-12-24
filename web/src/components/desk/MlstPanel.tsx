import React, { useMemo, useState } from 'react';
import type {
  MarginabilityBundle,
  MarginabilityExchangeEval,
  MarginabilityModelMetric,
} from '../../types/market';

import { fmtDate } from '../../utils/display';
import { featureName } from '../../utils/modelFeatures';
import { Notice, Segmented, StateBlock, Table, Term } from '../ui';
import { words } from './parts';

export interface MlstPanelProps {
  marginability: MarginabilityBundle | null | undefined;
  onSelectTicker?: (ticker: string) => void;
  /** Tickers the SEC view can show; others are listed without a link (SEC would show another stock). */
  secTickers?: ReadonlySet<string>;
}

type ExchangeFilter = 'ALL' | 'HOSE' | 'HNX';

const METRIC_COLUMNS: { key: keyof MarginabilityModelMetric; label: string; tip: string; kind: 'auc' | 'pct' | 'x' | 'brier' }[] = [
  { key: 'macro_pr_auc', label: 'PR-AUC', kind: 'auc', tip: 'Precision against recall over all cut-offs, averaged over periods. Compare it with the base rate; higher is better.' },
  { key: 'pooled_pr_auc', label: 'PR-AUC, pooled', kind: 'auc', tip: 'The same figure with all periods put together. Higher is better.' },
  { key: 'macro_roc_auc', label: 'ROC-AUC', kind: 'auc', tip: 'Chance that a stock that lost eligibility ranks above one that kept it. 0.5 is random.' },
  { key: 'macro_precision_at_k', label: 'Precision @K', kind: 'pct', tip: 'Share of the K highest ranked stocks that did lose eligibility.' },
  { key: 'macro_recall_at_k', label: 'Recall @K', kind: 'pct', tip: 'Share of the stocks that lost eligibility that were in the K highest ranked.' },
  { key: 'lift_precision_at_k_vs_base', label: 'Lift @K', kind: 'x', tip: 'Precision divided by the base rate: how many times better than picking at random.' },
  { key: 'pooled_brier_score', label: 'Brier', kind: 'brier', tip: 'Average squared error of the probabilities. Lower is better.' },
];

/** Model and field names of the evaluation in plain words. */
const MODEL_NAMES: Record<string, string> = {
  selected_procedure: 'Chosen each period (regression or boosted trees)',
  tier_rule: 'Simple rule: tier D or E today',
  published_rule: 'Simple rule: the published eligibility criteria',
  logistic_regression: 'Logistic regression',
  hist_gradient_boosting: 'Boosted trees',
};
const CALIBRATIONS: Record<string, string> = { prior_odds: 'adjusted to the real share of stocks that lose eligibility' };
const DATA_MODES: Record<string, string> = {
  full_market_live: 'prices and volumes of the whole market',
  eod_close_proxy: 'closing prices, volume estimated',
};
const DECIDED_BY: Record<string, string> = {
  tie_breaker_calibration: 'Too close on PR-AUC, so the more accurate probabilities (lower Brier) won',
  primary_metric: 'Higher PR-AUC',
};

/** Left out where the panel is narrow; maximize it or open Marginability for every figure. */
const EXTRA: Partial<Record<keyof MarginabilityModelMetric, true>> = { pooled_pr_auc: true, macro_roc_auc: true, macro_recall_at_k: true, pooled_brier_score: true };

function fmt(v: number | null | undefined, kind: 'auc' | 'pct' | 'x' | 'brier'): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  if (kind === 'pct') return `${(v * 100).toFixed(1)}%`;
  if (kind === 'x') return `${v.toFixed(2)}×`;
  if (kind === 'brier') return v.toFixed(4);
  return v.toFixed(3);
}

/** Best value per column (lower is better only for Brier), used to colour the winning cell. */
function bestByColumn(models: MarginabilityModelMetric[]): Partial<Record<keyof MarginabilityModelMetric, number>> {
  const best: Partial<Record<keyof MarginabilityModelMetric, number>> = {};
  for (const col of METRIC_COLUMNS) {
    const vals = models.map((m) => m[col.key]).filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
    if (vals.length) best[col.key] = col.kind === 'brier' ? Math.min(...vals) : Math.max(...vals);
  }
  return best;
}

const ModelTable: React.FC<{ models: MarginabilityModelMetric[]; highlight: string | null; k: number; testId?: string }> = ({
  models,
  highlight,
  k,
  testId,
}) => {
  const best = bestByColumn(models);
  return (
    <Table data-testid={testId} className="table stacked mlst-table">
      <thead>
        <tr>
          <th>Model or rule</th>
          {METRIC_COLUMNS.map((c) => (
            <th key={c.key} className={c.key in EXTRA ? 'num mlst-extra' : 'num'}><Term tip={c.tip}>{c.label.replace('@K', `@${k}`)}</Term></th>
          ))}
        </tr>
      </thead>
      <tbody>
        {models.map((m) => (
          <tr key={m.model} className={m.model === highlight ? 'is-selected' : undefined}>
            <td title={m.display_name}>{MODEL_NAMES[m.model] ?? m.display_name}</td>
            {METRIC_COLUMNS.map((c) => {
              const v = m[c.key] as number | null;
              const isBest = typeof v === 'number' && best[c.key] === v;
              return <td key={c.key} className={c.key in EXTRA ? 'num mlst-extra' : 'num'} data-label={c.label.replace('@K', `@${k}`)} data-best={isBest || undefined} title={isBest ? 'Best in this column' : undefined}>{fmt(v, c.kind)}</td>;
            })}
          </tr>
        ))}
      </tbody>
    </Table>
  );
};

function exchangeSummary(ex: MarginabilityExchangeEval): string {
  return `${ex.folds_included} of ${ex.folds_evaluated} periods, ${ex.test_positives} of ${ex.test_rows.toLocaleString('en-US')} rows lost eligibility (${(ex.base_rate * 100).toFixed(2)}%)`;
}

/** KPIs, model-vs-baseline tables and the selection facts of a usable evaluation block. */
const MlstEvaluation: React.FC<{ ev: MarginabilityBundle['eval_summary'] }> = ({ ev }) => {
  const k = ev.review_budget_top_k;
  const headline = ev.models.find((m) => m.model === 'selected_procedure') ?? ev.models.find((m) => m.model === ev.selected_model) ?? null;
  const sel = ev.model_selection;
  const inner = sel?.inner_split;
  const semantics = ev.score_semantics === 'calibrated_probability' ? 'calibrated probability' : ev.score_semantics ?? 'score';
  return (
    <>
      <dl className="mlst-kpis">
        <div>
          <dt>Selected model</dt>
          <dd className="mlst-name">{MODEL_NAMES[ev.selected_model ?? ''] ?? sel?.selected_display_name ?? '—'}</dd>
          <dd>{semantics}{ev.calibration_method ? `, ${CALIBRATIONS[ev.calibration_method] ?? words(ev.calibration_method).toLowerCase()}` : ''}</dd>
        </div>
        <div>
          <dt>PR-AUC</dt>
          <dd data-testid="mlst-kpi-prauc">{fmt(headline?.macro_pr_auc, 'auc')}</dd>
          <dd>on data the model had not seen</dd>
        </div>
        <div>
          <dt>Precision @{k}</dt>
          <dd data-testid="mlst-kpi-pk">{fmt(headline?.macro_precision_at_k, 'pct')}</dd>
          <dd>{fmt(headline?.lift_precision_at_k_vs_base, 'x')} the base rate</dd>
        </div>
        <div>
          <dt>Test periods</dt>
          <dd>{ev.folds_included} of {ev.folds_evaluated}</dd>
          <dd>base rate {(ev.base_rate * 100).toFixed(2)}%</dd>
        </div>
      </dl>

      <h3 className="desk-sub">Model against simple rules, top {k} stocks reviewed</h3>
      <p className="desk-sub-note">Bold marks the best figure in each column.</p>
      <ModelTable models={ev.models} highlight="selected_procedure" k={k} testId="mlst-model-table" />

      {(['HOSE', 'HNX'] as const).map((exName) => {
        const ex = ev.by_exchange?.[exName];
        return (
          <div key={exName} data-testid={`mlst-exchange-${exName}`}>
            <h3 className="desk-sub">{exName}</h3>
            <p className="desk-sub-note">{ex ? exchangeSummary(ex) : 'Not evaluated'}</p>
            {ex && <ModelTable models={ex.models} highlight="selected_procedure" k={k} />}
          </div>
        );
      })}

      {ev.secondary_removed_next && (
        <div>
          <h3 className="desk-sub">Second target: removed from the list next</h3>
          <p className="desk-sub-note">{exchangeSummary(ev.secondary_removed_next)}</p>
          <ModelTable models={ev.secondary_removed_next.models} highlight="selected_procedure" k={k} />
        </div>
      )}
      {inner?.available && (
        <div data-testid="mlst-inner-split">
          <h3 className="desk-sub">How the model was chosen</h3>
          <dl className="desk-facts mlst-facts">
            <div><dt>Decided by</dt><dd>{DECIDED_BY[String(sel?.decided_by)] ?? words(String(sel?.decided_by ?? '—'))}</dd></div>
            <div><dt>Training data ends</dt><dd>{fmtDate(inner.inner_cutoff)}</dd></div>
            <div><dt>Training rows</dt><dd>{inner.inner_train_rows?.toLocaleString('en-US') ?? '—'}, {inner.inner_train_positives ?? '—'} lost eligibility</dd></div>
            <div><dt>Validation rows</dt><dd>{inner.inner_val_rows?.toLocaleString('en-US') ?? '—'}, {inner.inner_val_positives ?? '—'} lost eligibility</dd></div>
            <div><dt>Labels used</dt><dd title={ev.label_maturity_rule}>Only results already published on the day of each test</dd></div>
          </dl>
        </div>
      )}
    </>
  );
};

export const MlstPanel: React.FC<MlstPanelProps> = ({ marginability, onSelectTicker, secTickers }) => {
  const [exchange, setExchange] = useState<ExchangeFilter>('ALL');

  const rows = useMemo(() => {
    const top = Array.isArray(marginability?.scores_top) ? marginability!.scores_top : [];
    return top
      .filter((r) => exchange === 'ALL' || r.exchange === exchange)
      .slice()
      .sort((a, b) => b.p_ineligible_next - a.p_ineligible_next);
  }, [marginability, exchange]);

  // The builder publishes eval_summary={} / scores_top=[] when evaluation is missing or the model's
  // labels post-date as_of: validate the shape instead of crashing the whole desk grid. Scores and the
  // evaluation are withheld independently (an evaluation of another run never hides valid scores).
  const evRaw = marginability?.eval_summary as Partial<MarginabilityBundle['eval_summary']> | undefined;
  const evalUsable = Boolean(
    marginability &&
      evRaw &&
      Array.isArray(evRaw.models) &&
      evRaw.models.length > 0 &&
      typeof evRaw.review_budget_top_k === 'number'
  );
  const scoresUsable = Boolean(marginability && Array.isArray(marginability.scores_top) && marginability.scores_top.length > 0);
  const unavailableNote = marginability?.unavailable_reason
    ? `Withheld: ${marginability.unavailable_reason}.`
    : 'The dashboard bundle has no usable marginability evaluation (model or evaluation not built).';
  if (!evalUsable && !scoresUsable) {
    return (
      <div data-testid="mlst-unavailable">
        <StateBlock kind="empty" title="No marginability results">{unavailableNote}</StateBlock>
      </div>
    );
  }

  const ev = evalUsable ? marginability!.eval_summary : null;
  // Only a published calibrated_probability is shown as a percentage; without the evaluation block the
  // calibration is unknown and the raw score is shown as such.
  const calibrated = ev?.score_semantics === 'calibrated_probability';
  const scoreLabel = calibrated ? 'Ineligibility probability' : ev ? 'Risk score (uncalibrated)' : 'Risk score (calibration unknown)';

  return (
    <div className="desk-section mlst-panel" data-testid="mlst-panel">
      <div className="desk-bar">
        <h3 className="desk-sub">
          {marginability!.scores_top.length} stocks most likely to lose eligibility
        </h3>
        <Segmented<ExchangeFilter>
          label="Exchange"
          value={exchange}
          onChange={setExchange}
          options={[{ value: 'ALL', label: 'ALL' }, { value: 'HOSE', label: 'HOSE' }, { value: 'HNX', label: 'HNX' }]}
        />
      </div>
      <p className="desk-sub-note">
        Data to {fmtDate(marginability!.as_of)}, model {marginability!.model_version}, from {DATA_MODES[marginability!.data_mode] ?? words(marginability!.data_mode).toLowerCase()}
      </p>
      <Table data-testid="mlst-scores-table" className="table mlst-scores">
        <thead>
          <tr>
            <th className="num">#</th>
            <th>Ticker</th>
            <th className="mid-w">Exchange</th>
            <th className="num">{scoreLabel}</th>
            <th className="mid-w">Main model factors</th>
          </tr>
        </thead>
        <tbody>
          {!scoresUsable && (
            <tr>
              <td colSpan={5} data-testid="mlst-scores-unavailable">No scores for this session. {marginability?.unavailable_reason ? unavailableNote : ''}</td>
            </tr>
          )}
          {rows.map((r, i) => (
            <tr key={`${r.exchange}:${r.ticker}`}>
              <td className="num">{i + 1}</td>
              <td className="ticker">
                {onSelectTicker && (!secTickers || secTickers.has(r.ticker)) ? (
                  <button type="button" className="desk-ticker-link" onClick={() => onSelectTicker(r.ticker)}>{r.ticker}</button>
                ) : (
                  <span title="This ticker has no detail page">{r.ticker}</span>
                )}
              </td>
              <td className="mid-w">{r.exchange}</td>
              <td className="num">{calibrated ? `${(r.p_ineligible_next * 100).toFixed(1)}%` : r.p_ineligible_next.toFixed(3)}</td>
              <td className="mid-w mlst-reasons">
                {r.top_reasons.slice(0, 3).map((t) => (
                  <span key={t.feature}>{featureName(t.feature)} {t.contribution >= 0 ? '+' : '−'}{Math.abs(t.contribution).toFixed(3)}</span>
                ))}
              </td>
            </tr>
          ))}
        </tbody>
      </Table>

      {ev ? (
        <MlstEvaluation ev={ev} />
      ) : (
        <div className="desk-messages" data-testid="mlst-eval-unavailable">
          <Notice tone="warn" title="No test results for this model.">{unavailableNote} The list above is today&apos;s model output only.</Notice>
        </div>
      )}
    </div>
  );
};
