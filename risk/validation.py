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
from risk.config import load_risk_config, load_universe_config
from risk.metrics import (
    INDEX_TICKERS,
    compute_point_in_time_metrics,
    detect_limit_closes,
    is_single_tick_move,
    ohlcv_to_wide,
    venue_frame,
)
from risk.scoring import compute_risk_scores
from risk.venues import is_suspended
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


def _venue_of(
    exchange_by_ticker: Optional[Dict[str, str] | pd.DataFrame], ticker: str, dates: pd.Index, default: str
) -> pd.Series:
    """Exchange per date: from a wide `venue_frame`, or one label for the whole history."""
    if isinstance(exchange_by_ticker, pd.DataFrame):
        if ticker in exchange_by_ticker.columns:
            return exchange_by_ticker[ticker].reindex(dates)
        return pd.Series(default, index=dates)
    return pd.Series((exchange_by_ticker or {}).get(ticker, default), index=dates)


def build_clean_adj_levels(
    adj_wide: pd.DataFrame,
    outlier_abs: float = 0.155,
    close_wide: Optional[pd.DataFrame] = None,
    exchange_by_ticker: Optional[Dict[str, str] | pd.DataFrame] = None,
    risk_cfg: Optional[Dict[str, Any]] = None,
) -> pd.DataFrame:
    """Causal clean level index per ticker from adj_close: sessions whose adjusted move is impossible
    under any VN band (unadjusted corporate actions) are neutralised — exempting moves of exactly one
    exchange minimum price tick loaded from `risk_cfg['price_ticks']`; NaN where the stock did not print."""
    cfg = risk_cfg if risk_cfg is not None else (load_risk_config() if exchange_by_ticker is not None and len(exchange_by_ticker) else {})
    price_ticks = cfg.get("price_ticks") or {}
    out = {}
    for col in adj_wide.columns:
        s = adj_wide[col]
        obs = s.dropna()
        r = obs.pct_change()
        cl_s = close_wide[col] if (close_wide is not None and col in close_wide.columns) else None
        venue = _venue_of(exchange_by_ticker, col, s.index, "")
        single_tick = pd.Series(False, index=s.index)
        for exch in venue.unique():
            single_tick |= is_single_tick_move(s, exch, price_ticks, close_series=cl_s) & (venue == exch)
        single_tick = single_tick.reindex(obs.index)
        is_outlier = (r.abs() > outlier_abs) & ~single_tick
        r = r.where(~is_outlier, 0.0).fillna(0.0)
        out[col] = ((1.0 + r).cumprod() * float(obs.iloc[0]) if len(obs) else obs).reindex(adj_wide.index)
    return pd.DataFrame(out, index=adj_wide.index)


def compute_live_bad_events(
    adj_wide: pd.DataFrame,
    close_wide: pd.DataFrame,
    exchange_by_ticker: Dict[str, str] | pd.DataFrame,
    risk_cfg: Dict[str, Any],
    horizon_days: int,
    dd_threshold: float,
    floor_streak_days: int,
) -> pd.DataFrame:
    """`ohlcv_live` label: forward adj_close drawdown OR consecutive exchange floor-limit RAW closes, on the band
    of the venue each session was traded on."""
    outlier_abs = float(risk_cfg.get("return_outlier_abs", 0.155))
    tickers = [c for c in adj_wide.columns if c not in INDEX_TICKERS]
    levels = build_clean_adj_levels(
        adj_wide[tickers],
        outlier_abs,
        close_wide=close_wide[tickers],
        exchange_by_ticker=exchange_by_ticker,
        risk_cfg=risk_cfg,
    )
    flags = {}
    for tk in tickers:
        venue = _venue_of(exchange_by_ticker, tk, adj_wide.index, "HOSE")
        flags[tk] = detect_limit_closes(adj_wide[tk], close_wide[tk], venue, risk_cfg)[1]
    flag_df = pd.DataFrame(flags, index=adj_wide.index)
    return _forward_bad_event_matrix(levels, flag_df, horizon_days, dd_threshold, floor_streak_days)


def run_walkforward_validation(
    scored_df: pd.DataFrame,
    price_df: pd.DataFrame,
    risk_cfg: Optional[Dict[str, Any]] = None,
    benchmark_col: str = "HNXINDEX",
    close_df: Optional[pd.DataFrame] = None,
    exchange_by_ticker: Optional[Dict[str, str] | pd.DataFrame] = None,
) -> Dict[str, Any]:
    """Run strict monthly walk-forward validation on real historical data.

    - Legacy (`close_df is None`): `price_df` is the wide HNX30 close CSV; single HNX floor threshold.
    - `ohlcv_live` (`close_df` given): `price_df` is the wide adj_close frame (stocks + index columns),
      `close_df` the wide RAW close frame and `exchange_by_ticker` gives each stock's exchange (one label, or a
      wide frame per date: `risk.metrics.venue_frame`) so the floor-streak leg of the label uses each exchange's own band. `benchmark_col` is the benchmark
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
    # Rows carried through a change of venue are not sessions of the stock.
    scored_df = scored_df.loc[~is_suspended(scored_df)]

    prices = price_df.sort_index()
    dates = prices.index
    if live:
        bad_mat = compute_live_bad_events(
            prices, close_df.reindex(dates), exchange_by_ticker if exchange_by_ticker is not None else {}, risk_cfg, horizon_days, dd_thresh, floor_days
        )
        labels = (
            exchange_by_ticker.to_numpy().ravel()
            if isinstance(exchange_by_ticker, pd.DataFrame)
            else (exchange_by_ticker or {}).values()
        )
        exchanges = sorted(set(labels)) or ["HOSE", "HNX"]
        floor_desc = ", ".join(
            f"raw close <= {-(bands.get(ex, 0.07) - band_tol) * 100:.1f}% on {ex}" for ex in exchanges
        )
        bad_rule = (
            f"Forward {horizon_days}D adj_close drawdown <= {dd_thresh * 100:.0f}% OR "
            f">= {floor_days} consecutive exchange floor-limit closes ({floor_desc}, or at the tick-rounded floor price)"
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
        wf_prices = build_clean_adj_levels(
            prices[stock_cols],
            outlier_abs,
            close_wide=close_df[stock_cols] if close_df is not None else None,
            exchange_by_ticker=exchange_by_ticker,
            risk_cfg=risk_cfg,
        )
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


def compute_pit_bounds(ohlcv_long: pd.DataFrame) -> pd.DataFrame:
    """Compute strict point-in-time `[first_trading_day, last_trading_day]` bounds per ticker.

    When a `delisting_date` column is present and non-null, `last_trading_day` is clamped to
    `<= delisting_date` so post-delisting placeholder ticks can never leak into the active window.
    """
    if ohlcv_long.empty:
        return pd.DataFrame(columns=["first_trading_day", "last_trading_day", "delisting_date"])
    df = ohlcv_long.copy()
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    df["ticker"] = df["ticker"].astype(str).str.upper()

    grouped = df.groupby("ticker", sort=True)["date"]
    bounds = pd.DataFrame(
        {
            "first_trading_day": grouped.min(),
            "last_trading_day": grouped.max(),
        }
    )
    if "delisting_date" in df.columns:
        delist_raw = df.groupby("ticker", sort=True)["delisting_date"].last()
        delist_ts = pd.to_datetime(delist_raw, errors="coerce").dt.normalize()
        bounds["delisting_date"] = delist_ts
        has_delist = delist_ts.notna()
        bounds.loc[has_delist, "last_trading_day"] = bounds.loc[has_delist, ["last_trading_day", "delisting_date"]].min(
            axis=1
        )
    else:
        bounds["delisting_date"] = pd.NaT
    return bounds


def filter_pit_universe(
    df: pd.DataFrame,
    as_of_date: Optional[pd.Timestamp | str] = None,
    bounds: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """Enforce zero-look-ahead PIT universe membership: a ticker exists ONLY on trading days
    within `[first_trading_day, last_trading_day]` (clamped to `<= delisting_date` when present).

    When `as_of_date` is provided, returns only rows active on that exact date (no carry-forward
    after delisting, no backfill before listing).
    """
    if df.empty:
        return df.copy()
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"]).dt.normalize()
    out["ticker"] = out["ticker"].astype(str).str.upper()

    pit = bounds if bounds is not None else compute_pit_bounds(out)
    first_map = out["ticker"].map(pit["first_trading_day"])
    last_map = out["ticker"].map(pit["last_trading_day"])
    mask = first_map.notna() & last_map.notna() & (out["date"] >= first_map) & (out["date"] <= last_map)
    if as_of_date is not None:
        target = pd.Timestamp(as_of_date).normalize()
        mask &= out["date"] == target
    return out.loc[mask].reset_index(drop=True)


def _summarize_pre_delisting_window(
    ticker_df: pd.DataFrame,
    levels: pd.Series,
    window_days: int,
) -> Dict[str, Any]:
    """Summarize strictly causal risk-tier rankings and drawdown capture in the final `window_days` sessions."""
    win = ticker_df.tail(window_days).copy()
    if win.empty:
        return {
            "window_days": window_days,
            "sessions_scored": 0,
            "avg_risk_score": None,
            "max_risk_score": None,
            "final_risk_score": None,
            "final_tier": None,
            "tier_distribution": {t: 0 for t in ("A", "B", "C", "D", "E")},
            "pct_days_tier_de": 0.0,
            "pct_days_tier_e": 0.0,
            "pct_days_top10_risk": 0.0,
            "window_return_pct": None,
            "window_max_drawdown_pct": None,
            "drawdown_captured_in_de_pct": None,
            "drawdown_captured_in_e_pct": None,
        }

    tiers = win["risk_tier"].astype(str)
    tier_dist = {t: int((tiers == t).sum()) for t in ("A", "B", "C", "D", "E")}
    is_de = tiers.isin(["D", "E"])
    is_e = tiers == "E"
    in_top10 = win["_in_top10"].astype(bool)

    win_lv = levels.reindex(win["date"]).dropna()
    if len(win_lv) >= 2 and float(win_lv.iloc[0]) > 0:
        win_ret_pct = round(((float(win_lv.iloc[-1]) / float(win_lv.iloc[0])) - 1.0) * 100.0, 2)
        run_peak = np.maximum.accumulate(win_lv.to_numpy(dtype=float))
        win_max_dd = round(float(np.min(win_lv.to_numpy(dtype=float) / run_peak - 1.0)) * 100.0, 2)
    else:
        win_ret_pct = None
        win_max_dd = None

    # Causal drawdown capture: share of negative daily return magnitude occurring on days where
    # the PRIOR trading day's (t-1) risk tier was already D/E (or E).
    full_lv = levels.reindex(ticker_df["date"]).to_numpy(dtype=float)
    full_tiers = ticker_df["risk_tier"].astype(str).to_numpy()
    start_idx = max(0, len(ticker_df) - len(win))
    total_down = 0.0
    down_in_de = 0.0
    down_in_e = 0.0
    for i in range(max(1, start_idx), len(ticker_df)):
        prev_lv, curr_lv = full_lv[i - 1], full_lv[i]
        if not (np.isfinite(prev_lv) and np.isfinite(curr_lv) and prev_lv > 0):
            continue
        r = (curr_lv / prev_lv) - 1.0
        if r < 0:
            mag = -r
            total_down += mag
            prev_tier = full_tiers[i - 1]
            if prev_tier in ("D", "E"):
                down_in_de += mag
            if prev_tier == "E":
                down_in_e += mag

    dd_cap_de = round((down_in_de / total_down) * 100.0, 1) if total_down > 1e-12 else None
    dd_cap_e = round((down_in_e / total_down) * 100.0, 1) if total_down > 1e-12 else None

    return {
        "window_days": window_days,
        "sessions_scored": int(len(win)),
        "avg_risk_score": round(float(win["risk_score"].mean()), 2),
        "max_risk_score": round(float(win["risk_score"].max()), 2),
        "final_risk_score": round(float(win["risk_score"].iloc[-1]), 2),
        "final_tier": str(tiers.iloc[-1]),
        "tier_distribution": tier_dist,
        "pct_days_tier_de": round(float(is_de.mean()) * 100.0, 1),
        "pct_days_tier_e": round(float(is_e.mean()) * 100.0, 1),
        "pct_days_top10_risk": round(float(in_top10.mean()) * 100.0, 1),
        "window_return_pct": win_ret_pct,
        "window_max_drawdown_pct": win_max_dd,
        "drawdown_captured_in_de_pct": dd_cap_de,
        "drawdown_captured_in_e_pct": dd_cap_e,
    }


def run_survivorship_study(
    current_ohlcv: pd.DataFrame,
    delisted_ohlcv: pd.DataFrame,
    current_validation: Dict[str, Any],
    risk_cfg: Optional[Dict[str, Any]] = None,
    universe_cfg: Optional[Dict[str, Any]] = None,
    benchmark_col: str = "VNINDEX",
    delisted_source: str = "data/delisted_ohlcv.csv.gz",
    delisted_audit: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run side-by-side walk-forward survivorship study: (a) current universe vs (b) current + delisted PIT.

    Zero look-ahead:
      - Every delisted ticker exists in the PIT universe strictly between its `first_trading_day`
        and `last_trading_day` (`<= delisting_date`).
      - All factor metrics, cross-sectional percentile ranks, and pre-delisting drawdown capture
        strictly use information `<= t` (or `t-1` for next-day drawdown capture).
    """
    risk_cfg = risk_cfg or load_risk_config()
    universe_cfg = universe_cfg or load_universe_config()
    val_cfg = risk_cfg.get("validation", {})
    horizon_days = int(val_cfg.get("horizon_days", 20))
    dd_thresh = float(val_cfg.get("bad_event_drawdown_threshold", -0.30))
    floor_days = int(val_cfg.get("bad_event_floor_streak_days", 3))
    top_k_pct = int(val_cfg.get("top_k_pct", 10))
    min_hist = int(val_cfg.get("min_history_days", 120))
    outlier_abs = float(risk_cfg.get("return_outlier_abs", 0.155))

    curr_df = current_ohlcv.copy()
    curr_df["date"] = pd.to_datetime(curr_df["date"]).dt.normalize()
    curr_df["ticker"] = curr_df["ticker"].astype(str).str.upper()
    curr_tickers = set(curr_df["ticker"].unique())

    del_pit = filter_pit_universe(delisted_ohlcv)
    del_pit = del_pit.loc[~del_pit["ticker"].isin(curr_tickers | set(INDEX_TICKERS))].reset_index(drop=True)
    if del_pit.empty:
        raise ValueError("No valid non-overlapping delisted tickers available for survivorship study.")

    del_bounds = compute_pit_bounds(del_pit)
    del_tickers = sorted(del_pit["ticker"].unique().tolist())
    del_set = set(del_tickers)

    canon_cols = [
        "date", "ticker", "exchange", "open", "high", "low", "close", "adj_close", "volume", "value_vnd", "source"
    ]
    for col in canon_cols:
        if col not in curr_df.columns:
            curr_df[col] = np.nan
        if col not in del_pit.columns:
            del_pit[col] = np.nan
    combined_ohlcv = pd.concat([curr_df[canon_cols], del_pit[canon_cols]], ignore_index=True)
    combined_ohlcv = combined_ohlcv.sort_values(["ticker", "date"]).reset_index(drop=True)

    comb_metrics, comb_data_mode = compute_point_in_time_metrics(
        combined_ohlcv, risk_cfg=risk_cfg, universe_cfg=universe_cfg
    )
    comb_scored = compute_risk_scores(comb_metrics, risk_cfg=risk_cfg)
    comb_adj_wide = ohlcv_to_wide(combined_ohlcv, "adj_close")
    comb_close_wide = ohlcv_to_wide(combined_ohlcv, "close").reindex(comb_adj_wide.index)
    comb_exch = venue_frame(comb_metrics, comb_adj_wide.index)

    combined_validation = run_walkforward_validation(
        comb_scored,
        comb_adj_wide,
        risk_cfg=risk_cfg,
        benchmark_col=benchmark_col,
        close_df=comb_close_wide,
        exchange_by_ticker=comb_exch,
    )

    # ---- Side-by-side headline comparison ----
    curr_m = current_validation["methodology"]
    comb_m = combined_validation["methodology"]
    curr_eq_count = len([t for t in curr_tickers if t not in INDEX_TICKERS])
    curr_base = (curr_m["total_bad_events"] / curr_m["total_stock_months"] * 100.0) if curr_m["total_stock_months"] else 0.0
    comb_base = (comb_m["total_bad_events"] / comb_m["total_stock_months"] * 100.0) if comb_m["total_stock_months"] else 0.0

    model_rows: List[Dict[str, Any]] = []
    for c_row, b_row in zip(current_validation["summary"], combined_validation["summary"]):
        model_rows.append(
            {
                "model": c_row["model"],
                "current_precision_pct": c_row["precision_at_k_pct"],
                "combined_precision_pct": b_row["precision_at_k_pct"],
                "delta_precision_pp": round(b_row["precision_at_k_pct"] - c_row["precision_at_k_pct"], 2),
                "current_recall_pct": c_row["recall_pct"],
                "combined_recall_pct": b_row["recall_pct"],
                "delta_recall_pp": round(b_row["recall_pct"] - c_row["recall_pct"], 2),
                "current_lift": c_row["lift_vs_random"],
                "combined_lift": b_row["lift_vs_random"],
                "delta_lift": round(b_row["lift_vs_random"] - c_row["lift_vs_random"], 2),
                "current_caught": c_row["bad_events_caught"],
                "combined_caught": b_row["bad_events_caught"],
                "delta_caught": int(b_row["bad_events_caught"] - c_row["bad_events_caught"]),
                "current_flagged": c_row["flagged_count"],
                "combined_flagged": b_row["flagged_count"],
            }
        )

    headline_comparison = {
        "current": {
            "label": "Current Universe (Survivors Only)",
            "universe_tickers": curr_eq_count,
            "evaluation_periods": curr_m["evaluation_periods"],
            "total_stock_months": curr_m["total_stock_months"],
            "total_bad_events": curr_m["total_bad_events"],
            "base_rate_pct": round(curr_base, 2),
        },
        "combined": {
            "label": "Current + Delisted (PIT Combined)",
            "universe_tickers": curr_eq_count + len(del_tickers),
            "evaluation_periods": comb_m["evaluation_periods"],
            "total_stock_months": comb_m["total_stock_months"],
            "total_bad_events": comb_m["total_bad_events"],
            "base_rate_pct": round(comb_base, 2),
        },
        "delta": {
            "delisted_tickers_added": len(del_tickers),
            "stock_months_added": int(comb_m["total_stock_months"] - curr_m["total_stock_months"]),
            "bad_events_added": int(comb_m["total_bad_events"] - curr_m["total_bad_events"]),
            "base_rate_delta_pp": round(comb_base - curr_base, 2),
        },
        "models": model_rows,
    }

    # ---- Delisted cohort walk-forward capture (same monthly rebalance dates & seasoning) ----
    bad_mat = compute_live_bad_events(
        comb_adj_wide, comb_close_wide, comb_exch, risk_cfg, horizon_days, dd_thresh, floor_days
    )
    dates = comb_adj_wide.index
    valid_dates = dates[min_hist : len(dates) - horizon_days]
    date_series = pd.Series(valid_dates, index=valid_dates)
    eval_dates = [pd.Timestamp(d) for d in date_series.resample(MONTH_END_FREQ).last().dropna().to_list()]

    seasoned = comb_scored.sort_values(["ticker", "date"]).copy()
    seasoned["_hist_n"] = seasoned.groupby("ticker").cumcount() + 1
    seasoned = seasoned.loc[seasoned["_hist_n"] >= min_hist]
    scored_by_date = {pd.Timestamp(d): grp for d, grp in seasoned.groupby("date")}

    del_sm = 0
    del_bad = 0
    del_sc_flagged = 0
    del_sc_caught = 0
    del_vol_flagged = 0
    del_vol_caught = 0
    del_de_sm = 0
    del_de_caught = 0
    del_e_sm = 0
    del_e_caught = 0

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
        top_sc_tks = set(day_valid.sort_values("risk_score", ascending=False).head(k)["ticker"])
        top_vol_tks = set(day_valid.sort_values("vol_20d", ascending=False).head(k)["ticker"])

        del_rows = day_valid.loc[day_valid["ticker"].isin(del_set)]
        if del_rows.empty:
            continue
        del_sm += int(len(del_rows))
        del_bad += int(del_rows["is_bad"].sum())
        sc_m = del_rows["ticker"].isin(top_sc_tks)
        vol_m = del_rows["ticker"].isin(top_vol_tks)
        de_m = del_rows["risk_tier"].isin(["D", "E"])
        e_m = del_rows["risk_tier"] == "E"

        del_sc_flagged += int(sc_m.sum())
        del_sc_caught += int(del_rows.loc[sc_m, "is_bad"].sum())
        del_vol_flagged += int(vol_m.sum())
        del_vol_caught += int(del_rows.loc[vol_m, "is_bad"].sum())
        del_de_sm += int(de_m.sum())
        del_de_caught += int(del_rows.loc[de_m, "is_bad"].sum())
        del_e_sm += int(e_m.sum())
        del_e_caught += int(del_rows.loc[e_m, "is_bad"].sum())

    delisted_cohort_walkforward = {
        "stock_months": del_sm,
        "bad_events": del_bad,
        "base_rate_pct": round((del_bad / del_sm) * 100.0, 2) if del_sm else 0.0,
        "scorecard_top10_flagged": del_sc_flagged,
        "scorecard_top10_caught": del_sc_caught,
        "scorecard_top10_recall_pct": round((del_sc_caught / del_bad) * 100.0, 2) if del_bad else 0.0,
        "vol_top10_flagged": del_vol_flagged,
        "vol_top10_caught": del_vol_caught,
        "vol_top10_recall_pct": round((del_vol_caught / del_bad) * 100.0, 2) if del_bad else 0.0,
        "tier_de_stock_months": del_de_sm,
        "tier_de_pct_of_stock_months": round((del_de_sm / del_sm) * 100.0, 1) if del_sm else 0.0,
        "tier_de_bad_events_caught": del_de_caught,
        "tier_de_recall_pct": round((del_de_caught / del_bad) * 100.0, 2) if del_bad else 0.0,
        "tier_e_stock_months": del_e_sm,
        "tier_e_bad_events_caught": del_e_caught,
        "tier_e_recall_pct": round((del_e_caught / del_bad) * 100.0, 2) if del_bad else 0.0,
    }

    # ---- Per-ticker 60D & 120D pre-delisting risk tier & drawdown capture ----
    # Daily cross-sectional Top-10% risk flag strictly within each date `t` (zero look-ahead)
    daily_rank = comb_scored.groupby("date")["risk_score"].rank(ascending=False, method="min")
    daily_n = comb_scored.groupby("date")["risk_score"].transform("count")
    daily_k = np.maximum(1, np.rint(daily_n * (top_k_pct / 100.0)))
    scored_with_flag = comb_scored.assign(_in_top10=(daily_rank <= daily_k))

    clean_levels = build_clean_adj_levels(
        comb_adj_wide[del_tickers],
        outlier_abs,
        close_wide=comb_close_wide[del_tickers],
        exchange_by_ticker=comb_exch,
        risk_cfg=risk_cfg,
    )
    pre_delisting_windows: List[Dict[str, Any]] = []
    for tk in del_tickers:
        t_df = scored_with_flag.loc[scored_with_flag["ticker"] == tk].sort_values("date").reset_index(drop=True)
        if t_df.empty:
            continue
        lv = clean_levels[tk].dropna()
        if len(lv) >= 2 and float(lv.max()) > 0:
            peak_to_final_dd = round(((float(lv.iloc[-1]) / float(lv.max())) - 1.0) * 100.0, 2)
            run_peak = np.maximum.accumulate(lv.to_numpy(dtype=float))
            full_max_dd = round(float(np.min(lv.to_numpy(dtype=float) / run_peak - 1.0)) * 100.0, 2)
        else:
            peak_to_final_dd = 0.0
            full_max_dd = 0.0

        w60 = _summarize_pre_delisting_window(t_df, clean_levels[tk], 60)
        w120 = _summarize_pre_delisting_window(t_df, clean_levels[tk], 120)

        # Lead time: first day inside the final 120 sessions that the stock was rated Tier D or E
        tail_120 = t_df.tail(120).reset_index(drop=True)
        de_indices = tail_120.index[tail_120["risk_tier"].isin(["D", "E"])].tolist()
        first_de_days_before = int(len(tail_120) - 1 - de_indices[0]) if de_indices else None

        tier_at_t60 = str(t_df.iloc[-60]["risk_tier"]) if len(t_df) >= 60 else str(t_df.iloc[0]["risk_tier"])
        b_row = del_bounds.loc[tk]
        delist_dt = (
            pd.Timestamp(b_row["delisting_date"]).strftime("%Y-%m-%d")
            if pd.notna(b_row["delisting_date"])
            else pd.Timestamp(b_row["last_trading_day"]).strftime("%Y-%m-%d")
        )
        pre_delisting_windows.append(
            {
                "ticker": tk,
                "exchange": str(comb_exch[tk].iloc[-1]) if tk in comb_exch.columns else "HOSE",
                "first_trading_day": pd.Timestamp(b_row["first_trading_day"]).strftime("%Y-%m-%d"),
                "last_trading_day": pd.Timestamp(b_row["last_trading_day"]).strftime("%Y-%m-%d"),
                "delisting_date": delist_dt,
                "sessions": int(len(t_df)),
                "peak_to_final_dd_pct": peak_to_final_dd,
                "full_max_drawdown_pct": full_max_dd,
                "tier_at_t_minus_60": tier_at_t60,
                "first_tier_de_days_before_final": first_de_days_before,
                "window_60d": w60,
                "window_120d": w120,
            }
        )

    def _mean_opt(vals: List[Optional[float]], nd: int = 1) -> Optional[float]:
        clean_v = [float(v) for v in vals if v is not None and np.isfinite(v)]
        return round(float(np.mean(clean_v)), nd) if clean_v else None

    dd_vals = [r["peak_to_final_dd_pct"] for r in pre_delisting_windows]
    n_del = len(pre_delisting_windows)
    pre_delisting_summary = {
        "delisted_count": n_del,
        "avg_peak_to_final_dd_pct": round(float(np.mean(dd_vals)), 2) if dd_vals else None,
        "median_peak_to_final_dd_pct": round(float(np.median(dd_vals)), 2) if dd_vals else None,
        "window_60d_avg_risk_score": _mean_opt([r["window_60d"]["avg_risk_score"] for r in pre_delisting_windows], 2),
        "window_60d_avg_pct_days_tier_de": _mean_opt([r["window_60d"]["pct_days_tier_de"] for r in pre_delisting_windows], 1),
        "window_60d_avg_pct_days_tier_e": _mean_opt([r["window_60d"]["pct_days_tier_e"] for r in pre_delisting_windows], 1),
        "window_60d_avg_pct_days_top10": _mean_opt([r["window_60d"]["pct_days_top10_risk"] for r in pre_delisting_windows], 1),
        "window_60d_avg_dd_captured_in_de_pct": _mean_opt(
            [r["window_60d"]["drawdown_captured_in_de_pct"] for r in pre_delisting_windows], 1
        ),
        "window_120d_avg_risk_score": _mean_opt([r["window_120d"]["avg_risk_score"] for r in pre_delisting_windows], 2),
        "window_120d_avg_pct_days_tier_de": _mean_opt([r["window_120d"]["pct_days_tier_de"] for r in pre_delisting_windows], 1),
        "window_120d_avg_pct_days_tier_e": _mean_opt([r["window_120d"]["pct_days_tier_e"] for r in pre_delisting_windows], 1),
        "window_120d_avg_pct_days_top10": _mean_opt([r["window_120d"]["pct_days_top10_risk"] for r in pre_delisting_windows], 1),
        "window_120d_avg_dd_captured_in_de_pct": _mean_opt(
            [r["window_120d"]["drawdown_captured_in_de_pct"] for r in pre_delisting_windows], 1
        ),
        "pct_tickers_tier_de_at_final_day": round(
            sum(1 for r in pre_delisting_windows if r["window_60d"]["final_tier"] in ("D", "E")) / n_del * 100.0, 1
        )
        if n_del
        else 0.0,
        "pct_tickers_tier_e_at_final_day": round(
            sum(1 for r in pre_delisting_windows if r["window_60d"]["final_tier"] == "E") / n_del * 100.0, 1
        )
        if n_del
        else 0.0,
        "pct_tickers_tier_de_at_t_minus_60": round(
            sum(1 for r in pre_delisting_windows if r["tier_at_t_minus_60"] in ("D", "E")) / n_del * 100.0, 1
        )
        if n_del
        else 0.0,
    }

    excluded_catalog = dict((delisted_audit or {}).get("dropped_symbols") or {})
    return {
        "data_mode": comb_data_mode,
        "delisted_source": delisted_source,
        "pit_rule": (
            "Strict point-in-time: each delisted ticker enters the cross-section on its first trading day "
            "and exits after its last active trading day (<= delisting_date); zero look-ahead."
        ),
        "delisted_count": n_del,
        "delisted_tickers": del_tickers,
        "excluded_catalog_tickers": excluded_catalog,
        "headline_comparison": headline_comparison,
        "delisted_cohort_walkforward": delisted_cohort_walkforward,
        "pre_delisting_summary": pre_delisting_summary,
        "pre_delisting_windows": pre_delisting_windows,
        "combined_by_exchange": combined_validation.get("by_exchange") or [],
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
    survivorship_study: Optional[Dict[str, Any]] = None,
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
            "each stock's exchange band (HOSE +/-7% -> <= -6.5%, HNX +/-10% -> <= -9.5%), or a close at "
            "the tick-rounded limit price."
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
            "A raw move beyond the band is never used as a floor/ceiling close; only `corporate_action` sessions can still count, "
            "through their adjusted move:",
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

    if survivorship_study:
        ss = survivorship_study
        hc = ss["headline_comparison"]
        dc = ss["delisted_cohort_walkforward"]
        ps = ss["pre_delisting_summary"]
        lines += [
            f"## {sec}. Survivorship Bias Study: Current Universe vs Current + Delisted (PIT)",
            "",
            f"To quantify survivorship bias without modifying the main dashboard universe, we ran the exact same "
            f"point-in-time walk-forward pipeline (`data_mode={ss.get('data_mode', data_mode)}`) on "
            f"(a) the current **{hc['current']['universe_tickers']}**-ticker universe and "
            f"(b) the combined **{hc['combined']['universe_tickers']}**-ticker PIT universe adding "
            f"**{ss['delisted_count']}** verified delisted/suspended HOSE/HNX/UPCoM tickers from `{ss['delisted_source']}` "
            f"({', '.join(ss['delisted_tickers'])}). {ss['pit_rule']}",
            "",
            "### Side-by-Side Walk-Forward Headline Metrics",
            "",
            f"- **Current (Survivors Only)**: **{hc['current']['total_stock_months']}** stock-months | "
            f"**{hc['current']['total_bad_events']}** bad events (base rate **{hc['current']['base_rate_pct']:.2f}%**)",
            f"- **Current + Delisted (PIT Combined)**: **{hc['combined']['total_stock_months']}** stock-months "
            f"(+{hc['delta']['stock_months_added']}) | **{hc['combined']['total_bad_events']}** bad events "
            f"(+{hc['delta']['bad_events_added']}, base rate **{hc['combined']['base_rate_pct']:.2f}%**, "
            f"{hc['delta']['base_rate_delta_pp']:+.2f} pp)",
            "",
        ]
        lines += _fmt_table(
            [
                "Model",
                "Current Prec@10%",
                "Combined Prec@10%",
                "Delta (pp)",
                "Current Lift",
                "Combined Lift",
                "Current Caught",
                "Combined Caught",
            ],
            ["---", "---:", "---:", "---:", "---:", "---:", "---:", "---:"],
            [
                [
                    m["model"],
                    f"{m['current_precision_pct']:.2f}%",
                    f"{m['combined_precision_pct']:.2f}%",
                    f"{m['delta_precision_pp']:+.2f}",
                    f"{m['current_lift']:.2f}x",
                    f"{m['combined_lift']:.2f}x",
                    m["current_caught"],
                    m["combined_caught"],
                ]
                for m in hc["models"]
            ],
        )
        lines += [
            "",
            "### Delisted Cohort Capture & Pre-Delisting 60D / 120D Risk-Tier Ranking",
            "",
            f"- **Delisted cohort walk-forward stock-months**: **{dc['stock_months']}** stock-months | "
            f"**{dc['bad_events']}** bad events (base rate **{dc['base_rate_pct']:.2f}%** vs current survivors **{hc['current']['base_rate_pct']:.2f}%**)",
            f"- **Delisted bad-event capture**: Scorecard Top-10% caught **{dc['scorecard_top10_caught']}/{dc['bad_events']}** "
            f"({dc['scorecard_top10_recall_pct']:.1f}% recall); Vol-Only Top-10% caught **{dc['vol_top10_caught']}/{dc['bad_events']}** "
            f"({dc['vol_top10_recall_pct']:.1f}% recall); Risk Tiers D/E covered **{dc['tier_de_bad_events_caught']}/{dc['bad_events']}** "
            f"({dc['tier_de_recall_pct']:.1f}% recall; Tier E 0%-margin alone covered **{dc['tier_e_bad_events_caught']}/{dc['bad_events']}**, "
            f"**{dc['tier_e_recall_pct']:.1f}%**).",
            f"- **Pre-delisting 60D / 120D tier averages across {ps['delisted_count']} delisted names**: "
            f"avg peak-to-final drawdown **{ps['avg_peak_to_final_dd_pct']:.2f}%** (median **{ps['median_peak_to_final_dd_pct']:.2f}%**); "
            f"in the final **60D**, avg risk score **{ps['window_60d_avg_risk_score']:.2f}**, rated Tier D/E on **{ps['window_60d_avg_pct_days_tier_de']:.1f}%** "
            f"of sessions (Tier E **{ps['window_60d_avg_pct_days_tier_e']:.1f}%**), with **{ps['window_60d_avg_dd_captured_in_de_pct']:.1f}%** "
            f"of down-day return magnitude occurring while already rated Tier D/E on day `t-1` (strictly causal). "
            f"Over the final **120D**, avg risk score **{ps['window_120d_avg_risk_score']:.2f}**, rated Tier D/E on "
            f"**{ps['window_120d_avg_pct_days_tier_de']:.1f}%** of sessions (causal drawdown capture **{ps['window_120d_avg_dd_captured_in_de_pct']:.1f}%**). "
            f"**{ps['pct_tickers_tier_de_at_final_day']:.1f}%** were in Tier D/E on their final trading day "
            f"(**{ps['pct_tickers_tier_e_at_final_day']:.1f}%** in Tier E 0% margin; **{ps['pct_tickers_tier_de_at_t_minus_60']:.1f}%** already in Tier D/E at T-60D).",
            "",
        ]
        lines += _fmt_table(
            [
                "Ticker",
                "Exch",
                "PIT Window",
                "Delist Date",
                "Peak->Final DD",
                "60D Avg Score",
                "60D % D/E",
                "120D % D/E",
                "60D Causal DD Cap (D/E)",
                "Final Tier",
            ],
            ["---", "---", "---", "---", "---:", "---:", "---:", "---:", "---:", "---:"],
            [
                [
                    r["ticker"],
                    r["exchange"],
                    f"{r['first_trading_day']}..{r['last_trading_day']}",
                    r["delisting_date"],
                    f"{r['peak_to_final_dd_pct']:.1f}%",
                    f"{r['window_60d']['avg_risk_score']:.1f}" if r["window_60d"]["avg_risk_score"] is not None else "n/a",
                    f"{r['window_60d']['pct_days_tier_de']:.1f}%",
                    f"{r['window_120d']['pct_days_tier_de']:.1f}%",
                    f"{r['window_60d']['drawdown_captured_in_de_pct']:.1f}%"
                    if r["window_60d"]["drawdown_captured_in_de_pct"] is not None
                    else "n/a",
                    r["window_60d"]["final_tier"] or "n/a",
                ]
                for r in ss["pre_delisting_windows"]
            ],
        )
        excluded = ss.get("excluded_catalog_tickers") or {}
        if excluded:
            ex_list = ", ".join(f"`{k}`" for k in sorted(excluded))
            lines += [
                "",
                f"> **Honest CafeF Coverage Caveat**: additional curated delisted/suspended names ({ex_list}) were queried "
                "from CafeF but excluded from the quantitative study because CafeF wiped their pre-delisting HOSE/HNX history "
                "after UPCoM migration and only serves frozen zero-volume post-suspension placeholder ticks (see "
                "`data/delisted_ohlcv_audit.json`). No prices are ever fabricated.",
            ]
        lines.append("")
        sec += 1

    lines += [f"## {sec}. Known Limitations & Survivorship Disclosure", ""]
    if live:
        surv_note = (
            f"1. **Survivorship Bias (Quantified in Section {sec - 1})**: the main dashboard universe remains today's {n_tk} "
            f"VN30 / HOSE mid-cap / HNX30 constituents backfilled to {start_str}. Section {sec - 1} quantifies the impact "
            f"of adding {survivorship_study['delisted_count']} verified delisted/suspended tickers in a strict PIT study, "
            "and daily VN30/HNX30 constituents archiving (`data/constituents/YYYY-MM-DD.json`) tracks future rebalances going forward."
            if survivorship_study
            else f"1. **Survivorship Bias**: the universe is today's {n_tk} VN30 / HOSE mid-cap / HNX30 constituents backfilled to "
            f"{start_str}. Names delisted or dropped from these baskets since 2020 are absent; Databricks Silver supports "
            "point-in-time `index_membership` (`effective_from`, `effective_to`) once full exchange history is backfilled."
        )
        lines += [
            surv_note,
            "2. **Static Listing Venue**: `exchange` is the CURRENT venue. Sessions a stock spent on UPCoM/HNX before moving to "
            "HOSE are evaluated against the HOSE band, so genuine UPCoM/HNX-era floor closes are classified "
            "`venue_band_or_transfer` and excluded from floor streaks (conservative: fewer floors, never invented ones). "
            "The move of every HNX stock to HOSE on 2026-12-28 is applied by date (`config/venue_changes.yml`).",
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
