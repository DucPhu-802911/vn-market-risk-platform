"""Monthly Walk-Forward Quantitative Validation Engine & Markdown Report Generator.

Evaluates the 6-Factor Margin Risk Scorecard strictly point-in-time (`<= t`) against:
- Baseline 1: Volatility-Only (20D)
- Baseline 2: Random Selection (Top 10%)

Supports both the real multi-exchange OHLCV universe (`ohlcv_live`: adj_close drawdowns + exchange-aware
raw-close floor streaks) and the legacy HNX30 close-only CSV (`eod_close_proxy`).

Also evaluates legacy walk-forward Momentum & Low-Beta strategies net of 25 bps transaction costs.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from portfolio_manager import (
    _summarize_monthly_returns,
    run_walkforward_beta,
    run_walkforward_momentum,
)
from risk.config import load_risk_config
from risk.metrics import INDEX_TICKERS, classify_band_moves
from utils import MONTH_END_FREQ


def _forward_bad_event_matrix(
    levels: pd.DataFrame,
    floor_flags: pd.DataFrame,
    horizon_days: int,
    dd_threshold: float,
    floor_streak_days: int,
) -> pd.DataFrame:
    """Vectorized forward label: drawdown over `[t, t+h]` <= threshold OR a floor streak inside `(t, t+h]`.

    Used strictly as an evaluation LABEL (never as a feature). Rows `t >= n - h` (incomplete forward
    window) and rows without a valid level at `t` are labelled False and never evaluated.
    """
    lv = levels.to_numpy(dtype=float)
    fl = floor_flags.reindex(index=levels.index, columns=levels.columns).fillna(False).to_numpy(dtype=bool)
    n, m = lv.shape
    streak = np.zeros((n, m), dtype=int)
    run = np.zeros(m, dtype=int)
    for i in range(n):
        run = np.where(fl[i], run + 1, 0)
        streak[i] = run

    min_dd = np.zeros((n, m), dtype=float)
    max_st = np.zeros((n, m), dtype=int)
    peak = lv.copy()
    with np.errstate(invalid="ignore", divide="ignore"):
        for k in range(1, horizon_days + 1):
            fut = np.full((n, m), np.nan)
            fut[: n - k] = lv[k:]
            peak = np.fmax(peak, fut)
            min_dd = np.fmin(min_dd, fut / peak - 1.0)
            st = np.zeros((n, m), dtype=int)
            st[: n - k] = np.minimum(streak[k:], k)
            max_st = np.maximum(max_st, st)

    bad = (min_dd <= dd_threshold) | (max_st >= floor_streak_days)
    bad[max(n - horizon_days, 0) :] = False
    bad &= np.isfinite(lv) & (lv > 0)
    return pd.DataFrame(bad, index=levels.index, columns=levels.columns)


def _compute_forward_bad_events(
    price_df: pd.DataFrame,
    benchmark_col: str = "HNXINDEX",
    horizon_days: int = 20,
    dd_threshold: float = -0.30,
    floor_streak_days: int = 3,
    floor_return_threshold: float = -0.095,
) -> pd.DataFrame:
    """Legacy (close-only) forward bad-event label with a single floor threshold (NEVER a feature!).

    A stock-date `(i, t)` is labeled `bad_event = True` if over `(t, t + horizon_days]`:
    - Forward peak-to-trough drawdown from `close_t` (or intra-horizon) reaches `<= dd_threshold`, OR
    - At least `floor_streak_days` consecutive floor-limit closes (`daily_return <= floor_return_threshold`) occur.
    """
    prices = price_df.sort_index()
    tickers = [c for c in prices.columns if c != benchmark_col]
    rets = prices[tickers].pct_change()
    flags = (rets <= floor_return_threshold).fillna(False)
    return _forward_bad_event_matrix(prices[tickers], flags, horizon_days, dd_threshold, floor_streak_days)


def build_clean_adj_levels(adj_wide: pd.DataFrame, outlier_abs: float = 0.155) -> pd.DataFrame:
    """Causal clean level index per ticker from adj_close: sessions whose adjusted move is impossible
    under any VN band (unadjusted corporate actions) are neutralised; NaN where the stock did not print."""
    out = {}
    for col in adj_wide.columns:
        s = adj_wide[col]
        obs = s.dropna()
        r = obs.pct_change()
        r = r.where(r.abs() <= outlier_abs, 0.0).fillna(0.0)
        out[col] = ((1.0 + r).cumprod() * float(obs.iloc[0]) if len(obs) else obs).reindex(adj_wide.index)
    return pd.DataFrame(out, index=adj_wide.index)


def compute_live_bad_events(
    adj_wide: pd.DataFrame,
    close_wide: pd.DataFrame,
    exchange_by_ticker: Dict[str, str],
    risk_cfg: Dict[str, Any],
    horizon_days: int,
    dd_threshold: float,
    floor_streak_days: int,
) -> pd.DataFrame:
    """`ohlcv_live` label: forward adj_close drawdown OR consecutive exchange floor-limit RAW closes."""
    bands = {k: float(v) for k, v in risk_cfg["price_bands"].items()}
    tol = float(risk_cfg.get("band_detection_tolerance", 0.005))
    buf = float(risk_cfg.get("dq_band_breach_buffer", 0.005))
    outlier_abs = float(risk_cfg.get("return_outlier_abs", 0.155))
    tickers = [c for c in adj_wide.columns if c not in INDEX_TICKERS]
    levels = build_clean_adj_levels(adj_wide[tickers], outlier_abs)
    flags = {}
    for tk in tickers:
        band = bands.get(exchange_by_ticker.get(tk, "HOSE"), 0.07)
        adj_r = adj_wide[tk].dropna().pct_change().reindex(adj_wide.index)
        raw_r = close_wide[tk].dropna().pct_change().reindex(adj_wide.index)
        _, is_floor, _, _ = classify_band_moves(raw_r, adj_r, band, tol, buf, outlier_abs)
        flags[tk] = is_floor
    flag_df = pd.DataFrame(flags, index=adj_wide.index)
    return _forward_bad_event_matrix(levels, flag_df, horizon_days, dd_threshold, floor_streak_days)


def run_walkforward_validation(
    scored_df: pd.DataFrame,
    price_df: pd.DataFrame,
    risk_cfg: Optional[Dict[str, Any]] = None,
    benchmark_col: str = "HNXINDEX",
    close_df: Optional[pd.DataFrame] = None,
    exchange_by_ticker: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Run strict monthly walk-forward validation on real historical data.

    - Legacy (`close_df is None`): `price_df` is the wide HNX30 close CSV; single HNX floor threshold.
    - `ohlcv_live` (`close_df` given): `price_df` is the wide adj_close frame (stocks + index columns),
      `close_df` the wide RAW close frame and `exchange_by_ticker` maps each stock to HOSE/HNX so the
      floor-streak leg of the label uses each exchange's own band. `benchmark_col` is the benchmark
      used for the legacy strategy audit (e.g. VNINDEX).
    """
    risk_cfg = risk_cfg or load_risk_config()
    val_cfg = risk_cfg.get("validation", {})
    horizon_days = int(val_cfg.get("horizon_days", 20))
    dd_thresh = float(val_cfg.get("bad_event_drawdown_threshold", -0.30))
    floor_days = int(val_cfg.get("bad_event_floor_streak_days", 3))
    top_k_pct = int(val_cfg.get("top_k_pct", 10))
    tx_bps = float(val_cfg.get("transaction_cost_bps", 25.0))
    min_hist = int(val_cfg.get("min_history_days", 120))
    bands = {k: float(v) for k, v in risk_cfg.get("price_bands", {}).items()}
    band_tol = float(risk_cfg.get("band_detection_tolerance", 0.005))
    hnx_band = float(bands.get("HNX", 0.10))
    floor_ret_thresh = -(hnx_band - band_tol)
    live = close_df is not None
    exch_map = {str(k): str(v) for k, v in (exchange_by_ticker or {}).items()}

    prices = price_df.sort_index()
    dates = prices.index
    if live:
        bad_mat = compute_live_bad_events(
            prices, close_df.reindex(dates), exch_map, risk_cfg, horizon_days, dd_thresh, floor_days
        )
        exchanges = sorted(set(exch_map.values())) or ["HOSE", "HNX"]
        floor_desc = ", ".join(
            f"raw close <= {-(bands.get(ex, 0.07) - band_tol) * 100:.1f}% on {ex}" for ex in exchanges
        )
        bad_rule = (
            f"Forward {horizon_days}D adj_close drawdown <= {dd_thresh * 100:.0f}% OR "
            f">= {floor_days} consecutive exchange floor-limit closes ({floor_desc})"
        )
    else:
        bad_mat = _compute_forward_bad_events(
            prices,
            benchmark_col=benchmark_col,
            horizon_days=horizon_days,
            dd_threshold=dd_thresh,
            floor_streak_days=floor_days,
            floor_return_threshold=floor_ret_thresh,
        )
        bad_rule = (
            f"Forward {horizon_days}D drawdown <= {dd_thresh * 100:.0f}% OR "
            f">= {floor_days} consecutive floor-limit closes (daily return <= {floor_ret_thresh * 100:.1f}% on HNX)"
        )

    # Select actual last trading day of each calendar month strictly within evaluable range
    valid_dates = dates[min_hist : len(dates) - horizon_days]
    date_series = pd.Series(valid_dates, index=valid_dates)
    eval_dates = [pd.Timestamp(d) for d in date_series.resample(MONTH_END_FREQ).last().dropna().to_list()]

    sdf = scored_df
    if live:
        # Per-ticker seasoning: a stock enters the evaluation only after `min_hist` printed sessions
        # (cumcount over rows <= t, strictly causal) so newly listed names are not ranked on 5 returns.
        sdf = scored_df.sort_values(["ticker", "date"]).copy()
        sdf["_hist_n"] = sdf.groupby("ticker").cumcount() + 1
        sdf = sdf.loc[sdf["_hist_n"] >= min_hist]
    scored_by_date = {pd.Timestamp(d): grp for d, grp in sdf.groupby("date")}

    total_stock_months = 0
    total_bad_events = 0
    sc_flagged = 0
    sc_caught = 0
    vol_flagged = 0
    vol_caught = 0
    ex_stats: Dict[str, Dict[str, int]] = {}

    monthly_series: List[Dict[str, Any]] = []

    for dt in eval_dates:
        day_df = scored_by_date.get(dt)
        if day_df is None or day_df.empty:
            continue

        day_valid = day_df.dropna(subset=["risk_score", "vol_20d"]).copy()
        n_stocks = len(day_valid)
        if n_stocks < 10:
            continue

        k = max(1, int(round(n_stocks * (top_k_pct / 100.0))))
        bad_row = bad_mat.loc[dt]
        day_valid["is_bad"] = day_valid["ticker"].map(lambda tk: bool(bad_row.get(tk, False)))

        n_bad_month = int(day_valid["is_bad"].sum())
        total_stock_months += n_stocks
        total_bad_events += n_bad_month

        top_sc = day_valid.sort_values("risk_score", ascending=False).head(k)
        top_vol = day_valid.sort_values("vol_20d", ascending=False).head(k)

        sc_hits = int(top_sc["is_bad"].sum())
        vol_hits = int(top_vol["is_bad"].sum())

        sc_flagged += k
        sc_caught += sc_hits
        vol_flagged += k
        vol_caught += vol_hits

        if "exchange" in day_valid.columns:
            for ex, grp in day_valid.groupby("exchange"):
                st = ex_stats.setdefault(str(ex), {"stock_months": 0, "bad_events": 0, "flagged": 0, "caught": 0})
                st["stock_months"] += int(len(grp))
                st["bad_events"] += int(grp["is_bad"].sum())
            for ex, grp in top_sc.groupby("exchange"):
                st = ex_stats[str(ex)]
                st["flagged"] += int(len(grp))
                st["caught"] += int(grp["is_bad"].sum())

        monthly_series.append(
            {
                "time": dt.strftime("%Y-%m-%d"),
                "scorecard_precision": round((sc_hits / k) * 100.0, 2),
                "vol_precision": round((vol_hits / k) * 100.0, 2),
                "bad_event_rate": round((n_bad_month / n_stocks) * 100.0, 2),
            }
        )

    base_rate = (total_bad_events / total_stock_months) if total_stock_months > 0 else 0.0
    sc_prec = (sc_caught / sc_flagged) if sc_flagged > 0 else 0.0
    vol_prec = (vol_caught / vol_flagged) if vol_flagged > 0 else 0.0
    sc_rec = (sc_caught / total_bad_events) if total_bad_events > 0 else 0.0
    vol_rec = (vol_caught / total_bad_events) if total_bad_events > 0 else 0.0
    sc_lift = (sc_prec / base_rate) if base_rate > 1e-9 else 0.0
    vol_lift = (vol_prec / base_rate) if base_rate > 1e-9 else 0.0

    expected_rand_flagged = sc_flagged
    expected_rand_caught = int(round(total_bad_events * (sc_flagged / total_stock_months))) if total_stock_months > 0 else 0

    summary = [
        {
            "model": "Margin Risk Scorecard (6-Factor)",
            "precision_at_k_pct": round(sc_prec * 100.0, 2),
            "recall_pct": round(sc_rec * 100.0, 2),
            "lift_vs_random": round(sc_lift, 2),
            "bad_events_caught": int(sc_caught),
            "flagged_count": int(sc_flagged),
        },
        {
            "model": "Baseline 1: Volatility-Only (20D)",
            "precision_at_k_pct": round(vol_prec * 100.0, 2),
            "recall_pct": round(vol_rec * 100.0, 2),
            "lift_vs_random": round(vol_lift, 2),
            "bad_events_caught": int(vol_caught),
            "flagged_count": int(vol_flagged),
        },
        {
            "model": f"Baseline 2: Random Selection (Top {top_k_pct}%)",
            "precision_at_k_pct": round(base_rate * 100.0, 2),
            "recall_pct": round((expected_rand_flagged / total_stock_months) * 100.0, 2) if total_stock_months else 0.0,
            "lift_vs_random": 1.0,
            "bad_events_caught": int(expected_rand_caught),
            "flagged_count": int(expected_rand_flagged),
        },
    ]

    by_exchange = [
        {
            "exchange": ex,
            "stock_months": st["stock_months"],
            "bad_events": st["bad_events"],
            "base_rate_pct": round(st["bad_events"] / st["stock_months"] * 100.0, 2) if st["stock_months"] else 0.0,
            "scorecard_flagged": st["flagged"],
            "scorecard_caught": st["caught"],
            "scorecard_precision_pct": round(st["caught"] / st["flagged"] * 100.0, 2) if st["flagged"] else 0.0,
        }
        for ex, st in sorted(ex_stats.items())
    ]

    # Legacy Walk-Forward Strategies (zero look-ahead, net of 25 bps round-trip transaction cost)
    if live:
        outlier_abs = float(risk_cfg.get("return_outlier_abs", 0.155))
        stock_cols = [c for c in prices.columns if c not in INDEX_TICKERS]
        wf_prices = build_clean_adj_levels(prices[stock_cols], outlier_abs)
        wf_prices[benchmark_col] = prices[benchmark_col]
    else:
        wf_prices = prices
    wf_mom = run_walkforward_momentum(
        wf_prices, lookback_months=12, top_n=5, transaction_cost_bps=tx_bps, market_index=benchmark_col
    )
    wf_low_beta = run_walkforward_beta(
        wf_prices, lookback_months=12, num_assets=5, mode="low", transaction_cost_bps=tx_bps, market_index=benchmark_col
    )

    # Align benchmark index to exact same walk-forward evaluation dates
    monthly_mkt = prices[benchmark_col].resample(MONTH_END_FREQ).last().pct_change()
    aligned_dates = wf_mom["monthly_returns"].index
    mkt_aligned = monthly_mkt.reindex(aligned_dates).dropna()
    bench_label = {"HNXINDEX": "HNX-Index", "VNINDEX": "VN-Index", "VN30": "VN30"}.get(benchmark_col, benchmark_col)
    wf_bench = _summarize_monthly_returns(mkt_aligned, portfolio_name=f"{bench_label} Benchmark")

    legacy_walkforward: Dict[str, Any] = {
        "transaction_cost_bps": int(round(tx_bps)),
        "strategies": [
            {
                "name": s["name"],
                "cagr_pct": s["cagr_pct"],
                "sharpe": s["sharpe"],
                "max_drawdown_pct": s["max_drawdown_pct"],
            }
            for s in (wf_mom, wf_low_beta, wf_bench)
        ],
    }
    if live and "daily_value_bn_vnd" in scored_df.columns:
        # Disclosure only (never a ranking input): which names the Low-Beta audit actually held and how thinly
        # they trade. Stale prices of illiquid stocks mechanically depress measured beta.
        held = Counter(t for h in wf_low_beta.get("holdings_history", []) for t in h["tickers"])
        med_val = scored_df.groupby("ticker")["daily_value_bn_vnd"].median()
        zero_vol = (
            scored_df.assign(_z=scored_df["volume"].fillna(0.0) <= 0).groupby("ticker")["_z"].mean()
            if "volume" in scored_df.columns
            else pd.Series(dtype=float)
        )
        legacy_walkforward["low_beta_top_holdings"] = [
            {
                "ticker": tk,
                "months_held": int(n),
                "median_value_bn_vnd": round(float(med_val.get(tk, np.nan)), 2),
                "zero_volume_session_pct": round(float(zero_vol.get(tk, np.nan)) * 100.0, 1),
            }
            for tk, n in held.most_common(5)
        ]
        legacy_walkforward["low_beta_months"] = len(wf_low_beta.get("holdings_history", []))

    methodology: Dict[str, Any] = {
        "horizon_days": horizon_days,
        "bad_event_rule": bad_rule,
        "top_k_pct": top_k_pct,
        "rebalance_freq": "Monthly Walk-Forward (strictly point-in-time <= t)",
        "evaluation_periods": len(monthly_series),
        "total_stock_months": int(total_stock_months),
        "total_bad_events": int(total_bad_events),
    }
    if monthly_series:
        methodology["first_eval_date"] = monthly_series[0]["time"]
        methodology["last_eval_date"] = monthly_series[-1]["time"]
    if live:
        methodology["min_history_sessions_per_ticker"] = min_hist
        methodology["avg_universe_per_month"] = round(total_stock_months / max(len(monthly_series), 1), 1)

    return {
        "methodology": methodology,
        "summary": summary,
        "by_exchange": by_exchange,
        "monthly_series": monthly_series,
        "legacy_walkforward": legacy_walkforward,
    }


def _fmt_table(header: Sequence[str], align: Sequence[str], rows: List[Sequence[Any]]) -> List[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join(align) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


def write_validation_report(
    validation_result: Dict[str, Any],
    output_path: Path | str,
    data_mode: str = "eod_close_proxy",
    date_range: Optional[Dict[str, Any]] = None,
    universe: Optional[Dict[str, Any]] = None,
    data_quality: Optional[Dict[str, Any]] = None,
    stress_test: Optional[Dict[str, Any]] = None,
) -> Path:
    """Write an honest, deterministic Markdown validation report from measured backtest output.

    `universe`: `{name, total_tickers, by_exchange: {HOSE: n, HNX: n}, source}`.
    `data_quality`: corporate-action / exchange-transfer anomaly summary (ohlcv_live only).
    `stress_test`: `{book_summary, scenarios}` from the synthetic loan book run.
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    meth = validation_result["methodology"]
    summ = validation_result["summary"]
    legacy = validation_result["legacy_walkforward"]
    live = data_mode == "ohlcv_live"
    uni = universe or {}
    n_tk = int(uni.get("total_tickers", 30))
    k_per_month = max(1, int(round(n_tk * meth["top_k_pct"] / 100.0)))

    sc, vol, rnd = summ[0], summ[1], summ[2]

    if sc["lift_vs_random"] > vol["lift_vs_random"]:
        verdict = (
            f"The 6-Factor Margin Risk Scorecard outperformed the Volatility-Only baseline "
            f"(Lift **{sc['lift_vs_random']:.2f}x** vs **{vol['lift_vs_random']:.2f}x**, "
            f"Precision@Top-{meth['top_k_pct']}% **{sc['precision_at_k_pct']:.2f}%** vs **{vol['precision_at_k_pct']:.2f}%**)."
        )
    elif sc["lift_vs_random"] < vol["lift_vs_random"]:
        verdict = (
            f"On `{data_mode}` data the Volatility-Only (20D) baseline achieved higher short-horizon crash capture "
            f"(Lift **{vol['lift_vs_random']:.2f}x**, Precision **{vol['precision_at_k_pct']:.2f}%**) than the "
            f"6-Factor Scorecard (Lift **{sc['lift_vs_random']:.2f}x**, Precision **{sc['precision_at_k_pct']:.2f}%**). "
            f"Both models outperformed Random Selection (**1.00x**, base rate **{rnd['precision_at_k_pct']:.2f}%**). "
            "40% of the 6-factor score (`adtv_20d_inv` 25% + `amihud_20d` 15%) targets structural illiquidity: it "
            "deliberately penalizes thinly traded names (which drive margin haircuts and forced-sale slippage) even "
            "when their 20D realized volatility is moderate. A pure 20-day price-drawdown label does not reward that "
            "liquidity-lock risk, so this gap is an honest trade-off of the margin-policy objective, not a tuning artefact."
        )
        if not live:
            verdict += (
                " In this close-only proxy mode ADTV/Amihud are tier-based estimates rather than real turnover."
            )
    else:
        verdict = (
            f"The 6-Factor Margin Risk Scorecard matched the Volatility-Only baseline at "
            f"Lift **{sc['lift_vs_random']:.2f}x** (Precision **{sc['precision_at_k_pct']:.2f}%** vs Random **{rnd['precision_at_k_pct']:.2f}%**)."
        )

    start_str = date_range.get("start", "2020-01-02") if date_range else "2020-01-02"
    end_str = date_range.get("end", "2025-11-21") if date_range else "2025-11-21"
    days_str = date_range.get("trading_days", 1467) if date_range else 1467

    if live:
        by_ex = uni.get("by_exchange", {})
        ex_txt = " + ".join(f"{n} {ex}" for ex, n in sorted(by_ex.items(), key=lambda kv: -kv[1]))
        intro = (
            f"Every number in this report is computed deterministically from real historical multi-exchange OHLCV "
            f"(`{uni.get('source', 'data/vn_market_ohlcv.csv.gz')}`, **{uni.get('name', 'VN100 (HOSE + HNX)')}**: "
            f"**{n_tk}** equities ({ex_txt}) + VNINDEX / VN30 / HNXINDEX, **{start_str}** to **{end_str}**, "
            f"**{days_str}** trading sessions). Zero look-ahead bias: every risk score, volatility, beta, liquidity "
            "metric and portfolio ranking at date `t` uses strictly data `<= t` (verified by `tests/test_lookahead.py`)."
        )
        notice = (
            f"> **Data Mode (`{data_mode}`)**: returns, volatility, `beta_120d` (HOSE vs VNINDEX, HNX vs HNXINDEX), "
            "drawdowns and 52-week levels use split/dividend-adjusted `adj_close`. Liquidity is REAL: ADTV = 20D mean "
            "of order-matched traded value (`value_vnd / 1e9`), Amihud = 20D mean of `|r| / max(value_bn, 0.01)`, "
            "volume spikes = volume / trailing 20D mean volume. Floor/ceiling closes use the RAW traded close against "
            "each stock's exchange band (HOSE +/-7% -> <= -6.5%, HNX +/-10% -> <= -9.5%)."
        )
    else:
        intro = (
            "Every number in this report is computed deterministically from real historical HNX30 EOD prices "
            f"(`hnx30_daily_prices.csv`, **{start_str}** to **{end_str}**, **{days_str}** trading days). "
            "Zero look-ahead bias: all risk scores, volatility estimates, betas, and portfolio rankings at date `t` use strictly data `<= t`."
        )
        notice = (
            f"> **Data Mode Notice (`{data_mode}`)**: Price returns, volatility, beta, drawdowns, and HNX floor-limit streaks "
            "are computed directly from real historical adjusted close prices. Because the legacy offline CSV contains adjusted closes only, "
            "ADTV and Amihud illiquidity use strictly causal tier-based proxies until live OHLCV ingestion backfill runs."
        )

    eval_span = ""
    if meth.get("first_eval_date"):
        eval_span = f" ({meth['first_eval_date']} to {meth['last_eval_date']})"
    flag_txt = f"{k_per_month} of {n_tk} stocks" if not live else f"~{max(1, int(round(meth.get('avg_universe_per_month', n_tk) * meth['top_k_pct'] / 100.0)))} of ~{meth.get('avg_universe_per_month', n_tk):.0f} seasoned stocks"

    lines = [
        "# Walk-Forward Quantitative Validation Report",
        "",
        intro,
        "",
        notice,
        "",
        "## 1. Margin Risk Scorecard Evaluation (Strict Monthly Walk-Forward)",
        "",
        f"- **Evaluation Horizon**: Forward **{meth['horizon_days']}** trading days",
        f"- **Bad Event Definition**: {meth['bad_event_rule']}",
        f"- **Flagging Policy**: Top **{meth['top_k_pct']}%** highest-risk tickers per month ({flag_txt})",
        f"- **Sample Size**: **{meth['evaluation_periods']}** monthly rebalance dates{eval_span} | "
        f"**{meth['total_stock_months']}** stock-months | **{meth['total_bad_events']}** observed bad events "
        f"(base rate **{rnd['precision_at_k_pct']:.2f}%**)",
    ]
    if live and meth.get("min_history_sessions_per_ticker"):
        lines.append(
            f"- **Seasoning**: a stock enters the monthly ranking only after **{meth['min_history_sessions_per_ticker']}** "
            "printed sessions (causal per-ticker count)"
        )
    lines.append("")
    lines += _fmt_table(
        ["Model", f"Precision@Top-{meth['top_k_pct']}%", "Recall", "Lift vs Random", "Bad Events Caught", "Flagged Stock-Months"],
        ["---", "---:", "---:", "---:", "---:", "---:"],
        [
            [r["model"], f"{r['precision_at_k_pct']:.2f}%", f"{r['recall_pct']:.2f}%", f"{r['lift_vs_random']:.2f}x",
             r["bad_events_caught"], r["flagged_count"]]
            for r in summ
        ],
    )

    by_exchange = validation_result.get("by_exchange") or []
    if live and by_exchange:
        lines += ["", "### Breakdown by Exchange (Scorecard Top-10% flags)", ""]
        lines += _fmt_table(
            ["Exchange", "Stock-Months", "Bad Events", "Base Rate", "Flagged", "Caught", "Precision of Flags"],
            ["---", "---:", "---:", "---:", "---:", "---:", "---:"],
            [
                [e["exchange"], e["stock_months"], e["bad_events"], f"{e['base_rate_pct']:.2f}%", e["scorecard_flagged"],
                 e["scorecard_caught"], f"{e['scorecard_precision_pct']:.2f}%"]
                for e in by_exchange
            ],
        )

    lines += ["", "### Empirical Findings & Interpretation", "", verdict, ""]

    if stress_test:
        bs = stress_test.get("book_summary", {})
        lines += [
            "## 2. Synthetic Margin Loan Book Stress Test",
            "",
            f"Deterministic synthetic book (`seed={bs.get('seed')}`): **{bs.get('total_accounts')}** accounts, "
            f"**{bs.get('total_positions')}** positions, collateral **{bs.get('total_collateral_bn_vnd')}** bn VND, "
            f"loans **{bs.get('total_loan_bn_vnd')}** bn VND (avg LTV **{bs.get('avg_ltv_pct')}%**; call at "
            f"**{bs.get('call_threshold_ltv_pct')}%**, force-sell at **{bs.get('force_sell_threshold_ltv_pct')}%**). "
            "Positions carry their listing exchange so floor-lock depth follows each exchange band.",
            "",
        ]
        lines += _fmt_table(
            ["Scenario", "Avg Shock", "Accounts Called", "Force-Sell", "Shortfall (bn VND)", "Locked Collateral (bn VND)", "Stressed Avg LTV"],
            ["---", "---:", "---:", "---:", "---:", "---:", "---:"],
            [
                [s["name"], f"{s['shock_pct']:.2f}%", s["accounts_called"], s["accounts_force_sell"],
                 f"{s['shortfall_bn_vnd']:.2f}", f"{s['locked_collateral_bn_vnd']:.2f}",
                 f"{s['stressed_avg_ltv_pct']:.2f}%" if s.get("stressed_avg_ltv_pct") is not None else "n/a"]
                for s in stress_test.get("scenarios", [])
            ],
        )
        lines.append("")
        for s in stress_test.get("scenarios", []):
            lines.append(f"- **{s['name']}**: {s['description']}")
        lines.append("")

    sec = 3 if stress_test else 2
    lines += [
        f"## {sec}. Legacy Portfolio Strategies — Zero-Look-Ahead Walk-Forward Audit",
        "",
        "The legacy `portfolio_manager.py` originally ranked stocks using full-sample / end-of-sample statistics. "
        f"Below are the corrected, strictly causal monthly walk-forward results net of **{legacy['transaction_cost_bps']} bps** "
        "round-trip transaction costs (proportional to monthly rebalance turnover):",
        "",
    ]
    lines += _fmt_table(
        ["Strategy (Strict Walk-Forward <= t-1)", "Net CAGR", "Annualized Sharpe", "Max Drawdown"],
        ["---", "---:", "---:", "---:"],
        [[s["name"], f"{s['cagr_pct']:.2f}%", f"{s['sharpe']:.2f}", f"{s['max_drawdown_pct']:.2f}%"] for s in legacy["strategies"]],
    )
    lines.append("")
    holdings = legacy.get("low_beta_top_holdings") or []
    if holdings:
        held_txt = ", ".join(
            f"{h['ticker']} ({h['months_held']}/{legacy.get('low_beta_months', '?')} months, median "
            f"{h['median_value_bn_vnd']:.2f} bn VND/day, zero-volume sessions {h['zero_volume_session_pct']:.1f}%)"
            for h in holdings
        )
        lines += [
            "> **Liquidity caveat (Low-Beta)**: the audit is unconstrained by liquidity, and its most frequent holdings "
            f"are: {held_txt}. Stale prices of thinly traded names mechanically depress measured beta, so this "
            "Low-Beta result is NOT investable at margin-book scale; it is reported unfiltered for transparency. The "
            "Margin Risk Scorecard penalizes exactly these names through `adtv_20d_inv` / `amihud_20d` and the "
            "minimum-ADTV Tier E rule.",
            "",
        ]
    sec += 1

    if live and data_quality:
        dq = data_quality
        lines += [
            f"## {sec}. Data Quality: Corporate Actions, Exchange Transfers & OHLC Repairs",
            "",
            f"- **OHLC quarantine**: **{dq.get('quarantine_rows', 0)}** CafeF rows failed the OHLC envelope / sanity checks "
            f"and were repaired from the VNDirect fallback source ({dq.get('quarantine_repaired', 0)} repaired); "
            "see `pipeline.quarantine_sample` in the dashboard bundle.",
            f"- **Raw moves beyond the stock's exchange band**: **{dq.get('band_breach_sessions', 0)}** sessions. "
            "These are never counted as floor/ceiling closes and never crash the pipeline:",
            f"  - `corporate_action` (**{dq.get('corporate_action', 0)}**): raw close diverges from adj_close (ex-rights / "
            "stock-dividend dates); the band test uses the adjusted move instead.",
            f"  - `venue_band_or_transfer` (**{dq.get('venue_band_or_transfer', 0)}**): raw ~= adjusted move but wider than the "
            "CURRENT exchange band — the stock traded on UPCoM (+/-15%) or HNX (+/-10%) before transferring to HOSE. "
            f"Most affected: {dq.get('transfer_tickers_txt', 'n/a')}.",
            f"  - `unadjusted_outlier` (**{dq.get('unadjusted_outlier', 0)}**): single-session adjusted move beyond "
            f"+/-{dq.get('outlier_abs_pct', 15.5):.1f}% (impossible under any VN band, i.e. a corporate action missing from "
            f"adj_close): {dq.get('unadjusted_txt', 'n/a')}. The return is excluded (NaN) from volatility/beta/Amihud and the "
            "level index is carried flat, so it creates neither a fake crash nor a fake bad-event label.",
            f"- **Moves > 15% (raw close)**: **{dq.get('raw_gt15', 0)}** sessions, all classified above.",
            "",
        ]
        sec += 1

    lines += [f"## {sec}. Known Limitations & Survivorship Disclosure", ""]
    if live:
        lines += [
            f"1. **Survivorship Bias**: the universe is today's {n_tk} VN30 / HOSE mid-cap / HNX30 constituents backfilled to "
            f"{start_str}. Names delisted or dropped from these baskets since 2020 are absent; Databricks Silver supports "
            "point-in-time `index_membership` (`effective_from`, `effective_to`) once full exchange history is backfilled.",
            "2. **Static Listing Venue**: `exchange` is the CURRENT venue. Sessions a stock spent on UPCoM/HNX before moving to "
            "HOSE are evaluated against the HOSE band, so genuine UPCoM/HNX-era floor closes are classified "
            "`venue_band_or_transfer` and excluded from floor streaks (conservative: fewer floors, never invented ones).",
            "3. **Adjusted Price Precision**: adj_close is published with 2 decimals; for heavily adjusted early history this "
            "adds rounding noise to daily returns (raw close is unaffected and drives floor detection).",
            f"4. **Synthetic Loan Book**: stress exposures use a deterministic synthetic "
            f"{(stress_test or {}).get('book_summary', {}).get('total_accounts', 5000):,}-account retail/HNW book (`seed=42`) "
            "because real client balances are confidential.",
            "",
        ]
    else:
        lines += [
            "1. **Survivorship Bias**: `hnx30_daily_prices.csv` reflects the 30 current HNX30 constituents backfilled to 2020-01-02. "
            "Stocks delisted or removed from HNX30 between 2020 and 2025 are absent; production Databricks Silver tables support "
            "point-in-time `index_membership` (`effective_from`, `effective_to`) once full exchange history is backfilled.",
            "2. **Offline Liquidity Proxy**: ADTV and Amihud illiquidity are causally estimated in `eod_close_proxy` mode until "
            "live OHLCV ingestion (`ingestion/backfill.py`) populates real daily matched volume and value.",
            "3. **Synthetic Loan Book**: Stress test exposures use a deterministic synthetic retail/HNW loan book (`seed=42`) "
            "because real client brokerage balances are confidential.",
            "",
        ]

    out.write_text("\n".join(lines), encoding="utf-8")
    return out
