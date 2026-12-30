"""Strictly point-in-time (zero look-ahead) market risk & liquidity feature calculation.

Every metric at date `t` uses strictly observations at timestamps `<= t`.
Supports both full OHLCV long DataFrames (`data_mode="ohlcv_live"`) and legacy
close-only wide DataFrames (`data_mode="eod_close_proxy"`).
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from risk.config import get_ticker_metadata_map, load_risk_config, load_universe_config
from risk.venues import SUSPENDED_TRANSFER, TRADING, rows_on_old_venue, suspension, venue_series


def _deterministic_ticker_multiplier(ticker: str) -> float:
    """Stable deterministic multiplier in [0.85, 1.15] based solely on ticker symbol."""
    digest = hashlib.sha256(ticker.encode("utf-8")).hexdigest()
    frac = int(digest[:8], 16) / float(0xFFFFFFFF)
    return 0.85 + 0.30 * frac


def _rolling_max_drawdown_pct(prices: np.ndarray, window: int = 250) -> np.ndarray:
    """Compute strictly causal trailing `window`-day worst peak-to-trough drawdown (%)."""
    n = len(prices)
    out = np.full(n, np.nan, dtype=float)
    for i in range(n):
        start = max(0, i - window + 1)
        seg = prices[start : i + 1]
        valid = seg[~np.isnan(seg)]
        if len(valid) < 2:
            out[i] = 0.0
            continue
        running_peak = np.maximum.accumulate(valid)
        dd = (valid / running_peak) - 1.0
        out[i] = float(np.min(dd)) * 100.0
    return out


def _consecutive_streak(flags: np.ndarray) -> np.ndarray:
    """Compute strictly causal consecutive True streak ending at each index."""
    out = np.zeros(len(flags), dtype=int)
    streak = 0
    for i, flag in enumerate(flags):
        if bool(flag):
            streak += 1
        else:
            streak = 0
        out[i] = streak
    return out


def _compute_rolling_beta(
    stock_ret: pd.Series,
    market_ret: pd.Series,
    window: int = 120,
    min_periods: int = 30,
) -> pd.Series:
    """Strictly causal rolling CAPM beta over trailing `window` trading days."""
    cov = stock_ret.rolling(window=window, min_periods=min_periods).cov(market_ret)
    var = market_ret.rolling(window=window, min_periods=min_periods).var()
    beta = cov / var.replace(0.0, np.nan)
    return beta.replace([np.inf, -np.inf], np.nan)


INDEX_TICKERS = ("VNINDEX", "VN30", "HNXINDEX")
LIVE_UNIVERSE_LABEL = "VN100 (HOSE + HNX)"


def live_universe_label(exchanges: Iterable[str]) -> str:
    """`VN100 (HOSE + HNX)` with the exchanges the universe is listed on that day."""
    names = sorted(set(exchanges), key=lambda ex: (ex != "HOSE", ex))
    return f"VN100 ({' + '.join(names)})" if names else LIVE_UNIVERSE_LABEL


LIVE_EW_CODE = "VN100_EW"
DEFAULT_EXCHANGE_BENCHMARKS = {"HOSE": "VNINDEX", "HNX": "HNXINDEX"}

# Anomaly labels emitted in the `price_anomaly` column (empty string = clean session).
ANOMALY_CORPORATE_ACTION = "corporate_action"
ANOMALY_VENUE_TRANSFER = "venue_band_or_transfer"
ANOMALY_UNADJUSTED = "unadjusted_outlier"


def load_ohlcv_long(path: Path | str) -> pd.DataFrame:
    """Load the canonical long OHLCV dataset (`data/vn_market_ohlcv.csv.gz`)."""
    df = pd.read_csv(path, parse_dates=["date"])
    df["ticker"] = df["ticker"].astype(str).str.upper()
    return df.sort_values(["ticker", "date"]).reset_index(drop=True)


def is_ohlcv_long_frame(df: pd.DataFrame) -> bool:
    """True when `df` is a long OHLCV frame (one row per date x ticker with `adj_close`)."""
    return {"date", "ticker", "close", "adj_close"}.issubset(df.columns)


def ohlcv_to_wide(ohlcv_long: pd.DataFrame, field: str = "adj_close") -> pd.DataFrame:
    """Pivot one field of the long OHLCV frame to a wide `date x ticker` frame on the union calendar."""
    o = ohlcv_long
    if not pd.api.types.is_datetime64_any_dtype(o["date"]):
        o = o.assign(date=pd.to_datetime(o["date"]))
    wide = o.pivot_table(index="date", columns="ticker", values=field, aggfunc="last").sort_index()
    wide.columns.name = None
    wide.index.name = "date"
    return wide


def _rolling_max_drawdown_pct_fast(levels: np.ndarray, window: int = 250) -> np.ndarray:
    """Causal trailing `window` worst peak-to-trough drawdown (%) on a level series with NaN gaps."""
    n = len(levels)
    out = np.full(n, np.nan, dtype=float)
    valid_mask = np.isfinite(levels)
    for i in range(n):
        if not valid_mask[i]:
            continue
        start = max(0, i - window + 1)
        seg = levels[start : i + 1]
        seg = seg[np.isfinite(seg)]
        if len(seg) < 2:
            out[i] = 0.0
            continue
        out[i] = float(np.min(seg / np.maximum.accumulate(seg) - 1.0)) * 100.0
    return out


def min_price_tick(
    prices: pd.Series,
    exchange: str,
    price_ticks: Mapping[str, Sequence[Mapping[str, Any]]],
) -> pd.Series:
    """Return the minimum exchange price tick (in thousand VND) for each price from config brackets.

    Each exchange entry in `price_ticks` is an ascending sequence of `{below, tick}` mappings where
    `below` is the exclusive upper bound in thousand VND (`None` = unbounded). Returns NaN where
    `prices` is NaN/non-positive or `exchange` is absent from `price_ticks`.
    """
    brackets = price_ticks.get(exchange) if price_ticks else None
    out = pd.Series(np.nan, index=prices.index, dtype=float)
    if not brackets:
        return out
    vals = pd.to_numeric(prices, errors="coerce")
    valid = vals.notna() & (vals > 0)
    if not valid.any():
        return out
    assigned = pd.Series(False, index=prices.index, dtype=bool)
    for rule in brackets:
        tick_val = float(rule["tick"])
        below = rule.get("below")
        mask = (valid & ~assigned) if below is None else (valid & ~assigned & (vals < float(below)))
        out = out.mask(mask, tick_val)
        assigned = assigned | mask
    return out


def is_single_tick_move(
    adj_series: pd.Series,
    exchange: Optional[str],
    price_ticks: Mapping[str, Sequence[Mapping[str, Any]]],
    close_series: Optional[pd.Series] = None,
    tick_tol: float = 1e-6,
    ca_div_tol: float = 0.01,
) -> pd.Series:
    """True on observed sessions where the price moved by exactly one minimum exchange price tick.

    Strictly causal: at date `t` uses only the current and immediately preceding printed session.
    When `close_series` is provided, tests the raw traded close against `price_ticks` and requires
    raw and adjusted returns to agree within `ca_div_tol` so unadjusted corporate actions are never
    exempted.
    """
    idx = adj_series.index
    false_s = pd.Series(False, index=idx, dtype=bool)
    if not exchange or not price_ticks or exchange not in price_ticks:
        return false_s

    adj_obs = pd.to_numeric(adj_series, errors="coerce").dropna()
    if len(adj_obs) < 2:
        return false_s

    if close_series is not None:
        cl_obs = pd.to_numeric(close_series, errors="coerce").dropna()
        if len(cl_obs) < 2:
            return false_s
        prev_px = cl_obs.shift(1)
        step = (cl_obs - prev_px).abs()
        tick = min_price_tick(prev_px, exchange, price_ticks)
        raw_one_tick = ((step - tick).abs() <= tick_tol).fillna(False).reindex(idx, fill_value=False)
        raw_ret = cl_obs.pct_change().reindex(idx)
        adj_ret = adj_obs.pct_change().reindex(idx)
        same_move = ((raw_ret - adj_ret).abs() <= ca_div_tol).fillna(False)
        return (raw_one_tick & same_move).astype(bool)

    prev_adj = adj_obs.shift(1)
    step = (adj_obs - prev_adj).abs()
    tick = min_price_tick(prev_adj, exchange, price_ticks)
    return ((step - tick).abs() <= tick_tol).fillna(False).reindex(idx, fill_value=False).astype(bool)


def closes_at_price_limit(
    close: pd.Series,
    exchange: Optional[str],
    band: float,
    price_ticks: Mapping[str, Sequence[Mapping[str, Any]]],
) -> Tuple[pd.Series, pd.Series]:
    """`(at_floor, at_ceiling)`: the raw close reached the session's tick-rounded limit price.

    The exchange rounds the floor up and the ceiling down to a valid tick, so on low prices the limit is well
    inside the band (HNX 3.4 -> floor 3.1, only -8.8%). A limit always allows at least one tick of movement.
    Strictly causal: uses the previous printed close only.
    """
    printed = pd.to_numeric(close, errors="coerce").dropna()
    prev = printed.shift(1)
    low, high = prev * (1.0 - band), prev * (1.0 + band)
    low_tick = min_price_tick(low, exchange or "", price_ticks)
    high_tick = min_price_tick(high, exchange or "", price_ticks)
    eps = 1e-6
    floor_px = np.minimum(np.ceil(low / low_tick - eps) * low_tick, prev - low_tick)
    ceil_px = np.maximum(np.floor(high / high_tick + eps) * high_tick, prev + high_tick)
    at_floor = (printed <= floor_px + eps).reindex(close.index, fill_value=False)
    at_ceiling = (printed >= ceil_px - eps).reindex(close.index, fill_value=False)
    return at_floor.astype(bool), at_ceiling.astype(bool)


def classify_band_moves(
    raw_ret: pd.Series,
    adj_ret: pd.Series,
    band: float,
    band_tol: float,
    breach_buffer: float,
    outlier_abs: float,
    single_tick_exempt: Optional[pd.Series] = None,
    price_limits: Optional[Tuple[pd.Series, pd.Series]] = None,
) -> Tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    """Exchange-aware floor/ceiling detection on the RAW traded close, robust to corporate actions.

    Uses only returns at `t` (close_t vs close_{t-1}) -> strictly causal.

    - Normal session: `|raw_ret| <= band + breach_buffer` -> the raw move is the band-relative move.
      With `price_limits` (`closes_at_price_limit`) a close at the tick-rounded limit also counts.
    - Ex-right / ex-dividend day (raw and adjusted returns differ by > 1pp and the adjusted one is inside the
      band): the exchange reference price was adjusted, so the adjusted return is the band-relative move. This
      holds for every size of raw move: a payout can also bring it just inside the band.
    - Raw move beyond band with raw ~= adj (e.g. a ticker trading on UPCoM +/-15% or HNX +/-10% before
      transferring to HOSE): flagged `venue_band_or_transfer`; never counted as a floor/ceiling.
    - `|adj_ret| > outlier_abs` (impossible under any VN band, e.g. unadjusted bonus shares): flagged
      `unadjusted_outlier` and excluded from every return-based metric by the caller.

    Returns `(band_ret, is_floor, is_ceiling, anomaly)`.
    """
    floor_thresh = -(band - band_tol)
    ceil_thresh = band - band_tol
    in_band_raw = raw_ret.abs() <= band + breach_buffer
    diverged = (raw_ret - adj_ret).abs() > 0.01
    in_band_adj = adj_ret.abs() <= band + breach_buffer

    band_ret = raw_ret.where(in_band_raw)
    ca_mask = diverged & in_band_adj & raw_ret.notna()
    band_ret = band_ret.where(~ca_mask, adj_ret)

    exempt = (
        single_tick_exempt.reindex(raw_ret.index).fillna(False).astype(bool)
        if single_tick_exempt is not None
        else pd.Series(False, index=raw_ret.index, dtype=bool)
    )
    anomaly = pd.Series("", index=raw_ret.index, dtype=object)
    beyond = (~in_band_raw) & raw_ret.notna()
    anomaly = anomaly.mask(beyond & diverged, ANOMALY_CORPORATE_ACTION)
    anomaly = anomaly.mask(beyond & ~diverged, ANOMALY_VENUE_TRANSFER)
    anomaly = anomaly.mask((adj_ret.abs() > outlier_abs) & ~exempt, ANOMALY_UNADJUSTED)

    is_floor = (band_ret <= floor_thresh).fillna(False).astype(bool)
    is_ceil = (band_ret >= ceil_thresh).fillna(False).astype(bool)
    if price_limits is not None:
        # The previous close is the reference price only without a corporate action.
        plain = in_band_raw & ~diverged
        is_floor = is_floor | (plain & price_limits[0])
        is_ceil = is_ceil | (plain & price_limits[1])
    return band_ret, is_floor, is_ceil, anomaly


def detect_limit_closes(
    adj: pd.Series,
    close: pd.Series,
    venue: pd.Series,
    risk_cfg: Mapping[str, Any],
) -> Tuple[pd.Series, pd.Series, pd.Series, pd.Series, pd.Series]:
    """`(raw_ret, is_floor, is_ceiling, anomaly, single_tick)` for one stock, on the band and price ticks of the
    venue it traded on that day (`venue`: exchange per date).

    Returns run over the stock's own printed sessions (a suspension gap yields one return from the last print
    to the next one), also across a change of venue: the first reference price there is the last close before.
    """
    bands = {str(k): float(v) for k, v in risk_cfg["price_bands"].items()}
    ticks = risk_cfg.get("price_ticks") or {}
    dates = adj.index
    venue = venue.reindex(dates)
    adj_ret = adj.dropna().pct_change().reindex(dates)
    raw_ret = close.dropna().pct_change().reindex(dates)
    parts = []
    for exchange in venue.unique():
        band = bands.get(exchange, 0.07)
        single_tick = is_single_tick_move(adj, exchange, ticks, close_series=close)
        _, is_floor, is_ceil, anomaly = classify_band_moves(
            raw_ret,
            adj_ret,
            band,
            float(risk_cfg.get("band_detection_tolerance", 0.005)),
            float(risk_cfg.get("dq_band_breach_buffer", 0.005)),
            float(risk_cfg.get("return_outlier_abs", 0.155)),
            single_tick_exempt=single_tick,
            price_limits=closes_at_price_limit(close, exchange, band, ticks),
        )
        days = venue == exchange
        parts.append([s.loc[days] for s in (is_floor, is_ceil, anomaly, single_tick)])
    if len(parts) == 1:
        joined = parts[0]
    else:
        joined = [pd.concat([p[i] for p in parts]).reindex(dates) for i in range(4)]
    return raw_ret, joined[0], joined[1], joined[2], joined[3]


def venues_by_date(exchange: pd.Series, dates: pd.Index, default: str) -> pd.Series:
    """Exchange per date of one stock from its printed rows: the last label, except on days before a venue
    change that the stock went through (`config/venue_changes.yml`), which keep the label they were stored with."""
    labels = exchange.reindex(dates)
    known = labels.dropna()
    if known.empty:
        return venue_series(pd.Series(default, index=dates, dtype=object), pd.Series(dates, index=dates))
    if known.nunique() == 1:
        return venue_series(pd.Series(str(known.iloc[-1]), index=dates, dtype=object), pd.Series(dates, index=dates))
    last = pd.Series(str(known.iloc[-1]), index=dates, dtype=object)
    return rows_on_old_venue(last, labels.ffill().bfill(), pd.Series(dates, index=dates), known.index[-1])


def venue_frame(metrics_df: pd.DataFrame, dates: pd.Index) -> pd.DataFrame:
    """Wide `date x ticker` frame of the exchange each stock was listed on."""
    wide = metrics_df.pivot_table(index="date", columns="ticker", values="exchange", aggfunc="last")
    return wide.reindex(dates).ffill().bfill()


def _carry_suspended(t_df: pd.DataFrame, observed: np.ndarray, venue: pd.Series) -> pd.DataFrame:
    """Printed rows, plus one row per session that a change of venue keeps the stock from trading.

    The added rows repeat the metrics of the last session and say so (`trading_status`, `last_trade_date`). They
    carry no move, volume or limit close of their own: nothing was traded.
    """
    printed = t_df.loc[observed].copy()
    printed["trading_status"] = TRADING
    printed["last_trade_date"] = printed["date"]
    carried = []
    for i in np.flatnonzero(~observed):
        change = suspension(venue.iloc[i], venue.index[i])
        if change is None:
            continue
        last = printed.loc[printed["date"] == pd.Timestamp(change.last_session)]
        if last.empty:
            continue
        carried.append(
            last.assign(
                date=venue.index[i],
                trading_status=SUSPENDED_TRANSFER,
                change_1d_pct=np.nan,
                raw_change_1d_pct=np.nan,
                volume=np.nan,
                daily_value_bn_vnd=np.nan,
                vol_ratio_20d=np.nan,
                volume_spike_ratio=np.nan,
                is_floor_close=False,
                is_ceiling_close=False,
                is_52w_high=False,
                is_52w_low=False,
                price_anomaly="",
            )
        )
    return pd.concat([printed, *carried], ignore_index=True) if carried else printed


def compute_ohlcv_live_metrics(
    ohlcv_long: pd.DataFrame,
    risk_cfg: Optional[Dict[str, Any]] = None,
    universe_cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[pd.DataFrame, str]:
    """Point-in-time risk metrics computed natively from real multi-exchange OHLCV (`ohlcv_live`).

    Every value at date `t` uses rows with `date <= t` only (rolling/backward windows, no centering,
    no full-sample statistics). Returns `(metrics_df, "ohlcv_live")`.

    - Returns, volatility, beta, drawdowns and 52W levels use `adj_close` (split/dividend immune); single
      sessions whose adjusted move is impossible under any VN price band (`return_outlier_abs`) are
      treated as unadjusted corporate actions and excluded (return set to NaN, level index carried).
    - `beta_120d` regresses each stock on the benchmark of its exchange on date `t` (HOSE -> VNINDEX, HNX ->
      HNXINDEX), over the whole window also when the stock changed exchange inside it.
    - Liquidity is REAL: traded value (`value_vnd / 1e9`, fallback `close * volume / 1e6`).
    - Floor/ceiling use the RAW traded close vs the band of the stock's exchange on that date (HOSE 7%, HNX 10%).
    - Stocks suspended by a change of venue keep a row with their last metrics (`_carry_suspended`).
    """
    risk_cfg = risk_cfg or load_risk_config()
    universe_cfg = universe_cfg or load_universe_config()
    meta_map = get_ticker_metadata_map(universe_cfg)

    outlier_abs = float(risk_cfg.get("return_outlier_abs", 0.155))
    liq_cfg = risk_cfg.get("liquidation", {})
    bench_pos_bn = float(liq_cfg.get("benchmark_position_bn_vnd", 5.0))
    max_part = float(liq_cfg.get("max_daily_volume_participation", 0.20))
    exch_bench: Dict[str, str] = dict(
        (universe_cfg.get("expanded_universe", {}) or {}).get("exchange_benchmarks") or DEFAULT_EXCHANGE_BENCHMARKS
    )

    o = ohlcv_long.copy()
    o["date"] = pd.to_datetime(o["date"])
    o["ticker"] = o["ticker"].astype(str).str.upper()
    for col in ("close", "adj_close", "volume", "value_vnd"):
        if col in o.columns:
            o[col] = pd.to_numeric(o[col], errors="coerce")
    if "value_vnd" not in o.columns:
        o["value_vnd"] = np.nan
    if "volume" not in o.columns:
        o["volume"] = np.nan
    # Real traded value in bn VND; fallback close (thousand VND) * volume / 1e6 when value is missing.
    o["value_bn_vnd"] = (o["value_vnd"] / 1e9).where(o["value_vnd"] > 0, o["close"] * o["volume"] / 1e6)

    labels: Dict[str, pd.Series] = (
        {
            str(tk): g.drop_duplicates("date", keep="last").set_index("date")["exchange"].astype(str)
            for tk, g in o.dropna(subset=["exchange"]).sort_values("date", kind="mergesort").groupby("ticker")
        }
        if "exchange" in o.columns
        else {}
    )

    adj_w = ohlcv_to_wide(o, "adj_close")
    close_w = ohlcv_to_wide(o, "close").reindex(adj_w.index)
    vol_w = ohlcv_to_wide(o, "volume").reindex(adj_w.index)
    val_w = ohlcv_to_wide(o, "value_bn_vnd").reindex(adj_w.index)
    dates = adj_w.index

    index_cols = [c for c in adj_w.columns if c in INDEX_TICKERS]
    tickers = [c for c in adj_w.columns if c not in INDEX_TICKERS]
    bench_ret = {c: adj_w[c].pct_change(fill_method=None) for c in index_cols}
    fallback_mkt = adj_w[tickers].pct_change(fill_method=None).mean(axis=1)

    frames = []
    for ticker in tickers:
        t_meta = meta_map.get(ticker, {})
        venue = venues_by_date(
            labels.get(ticker, pd.Series(dtype=object)), dates, str(t_meta.get("exchange", "HOSE"))
        )
        bench_codes = venue.map(lambda ex: exch_bench.get(ex, "VNINDEX"))

        adj = adj_w[ticker]
        close = close_w[ticker]
        observed = adj.notna()
        # Session-to-session returns over the stock's own printed sessions (a suspension gap yields one
        # return from the last print to the next print instead of a silently dropped move).
        adj_ret_raw = adj.dropna().pct_change().reindex(dates)
        raw_ret, is_floor, is_ceil, anomaly, single_tick = detect_limit_closes(adj, close, venue, risk_cfg)
        # Clean adjusted return: drop sessions whose adjusted move is impossible under any VN band,
        # exempting moves of exactly one minimum exchange price tick.
        is_outlier = (adj_ret_raw.abs() > outlier_abs) & ~single_tick
        ret_1d = adj_ret_raw.where(~is_outlier)
        # Causal clean level index (carries the previous level across excluded outlier sessions).
        level = (1.0 + ret_1d.fillna(0.0)).cumprod().where(observed)
        level_ff = level.ffill()

        ret_5d = level_ff / level_ff.shift(5) - 1.0
        ret_1m = level_ff / level_ff.shift(21) - 1.0

        # Days on which a change of venue stops trading do not end a run of floor closes.
        open_days = np.array([suspension(ex, d) is None for ex, d in zip(venue, dates)], dtype=bool)
        streak = np.zeros(len(dates), dtype=int)
        streak[open_days] = _consecutive_streak(is_floor.to_numpy(dtype=bool)[open_days])
        floor_streak = pd.Series(streak, index=dates)
        floor_days_60d = is_floor.astype(int).rolling(window=60, min_periods=1).sum().astype(int)

        vol_20d = ret_1d.rolling(window=20, min_periods=5).std(ddof=1) * np.sqrt(252.0) * 100.0
        vol_60d = ret_1d.rolling(window=60, min_periods=10).std(ddof=1) * np.sqrt(252.0) * 100.0
        beta_120d = pd.Series(np.nan, index=dates)
        for code in bench_codes.unique():
            beta = _compute_rolling_beta(ret_1d, bench_ret.get(code, fallback_mkt), window=120, min_periods=30)
            beta_120d = beta_120d.where(bench_codes != code, beta)

        hi_250 = level.rolling(window=250, min_periods=1).max()
        drawdown_pct = (level / hi_250 - 1.0) * 100.0
        max_dd_250 = pd.Series(
            _rolling_max_drawdown_pct_fast(level.to_numpy(dtype=float), window=250), index=dates, dtype=float
        )
        prior_hi = level.shift(1).rolling(window=249, min_periods=249).max()
        prior_lo = level.shift(1).rolling(window=249, min_periods=249).min()
        is_52w_high = (level >= prior_hi).fillna(False) & observed
        is_52w_low = (level <= prior_lo).fillna(False) & observed

        daily_value_bn = val_w[ticker].clip(lower=0.0)
        adtv_20d_bn = daily_value_bn.rolling(window=20, min_periods=1).mean()
        amihud_daily = ret_1d.abs() / daily_value_bn.clip(lower=0.01)
        amihud_20d = amihud_daily.rolling(window=20, min_periods=5).mean()
        days_to_liq = bench_pos_bn / (max_part * adtv_20d_bn.clip(lower=0.05))
        volume = vol_w[ticker]
        trailing_vol = volume.shift(1).rolling(window=20, min_periods=5).mean()
        vol_ratio_20d = (volume / trailing_vol.where(trailing_vol > 0)).replace([np.inf, -np.inf], np.nan)

        t_df = pd.DataFrame(
            {
                "date": dates,
                "ticker": ticker,
                "company_name": str(t_meta.get("company_name", ticker)),
                "exchange": venue.to_numpy(dtype=object),
                "sector": str(t_meta.get("sector", "Industrials")),
                "index_group": t_meta["index_group"] if "index_group" in t_meta else venue.to_numpy(dtype=object),
                "benchmark": bench_codes.to_numpy(dtype=object),
                "close": close.to_numpy(dtype=float),
                "adj_close": adj.to_numpy(dtype=float),
                "volume": volume.to_numpy(dtype=float),
                "change_1d_pct": (ret_1d * 100.0).to_numpy(dtype=float),
                "raw_change_1d_pct": (raw_ret * 100.0).to_numpy(dtype=float),
                "change_5d_pct": (ret_5d * 100.0).to_numpy(dtype=float),
                "change_1m_pct": (ret_1m * 100.0).to_numpy(dtype=float),
                "daily_value_bn_vnd": daily_value_bn.to_numpy(dtype=float),
                "vol_20d": vol_20d.to_numpy(dtype=float),
                "vol_60d": vol_60d.to_numpy(dtype=float),
                "beta_120d": beta_120d.to_numpy(dtype=float),
                "adtv_20d_bn_vnd": adtv_20d_bn.to_numpy(dtype=float),
                "amihud_20d": amihud_20d.to_numpy(dtype=float),
                "days_to_liquidate": days_to_liq.to_numpy(dtype=float),
                "drawdown_pct": drawdown_pct.to_numpy(dtype=float),
                "high_52w_pct": drawdown_pct.to_numpy(dtype=float),
                "is_52w_high": is_52w_high.to_numpy(dtype=bool),
                "is_52w_low": is_52w_low.to_numpy(dtype=bool),
                "max_drawdown_250d": max_dd_250.to_numpy(dtype=float),
                "floor_streak": floor_streak.to_numpy(dtype=int),
                "floor_days_60d": floor_days_60d.to_numpy(dtype=int),
                "is_floor_close": is_floor.to_numpy(dtype=bool),
                "is_ceiling_close": is_ceil.to_numpy(dtype=bool),
                "price_anomaly": anomaly.to_numpy(dtype=object),
                "vol_ratio_20d": vol_ratio_20d.to_numpy(dtype=float),
                "volume_spike_ratio": vol_ratio_20d.to_numpy(dtype=float),
            }
        )
        # Only sessions where the stock actually printed (not yet listed / suspended rows are dropped).
        frames.append(_carry_suspended(t_df, observed.to_numpy(), venue))

    metrics_df = pd.concat(frames, ignore_index=True)
    metrics_df = metrics_df.sort_values(["date", "ticker"]).reset_index(drop=True)
    return metrics_df, "ohlcv_live"


def compute_point_in_time_metrics(
    price_data: pd.DataFrame,
    risk_cfg: Optional[Dict[str, Any]] = None,
    universe_cfg: Optional[Dict[str, Any]] = None,
    benchmark_col: str = "HNXINDEX",
    ohlcv_long: Optional[pd.DataFrame] = None,
) -> Tuple[pd.DataFrame, str]:
    """Compute daily point-in-time risk metrics for all tickers.

    Parameters
    ----------
    price_data:
        Either the canonical LONG OHLCV frame (`date, ticker, exchange, open, high, low, close, adj_close,
        volume, value_vnd`) -> dispatched to `compute_ohlcv_live_metrics` (`data_mode="ohlcv_live"`), or a
        legacy wide DataFrame indexed by trading `date` with stock close columns and `benchmark_col`.
    risk_cfg:
        Loaded `config/risk_weights.yml`.
    universe_cfg:
        Loaded `config/universe.yml`.
    benchmark_col:
        Column name for market benchmark index (default `HNXINDEX`).
    ohlcv_long:
        Optional long DataFrame with columns `['date', 'ticker', 'close', 'volume', 'value_vnd']`
        (or `value_bn_vnd`). When provided with real volume/value, `data_mode` is `"ohlcv_live"`.
        Otherwise, daily turnover is estimated causally from `universe.yml` liquidity tiers
        and `data_mode` is explicitly flagged as `"eod_close_proxy"`.

    Returns
    -------
    (metrics_df, data_mode)
        Long DataFrame sorted by `['date', 'ticker']` with all point-in-time risk metrics.
    """
    if is_ohlcv_long_frame(price_data):
        return compute_ohlcv_live_metrics(price_data, risk_cfg=risk_cfg, universe_cfg=universe_cfg)

    risk_cfg = risk_cfg or load_risk_config()
    universe_cfg = universe_cfg or load_universe_config()
    meta_map = get_ticker_metadata_map(universe_cfg)

    price_bands: Dict[str, float] = risk_cfg["price_bands"]
    band_tol = float(risk_cfg.get("band_detection_tolerance", 0.005))
    liq_cfg = risk_cfg.get("liquidation", {})
    bench_pos_bn = float(liq_cfg.get("benchmark_position_bn_vnd", 5.0))
    max_part = float(liq_cfg.get("max_daily_volume_participation", 0.20))
    tier_baselines: Dict[str, float] = universe_cfg.get(
        "liquidity_tier_baselines_bn_vnd",
        {"HIGH": 95.0, "MID_HIGH": 42.0, "MID": 18.0, "MID_LOW": 7.5, "LOW": 2.2},
    )

    prices = price_data.copy().sort_index()
    prices.index = pd.to_datetime(prices.index)
    tickers = [c for c in prices.columns if c != benchmark_col]

    # Market returns (strictly causal)
    if benchmark_col in prices.columns:
        mkt_ret = prices[benchmark_col].pct_change()
    else:
        mkt_ret = prices[tickers].pct_change().mean(axis=1)

    # Optional real OHLCV value map
    real_value_pivot: Optional[pd.DataFrame] = None
    data_mode = "eod_close_proxy"
    if ohlcv_long is not None and not ohlcv_long.empty:
        o = ohlcv_long.copy()
        o["date"] = pd.to_datetime(o["date"])
        if "value_bn_vnd" in o.columns:
            val_col = "value_bn_vnd"
        elif "value_vnd" in o.columns:
            o["value_bn_vnd"] = pd.to_numeric(o["value_vnd"], errors="coerce") / 1e9
            val_col = "value_bn_vnd"
        elif "volume" in o.columns and "close" in o.columns:
            # Vietnam price conventions: close in thousand VND -> close * 1000 * volume / 1e9
            o["value_bn_vnd"] = (
                pd.to_numeric(o["close"], errors="coerce")
                * pd.to_numeric(o["volume"], errors="coerce")
                * 1000.0
                / 1e9
            )
            val_col = "value_bn_vnd"
        else:
            val_col = ""
        if val_col:
            real_value_pivot = o.pivot_table(index="date", columns="ticker", values=val_col, aggfunc="last")
            real_value_pivot = real_value_pivot.reindex(prices.index)
            data_mode = "ohlcv_live"

    frames = []
    for ticker in tickers:
        close = pd.to_numeric(prices[ticker], errors="coerce")
        ret_1d = close.pct_change()
        ret_5d = close.pct_change(5)
        ret_1m = close.pct_change(21)

        t_meta = meta_map.get(ticker, {})
        exchange = str(t_meta.get("exchange", "HNX"))
        sector = str(t_meta.get("sector", "Industrials"))
        company_name = str(t_meta.get("company_name", ticker))
        liq_tier = str(t_meta.get("liquidity_tier", "MID"))

        band = float(price_bands.get(exchange, 0.10))
        floor_thresh = -(band - band_tol)
        ceil_thresh = band - band_tol

        is_floor = (ret_1d <= floor_thresh).fillna(False)
        is_ceil = (ret_1d >= ceil_thresh).fillna(False)
        floor_streak = pd.Series(
            _consecutive_streak(is_floor.to_numpy(dtype=bool)),
            index=prices.index,
            dtype=int,
        )
        floor_days_60d = is_floor.astype(int).rolling(window=60, min_periods=1).sum().astype(int)

        vol_20d = ret_1d.rolling(window=20, min_periods=5).std(ddof=1) * np.sqrt(252.0) * 100.0
        vol_60d = ret_1d.rolling(window=60, min_periods=10).std(ddof=1) * np.sqrt(252.0) * 100.0
        beta_120d = _compute_rolling_beta(ret_1d, mkt_ret, window=120, min_periods=30)

        # Current drawdown from trailing 250-day peak & worst 250-day peak-to-trough drawdown
        trailing_250_max = close.rolling(window=250, min_periods=1).max()
        drawdown_pct = ((close / trailing_250_max) - 1.0) * 100.0
        max_drawdown_250d = pd.Series(
            _rolling_max_drawdown_pct(close.to_numpy(dtype=float), window=250),
            index=prices.index,
            dtype=float,
        )

        # Daily traded value (bn VND) — real OHLCV if provided, else strictly causal proxy
        if real_value_pivot is not None and ticker in real_value_pivot.columns:
            daily_value_bn = real_value_pivot[ticker].fillna(0.0).clip(lower=0.0)
        else:
            base_bn = float(tier_baselines.get(liq_tier, 18.0)) * _deterministic_ticker_multiplier(ticker)
            trailing_median = close.rolling(window=250, min_periods=1).median().replace(0.0, np.nan)
            price_scale = (close / trailing_median).clip(lower=0.55, upper=1.85).fillna(1.0)
            move_boost = 1.0 + 4.5 * ret_1d.abs().clip(upper=0.10).fillna(0.0)
            # Floor-lock sessions experience liquidity evaporation (sellers locked at floor)
            floor_liq_damp = np.where(is_floor, 0.35, 1.0)
            daily_value_bn = (base_bn * price_scale * move_boost * floor_liq_damp).clip(lower=0.25)

        adtv_20d_bn = daily_value_bn.rolling(window=20, min_periods=1).mean()
        # Amihud illiquidity: rolling 20-day mean of (|ret_t| * 100) / value_bn_vnd_t
        amihud_daily = (ret_1d.abs().fillna(0.0) * 100.0) / daily_value_bn.clip(lower=0.05)
        amihud_20d = amihud_daily.rolling(window=20, min_periods=5).mean()
        days_to_liq = bench_pos_bn / (max_part * adtv_20d_bn.clip(lower=0.05))
        vol_spike_ratio = daily_value_bn / adtv_20d_bn.shift(1).clip(lower=0.05)

        t_df = pd.DataFrame(
            {
                "date": prices.index,
                "ticker": ticker,
                "company_name": company_name,
                "exchange": exchange,
                "sector": sector,
                "close": close.to_numpy(dtype=float),
                "change_1d_pct": (ret_1d * 100.0).to_numpy(dtype=float),
                "change_5d_pct": (ret_5d * 100.0).to_numpy(dtype=float),
                "change_1m_pct": (ret_1m * 100.0).to_numpy(dtype=float),
                "daily_value_bn_vnd": daily_value_bn.to_numpy(dtype=float),
                "vol_20d": vol_20d.to_numpy(dtype=float),
                "vol_60d": vol_60d.to_numpy(dtype=float),
                "beta_120d": beta_120d.to_numpy(dtype=float),
                "adtv_20d_bn_vnd": adtv_20d_bn.to_numpy(dtype=float),
                "amihud_20d": amihud_20d.to_numpy(dtype=float),
                "days_to_liquidate": days_to_liq.to_numpy(dtype=float),
                "drawdown_pct": drawdown_pct.to_numpy(dtype=float),
                "max_drawdown_250d": max_drawdown_250d.to_numpy(dtype=float),
                "floor_streak": floor_streak.to_numpy(dtype=int),
                "floor_days_60d": floor_days_60d.to_numpy(dtype=int),
                "is_floor_close": is_floor.to_numpy(dtype=bool),
                "is_ceiling_close": is_ceil.to_numpy(dtype=bool),
                "volume_spike_ratio": vol_spike_ratio.to_numpy(dtype=float),
            }
        )
        frames.append(t_df)

    metrics_df = pd.concat(frames, ignore_index=True)
    metrics_df = metrics_df.sort_values(["date", "ticker"]).reset_index(drop=True)
    return metrics_df, data_mode
