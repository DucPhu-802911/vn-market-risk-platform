"""Risk alerts: raised on the day of change, never truncated, true totals in the brief (audit M2, M3, M15, M17)."""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from brief.build_brief import build_morning_briefs
from risk.config import load_risk_config
from risk.scoring import generate_alerts
from scripts.detect_artifact_changes import normalize_brief_html

DAYS = pd.bdate_range("2026-12-14", periods=7)
CFG = load_risk_config()


def _rows(ticker: str, scores, tiers, adtv=50.0, **extra) -> pd.DataFrame:
    df = pd.DataFrame(
        {
            "date": DAYS, "ticker": ticker, "sector": "Banks", "risk_score": [float(s) for s in scores],
            "risk_tier": list(tiers), "adtv_20d_bn_vnd": adtv, "floor_streak": 0, "volume_spike_ratio": 1.0,
            "change_1d_pct": 0.1, "is_ceiling_close": False, "is_floor_close": False, "daily_value_bn_vnd": 10.0,
            "vol_20d": 20.0, "drawdown_pct": -5.0, "vol_ratio_20d": 1.0,
        }
    )
    df["prev_risk_score_5d"] = df["risk_score"].shift(5).fillna(df["risk_score"])
    df["score_change_5d"] = df["risk_score"] - df["prev_risk_score_5d"]
    return df.assign(**extra)


def test_lasting_changes_alert_once_on_their_day():
    scored = _rows("AAA", [50, 50, 80, 80, 80, 80, 80], "BBDDDDD")
    alerts = generate_alerts(scored, DAYS[-1])
    day = DAYS[2].strftime("%Y-%m-%d")
    by_type = {}
    for a in alerts:
        by_type.setdefault(a["alert_type"], []).append(a["date"])
    assert by_type["TIER_DOWNGRADE"] == by_type["HIGH_RISK_ENTRY"] == [day]
    assert len(by_type["SCORE_SPIKE_5D"]) == 1


def test_liquidity_downgrade_shows_the_adtv_rule():
    scored = _rows("DXP", [55.7] * 7, "BBBBBBE", adtv=[3, 3, 3, 3, 3, 3, 2.15])
    (alert,) = generate_alerts(scored, DAYS[-1])
    minimum = CFG["min_adtv_eligible_bn_vnd"]
    assert (alert["value"], alert["threshold"], alert["metric_label"]) == (2.15, minimum, "ADTV 20D (bn VND)")
    assert "ADTV below" in alert["title"]


def _many() -> pd.DataFrame:
    return pd.concat([_rows(f"T{i:02d}", [50] * 7, "BBBBBBB", volume_spike_ratio=4.0) for i in range(9)], ignore_index=True)


def test_alert_list_is_complete():
    assert len(generate_alerts(_many(), DAYS[-1])) == 9 * 7


def test_brief_reports_the_true_alert_count_and_its_real_build_time():
    scored = _many()
    prices = pd.DataFrame({"VNINDEX": range(1000, 1007)}, index=DAYS)
    built = datetime(2026, 12, 22, 12, 40, tzinfo=timezone.utc)
    (brief,) = build_morning_briefs(
        scored, prices, num_days=1, risk_cfg=CFG, index_cols=["VNINDEX"], use_llm=False, built_at=built
    )
    assert (len(brief["risk_alerts"]), brief["risk_alerts_total"]) == (5, 9)
    assert "9 Risk Alerts" in brief["headline"] and "9 active margin risk alerts" in brief["guarded_summary"]["text"]
    assert brief["guarded_summary"]["guard_passed"] and "Showing 5 of 9 alerts" in brief["html"]
    assert brief["generated_at"] == "2026-12-22T19:40+07:00" and "Session: 2026-12-22 close" in brief["html"]
    later = brief["html"].replace("19:40", "20:05")
    assert later != brief["html"] and normalize_brief_html(later) == normalize_brief_html(brief["html"])
