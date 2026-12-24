"""TDD tests for Step 3: Real Loan Book Upload (`POST /api/book/analyze`, `risk/book_analyzer.py`, `[BOOK]` panel)."""
from __future__ import annotations

import logging
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def test_book_analyze_valid_csv_multipart_and_raw_and_reuses_stress_engine(caplog: pytest.LogCaptureFixture) -> None:
    from fastapi.testclient import TestClient

    import api.main as api_main
    from risk.config import load_risk_config
    from risk.stress_test import run_custom_stress_test

    bundle = api_main._load_bundle()
    sc = {r["ticker"]: r for r in bundle["scorecard"]}
    hpg = sc["HPG"]
    fpt = sc["FPT"]
    shs = sc["SHS"]

    # ACC-SAFE: HPG 10,000 sh, small loan + cash -> OK
    # ACC-CALL: FPT 5,000 sh, ~75% LTV -> MARGIN_CALL
    # ACC-FORCE: SHS 10,000 sh, ~90% LTV -> FORCE_SELL
    hpg_mv = 10_000 * hpg["close"] * 1000.0
    fpt_mv = 5_000 * fpt["close"] * 1000.0
    shs_mv = 10_000 * shs["close"] * 1000.0

    csv_text = "\n".join(
        [
            "account_id,ticker,quantity,loan_vnd,cash_vnd",
            f"ACC-SAFE,HPG,10000,{round(hpg_mv * 0.40)},50000000",
            f"ACC-CALL,FPT,5000,{round(fpt_mv * 0.75)},0",
            f"ACC-FORCE,SHS,10000,{round(shs_mv * 0.90)},",
        ]
    )

    client = TestClient(api_main.app)
    with caplog.at_level(logging.DEBUG):
        res_raw = client.post("/api/book/analyze", content=csv_text.encode("utf-8"), headers={"Content-Type": "text/csv"})
    assert res_raw.status_code == 200, res_raw.text
    # Privacy invariant: never log account IDs or CSV contents
    assert "ACC-SAFE" not in caplog.text and "ACC-FORCE" not in caplog.text

    # Also accepts multipart/form-data upload
    res_mp = client.post(
        "/api/book/analyze",
        files={"file": ("my_book.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert res_mp.status_code == 200, res_mp.text
    data = res_mp.json()
    assert data == res_raw.json()

    # Check summary & per-account metrics
    assert data["summary"]["total_accounts"] == 3
    assert data["summary"]["margin_call_accounts"] == 1
    assert data["summary"]["force_sell_accounts"] == 1
    assert data["summary"]["ok_accounts"] == 1

    by_acc = {a["account_id"]: a for a in data["accounts"]}
    assert by_acc["ACC-SAFE"]["status"] == "OK"
    assert by_acc["ACC-CALL"]["status"] == "MARGIN_CALL"
    assert by_acc["ACC-FORCE"]["status"] == "FORCE_SELL"

    # Haircut-adjusted value uses current tier margin ratio + 100% of cash
    exp_haircut_safe = hpg_mv * (hpg["suggested_margin_ratio"] / 100.0) + 50_000_000.0
    assert by_acc["ACC-SAFE"]["haircut_collateral_vnd"] == pytest.approx(exp_haircut_safe, rel=1e-4)
    assert by_acc["ACC-SAFE"]["collateral_vnd"] == pytest.approx(hpg_mv + 50_000_000.0, rel=1e-4)

    # Concentration
    conc = data["concentration"]
    assert conc["top_1_ticker_pct"] > 0 and conc["top_5_tickers_pct"] == pytest.approx(100.0, abs=0.1)
    assert len(conc["by_ticker"]) == 3 and len(conc["by_sector"]) >= 1

    # Stress scenarios: must match existing run_custom_stress_test engine identically
    assert len(data["scenarios"]) == 3
    cfg = load_risk_config()
    bands = {k: float(v) for k, v in cfg["price_bands"].items()}
    engine_accounts = [
        {
            "account_id": "ACC-SAFE",
            "positions": [{"ticker": "HPG", "sector": hpg["sector"], "exchange": hpg["exchange"], "market_value_mn_vnd": hpg_mv / 1e6}],
            "cash_mn_vnd": 50.0,
            "loan_mn_vnd": round(hpg_mv * 0.40) / 1e6,
            "collateral_mn_vnd": (hpg_mv + 50_000_000.0) / 1e6,
        },
        {
            "account_id": "ACC-CALL",
            "positions": [{"ticker": "FPT", "sector": fpt["sector"], "exchange": fpt["exchange"], "market_value_mn_vnd": fpt_mv / 1e6}],
            "cash_mn_vnd": 0.0,
            "loan_mn_vnd": round(fpt_mv * 0.75) / 1e6,
            "collateral_mn_vnd": fpt_mv / 1e6,
        },
        {
            "account_id": "ACC-FORCE",
            "positions": [{"ticker": "SHS", "sector": shs["sector"], "exchange": shs["exchange"], "market_value_mn_vnd": shs_mv / 1e6}],
            "cash_mn_vnd": 0.0,
            "loan_mn_vnd": round(shs_mv * 0.90) / 1e6,
            "collateral_mn_vnd": shs_mv / 1e6,
        },
    ]
    sc1_expected = run_custom_stress_test(
        engine_accounts,
        shock_pct=-10.0,
        floor_lock_days=0,
        target_sector="ALL",
        call_ltv=float(cfg["stress_test"]["call_ltv"]),
        force_sell_ltv=float(cfg["stress_test"]["force_sell_ltv"]),
        price_bands=bands,
        risk_cfg=cfg,
    )
    sc1_got = data["scenarios"][0]
    assert sc1_got["accounts_called"] == sc1_expected["accounts_called"]
    assert sc1_got["accounts_force_sell"] == sc1_expected["accounts_force_sell"]
    assert sc1_got["shortfall_bn_vnd"] == sc1_expected["shortfall_bn_vnd"]


def test_book_analyze_per_row_validation_errors() -> None:
    from fastapi.testclient import TestClient

    import api.main as api_main

    client = TestClient(api_main.app)
    bad_csv = "\n".join(
        [
            "account_id,ticker,quantity,loan_vnd,cash_vnd",
            "ACC-1,ZZZZ,100,1000000,0",       # row 2: unknown ticker
            "ACC-2,HPG,-50,1000000,0",        # row 3: negative quantity
            "ACC-3,HPG,100,-5,0",             # row 4: negative loan_vnd
            ",HPG,100,1000,0",                # row 5: missing account_id
            "ACC-5,HPG,100,1000,-10",         # row 6: negative cash_vnd
            "=CMD|' /C calc'!A0,HPG,100,1000,0",  # row 7: formula injection in account_id
        ]
    )
    res = client.post("/api/book/analyze", content=bad_csv.encode("utf-8"), headers={"Content-Type": "text/csv"})
    assert res.status_code == 422
    detail = res.json()["detail"]
    rows = {e["row"] for e in detail["errors"]}
    assert {2, 3, 4, 5, 6, 7} <= rows


def test_book_analyze_caps_size_and_row_count() -> None:
    from fastapi.testclient import TestClient

    import api.main as api_main
    from risk.book_analyzer import MAX_BOOK_BYTES, MAX_BOOK_ROWS

    client = TestClient(api_main.app)
    # > 5 MB -> 413
    oversize = b"account_id,ticker,quantity,loan_vnd\n" + (b"A" * (MAX_BOOK_BYTES + 1024))
    res_big = client.post("/api/book/analyze", content=oversize, headers={"Content-Type": "text/csv"})
    assert res_big.status_code == 413

    # > 20k rows (under 5 MB) -> 422
    header = "account_id,ticker,quantity,loan_vnd\n"
    line = "A1,HPG,1,1\n"
    too_many = header + line * (MAX_BOOK_ROWS + 5)
    assert len(too_many.encode("utf-8")) < MAX_BOOK_BYTES
    res_rows = client.post("/api/book/analyze", content=too_many.encode("utf-8"), headers={"Content-Type": "text/csv"})
    assert res_rows.status_code == 422
    assert "20,000" in str(res_rows.json()) or "20000" in str(res_rows.json())


def test_formula_injection_rejected_on_export_and_template_is_valid() -> None:
    from risk.book_analyzer import build_template_csv, export_book_results_csv, validate_no_formula_injection

    for bad in (
        "=SUM(A1:A10)",
        "+1+1",
        "-2+3",
        "@HYPERLINK(\"http://x\")",
        "\t=1+1",
        " =CMD()",
        "\r+1",
        "\n=1+1",
        "\x0b=1+1",
        "\xa0=1+1",
        " \tfoo",
    ):
        with pytest.raises(ValueError):
            validate_no_formula_injection(bad)

    with pytest.raises(ValueError):
        export_book_results_csv(
            [
                {
                    "account_id": "=1+1",
                    "positions_count": 1,
                    "top_ticker": "HPG",
                    "equity_collateral_vnd": 100.0,
                    "cash_vnd": 0.0,
                    "collateral_vnd": 100.0,
                    "haircut_collateral_vnd": 50.0,
                    "loan_vnd": 40.0,
                    "ltv_pct": 40.0,
                    "status": "OK",
                    "haircut_breach": False,
                    "excess_margin_vnd": 10.0,
                }
            ]
        )

    # Safe export succeeds (including negative numeric excess_margin_vnd)
    safe_csv = export_book_results_csv(
        [
            {
                "account_id": "ACC-0001",
                "positions_count": 2,
                "top_ticker": "HPG",
                "equity_collateral_vnd": 100_000_000.0,
                "cash_vnd": 0.0,
                "collateral_vnd": 100_000_000.0,
                "haircut_collateral_vnd": 50_000_000.0,
                "loan_vnd": 60_000_000.0,
                "ltv_pct": 60.0,
                "status": "OK",
                "haircut_breach": True,
                "excess_margin_vnd": -10_000_000.0,
            }
        ]
    )
    assert "ACC-0001" in safe_csv and "-10000000" in safe_csv

    # Template CSV is valid synthetic CSV
    tpl = build_template_csv()
    assert tpl.startswith("account_id,ticker,quantity,loan_vnd,cash_vnd")
    assert len(tpl.strip().splitlines()) >= 5


def test_book_panel_and_command_palette_wiring() -> None:
    book_view = REPO_ROOT / "web" / "src" / "views" / "BookUploadView.tsx"
    assert book_view.exists(), "Expected web/src/views/BookUploadView.tsx"
    src = book_view.read_text(encoding="utf-8")
    assert "not stored" in src.lower() or "never stored" in src.lower() or "never written to disk" in src.lower()
    assert "/api/book/analyze" in src or "analyzeLoanBook" in src

    palette = (REPO_ROOT / "web" / "src" / "components" / "CommandPalette.tsx").read_text(encoding="utf-8")
    assert "  BOOK: '" in palette
    nav = (REPO_ROOT / "web" / "src" / "components" / "nav.tsx").read_text(encoding="utf-8")
    assert "code: 'BOOK'" in nav
    types_ts = (REPO_ROOT / "web" / "src" / "types" / "market.ts").read_text(encoding="utf-8")
    assert "'BOOK'" in types_ts
    assert "The live API is not available here." in src


def test_book_analyze_multipart_with_preceding_form_fields() -> None:
    """Bug 3: multipart upload with non-file form fields before the CSV file part must select the file part."""
    from fastapi.testclient import TestClient

    import api.main as api_main

    csv_text = "account_id,ticker,quantity,loan_vnd,cash_vnd\nACC-1,HPG,10000,50000000,10000000\n"
    client = TestClient(api_main.app)

    res_raw = client.post("/api/book/analyze", content=csv_text.encode("utf-8"), headers={"Content-Type": "text/csv"})
    assert res_raw.status_code == 200, res_raw.text

    res_mp = client.post(
        "/api/book/analyze",
        data={"description": "Q4 margin book", "source": "desk"},
        files={"file": ("margin_book.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert res_mp.status_code == 200, res_mp.text
    assert res_mp.json() == res_raw.json()

    # Multipart with only a non-file metadata field must reject with "No CSV file part"
    res_no_file = client.post("/api/book/analyze", data={"description": "metadata only"}, files={"note": (None, "hello")})
    assert res_no_file.status_code == 422
    assert "No CSV file part" in str(res_no_file.json())


def test_export_book_results_csv_rejects_whitespace_prefixed_formula() -> None:
    """Bug 8: non-space leading whitespace before formula chars must be rejected on CSV export."""
    from risk.book_analyzer import export_book_results_csv

    for payload in ("\n=1+1", "\x0b=1+1", "\xa0=1+1"):
        with pytest.raises(ValueError):
            export_book_results_csv(
                [
                    {
                        "account_id": payload,
                        "positions_count": 1,
                        "top_ticker": "HPG",
                        "equity_collateral_vnd": 100.0,
                        "cash_vnd": 0.0,
                        "collateral_vnd": 100.0,
                        "haircut_collateral_vnd": 50.0,
                        "loan_vnd": 40.0,
                        "ltv_pct": 40.0,
                        "status": "OK",
                        "haircut_breach": False,
                        "excess_margin_vnd": 10.0,
                    }
                ]
            )


def test_an_account_with_a_stock_outside_the_scorecard_is_left_out_whole_and_named() -> None:
    """Dropping only the row would keep the loan without its collateral and invent a force-sell."""
    from fastapi.testclient import TestClient

    import api.main as api_main

    client = TestClient(api_main.app)
    head = "account_id,ticker,quantity,loan_vnd,cash_vnd"
    mixed = "\n".join([head, "ACC-1,HPG,1000,1000000,0", "ACC-2,HPG,1000,20000000,0", "ACC-2,ZZZZ,9000,1000000,0"])
    res = client.post("/api/book/analyze", content=mixed.encode(), headers={"Content-Type": "text/csv"})
    assert res.status_code == 200
    data = res.json()
    assert [a["account_id"] for a in data["accounts"]] == ["ACC-1"]
    assert data["left_out"] == {"accounts": 1, "rows": 2, "tickers": ["ZZZZ"]}
    assert data["summary"]["force_sell_accounts"] == 0

    alone = "\n".join([head, "ACC-2,HPG,1000,20000000,0", "ACC-2,ZZZZ,9000,1000000,0"])
    res = client.post("/api/book/analyze", content=alone.encode(), headers={"Content-Type": "text/csv"})
    assert res.status_code == 422
    assert "ZZZZ is not in the Scorecard" in str(res.json())

    garbage = "\n".join([head, "ACC-1,HPG,1000,1000000,0", "ACC-2,HP G!,1000,0,0"])
    res = client.post("/api/book/analyze", content=garbage.encode(), headers={"Content-Type": "text/csv"})
    assert res.status_code == 422
