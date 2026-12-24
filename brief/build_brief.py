"""Morning Market Brief builder producing structured JSON entries + rendered HTML."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import json
import os
from pathlib import Path
import re
import smtplib
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence

import jinja2
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:  # allow `python brief/build_brief.py`
    sys.path.insert(0, str(_REPO_ROOT))

from brief.llm_summary import generate_guarded_summary
from risk.metrics import live_universe_label
from risk.scoring import generate_alerts
from risk.venues import is_suspended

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


ICT = timezone(timedelta(hours=7))
ARCHIVE_MANIFEST = "archive_manifest.json"
_DATED_PAGE = re.compile(r"^\d{4}-\d{2}-\d{2}\.html$")
_ARCHIVE_NAV = (
    '<div style="max-width:760px;margin:0 auto 10px;font:12px -apple-system,Segoe UI,Arial,sans-serif">'
    '<a href="index.html" style="color:#9aa1ad;text-decoration:none">&larr; Brief archive</a></div>'
)


def _archive_entry(brief: Dict[str, Any]) -> Dict[str, Any]:
    idx = brief.get("indices_summary") or [{}]
    breadth = brief.get("breadth") or {}
    return {
        "date": brief["date"],
        "headline": brief.get("headline", ""),
        "status": brief.get("status", "FRESH"),
        "index_code": idx[0].get("code", "HNXINDEX"),
        "index_close": idx[0].get("close"),
        "index_change_pct": float(idx[0].get("change_pct") or 0.0),
        "advances": int(breadth.get("advances", 0)),
        "declines": int(breadth.get("declines", 0)),
        "alerts": int(brief.get("risk_alerts_total", 0)),
    }


def _with_archive_nav(html: str) -> str:
    """Add a back-link to the archive index right after <body> (the e-mail/latest copy stays clean)."""
    return re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + _ARCHIVE_NAV, html, count=1)


def plan_brief_archive(briefs: List[Dict[str, Any]], archive_dir: Path | str) -> List[Path]:
    """Paths `write_brief_archive` would write (used by --dry-run)."""
    root = Path(archive_dir)
    files = [root / f"{b['date']}.html" for b in briefs]
    return files + [root / "latest_brief.html", root / "index.html", root / ARCHIVE_MANIFEST]


def write_brief_archive(
    briefs: List[Dict[str, Any]],
    archive_dir: Path | str,
    data_mode: str = "eod_close_proxy",
) -> Dict[str, Any]:
    """Write `YYYY-MM-DD.html` per brief + `latest_brief.html` + a browsable `index.html`.

    The archive is incremental: a JSON manifest remembers earlier sessions, so re-running on a new day
    adds rows without needing old pages to be regenerated. Entries whose page is missing are pruned.
    Re-running for the same dates is idempotent (byte-identical output).
    """
    root = Path(archive_dir)
    root.mkdir(parents=True, exist_ok=True)
    manifest_path = root / ARCHIVE_MANIFEST
    manifest: Dict[str, Dict[str, Any]] = {}
    if manifest_path.exists():
        try:
            manifest = {e["date"]: e for e in json.loads(manifest_path.read_text(encoding="utf-8"))["entries"]}
        except (ValueError, KeyError, TypeError):
            manifest = {}

    for b in briefs:
        (root / f"{b['date']}.html").write_text(_with_archive_nav(b["html"]), encoding="utf-8")
        manifest[b["date"]] = _archive_entry(b)

    entries = sorted(
        (e for d, e in manifest.items() if (root / f"{d}.html").exists()),
        key=lambda e: e["date"],
        reverse=True,
    )
    if briefs:
        latest = max(briefs, key=lambda b: b["date"])
        if not entries or latest["date"] >= entries[0]["date"]:
            (root / "latest_brief.html").write_text(latest["html"], encoding="utf-8")

    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=jinja2.select_autoescape(["html", "xml", "j2"]),
    )
    index_html = env.get_template("brief_archive_index.html.j2").render(
        entries=entries,
        latest_date=entries[0]["date"] if entries else "—",
        data_mode=data_mode,
    )
    (root / "index.html").write_text(index_html, encoding="utf-8")
    manifest_path.write_text(json.dumps({"entries": entries}, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"dir": str(root), "pages": len(entries), "latest": entries[0]["date"] if entries else None}


SMTP_REQUIRED_ENV = ("SMTP_HOST", "SMTP_USER", "SMTP_PASS", "BRIEF_RECIPIENTS")


def send_brief_email(
    brief: Dict[str, Any],
    env: Optional[Mapping[str, str]] = None,
    dry_run: bool = False,
) -> str:
    """E-mail the brief when SMTP secrets are configured. Never raises on missing config.

    Returns one of: "dry_run", "skipped_no_smtp_config", "sent".
    """
    env = os.environ if env is None else env
    missing = [k for k in SMTP_REQUIRED_ENV if not str(env.get(k, "")).strip()]
    if dry_run:
        return "dry_run"
    if missing:
        return "skipped_no_smtp_config"

    recipients = [r.strip() for r in str(env["BRIEF_RECIPIENTS"]).split(",") if r.strip()]
    msg = EmailMessage()
    msg["Subject"] = f"[VN Morning Brief] {brief['date']} — {brief.get('headline', '')}"
    msg["From"] = str(env.get("BRIEF_SENDER") or env["SMTP_USER"])
    msg["To"] = ", ".join(recipients)
    summary = (brief.get("guarded_summary") or {}).get("text") or brief.get("headline", "")
    msg.set_content(summary)
    msg.add_alternative(brief["html"], subtype="html")

    port = int(str(env.get("SMTP_PORT") or 587))
    with smtplib.SMTP(str(env["SMTP_HOST"]), port, timeout=30) as smtp:
        smtp.starttls()
        smtp.login(str(env["SMTP_USER"]), str(env["SMTP_PASS"]))
        smtp.send_message(msg)
    return "sent"


INDEX_DISPLAY_NAMES = {"VNINDEX": "VN-Index", "VN30": "VN30", "HNXINDEX": "HNX-Index"}

# Section 5 signal priority (lower = shown first). Each ticker contributes at most one signal.
_SIGNAL_PRIORITY = {
    "FLOOR_LIMIT_HIT": 0,
    "CEILING_LIMIT_HIT": 1,
    "VOLUME_SPIKE": 2,
    "52W_LOW": 3,
    "52W_HIGH": 4,
    "DEEP_DRAWDOWN": 5,
    "VOLATILITY_SURGE": 6,
}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    return f if pd.notna(f) else default


def _unusual_signal(r: pd.Series, volume_spike_min: float) -> Optional[Dict[str, str]]:
    """Highest-priority unusual signal for one stock-session (None when nothing is unusual).

    `VOLUME_SPIKE` and `52W_HIGH` / `52W_LOW` only fire when the row carries REAL volume and 52-week
    breakout flags (`ohlcv_live`); close-only proxy rows never fabricate them.
    """
    tk = str(r["ticker"])
    dd = _num(r.get("drawdown_pct"))
    v20 = _num(r.get("vol_20d"))
    c1d = _num(r.get("change_1d_pct"))
    vol_ratio = _num(r.get("vol_ratio_20d"), default=float("nan")) if "vol_ratio_20d" in r.index else float("nan")
    if bool(r["is_floor_close"]):
        return {"ticker": tk, "signal": "FLOOR_LIMIT_HIT", "detail": f"Closed at floor ({c1d:+.2f}%); Vol 20D {v20:.1f}%"}
    if bool(r["is_ceiling_close"]):
        return {"ticker": tk, "signal": "CEILING_LIMIT_HIT", "detail": f"Closed at ceiling ({c1d:+.2f}%); Vol 20D {v20:.1f}%"}
    if pd.notna(vol_ratio) and vol_ratio >= volume_spike_min:
        return {
            "ticker": tk,
            "signal": "VOLUME_SPIKE",
            "detail": f"Volume {vol_ratio:.1f}x its 20D average ({c1d:+.2f}%)",
        }
    if bool(r.get("is_52w_low", False)) and c1d < 0:  # flat at yesterday's low is not a new low
        return {"ticker": tk, "signal": "52W_LOW", "detail": f"New 52W low ({c1d:+.2f}%); {abs(dd):.1f}% below 52W high"}
    if bool(r.get("is_52w_high", False)) and c1d > 0:
        return {"ticker": tk, "signal": "52W_HIGH", "detail": f"New 52W high breakout ({c1d:+.2f}%); Vol 20D {v20:.1f}%"}
    if dd <= -25.0:
        return {"ticker": tk, "signal": "DEEP_DRAWDOWN", "detail": f"Drawdown {dd:.1f}% from 52W peak; Vol 20D {v20:.1f}%"}
    if v20 >= 45.0:
        return {"ticker": tk, "signal": "VOLATILITY_SURGE", "detail": f"Annualized 20D Vol {v20:.1f}% (1D {c1d:+.2f}%)"}
    return None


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
    index_cols: Optional[Sequence[str]] = None,
    ew_code: str = "HNX30_EW",
    universe_label: Optional[str] = "HNX30",
    max_signals: int = 6,
    built_at: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Build structured morning briefs + rendered HTML for the latest `num_days` trading dates.

    Legacy (`index_cols=None`): `price_df` is the wide close-only frame; Section 1 shows `benchmark_col`
    and an equal-weight index of the remaining columns.
    `ohlcv_live` (`index_cols=["VNINDEX", "VN30", "HNXINDEX"]`): `price_df` is the wide adj_close frame;
    Section 1 shows every listed index plus an equal-weight index (`ew_code`) built from the scored rows'
    clean daily returns (unadjusted corporate-action sessions are already excluded there).
    `universe_label=None` names the exchanges of each brief's own date. Stocks suspended by a change of venue
    (rows without a session of their own) are left out of every section and counted in `suspended_transfer`.
    """
    built_at_str = (built_at or datetime.now(ICT)).astimezone(ICT).isoformat(timespec="minutes")
    prices = price_df.sort_index()
    if index_cols is None:
        idx_codes = [benchmark_col] if benchmark_col in prices.columns else []
        stock_cols = [c for c in prices.columns if c != benchmark_col]
        ew_ret = prices[stock_cols].pct_change().mean(axis=1) * 100.0
    else:
        idx_codes = [c for c in index_cols if c in prices.columns]
        ew_ret = scored_df.groupby("date")["change_1d_pct"].mean().sort_index()
        ew_ret.index = pd.to_datetime(ew_ret.index)
    idx_ret = {c: prices[c].dropna().pct_change() * 100.0 for c in idx_codes}
    ew_index = (1.0 + ew_ret.fillna(0.0) / 100.0).cumprod() * 100.0

    vs_rule = ((alerts_cfg or {}).get("alerts", {}) or {}).get("volume_spike", {}) or {}
    volume_spike_min = float(vs_rule.get("min_multiple", 3.0))

    all_dates = sorted(scored_df["date"].unique())
    target_dates = [pd.Timestamp(d) for d in all_dates[-num_days:]]
    target_dates.reverse()  # Most recent first

    briefs: List[Dict[str, Any]] = []
    for dt in target_dates:
        dt_str = dt.strftime("%Y-%m-%d")
        day_df = scored_df.loc[scored_df["date"] == dt].copy()
        label = live_universe_label(day_df["exchange"].astype(str)) if universe_label is None else universe_label
        suspended = is_suspended(day_df)
        suspended_transfer = sorted(day_df.loc[suspended, "ticker"].astype(str))
        day_df = day_df.loc[~suspended]

        # 1. Indices summary (every real index printed on `dt`, then the equal-weight universe index)
        indices_summary: List[Dict[str, Any]] = []
        for code in idx_codes:
            series = prices[code]
            if dt not in series.index or pd.isna(series.loc[dt]):
                continue
            chg = idx_ret[code].get(dt, float("nan"))
            indices_summary.append(
                {
                    "code": code,
                    "close": round(float(series.loc[dt]), 2),
                    "change_pct": round(float(chg) if pd.notna(chg) else 0.0, 2),
                }
            )
        if dt in ew_index.index:
            indices_summary.append(
                {
                    "code": ew_code,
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
            .dropna()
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

        # 5. Unusual signals: floor/ceiling, REAL volume spikes, 52W breakouts, deep drawdown, vol surge
        candidates: List[tuple] = []
        for _, r in day_df.iterrows():
            sig = _unusual_signal(r, volume_spike_min)
            if sig is not None:
                candidates.append((_SIGNAL_PRIORITY[sig["signal"]], -_num(r.get("vol_20d")), sig["ticker"], sig))
        candidates.sort(key=lambda c: c[:3])
        legacy_cap = 4 if index_cols is None else max_signals
        unusual_signals: List[Dict[str, str]] = [c[3] for c in candidates[:legacy_cap]]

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
        main_name = INDEX_DISPLAY_NAMES.get(indices_summary[0]["code"], indices_summary[0]["code"]) if indices_summary else "Index"
        headline = (
            f"{main_name} {main_chg:+.2f}% | Breadth {advances}/{declines} | "
            f"{len(day_alerts)} Risk Alert{'s' if len(day_alerts) != 1 else ''}"
        )

        brief_entry: Dict[str, Any] = {
            "date": dt_str,
            "generated_at": built_at_str,
            "status": "STALE" if is_stale else "FRESH",
            "universe_label": label,
            "headline": headline,
            "indices_summary": indices_summary,
            "breadth": breadth,
            "top_sectors": top_sectors,
            "bottom_sectors": bottom_sectors,
            "top_turnover": top_turnover,
            "unusual_signals": unusual_signals,
            "risk_alerts": risk_alerts,
            "risk_alerts_total": len(day_alerts),
        }
        if suspended_transfer:
            brief_entry["suspended_transfer"] = suspended_transfer
        brief_entry["guarded_summary"] = generate_guarded_summary(brief_entry, use_llm=use_llm)
        brief_entry["html"] = _render_brief_html(brief_entry, is_stale=is_stale, data_mode=data_mode)
        briefs.append(brief_entry)

    return briefs


def main(argv: Optional[List[str]] = None) -> int:
    """CLI: build the latest morning brief(s) straight from the price CSV.

    `--dry-run` computes and validates everything (incl. numeric guard) but writes nothing.
    """
    from data_loader import validate_price_frame
    from risk.config import load_alerts_config, load_risk_config, load_universe_config
    from risk.metrics import (
        INDEX_TICKERS,
        LIVE_EW_CODE,
        compute_ohlcv_live_metrics,
        compute_point_in_time_metrics,
        load_ohlcv_long,
        ohlcv_to_wide,
    )
    from risk.scoring import compute_risk_scores

    parser = argparse.ArgumentParser(description="Build the 07:30 ICT Morning Market Brief.")
    parser.add_argument(
        "--ohlcv",
        default=str(_REPO_ROOT / "data" / "vn_market_ohlcv.csv.gz"),
        help="Canonical HOSE + HNX OHLCV (ohlcv_live). Falls back to --csv when the file is absent; pass '' to force it.",
    )
    parser.add_argument("--csv", default=str(_REPO_ROOT / "hnx30_daily_prices.csv"))
    parser.add_argument("--output", default=str(_REPO_ROOT / "output_reports" / "briefs" / "latest_brief.html"))
    parser.add_argument("--num-days", type=int, default=1)
    parser.add_argument("--use-llm", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--archive-dir",
        default=None,
        help="Also write a static archive (index.html + YYYY-MM-DD.html) here, e.g. output_reports/briefs.",
    )
    parser.add_argument(
        "--archive-days",
        type=int,
        default=20,
        help="Trading sessions to (re)generate into the archive; history is rebuilt deterministically.",
    )
    parser.add_argument(
        "--email",
        action="store_true",
        help="E-mail the latest brief if SMTP_HOST/SMTP_USER/SMTP_PASS/BRIEF_RECIPIENTS are set (else skip).",
    )
    args = parser.parse_args(argv)

    risk_cfg = load_risk_config()
    universe_cfg = load_universe_config()
    alerts_cfg = load_alerts_config()
    benchmark = str(universe_cfg.get("benchmark_index", "HNXINDEX"))
    num_days = max(args.num_days, args.archive_days if args.archive_dir else 0)

    ohlcv_path = Path(args.ohlcv) if args.ohlcv else None
    if ohlcv_path is not None and ohlcv_path.exists():
        ohlcv_long = load_ohlcv_long(ohlcv_path)
        metrics_df, data_mode = compute_ohlcv_live_metrics(ohlcv_long, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
        scored = compute_risk_scores(metrics_df, risk_cfg=risk_cfg)
        briefs = build_morning_briefs(
            scored,
            ohlcv_to_wide(ohlcv_long, "adj_close"),
            benchmark_col="VNINDEX",
            num_days=num_days,
            data_mode=data_mode,
            use_llm=args.use_llm,
            alerts_cfg=alerts_cfg,
            risk_cfg=risk_cfg,
            index_cols=INDEX_TICKERS,
            ew_code=LIVE_EW_CODE,
            universe_label=None,
        )
    else:
        raw = pd.read_csv(args.csv, index_col="date", parse_dates=True)
        raw = raw.loc[:, ~raw.columns.str.contains("^Unnamed")].sort_index()
        clean, _ = validate_price_frame(
            raw,
            price_band=float(risk_cfg["price_bands"]["HNX"]),
            band_buffer=float(risk_cfg.get("dq_band_breach_buffer", 0.005)),
        )
        metrics_df, data_mode = compute_point_in_time_metrics(clean, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
        scored = compute_risk_scores(metrics_df, risk_cfg=risk_cfg)
        briefs = build_morning_briefs(
            scored,
            clean,
            benchmark_col=benchmark,
            num_days=num_days,
            data_mode=data_mode,
            use_llm=args.use_llm,
            alerts_cfg=alerts_cfg,
            risk_cfg=risk_cfg,
        )
    if not briefs:
        print("[build_brief] No trading dates available — nothing built.")
        return 1

    latest = briefs[0]
    guard = latest["guarded_summary"]
    print(f"[build_brief] date={latest['date']} status={latest['status']} data_mode={data_mode}")
    print(f"[build_brief] headline: {latest['headline']}")
    print(
        f"[build_brief] numeric guard passed={guard['guard_passed']} "
        f"checked={len(guard['checked_numbers'])} rejected={len(guard['rejected_numbers'])} "
        f"html_chars={len(latest['html'])}"
    )
    exit_code = 0 if guard["guard_passed"] else 2
    if args.dry_run:
        print(f"[build_brief] DRY RUN — would write {args.output}")
        if args.archive_dir:
            planned = plan_brief_archive(briefs, args.archive_dir)
            print(f"[build_brief] DRY RUN — would write {len(planned)} archive files to {args.archive_dir}")
        if args.email:
            print(f"[build_brief] e-mail: {send_brief_email(latest, dry_run=True)}")
        return exit_code
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(latest["html"], encoding="utf-8")
    print(f"[build_brief] Wrote {out}")
    if args.archive_dir:
        info = write_brief_archive(briefs, args.archive_dir, data_mode=data_mode)
        print(f"[build_brief] Archive: {info['pages']} page(s), latest={info['latest']} -> {info['dir']}/index.html")
    if args.email:
        try:
            status = send_brief_email(latest)
        except (OSError, smtplib.SMTPException) as exc:  # delivery failure must not lose the archive
            status = f"failed ({type(exc).__name__}: {str(exc)[:120]})"
        print(f"[build_brief] e-mail: {status}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
