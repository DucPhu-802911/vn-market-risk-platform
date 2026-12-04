"""Morning Market Brief builder producing structured JSON entries + rendered HTML."""
from __future__ import annotations

import argparse
from datetime import timedelta
from email.message import EmailMessage
import json
import os
from pathlib import Path
import re
import smtplib
import sys
from typing import Any, Dict, List, Mapping, Optional

import jinja2
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:  # allow `python brief/build_brief.py`
    sys.path.insert(0, str(_REPO_ROOT))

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
        "index_close": idx[0].get("close"),
        "index_change_pct": float(idx[0].get("change_pct") or 0.0),
        "advances": int(breadth.get("advances", 0)),
        "declines": int(breadth.get("declines", 0)),
        "alerts": len(brief.get("risk_alerts") or []),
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


def main(argv: Optional[List[str]] = None) -> int:
    """CLI: build the latest morning brief(s) straight from the price CSV.

    `--dry-run` computes and validates everything (incl. numeric guard) but writes nothing.
    """
    from data_loader import validate_price_frame
    from risk.config import load_alerts_config, load_risk_config, load_universe_config
    from risk.metrics import compute_point_in_time_metrics
    from risk.scoring import compute_risk_scores

    parser = argparse.ArgumentParser(description="Build the 07:30 ICT Morning Market Brief.")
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
        num_days=max(args.num_days, args.archive_days if args.archive_dir else 0),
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
