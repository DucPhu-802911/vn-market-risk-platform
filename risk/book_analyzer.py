"""In-memory real margin loan book CSV analyzer.

Strict privacy & safety invariants:
- Processes uploaded CSV strictly in RAM (`io.StringIO` / Python objects); NEVER writes to disk,
  NEVER logs account IDs or uploaded contents.
- Caps upload size at 5 MB and 20,000 data rows.
- Rejects CSV formula-injection payloads (`=`, `+`, `-`, `@`, `\\t`, `\\r`) both on account IDs
  and on every string cell of any CSV export.
- Reuses `risk.stress_test.run_custom_stress_test` directly for the 3 canonical stress scenarios
  (zero duplicated stress formulas).
"""
from __future__ import annotations

import csv
import io
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from risk.config import load_risk_config
from risk.stress_test import run_custom_stress_test

MAX_BOOK_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_BOOK_ROWS = 20_000
MAX_REPORTED_ERRORS = 200
REQUIRED_COLUMNS = ("account_id", "ticker", "quantity", "loan_vnd")
OPTIONAL_COLUMNS = ("cash_vnd",)
_TICKER_RE = re.compile(r"^[A-Z0-9]{3,10}$")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_FORMULA_PREFIX_RE = re.compile(r"^\s*[=+\-@\t\r]")


class BookValidationError(ValueError):
    """Structured per-row validation error list for an uploaded loan book CSV."""

    def __init__(self, message: str, errors: List[Dict[str, Any]], total_errors: Optional[int] = None) -> None:
        super().__init__(message)
        self.message = message
        self.errors = errors
        self.total_errors = total_errors if total_errors is not None else len(errors)


def validate_no_formula_injection(value: str, field: str = "cell") -> str:
    """Reject strings starting with spreadsheet formula triggers (=, +, -, @, tab, CR) even after leading whitespace."""
    text = str(value)
    if text.startswith(_FORMULA_PREFIXES) or _FORMULA_PREFIX_RE.match(text):
        raise ValueError(
            f"Formula-injection prefix rejected in {field}: strings must not start with =, +, -, @, tab, or CR."
        )
    return text


def _parse_finite_float(raw: str) -> Optional[float]:
    s = raw.strip().replace(",", "")
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def parse_and_validate_book_csv(
    raw_bytes: bytes,
    scorecard: Sequence[Dict[str, Any]],
    unpriced: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Parse and validate CSV bytes strictly in memory. Raises BookValidationError on any issue.

    A well-formed ticker without a score goes to `unpriced` when that list is given; otherwise, and
    whenever the file has another error, it is an error too.
    """
    if len(raw_bytes) > MAX_BOOK_BYTES:
        raise BookValidationError(
            f"Upload exceeds maximum size of {MAX_BOOK_BYTES // (1024 * 1024)} MB.",
            [{"row": 0, "field": "file", "message": "File exceeds 5 MB limit."}],
        )
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BookValidationError(
            "CSV must be valid UTF-8 encoded text.",
            [{"row": 0, "field": "file", "message": "Invalid UTF-8 encoding."}],
        ) from exc

    if not text.strip():
        raise BookValidationError(
            "Uploaded CSV is empty.",
            [{"row": 1, "field": "file", "message": "CSV contains no rows."}],
        )

    reader = csv.reader(io.StringIO(text))
    try:
        raw_header = next(reader)
    except StopIteration as exc:
        raise BookValidationError(
            "Uploaded CSV has no header row.",
            [{"row": 1, "field": "header", "message": "Missing CSV header row."}],
        ) from exc

    header = [h.strip().lower() for h in raw_header]
    col_idx = {name: i for i, name in enumerate(header) if name}
    missing_cols = [c for c in REQUIRED_COLUMNS if c not in col_idx]
    if missing_cols:
        raise BookValidationError(
            f"Missing required column(s): {', '.join(missing_cols)}.",
            [
                {
                    "row": 1,
                    "field": c,
                    "message": f"Required column '{c}' is missing from header.",
                }
                for c in missing_cols
            ],
        )

    sc_by_ticker = {str(r["ticker"]).upper(): r for r in scorecard}
    parsed_rows: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    total_errors = 0

    def add_err(row_no: int, field: str, msg: str) -> None:
        nonlocal total_errors
        total_errors += 1
        if len(errors) < MAX_REPORTED_ERRORS:
            errors.append({"row": row_no, "field": field, "message": msg})

    without_score: List[Dict[str, Any]] = []
    data_rows_seen = 0
    for row_no, row in enumerate(reader, start=2):
        if not row or all(not cell.strip() for cell in row):
            continue
        data_rows_seen += 1
        if data_rows_seen > MAX_BOOK_ROWS:
            raise BookValidationError(
                f"CSV exceeds maximum row limit of {MAX_BOOK_ROWS:,} rows.",
                [{"row": row_no, "field": "file", "message": f"Maximum {MAX_BOOK_ROWS:,} data rows allowed."}],
            )

        def cell(col_name: str) -> str:
            idx = col_idx.get(col_name)
            if idx is None or idx >= len(row):
                return ""
            return row[idx].strip()

        acc_id = cell("account_id")
        ticker = cell("ticker").upper()
        qty_s = cell("quantity")
        loan_s = cell("loan_vnd")
        cash_s = cell("cash_vnd")

        row_ok = True
        if not acc_id:
            add_err(row_no, "account_id", "account_id is required.")
            row_ok = False
        elif len(acc_id) > 64:
            add_err(row_no, "account_id", "account_id must be at most 64 characters.")
            row_ok = False
        else:
            try:
                validate_no_formula_injection(acc_id, field="account_id")
            except ValueError as exc:
                add_err(row_no, "account_id", str(exc))
                row_ok = False

        if not ticker:
            add_err(row_no, "ticker", "ticker is required.")
            row_ok = False
        elif ticker not in sc_by_ticker:
            row_ok = False
            if _TICKER_RE.match(ticker):
                without_score.append({"row": row_no, "ticker": ticker, "account_id": acc_id})
            else:
                add_err(row_no, "ticker", "ticker must be a stock code of 3 to 10 letters or digits.")

        qty = _parse_finite_float(qty_s)
        if qty is None or qty <= 0.0:
            add_err(row_no, "quantity", "quantity must be a finite number > 0.")
            row_ok = False

        loan_vnd = _parse_finite_float(loan_s)
        if loan_vnd is None or loan_vnd < 0.0:
            add_err(row_no, "loan_vnd", "loan_vnd must be a finite number >= 0.")
            row_ok = False

        if cash_s == "":
            cash_vnd = 0.0
        else:
            parsed_cash = _parse_finite_float(cash_s)
            if parsed_cash is None or parsed_cash < 0.0:
                add_err(row_no, "cash_vnd", "cash_vnd must be blank or a finite number >= 0.")
                row_ok = False
                cash_vnd = 0.0
            else:
                cash_vnd = parsed_cash

        if row_ok and qty is not None and loan_vnd is not None:
            parsed_rows.append(
                {
                    "account_id": acc_id,
                    "ticker": ticker,
                    "quantity": qty,
                    "loan_vnd": loan_vnd,
                    "cash_vnd": cash_vnd,
                }
            )

    if without_score and (unpriced is None or total_errors > 0 or not parsed_rows):
        for item in without_score:
            add_err(
                item["row"], "ticker",
                f"{item['ticker']} has no price and score here. Only the {len(sc_by_ticker)} stocks in the Scorecard do.",
            )
        errors.sort(key=lambda e: e["row"])
    elif unpriced is not None:
        unpriced.extend(without_score)

    if total_errors > 0:
        raise BookValidationError(
            f"Validation failed with {total_errors} error(s) across uploaded rows.",
            errors,
            total_errors=total_errors,
        )
    if not parsed_rows:
        raise BookValidationError(
            "CSV contains header only and zero data rows.",
            [{"row": 2, "field": "file", "message": "At least one position row is required."}],
        )
    return parsed_rows


def analyze_loan_book_csv(
    raw_bytes: bytes,
    bundle: Dict[str, Any],
    risk_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Analyze an uploaded loan book CSV in memory and run the 3 canonical stress scenarios."""
    cfg = risk_cfg if risk_cfg is not None else load_risk_config()
    st_cfg = cfg.get("stress_test", {}) or {}
    liq_cfg = cfg.get("liquidation", {}) or {}
    call_ltv = float(st_cfg.get("call_ltv", 0.70))
    force_sell_ltv = float(st_cfg.get("force_sell_ltv", 0.85))
    max_part = max(float(liq_cfg.get("max_daily_volume_participation", 0.20)), 1e-6)
    bands = {str(k): float(v) for k, v in (cfg.get("price_bands") or {"HOSE": 0.07, "HNX": 0.10}).items()}
    hnx_band = float(bands.get("HNX", 0.10))

    scorecard: List[Dict[str, Any]] = bundle.get("scorecard", [])
    sc_by_ticker = {str(r["ticker"]).upper(): r for r in scorecard}
    unpriced: List[Dict[str, Any]] = []
    rows = parse_and_validate_book_csv(raw_bytes, scorecard, unpriced)
    # Without one of its stocks an account would look too risky, so the whole account is left out.
    left_out = {item["account_id"] for item in unpriced}
    rows_in_file = len(rows) + len(unpriced)
    rows = [r for r in rows if r["account_id"] not in left_out]
    if not rows:
        raise BookValidationError(
            "Every account in this file holds a stock without a price and score here.",
            [
                {"row": u["row"], "field": "ticker", "message": f"{u['ticker']} is not in the Scorecard."}
                for u in unpriced[:MAX_REPORTED_ERRORS]
            ],
            total_errors=len(unpriced),
        )

    # Aggregate multi-row accounts in memory
    acc_map: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        aid = r["account_id"]
        entry = acc_map.setdefault(aid, {"account_id": aid, "tickers": {}, "loan_vnd": 0.0, "cash_vnd": 0.0})
        entry["tickers"][r["ticker"]] = entry["tickers"].get(r["ticker"], 0.0) + float(r["quantity"])
        entry["loan_vnd"] += float(r["loan_vnd"])
        entry["cash_vnd"] += float(r["cash_vnd"])

    accounts_out: List[Dict[str, Any]] = []
    engine_accounts: List[Dict[str, Any]] = []

    ticker_agg: Dict[str, Dict[str, Any]] = {}
    sector_agg: Dict[str, Dict[str, float]] = {}
    tier_agg: Dict[str, Dict[str, float]] = {
        t: {"market_value_vnd": 0.0, "haircut_value_vnd": 0.0, "positions": 0.0} for t in ("A", "B", "C", "D", "E")
    }

    total_equity_vnd = 0.0
    total_cash_vnd = 0.0
    total_haircut_vnd = 0.0
    total_loan_vnd = 0.0
    ok_count = 0
    call_count = 0
    force_count = 0
    haircut_breach_count = 0

    for aid, acc in acc_map.items():
        positions_engine: List[Dict[str, Any]] = []
        eq_vnd = 0.0
        eq_haircut_vnd = 0.0
        top_tk = ""
        top_tk_mv = -1.0

        pos_records: List[Tuple[str, float, float, Dict[str, Any]]] = []
        for tk, qty in acc["tickers"].items():
            sc = sc_by_ticker[tk]
            # Scorecard close prices are in thousand VND (see data/vn_market_ohlcv_audit.json)
            price_vnd = float(sc["close"]) * 1000.0
            mv_vnd = qty * price_vnd
            margin_ratio_pct = float(sc["suggested_margin_ratio"])
            hc_vnd = mv_vnd * (margin_ratio_pct / 100.0)
            eq_vnd += mv_vnd
            eq_haircut_vnd += hc_vnd
            if mv_vnd > top_tk_mv:
                top_tk_mv = mv_vnd
                top_tk = tk
            pos_records.append((tk, mv_vnd, hc_vnd, sc))
            positions_engine.append(
                {
                    "ticker": tk,
                    "sector": str(sc["sector"]),
                    "exchange": str(sc.get("exchange", "HNX")),
                    "market_value_mn_vnd": mv_vnd / 1_000_000.0,
                }
            )

        cash_vnd = acc["cash_vnd"]
        loan_vnd = acc["loan_vnd"]
        coll_vnd = eq_vnd + cash_vnd
        haircut_coll_vnd = eq_haircut_vnd + cash_vnd
        ltv = (loan_vnd / coll_vnd) if coll_vnd > 1e-6 else (9.99 if loan_vnd > 0 else 0.0)
        ltv_pct = round(ltv * 100.0, 2)

        if ltv >= force_sell_ltv:
            status = "FORCE_SELL"
            force_count += 1
        elif ltv >= call_ltv:
            status = "MARGIN_CALL"
            call_count += 1
        else:
            status = "OK"
            ok_count += 1

        haircut_breach = loan_vnd > haircut_coll_vnd + 1e-6
        if haircut_breach:
            haircut_breach_count += 1
        excess_margin_vnd = haircut_coll_vnd - loan_vnd

        total_equity_vnd += eq_vnd
        total_cash_vnd += cash_vnd
        total_haircut_vnd += haircut_coll_vnd
        total_loan_vnd += loan_vnd

        accounts_out.append(
            {
                "account_id": aid,
                "positions_count": len(pos_records),
                "top_ticker": top_tk,
                "equity_collateral_vnd": round(eq_vnd, 2),
                "cash_vnd": round(cash_vnd, 2),
                "collateral_vnd": round(coll_vnd, 2),
                "haircut_collateral_vnd": round(haircut_coll_vnd, 2),
                "loan_vnd": round(loan_vnd, 2),
                "ltv_pct": ltv_pct,
                "status": status,
                "haircut_breach": haircut_breach,
                "excess_margin_vnd": round(excess_margin_vnd, 2),
            }
        )
        engine_accounts.append(
            {
                "account_id": aid,
                "positions": positions_engine,
                "cash_mn_vnd": cash_vnd / 1_000_000.0,
                "loan_mn_vnd": loan_vnd / 1_000_000.0,
                "collateral_mn_vnd": coll_vnd / 1_000_000.0,
                "ltv_pct": ltv_pct,
            }
        )

        # Concentration attributions
        for tk, mv_vnd, hc_vnd, sc in pos_records:
            share = mv_vnd / eq_vnd if eq_vnd > 0 else 0.0
            attr_loan = loan_vnd * share
            t_entry = ticker_agg.setdefault(
                tk,
                {
                    "ticker": tk,
                    "exchange": str(sc.get("exchange", "HNX")),
                    "sector": str(sc["sector"]),
                    "risk_tier": str(sc["risk_tier"]),
                    "suggested_margin_ratio": int(sc["suggested_margin_ratio"]),
                    "adtv_20d_bn_vnd": float(sc.get("adtv_20d_bn_vnd", 0.0) or 0.0),
                    "accounts_holding": 0,
                    "market_value_vnd": 0.0,
                    "haircut_value_vnd": 0.0,
                    "attributed_loan_vnd": 0.0,
                },
            )
            t_entry["accounts_holding"] += 1
            t_entry["market_value_vnd"] += mv_vnd
            t_entry["haircut_value_vnd"] += hc_vnd
            t_entry["attributed_loan_vnd"] += attr_loan

            sec = str(sc["sector"])
            s_entry = sector_agg.setdefault(sec, {"market_value_vnd": 0.0, "attributed_loan_vnd": 0.0})
            s_entry["market_value_vnd"] += mv_vnd
            s_entry["attributed_loan_vnd"] += attr_loan

            tier = str(sc["risk_tier"])
            if tier in tier_agg:
                tier_agg[tier]["market_value_vnd"] += mv_vnd
                tier_agg[tier]["haircut_value_vnd"] += hc_vnd
                tier_agg[tier]["positions"] += 1

    # Sort accounts riskiest first (FORCE_SELL -> MARGIN_CALL -> OK, then highest LTV)
    status_rank = {"FORCE_SELL": 0, "MARGIN_CALL": 1, "OK": 2}
    accounts_out.sort(key=lambda a: (status_rank.get(a["status"], 9), -a["ltv_pct"], -a["loan_vnd"]))

    # Concentration summaries
    by_ticker: List[Dict[str, Any]] = []
    hhi_ticker = 0.0
    for tk, v in ticker_agg.items():
        share_pct = (v["market_value_vnd"] / total_equity_vnd * 100.0) if total_equity_vnd > 0 else 0.0
        hhi_ticker += share_pct ** 2
        mv_bn = v["market_value_vnd"] / 1e9
        adtv_bn = v["adtv_20d_bn_vnd"]
        dtl = round(mv_bn / (adtv_bn * max_part), 2) if adtv_bn > 1e-6 else None
        by_ticker.append(
            {
                "ticker": tk,
                "exchange": v["exchange"],
                "sector": v["sector"],
                "risk_tier": v["risk_tier"],
                "suggested_margin_ratio": v["suggested_margin_ratio"],
                "accounts_holding": int(v["accounts_holding"]),
                "market_value_vnd": round(v["market_value_vnd"], 2),
                "haircut_value_vnd": round(v["haircut_value_vnd"], 2),
                "attributed_loan_vnd": round(v["attributed_loan_vnd"], 2),
                "share_of_collateral_pct": round(share_pct, 2),
                "days_to_liquidate": dtl,
            }
        )
    by_ticker.sort(key=lambda r: r["market_value_vnd"], reverse=True)

    by_sector = [
        {
            "sector": sec,
            "market_value_vnd": round(v["market_value_vnd"], 2),
            "attributed_loan_vnd": round(v["attributed_loan_vnd"], 2),
            "share_of_collateral_pct": round(
                (v["market_value_vnd"] / total_equity_vnd * 100.0) if total_equity_vnd > 0 else 0.0, 2
            ),
        }
        for sec, v in sector_agg.items()
    ]
    by_sector.sort(key=lambda r: r["market_value_vnd"], reverse=True)

    by_tier = [
        {
            "tier": tier,
            "positions": int(v["positions"]),
            "market_value_vnd": round(v["market_value_vnd"], 2),
            "haircut_value_vnd": round(v["haircut_value_vnd"], 2),
            "share_of_collateral_pct": round(
                (v["market_value_vnd"] / total_equity_vnd * 100.0) if total_equity_vnd > 0 else 0.0, 2
            ),
        }
        for tier, v in tier_agg.items()
    ]

    sorted_acc_loans = sorted((a["loan_vnd"] for a in accounts_out), reverse=True)
    top1_acc_pct = round((sorted_acc_loans[0] / total_loan_vnd * 100.0) if total_loan_vnd > 0 and sorted_acc_loans else 0.0, 2)
    top5_acc_pct = round((sum(sorted_acc_loans[:5]) / total_loan_vnd * 100.0) if total_loan_vnd > 0 else 0.0, 2)
    top1_tk_pct = round(by_ticker[0]["share_of_collateral_pct"], 2) if by_ticker else 0.0
    top5_tk_pct = round(sum(r["share_of_collateral_pct"] for r in by_ticker[:5]), 2)

    # Reuse the existing stress test engine directly for the same 3 canonical scenarios
    bundle_scenarios: List[Dict[str, Any]] = bundle.get("stress_test", {}).get("scenarios", [])
    scenarios_out: List[Dict[str, Any]] = []
    if bundle_scenarios:
        for sc in bundle_scenarios[:3]:
            res = run_custom_stress_test(
                accounts=engine_accounts,
                shock_pct=float(sc["shock_pct"]),
                floor_lock_days=int(sc["floor_lock_days"]),
                target_sector=str(sc["target_sector"]),
                call_ltv=call_ltv,
                force_sell_ltv=force_sell_ltv,
                ticker_shocks_pct=sc.get("ticker_shocks_pct"),
                scenario_id=str(sc["id"]),
                name=str(sc["name"]),
                description=str(sc["description"]),
                hnx_band=hnx_band,
                price_bands=bands,
                risk_cfg=cfg,
            )
            scenarios_out.append(res)
    else:
        broad_shock = float(st_cfg.get("broad_shock_pct", -10.0))
        fl_days = int(st_cfg.get("floor_lock_scenario_days", 3))
        fl_sectors = str(st_cfg.get("floor_lock_target_sectors", "Real Estate,Financials"))
        hose_3d = round(((1.0 - float(bands.get("HOSE", 0.07))) ** fl_days - 1.0) * 100.0, 2)
        hnx_3d = round(((1.0 - hnx_band) ** fl_days - 1.0) * 100.0, 2)
        for spec in (
            ("market_shock_10", f"Broad Market {broad_shock:.0f}% (3 Sessions)", broad_shock, 0, "ALL"),
            ("re_fin_floor_lock", f"Real Estate & Financials Floor Lock ({fl_days} Sessions)", max(hose_3d, hnx_3d), fl_days, fl_sectors),
            ("severe_crash", "Severe Broad Market -30% (2-Session Floor Lock)", -30.0, 2, "ALL"),
        ):
            scenarios_out.append(
                run_custom_stress_test(
                    accounts=engine_accounts,
                    shock_pct=spec[2],
                    floor_lock_days=spec[3],
                    target_sector=spec[4],
                    call_ltv=call_ltv,
                    force_sell_ltv=force_sell_ltv,
                    scenario_id=spec[0],
                    name=spec[1],
                    hnx_band=hnx_band,
                    price_bands=bands,
                    risk_cfg=cfg,
                )
            )

    total_coll_vnd = total_equity_vnd + total_cash_vnd
    avg_ltv_pct = round((total_loan_vnd / total_coll_vnd) * 100.0, 2) if total_coll_vnd > 1e-6 else 0.0

    return {
        "as_of_date": bundle.get("meta", {}).get("as_of_date"),
        "storage_notice": "Processed in memory only; uploaded data is never written to disk, stored, or logged.",
        "summary": {
            "total_rows": len(rows),
            "total_accounts": len(accounts_out),
            "total_equity_collateral_vnd": round(total_equity_vnd, 2),
            "total_cash_vnd": round(total_cash_vnd, 2),
            "total_collateral_vnd": round(total_coll_vnd, 2),
            "total_haircut_collateral_vnd": round(total_haircut_vnd, 2),
            "total_loan_vnd": round(total_loan_vnd, 2),
            "avg_ltv_pct": avg_ltv_pct,
            "call_threshold_ltv_pct": round(call_ltv * 100.0, 1),
            "force_sell_threshold_ltv_pct": round(force_sell_ltv * 100.0, 1),
            "ok_accounts": ok_count,
            "margin_call_accounts": call_count,
            "force_sell_accounts": force_count,
            "haircut_breach_accounts": haircut_breach_count,
        },
        "concentration": {
            "top_1_ticker_pct": top1_tk_pct,
            "top_5_tickers_pct": top5_tk_pct,
            "top_1_account_loan_pct": top1_acc_pct,
            "top_5_accounts_loan_pct": top5_acc_pct,
            "hhi_ticker": round(hhi_ticker, 1),
            "by_ticker": by_ticker,
            "by_sector": by_sector,
            "by_tier": by_tier,
        },
        "scenarios": scenarios_out,
        "accounts": accounts_out,
        "left_out": {
            "accounts": len(left_out),
            "rows": rows_in_file - len(rows),
            "tickers": sorted({u["ticker"] for u in unpriced}),
        },
    }


EXPORT_COLUMNS = (
    "account_id",
    "positions_count",
    "top_ticker",
    "equity_collateral_vnd",
    "cash_vnd",
    "collateral_vnd",
    "haircut_collateral_vnd",
    "loan_vnd",
    "ltv_pct",
    "status",
    "haircut_breach",
    "excess_margin_vnd",
)
_STRING_EXPORT_COLUMNS = {"account_id", "top_ticker", "status"}


def export_book_results_csv(accounts: Sequence[Dict[str, Any]]) -> str:
    """Serialize analyzed account results to CSV in memory, rejecting any formula-injection payload."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(EXPORT_COLUMNS)
    for acc in accounts:
        row: List[Any] = []
        for col in EXPORT_COLUMNS:
            val = acc.get(col, "")
            if col in _STRING_EXPORT_COLUMNS or isinstance(val, str):
                validate_no_formula_injection(str(val), field=col)
            row.append(val)
        writer.writerow(row)
    return buf.getvalue()


def build_template_csv() -> str:
    """Return a synthetic downloadable CSV template demonstrating the expected schema."""
    rows = [
        ("account_id", "ticker", "quantity", "loan_vnd", "cash_vnd"),
        ("DEMO-0001", "HPG", 20000, 180000000, 25000000),
        ("DEMO-0001", "VCB", 5000, 90000000, 0),
        ("DEMO-0002", "FPT", 8000, 280000000, 0),
        ("DEMO-0003", "SSI", 25000, 320000000, 10000000),
        ("DEMO-0004", "SHS", 30000, 315000000, 0),
        ("DEMO-0005", "CEO", 15000, 120000000, 5000000),
        ("DEMO-0005", "NVL", 20000, 140000000, 0),
    ]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for r in rows:
        writer.writerow(r)
    return buf.getvalue()
