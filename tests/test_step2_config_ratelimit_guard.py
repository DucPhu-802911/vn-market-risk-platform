"""TDD tests for Step 2: config-driven risk constants, /api/rag/search rate limit, sign-aware numeric guard."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


# ---------------------------------------------------------------------------
# 2A. Hard-coded risk constants moved to config/risk_weights.yml
# ---------------------------------------------------------------------------
def test_stress_recovery_constants_live_in_config_and_affect_shortfall() -> None:
    from risk.config import load_risk_config
    from risk.stress_test import run_custom_stress_test

    cfg = load_risk_config()
    st = cfg["stress_test"]
    assert st["liquid_recovery_rate"] == pytest.approx(0.97)
    assert st["locked_recovery_rate"] == pytest.approx(0.65)

    # Source must not hardcode the literal 0.97 * liquid_coll + 0.65 * locked_coll_mn expression
    src = (REPO_ROOT / "risk" / "stress_test.py").read_text(encoding="utf-8")
    assert "0.97 * liquid_coll" not in src
    assert "0.65 * locked_coll_mn" not in src

    accounts = [
        {
            "account_id": "ACC-1",
            "positions": [
                {"ticker": "CEO", "sector": "Real Estate", "exchange": "HNX", "market_value_mn_vnd": 100.0},
            ],
            "loan_mn_vnd": 75.0,
            "collateral_mn_vnd": 100.0,
            "ltv_pct": 75.0,
        }
    ]
    res_default = run_custom_stress_test(
        accounts, shock_pct=-20.0, floor_lock_days=3, target_sector="Real Estate", risk_cfg=cfg
    )
    cfg_harsher = copy.deepcopy(cfg)
    cfg_harsher["stress_test"]["locked_recovery_rate"] = 0.40
    res_harsher = run_custom_stress_test(
        accounts, shock_pct=-20.0, floor_lock_days=3, target_sector="Real Estate", risk_cfg=cfg_harsher
    )
    assert res_harsher["shortfall_bn_vnd"] > res_default["shortfall_bn_vnd"]


def test_default_config_preserves_canonical_stress_results() -> None:
    """Moving constants to YAML must produce identical canonical stress test results."""
    from risk.config import load_risk_config
    from risk.loan_book import generate_synthetic_loan_book
    from risk.metrics import INDEX_TICKERS, load_ohlcv_long, ohlcv_to_wide
    from risk.stress_test import run_canonical_stress_tests
    from risk.validation import build_clean_adj_levels

    bundle_path = REPO_ROOT / "web" / "public" / "data" / "dashboard_bundle.json"
    ohlcv_path = REPO_ROOT / "data" / "vn_market_ohlcv.csv.gz"
    if not bundle_path.exists() or not ohlcv_path.exists():
        pytest.skip("Requires built bundle and ohlcv dataset")

    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    cfg = load_risk_config()
    book = generate_synthetic_loan_book(bundle["scorecard"], risk_cfg=cfg)
    assert book["book_summary"]["liquid_recovery_rate"] == pytest.approx(0.97)
    assert book["book_summary"]["locked_recovery_rate"] == pytest.approx(0.65)

    ohlcv_long = load_ohlcv_long(ohlcv_path)
    adj_wide = ohlcv_to_wide(ohlcv_long, "adj_close")
    stock_cols = sorted(c for c in adj_wide.columns if c not in INDEX_TICKERS)
    clean_levels = build_clean_adj_levels(adj_wide[stock_cols], float(cfg.get("return_outlier_abs", 0.155)))
    exch = {str(r["ticker"]): str(r["exchange"]) for r in bundle["scorecard"]}

    scenarios = run_canonical_stress_tests(
        book["accounts"], clean_levels, risk_cfg=cfg, exchange_by_ticker=exch, universe_label="VN100 (HOSE + HNX)"
    )
    for got, exp in zip(scenarios, bundle["stress_test"]["scenarios"]):
        for key in ("accounts_called", "accounts_force_sell", "shortfall_bn_vnd", "locked_collateral_bn_vnd", "stressed_avg_ltv_pct"):
            assert got[key] == exp[key], f"{exp['id']}.{key}: {got[key]} != {exp[key]}"


# ---------------------------------------------------------------------------
# 2B. Rate limit on /api/rag/search
# ---------------------------------------------------------------------------
def test_rag_search_is_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    import api.main as api_main

    client = TestClient(api_main.app)
    monkeypatch.setattr(api_main, "_chat_limiter", api_main._RateLimiter(0))
    res = client.get("/api/rag/search", params={"q": "biên độ dao động giá HNX", "k": 3, "mode": "bm25"})
    assert res.status_code == 429


# ---------------------------------------------------------------------------
# 2C. Sign-aware anti-hallucination numeric guard (EN + Vietnamese)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "VN-Index +2.1% today.",
        "VN-Index rose 2.1% today.",
        "VN-Index gained 2.1%.",
        "VN-Index tăng 2.1%.",
        "VN-Index tăng mạnh 2.1%.",
        "VN-Index tăng nhẹ 2.1%.",
        "VN-Index tang 2.1%.",
        "VN-Index tăng -2.1%.",  # contradictory sign vs Vietnamese wording
        "VN-Index rose -2.1%.",  # contradictory sign vs English wording
    ],
)
def test_numeric_guard_rejects_positive_flip_when_fact_is_negative(text: str) -> None:
    from brief.llm_summary import verify_numeric_grounding

    ok, _checked, rejected = verify_numeric_grounding(text, [-2.1])
    assert ok is False, f"Expected sign flip to be rejected: {text!r}"
    assert rejected, f"Expected rejected tokens for: {text!r}"


@pytest.mark.parametrize(
    "text",
    [
        "VN-Index -2.1% today.",
        "VN-Index fell 2.1% today.",
        "VN-Index declined 2.1%.",
        "VN-Index giảm 2.1%.",
        "VN-Index giảm mạnh 2.1%.",
        "VN-Index giảm sâu 2.1%.",
        "VN-Index giam 2.1%.",
        "VN-Index giảm +2.1%.",  # contradictory sign vs Vietnamese wording
        "VN-Index fell +2.1%.",  # contradictory sign vs English wording
    ],
)
def test_numeric_guard_rejects_negative_flip_when_fact_is_positive(text: str) -> None:
    from brief.llm_summary import verify_numeric_grounding

    ok, _checked, rejected = verify_numeric_grounding(text, [2.1])
    assert ok is False, f"Expected sign flip to be rejected: {text!r}"
    assert rejected, f"Expected rejected tokens for: {text!r}"


@pytest.mark.parametrize(
    ("text", "allowed"),
    [
        ("VN-Index -2.1% today.", [-2.1]),
        ("VN-Index declined -2.1% to 1250.5.", [-2.1, 1250.5]),
        ("VN-Index declined 2.1% to 1250.5.", [-2.1, 1250.5]),
        ("VN-Index giảm 2.1% xuống 1250.5 điểm.", [-2.1, 1250.5]),
        ("VN-Index giảm mạnh 2.1% còn 1250.5.", [-2.1, 1250.5]),
        ("VN-Index giam 2.1%.", [-2.1]),
        ("VN-Index +2.1% today.", [2.1]),
        ("VN-Index tăng 2.1% lên 1250.5 điểm.", [2.1, 1250.5]),
        ("VN-Index tăng nhẹ 2.1%.", [2.1]),
        ("VN-Index tang 2.1%.", [2.1]),
        ("Công ty giảm tỷ lệ ký quỹ từ 50% xuống 40%.", [50, 40]),
    ],
)
def test_numeric_guard_accepts_matching_signed_and_vietnamese_wording(
    text: str, allowed: list[float]
) -> None:
    from brief.llm_summary import verify_numeric_grounding

    ok, _checked, rejected = verify_numeric_grounding(text, allowed)
    assert ok is True, f"False rejection on {text!r}: rejected={rejected}"


def test_extract_numeric_tokens_preserves_negative_sign_from_json() -> None:
    from brief.llm_summary import extract_numeric_tokens, verify_numeric_grounding

    allowed = extract_numeric_tokens('{"change_1d_pct":-2.1,"close":1250.5}')
    assert "-2.1" in allowed
    assert verify_numeric_grounding("VN-Index tăng 2.1%.", allowed)[0] is False
    assert verify_numeric_grounding("VN-Index giảm 2.1%.", allowed)[0] is True


def test_numeric_guard_preserves_sign_on_large_unformatted_negatives() -> None:
    """Bug 1: unformatted negative numbers with >=4 integer digits must keep their minus sign."""
    from brief.llm_summary import extract_numeric_tokens, verify_numeric_grounding

    assert extract_numeric_tokens("Move -1250.5 pts and −10000.") == ["-1250.5", "-10000"]
    allowed_from_json = extract_numeric_tokens('{"val": -1250.5}')
    assert allowed_from_json == ["-1250.5"]
    assert verify_numeric_grounding("Index rose 1250.5.", allowed_from_json)[0] is False
    assert verify_numeric_grounding("Index -1250.5.", [-1250.5])[0] is True


@pytest.mark.parametrize(
    ("text", "allowed"),
    [
        ("Estimated shortfall of 257.77B VND.", [257.77]),
        ("collateral shortfall 257.77B VND.", [257.77]),
        ("Estimated loss of 257.77B VND.", [257.77]),
        ("Max drawdown of 25.4%.", [25.4]),
        ("Thua lỗ 257.77 tỷ và lỗ 12.5 tỷ.", [257.77, 12.5]),
        ("VN-Index closed at 1250.5 below resistance 1300.", [1250.5, 1300]),
        ("Giá 24.5 dưới mốc 25.0.", [24.5, 25.0]),
    ],
)
def test_numeric_guard_does_not_flip_noun_magnitudes_or_price_levels(
    text: str, allowed: list[float]
) -> None:
    """Bug 2: noun magnitudes (shortfall/loss/drawdown/thua lỗ/lỗ) and level comparisons ('below'/'dưới') must not sign-flip."""
    from brief.llm_summary import verify_numeric_grounding

    ok, _checked, rejected = verify_numeric_grounding(text, allowed)
    assert ok is True, f"False rejection on {text!r}: rejected={rejected}"


@pytest.mark.parametrize("source", ["± 10% so với giá tham chiếu", "±10%", "+/-10%", "+/- 10%", "+/\u221210%"])
@pytest.mark.parametrize("answer", ["HNX: +/-10%.", "HNX: +/- 10%.", "HNX: ±10%.", "HNX: 10%."])
def test_plus_minus_band_is_not_a_negative_number(source: str, answer: str) -> None:
    from brief.llm_summary import extract_numeric_tokens, verify_numeric_grounding

    allowed = extract_numeric_tokens(source)
    assert allowed == ["10"]
    assert verify_numeric_grounding(answer, allowed)[0] is True
    assert verify_numeric_grounding("HNX: -10%.", allowed)[0] is False
    assert verify_numeric_grounding("HNX: +/-9%.", allowed)[0] is False


@pytest.mark.parametrize("chg, words", [(-0.86, "declined 0.86%"), (0.5, "advanced 0.50%")])
def test_the_brief_states_the_direction_once_and_still_passes_its_own_guard(chg: float, words: str) -> None:
    from brief.llm_summary import _build_deterministic_summary, verify_numeric_grounding

    data = {"indices_summary": [{"code": "VNINDEX", "close": 1605.59, "change_pct": chg}], "breadth": {}, "risk_alerts": []}
    text = _build_deterministic_summary(data)
    assert words in text
    assert verify_numeric_grounding(text, [chg, 1605.59, 0])[0]
    assert not verify_numeric_grounding(text, [-chg, 1605.59, 0])[0]
