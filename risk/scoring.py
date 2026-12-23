"""Daily cross-sectional Margin Risk Scoring, Tier Mapping, and Alert Engine.

All weights, tier thresholds, and alert rules are loaded from YAML configs (`config/`).
Zero look-ahead: cross-sectional percentile ranks at date `t` use strictly date `t`.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np
import pandas as pd

from risk.config import load_alerts_config, load_risk_config
from risk.venues import SUSPENDED_TRANSFER, TRADING, is_suspended

TIER_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4}


def _cross_sectional_pct_rank(series: pd.Series, zero_when_all_equal: bool = False) -> pd.Series:
    """Compute cross-sectional percentile rank in [0, 100] for a single date slice."""
    valid = series.dropna()
    if valid.empty:
        return pd.Series(50.0, index=series.index)
    if zero_when_all_equal and valid.nunique() <= 1 and float(valid.iloc[0]) == 0.0:
        return pd.Series(0.0, index=series.index)
    ranked = series.rank(pct=True, method="average") * 100.0
    return ranked.fillna(50.0)


def map_risk_tier(
    risk_score: float,
    adtv_20d_bn_vnd: float,
    risk_cfg: Dict[str, Any],
) -> Tuple[str, int]:
    """Map risk score and ADTV to Margin Risk Tier (A-E) and suggested margin ratio (%)."""
    min_adtv = float(risk_cfg.get("min_adtv_eligible_bn_vnd", 1.5))
    tiers = risk_cfg["margin_tiers"]

    if adtv_20d_bn_vnd < min_adtv:
        return "E", int(tiers["E"]["margin_ratio"])

    for tier_code in ("A", "B", "C", "D", "E"):
        t_cfg = tiers[tier_code]
        if risk_score < float(t_cfg["max_score"]) or tier_code == "E":
            return tier_code, int(t_cfg["margin_ratio"])

    return "E", int(tiers["E"]["margin_ratio"])


def _build_top_reasons(row: pd.Series, weights: Dict[str, float]) -> List[str]:
    """Construct the top 3 human-readable risk drivers for a stock on date `t`."""
    candidates = [
        (
            float(weights["vol_20d"]) * float(row["pct_vol_20d"]),
            f"High 20D Volatility {row['vol_20d']:.1f}% (Pct {row['pct_vol_20d']:.0f})"
            if row["pct_vol_20d"] >= 50
            else f"Contained 20D Volatility {row['vol_20d']:.1f}% (Pct {row['pct_vol_20d']:.0f})",
        ),
        (
            float(weights["adtv_20d_inv"]) * float(row["pct_adtv_20d_inv"]),
            f"Low Liquidity ADTV {row['adtv_20d_bn_vnd']:.1f}B VND (Pct {row['pct_adtv_20d_inv']:.0f})"
            if row["pct_adtv_20d_inv"] >= 50
            else f"Liquid ADTV {row['adtv_20d_bn_vnd']:.1f}B VND (Pct {row['pct_adtv_20d_inv']:.0f})",
        ),
        (
            float(weights["amihud_20d"]) * float(row["pct_amihud_20d"]),
            f"Amihud Impact {row['amihud_20d']:.3f} (Pct {row['pct_amihud_20d']:.0f})",
        ),
        (
            float(weights["floor_streak"]) * float(row["pct_floor_streak"]),
            f"Floor Streak: {int(row['floor_streak'])}D | Floor 60D: {int(row['floor_days_60d'])}"
            if int(row["floor_streak"]) > 0
            else f"Floor-Limit Hits 60D: {int(row['floor_days_60d'])} (Pct {row['pct_floor_streak']:.0f})",
        ),
        (
            float(weights["max_drawdown_250d"]) * float(row["pct_max_drawdown_250d"]),
            f"250D Max Drawdown {row['max_drawdown_250d']:.1f}% (Pct {row['pct_max_drawdown_250d']:.0f})",
        ),
        (
            float(weights["beta_120d"]) * float(row["pct_beta_120d"]),
            f"120D Beta {row['beta_120d']:.2f} (Pct {row['pct_beta_120d']:.0f})",
        ),
    ]
    if int(row["floor_streak"]) == 0 and int(row["floor_days_60d"]) == 0:
        # Zero-signal names share a tied mid-rank percentile; a floor reason would be misleading
        # ("Floor Streak: 0D") because no floor-limit session was observed at all.
        candidates = [c for c in candidates if not c[1].startswith(("Floor Streak", "Floor-Limit"))]
    candidates.sort(key=lambda x: x[0], reverse=True)
    return [c[1] for c in candidates[:3]]


def _keep_last_traded(df: pd.DataFrame, columns: List[str]) -> pd.DataFrame:
    """Rows of stocks suspended by a change of venue repeat `columns` of their last session (`df` sorted by
    ticker and date): a stock that cannot trade does not change tier because others moved."""
    suspended = is_suspended(df)
    if suspended.any():
        last = df[columns].where(~suspended).groupby(df["ticker"]).ffill()
        for col in columns:
            kind = df[col].dtype
            df[col] = df[col].where(~suspended, last[col]).astype(kind)
    return df


def compute_risk_scores(
    metrics_df: pd.DataFrame,
    risk_cfg: Optional[Dict[str, Any]] = None,
) -> pd.DataFrame:
    """Compute daily cross-sectional percentile ranks, YAML-weighted risk score, and tiers.

    Strictly point-in-time: each date `t` is ranked solely against tickers observed on date `t`.
    """
    risk_cfg = risk_cfg or load_risk_config()
    weights: Dict[str, float] = {k: float(v) for k, v in risk_cfg["weights"].items()}

    df = metrics_df.copy().sort_values(["date", "ticker"]).reset_index(drop=True)

    # Composite floor risk signal: active floor streak dominates recent 60D floor hits
    floor_mult = float(risk_cfg.get("floor_streak_multiplier", 10.0))
    df["_floor_signal"] = df["floor_streak"].astype(float) * floor_mult + df["floor_days_60d"].astype(float)
    df["_adtv_inv"] = -df["adtv_20d_bn_vnd"].astype(float)
    df["_dd_mag"] = -df["max_drawdown_250d"].astype(float)

    grouped = df.groupby("date", sort=False)
    df["pct_vol_20d"] = grouped["vol_20d"].transform(lambda s: _cross_sectional_pct_rank(s))
    df["pct_adtv_20d_inv"] = grouped["_adtv_inv"].transform(lambda s: _cross_sectional_pct_rank(s))
    df["pct_amihud_20d"] = grouped["amihud_20d"].transform(lambda s: _cross_sectional_pct_rank(s))
    df["pct_floor_streak"] = grouped["_floor_signal"].transform(
        lambda s: _cross_sectional_pct_rank(s, zero_when_all_equal=True)
    )
    df["pct_max_drawdown_250d"] = grouped["_dd_mag"].transform(lambda s: _cross_sectional_pct_rank(s))
    df["pct_beta_120d"] = grouped["beta_120d"].transform(lambda s: _cross_sectional_pct_rank(s))

    df["risk_score"] = (
        weights["vol_20d"] * df["pct_vol_20d"]
        + weights["adtv_20d_inv"] * df["pct_adtv_20d_inv"]
        + weights["amihud_20d"] * df["pct_amihud_20d"]
        + weights["floor_streak"] * df["pct_floor_streak"]
        + weights["max_drawdown_250d"] * df["pct_max_drawdown_250d"]
        + weights["beta_120d"] * df["pct_beta_120d"]
    ).clip(lower=0.0, upper=100.0)

    tiers_out: List[str] = []
    ratios_out: List[int] = []
    for score, adtv in zip(df["risk_score"].to_numpy(), df["adtv_20d_bn_vnd"].to_numpy()):
        t_code, m_ratio = map_risk_tier(float(score), float(adtv), risk_cfg)
        tiers_out.append(t_code)
        ratios_out.append(m_ratio)

    df["risk_tier"] = tiers_out
    df["suggested_margin_ratio"] = ratios_out

    # Strictly causal 5-trading-day deltas per ticker
    df = df.sort_values(["ticker", "date"]).reset_index(drop=True)
    pct_cols = ["pct_vol_20d", "pct_adtv_20d_inv", "pct_amihud_20d", "pct_floor_streak", "pct_max_drawdown_250d", "pct_beta_120d"]
    df = _keep_last_traded(df, [*pct_cols, "risk_score", "risk_tier", "suggested_margin_ratio"])
    df["prev_risk_score_5d"] = df.groupby("ticker")["risk_score"].shift(5)
    df["prev_tier_5d"] = df.groupby("ticker")["risk_tier"].shift(5)
    df["prev_risk_score_5d"] = df["prev_risk_score_5d"].fillna(df["risk_score"])
    df["prev_tier_5d"] = df["prev_tier_5d"].fillna(df["risk_tier"])
    df["score_change_5d"] = df["risk_score"] - df["prev_risk_score_5d"]
    df = _keep_last_traded(df, ["prev_risk_score_5d", "prev_tier_5d", "score_change_5d"])

    df = df.drop(columns=["_floor_signal", "_adtv_inv", "_dd_mag"])
    df = df.sort_values(["date", "ticker"]).reset_index(drop=True)
    return df


def _opt_round(value: Any, ndigits: int) -> Optional[float]:
    """Round a possibly-missing numeric value (NaN/None -> None so the bundle stays JSON-clean)."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return round(f, ndigits) if np.isfinite(f) else None


def build_scorecard_records(
    scored_df: pd.DataFrame,
    as_of_date: pd.Timestamp,
    risk_cfg: Optional[Dict[str, Any]] = None,
    regulatory: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Format the latest trading date's scored table into `dashboard_bundle.json` scorecard rows.

    `regulatory` maps a ticker to its citation on the official non-marginable list known at `as_of_date`
    (`regulatory_by_ticker`). Those rows get `regulatory_ineligible: true`, the citation, and a margin ratio of
    0%; `risk_score` / `risk_tier` stay what the model says and `model_margin_ratio` keeps the tier's ratio.

    A stock suspended by a change of venue keeps its last metrics, with `trading_status: "suspended_transfer"`,
    the `last_trade_date` they come from, and `change_1d_pct: null` (no session, so no move).
    """
    risk_cfg = risk_cfg or load_risk_config()
    weights = {k: float(v) for k, v in risk_cfg["weights"].items()}
    day_df = scored_df.loc[scored_df["date"] == pd.Timestamp(as_of_date)].sort_values(
        "risk_score", ascending=False
    )

    records: List[Dict[str, Any]] = []
    for _, row in day_df.iterrows():
        reg = (regulatory or {}).get(str(row["ticker"]))
        tier_ratio = int(row["suggested_margin_ratio"])
        reasons = _build_top_reasons(row, weights)
        if reg:
            reasons.insert(0, f"Officially non-marginable on {reg['exchange']} (announced {reg['announce_date']})")
        status = str(row.get("trading_status", TRADING))
        records.append(
            {
                "ticker": str(row["ticker"]),
                "company_name": str(row["company_name"]),
                "exchange": str(row["exchange"]),
                "index_group": str(row.get("index_group", row["exchange"])),
                "sector": str(row["sector"]),
                "close": round(float(row["close"]), 2),
                "trading_status": status,
                "last_trade_date": pd.Timestamp(row.get("last_trade_date", row["date"])).strftime("%Y-%m-%d"),
                "change_1d_pct": None
                if status == SUSPENDED_TRANSFER
                else round(float(row["change_1d_pct"]) if pd.notna(row["change_1d_pct"]) else 0.0, 2),
                "change_5d_pct": round(float(row["change_5d_pct"]) if pd.notna(row["change_5d_pct"]) else 0.0, 2),
                "change_1m_pct": round(float(row["change_1m_pct"]) if pd.notna(row["change_1m_pct"]) else 0.0, 2),
                "vol_20d": round(float(row["vol_20d"]) if pd.notna(row["vol_20d"]) else 0.0, 2),
                "vol_60d": round(float(row["vol_60d"]) if pd.notna(row["vol_60d"]) else 0.0, 2),
                "beta_120d": round(float(row["beta_120d"]) if pd.notna(row["beta_120d"]) else 1.0, 2),
                "adtv_20d_bn_vnd": round(float(row["adtv_20d_bn_vnd"]), 2),
                "amihud_20d": round(float(row["amihud_20d"]) if pd.notna(row["amihud_20d"]) else 0.0, 6),
                "days_to_liquidate": round(float(row["days_to_liquidate"]), 2),
                "max_drawdown_250d": round(float(row["max_drawdown_250d"]), 2),
                "floor_streak": int(row["floor_streak"]),
                "floor_days_60d": int(row["floor_days_60d"]),
                "is_floor_close": bool(row["is_floor_close"]),
                "is_ceiling_close": bool(row["is_ceiling_close"]),
                "vol_ratio_20d": _opt_round(row.get("vol_ratio_20d", row.get("volume_spike_ratio")), 2),
                "high_52w_pct": _opt_round(row.get("high_52w_pct", row.get("drawdown_pct")), 2),
                "is_52w_high": bool(row.get("is_52w_high", False)),
                "is_52w_low": bool(row.get("is_52w_low", False)),
                "risk_score": round(float(row["risk_score"]), 2),
                "prev_risk_score_5d": round(float(row["prev_risk_score_5d"]), 2),
                "score_change_5d": round(float(row["score_change_5d"]), 2),
                "risk_tier": str(row["risk_tier"]),
                "prev_tier_5d": str(row["prev_tier_5d"]),
                "suggested_margin_ratio": 0 if reg else tier_ratio,
                "model_margin_ratio": tier_ratio,
                "regulatory_ineligible": bool(reg),
                "regulatory": {
                    k: str(reg.get(k, "")) for k in ("exchange", "announce_date", "reason_code", "reason_text", "source_url")
                } if reg else None,
                "reasons": reasons,
                "pct_ranks": {
                    "vol_20d": round(float(row["pct_vol_20d"]), 1),
                    "adtv_20d_inv": round(float(row["pct_adtv_20d_inv"]), 1),
                    "amihud_20d": round(float(row["pct_amihud_20d"]), 1),
                    "floor_streak": round(float(row["pct_floor_streak"]), 1),
                    "max_drawdown_250d": round(float(row["pct_max_drawdown_250d"]), 1),
                    "beta_120d": round(float(row["pct_beta_120d"]), 1),
                },
            }
        )
    return records


def generate_alerts(
    scored_df: pd.DataFrame,
    as_of_date: pd.Timestamp,
    alerts_cfg: Optional[Dict[str, Any]] = None,
    risk_cfg: Optional[Dict[str, Any]] = None,
    lookback_sessions: int = 10,
) -> List[Dict[str, Any]]:
    """Every risk alert of the recent sessions, strictly using `config/alerts.yml` (never truncated).

    A downgrade, score jump or high-risk entry is raised once, on the session where it happens: the row is
    compared with the ticker's previous session, so a condition that persists is not repeated every day.
    """
    alerts_cfg = alerts_cfg or load_alerts_config()
    risk_cfg = risk_cfg or load_risk_config()
    rules = alerts_cfg.get("alerts", {})
    tiers_cfg = risk_cfg["margin_tiers"]

    all_dates = sorted(scored_df["date"].unique())
    target_ts = pd.Timestamp(as_of_date)
    eligible_dates = [d for d in all_dates if pd.Timestamp(d) <= target_ts][-lookback_sessions:]
    history = scored_df.loc[(scored_df["date"] <= target_ts) & ~is_suspended(scored_df)].sort_values(["ticker", "date"])
    before = history.groupby("ticker")[["risk_tier", "risk_score", "score_change_5d"]].shift(1).add_prefix("prev_")
    recent_df = history.join(before)
    recent_df = recent_df.loc[recent_df["date"].isin(eligible_dates)].sort_values(
        ["date", "risk_score"], ascending=[False, False]
    )
    min_adtv = float(risk_cfg["min_adtv_eligible_bn_vnd"])

    alerts: List[Dict[str, Any]] = []
    seen_keys: set[Tuple[str, str, str]] = set()
    seq_by_date_ticker: Dict[Tuple[str, str], int] = {}

    def _add_alert(
        dt_str: str,
        ticker: str,
        sector: str,
        alert_type: str,
        severity: str,
        title: str,
        value: float,
        threshold: float,
        metric_label: str,
    ) -> None:
        dedup = (dt_str, ticker, alert_type)
        if dedup in seen_keys:
            return
        seen_keys.add(dedup)
        seq_key = (dt_str, ticker)
        seq_by_date_ticker[seq_key] = seq_by_date_ticker.get(seq_key, 0) + 1
        seq = seq_by_date_ticker[seq_key]
        alerts.append(
            {
                "id": f"ALRT-{dt_str.replace('-', '')}-{ticker}-{seq:02d}",
                "date": dt_str,
                "ticker": ticker,
                "sector": sector,
                "alert_type": alert_type,
                "severity": severity,
                "title": title,
                "value": round(float(value), 2),
                "threshold": round(float(threshold), 2),
                "metric_label": metric_label,
            }
        )

    # ohlcv_live: real share-volume multiple (`vol_ratio_20d`); legacy proxy: turnover multiple.
    live_volume = "vol_ratio_20d" in scored_df.columns
    spike_noun = "volume" if live_volume else "turnover"
    spike_label = "Volume Multiple (20D)" if live_volume else "Turnover Multiple"

    for _, row in recent_df.iterrows():
        dt_str = pd.Timestamp(row["date"]).strftime("%Y-%m-%d")
        ticker = str(row["ticker"])
        sector = str(row["sector"])
        score = float(row["risk_score"])
        curr_tier = str(row["risk_tier"])
        first_session = pd.isna(row["prev_risk_score"])
        prev_tier = curr_tier if first_session else str(row["prev_risk_tier"])
        prev_score = score if first_session else float(row["prev_risk_score"])
        score_chg = float(row["score_change_5d"])
        floor_streak = int(row["floor_streak"])
        vol_ratio = float(row["volume_spike_ratio"]) if pd.notna(row["volume_spike_ratio"]) else 1.0

        # 1. TIER_DOWNGRADE
        r_td = rules.get("tier_downgrade", {})
        if r_td.get("enabled", True) and TIER_ORDER.get(curr_tier, 0) > TIER_ORDER.get(prev_tier, 0):
            old_m = int(tiers_cfg[prev_tier]["margin_ratio"])
            new_m = int(tiers_cfg[curr_tier]["margin_ratio"])
            title = f"{ticker} downgraded {prev_tier} -> {curr_tier} (Margin cut {old_m}% -> {new_m}%)"
            adtv = float(row["adtv_20d_bn_vnd"])
            by_liquidity = adtv < min_adtv
            _add_alert(
                dt_str,
                ticker,
                sector,
                "TIER_DOWNGRADE",
                str(r_td.get("severity", "HIGH")),
                f"{title}: ADTV below the {min_adtv:g} bn VND minimum" if by_liquidity else title,
                adtv if by_liquidity else score,
                min_adtv if by_liquidity else float(tiers_cfg[prev_tier]["max_score"]),
                "ADTV 20D (bn VND)" if by_liquidity else "Risk Score",
            )

        # 2. FLOOR_STREAK
        r_fs = rules.get("floor_streak", {})
        min_days = int(r_fs.get("min_days", 2))
        if r_fs.get("enabled", True) and floor_streak >= min_days:
            _add_alert(
                dt_str,
                ticker,
                sector,
                "FLOOR_STREAK",
                str(r_fs.get("severity", "CRITICAL")),
                f"{ticker} hit {floor_streak} consecutive floor-limit sessions",
                float(floor_streak),
                float(min_days),
                "Floor Streak (Days)",
            )

        # 3. SCORE_SPIKE_5D
        r_ss = rules.get("score_spike_5d", {})
        min_delta = float(r_ss.get("min_delta", 10.0))
        already_up = pd.notna(row["prev_score_change_5d"]) and float(row["prev_score_change_5d"]) >= min_delta
        if r_ss.get("enabled", True) and score_chg >= min_delta and not already_up:
            _add_alert(
                dt_str,
                ticker,
                sector,
                "SCORE_SPIKE_5D",
                str(r_ss.get("severity", "MEDIUM")),
                f"{ticker} 5D risk score jumped +{score_chg:.1f} pts to {score:.1f}",
                score_chg,
                min_delta,
                "5D Score Delta",
            )

        # 4. VOLUME_SPIKE
        r_vs = rules.get("volume_spike", {})
        min_mult = float(r_vs.get("min_multiple", 3.0))
        if r_vs.get("enabled", True) and vol_ratio >= min_mult:
            _add_alert(
                dt_str,
                ticker,
                sector,
                "VOLUME_SPIKE",
                str(r_vs.get("severity", "MEDIUM")),
                f"{ticker} {spike_noun} spiked {vol_ratio:.1f}x vs 20D average",
                vol_ratio,
                min_mult,
                spike_label,
            )

        # 5. HIGH_RISK_ENTRY
        r_hr = rules.get("high_risk_entry", {})
        min_score = float(r_hr.get("min_score", 75.0))
        if r_hr.get("enabled", True) and score >= min_score and prev_score < min_score:
            _add_alert(
                dt_str,
                ticker,
                sector,
                "HIGH_RISK_ENTRY",
                str(r_hr.get("severity", "HIGH")),
                f"{ticker} entered High-Risk zone (Score {score:.1f}, Tier {curr_tier})",
                score,
                min_score,
                "Risk Score",
            )

    severity_rank = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
    alerts.sort(key=lambda a: (a["date"], -severity_rank.get(a["severity"], 9)), reverse=True)
    return alerts
