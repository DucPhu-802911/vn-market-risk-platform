"""Morning Market Brief builder producing structured JSON entries + rendered HTML."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import jinja2
import pandas as pd

from brief.llm_summary import generate_guarded_summary
from risk.scoring import generate_alerts

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"


def _render_brief_html(brief_dict: Dict[str, Any], is_stale: bool, data_mode: str) -> str:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=jinja2.select_autoescape(["html", "xml"]),
    )
    template = env.get_template("morning_brief.html.j2")
    return template.render(
        **brief_dict,
        is_stale=is_stale,
        data_mode=data_mode,
    )


def build_morning_briefs(
    scored_df: pd.DataFrame,
    price_df: pd.DataFrame,
    benchmark_col: str = "HNXINDEX",
    num_days: int = 5,
    data_mode: str = "eod_close_proxy",
    is_stale: bool = False,
    use_llm: bool = False,
    alerts_cfg: Optional[Dict[str, Any]] = None,
    risk_cfg: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Build structured morning briefs + rendered HTML for the latest `num_days` trading dates."""
    prices = price_df.sort_index()
    mkt_series = prices[benchmark_col] if benchmark_col in prices.columns else None
    mkt_ret = mkt_series.pct_change() * 100.0 if mkt_series is not None else None

    stock_cols = [c for c in prices.columns if c != benchmark_col]
    ew_ret = prices[stock_cols].pct_change().mean(axis=1) * 100.0
    ew_index = (1.0 + ew_ret.fillna(0.0) / 100.0).cumprod() * 100.0

    all_dates = sorted(scored_df["date"].unique())
    target_dates = [pd.Timestamp(d) for d in all_dates[-num_days:]]
    target_dates.reverse()  # Most recent first

    briefs: List[Dict[str, Any]] = []
    for dt in target_dates:
        dt_str = dt.strftime("%Y-%m-%d")
        gen_dt = (dt + timedelta(days=1)).strftime("%Y-%m-%dT07:30:00+07:00")
        day_df = scored_df.loc[scored_df["date"] == dt].copy()

        # 1. Indices summary
        indices_summary: List[Dict[str, Any]] = []
        if mkt_series is not None and dt in mkt_series.index:
            m_close = round(float(mkt_series.loc[dt]), 2)
            m_chg = round(float(mkt_ret.loc[dt]) if pd.notna(mkt_ret.loc[dt]) else 0.0, 2)
            indices_summary.append({"code": benchmark_col, "close": m_close, "change_pct": m_chg})
        if dt in ew_index.index:
            indices_summary.append(
                {
                    "code": "HNX30_EW",
                    "close": round(float(ew_index.loc[dt]), 2),
                    "change_pct": round(float(ew_ret.loc[dt]) if pd.notna(ew_ret.loc[dt]) else 0.0, 2),
                }
            )

        # 2. Breadth
        chg_s = day_df["change_1d_pct"].fillna(0.0)
        advances = int((chg_s > 0.001).sum())
        declines = int((chg_s < -0.001).sum())
        unchanged = int(len(day_df) - advances - declines)
        ceiling = int(day_df["is_ceiling_close"].sum())
        floor = int(day_df["is_floor_close"].sum())
        breadth = {
            "advances": advances,
            "declines": declines,
            "unchanged": unchanged,
            "ceiling": ceiling,
            "floor": floor,
        }

        # 3. Top & bottom sectors
        sec_perf = (
            day_df.groupby("sector", as_index=False)["change_1d_pct"]
            .mean()
            .sort_values("change_1d_pct", ascending=False)
        )
        top_sectors = [
            {"sector": str(r["sector"]), "change_pct": round(float(r["change_1d_pct"]), 2)}
            for _, r in sec_perf.head(2).iterrows()
        ]
        bottom_sectors = [
            {"sector": str(r["sector"]), "change_pct": round(float(r["change_1d_pct"]), 2)}
            for _, r in sec_perf.tail(2).sort_values("change_1d_pct", ascending=True).iterrows()
        ]

        # 4. Top turnover
        top_turn_df = day_df.sort_values("daily_value_bn_vnd", ascending=False).head(5)
        top_turnover = [
            {
                "ticker": str(r["ticker"]),
                "value_bn_vnd": round(float(r["daily_value_bn_vnd"]), 2),
                "change_pct": round(float(r["change_1d_pct"]) if pd.notna(r["change_1d_pct"]) else 0.0, 2),
            }
            for _, r in top_turn_df.iterrows()
        ]

        # 5. Unusual signals (52W low / high volatility / sharp 1D move)
        unusual_signals: List[Dict[str, str]] = []
        for _, r in day_df.sort_values("vol_20d", ascending=False).iterrows():
            tk = str(r["ticker"])
            dd = float(r["drawdown_pct"]) if pd.notna(r["drawdown_pct"]) else 0.0
            v20 = float(r["vol_20d"]) if pd.notna(r["vol_20d"]) else 0.0
            c1d = float(r["change_1d_pct"]) if pd.notna(r["change_1d_pct"]) else 0.0
            if bool(r["is_floor_close"]):
                unusual_signals.append(
                    {"ticker": tk, "signal": "FLOOR_LIMIT_HIT", "detail": f"Closed at floor ({c1d:+.2f}%); Vol 20D {v20:.1f}%"}
                )
            elif bool(r["is_ceiling_close"]):
                unusual_signals.append(
                    {"ticker": tk, "signal": "CEILING_LIMIT_HIT", "detail": f"Closed at ceiling ({c1d:+.2f}%); Vol 20D {v20:.1f}%"}
                )
            elif dd <= -25.0:
                unusual_signals.append(
                    {"ticker": tk, "signal": "DEEP_DRAWDOWN", "detail": f"Drawdown {dd:.1f}% from 52W peak; Vol 20D {v20:.1f}%"}
                )
            elif v20 >= 45.0:
                unusual_signals.append(
                    {"ticker": tk, "signal": "VOLATILITY_SURGE", "detail": f"Annualized 20D Vol {v20:.1f}% (1D {c1d:+.2f}%)"}
                )
            if len(unusual_signals) >= 4:
                break

        # 6. Risk alerts for date `dt`
        day_alerts = generate_alerts(
            scored_df,
            as_of_date=dt,
            alerts_cfg=alerts_cfg,
            risk_cfg=risk_cfg,
            lookback_sessions=1,
        )
        risk_alerts = [
            {"ticker": a["ticker"], "alert_type": a["alert_type"], "detail": a["title"]}
            for a in day_alerts[:5]
        ]

        main_chg = indices_summary[0]["change_pct"] if indices_summary else 0.0
        headline = (
            f"HNX-Index {main_chg:+.2f}% | Breadth {advances}/{declines} | "
            f"{len(risk_alerts)} Risk Alert{'s' if len(risk_alerts) != 1 else ''}"
        )

        brief_entry: Dict[str, Any] = {
            "date": dt_str,
            "generated_at": gen_dt,
            "status": "STALE" if is_stale else "FRESH",
            "headline": headline,
            "indices_summary": indices_summary,
            "breadth": breadth,
            "top_sectors": top_sectors,
            "bottom_sectors": bottom_sectors,
            "top_turnover": top_turnover,
            "unusual_signals": unusual_signals,
            "risk_alerts": risk_alerts,
        }
        brief_entry["guarded_summary"] = generate_guarded_summary(brief_entry, use_llm=use_llm)
        brief_entry["html"] = _render_brief_html(brief_entry, is_stale=is_stale, data_mode=data_mode)
        briefs.append(brief_entry)

    return briefs
