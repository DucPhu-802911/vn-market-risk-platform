"""Deterministic synthetic Vietnam brokerage margin loan book generator."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from risk.config import load_risk_config


def generate_synthetic_loan_book(
    scorecard: List[Dict[str, Any]],
    risk_cfg: Optional[Dict[str, Any]] = None,
    seed: Optional[int] = None,
    num_accounts: Optional[int] = None,
) -> Dict[str, Any]:
    """Generate a deterministic synthetic margin loan book across active scorecard tickers.

    Accounts hold 1-5 stocks drawn from margin-eligible tiers (A-D by default; weights in
    `stress_test.tier_allocation_weights`) and tilted toward liquidity (`ADTV ** adtv_allocation_exponent`).
    Every position carries its listing `exchange` (HOSE/HNX) so stress scenarios can apply exchange-
    specific floor-limit bands. All quantities are strictly reproducible for a given `seed` and `scorecard`.
    """
    risk_cfg = risk_cfg or load_risk_config()
    st_cfg = risk_cfg.get("stress_test", {})
    seed_val = int(seed if seed is not None else st_cfg.get("seed", 42))
    n_accounts = int(num_accounts if num_accounts is not None else st_cfg.get("num_accounts", 5000))
    min_stocks = int(st_cfg.get("min_stocks_per_account", 1))
    max_stocks = int(st_cfg.get("max_stocks_per_account", 5))
    call_ltv = float(st_cfg.get("call_ltv", 0.70))
    force_sell_ltv = float(st_cfg.get("force_sell_ltv", 0.85))
    sample_size = int(st_cfg.get("account_sample_size", 400))
    price_bands = {k: float(v) for k, v in risk_cfg.get("price_bands", {"HOSE": 0.07, "HNX": 0.10}).items()}

    rng = np.random.default_rng(seed_val)

    # Weight ticker selection toward margin-eligible tiers (A-D) and higher ADTV (config-driven)
    tier_weight = {
        str(k): float(v)
        for k, v in (st_cfg.get("tier_allocation_weights") or {"A": 2.6, "B": 2.2, "C": 1.6, "D": 1.1, "E": 0.0}).items()
    }
    adtv_exp = float(st_cfg.get("adtv_allocation_exponent", 0.4))
    raw_weights = np.array(
        [
            0.0
            if row.get("regulatory_ineligible")  # officially non-marginable: never pledged
            else tier_weight.get(str(row["risk_tier"]), 1.0) * max(float(row["adtv_20d_bn_vnd"]), 0.5) ** adtv_exp
            for row in scorecard
        ],
        dtype=float,
    )
    if raw_weights.sum() <= 0:  # degenerate (e.g. every ticker in tier E): fall back to liquidity only
        raw_weights = np.array([max(float(r["adtv_20d_bn_vnd"]), 0.5) ** adtv_exp for r in scorecard], dtype=float)
    probs = raw_weights / raw_weights.sum()
    n_tickers = len(scorecard)
    max_k = min(max_stocks, n_tickers, int((probs > 0).sum()))

    accounts: List[Dict[str, Any]] = []
    ticker_acc_count: Dict[str, int] = {r["ticker"]: 0 for r in scorecard}
    ticker_coll_mn: Dict[str, float] = {r["ticker"]: 0.0 for r in scorecard}
    ticker_loan_mn: Dict[str, float] = {r["ticker"]: 0.0 for r in scorecard}
    ticker_ltvs: Dict[str, List[float]] = {r["ticker"]: [] for r in scorecard}

    total_positions = 0
    positions_by_exchange: Dict[str, int] = {}
    total_collateral_mn = 0.0
    total_loan_mn = 0.0

    for i in range(n_accounts):
        k = int(rng.integers(min_stocks, max_k + 1))
        chosen_idx = rng.choice(n_tickers, size=k, replace=False, p=probs)

        # Realistic Vietnam brokerage retail/HNW collateral per account (150M - 3,500M VND)
        total_val_mn = float(np.clip(rng.lognormal(mean=6.4, sigma=0.75), 150.0, 3500.0))
        alloc = rng.dirichlet(np.ones(k) * 1.4)

        positions: List[Dict[str, Any]] = []
        weighted_margin_cap = 0.0
        for idx_pos, w in zip(chosen_idx, alloc):
            row = scorecard[int(idx_pos)]
            mv_mn = round(total_val_mn * float(w), 2)
            positions.append(
                {
                    "ticker": str(row["ticker"]),
                    "sector": str(row["sector"]),
                    "exchange": str(row.get("exchange", "HNX")),
                    "market_value_mn_vnd": mv_mn,
                }
            )
            # Base borrowing capacity on brokerage margin policy (allow slightly higher legacy loans)
            eff_cap = max(float(row["suggested_margin_ratio"]) / 100.0, 0.20)
            weighted_margin_cap += float(w) * eff_cap

        coll_mn = round(sum(p["market_value_mn_vnd"] for p in positions), 2)
        # Realistic Vietnam brokerage LTV mixture:
        # 68% core conservative/moderate accounts (25-54% LTV) + 32% leveraged margin tail (55-69% LTV)
        if float(rng.random()) < 0.32:
            ltv_draw = float(np.clip(rng.uniform(0.55, 0.695), 0.55, 0.695))
            target_ltv = float(np.clip(0.85 * ltv_draw + 0.15 * (weighted_margin_cap + 0.22), 0.52, 0.695))
        else:
            ltv_draw = float(np.clip(rng.beta(a=3.6, b=4.2) * 0.72, 0.18, 0.58))
            target_ltv = float(np.clip(0.70 * ltv_draw + 0.30 * (weighted_margin_cap + 0.10), 0.18, 0.58))
        loan_mn = round(coll_mn * target_ltv, 2)
        ltv_pct = round((loan_mn / coll_mn) * 100.0, 2) if coll_mn > 0 else 0.0

        accounts.append(
            {
                "account_id": f"ACC-{i + 1:04d}",
                "positions": positions,
                "loan_mn_vnd": loan_mn,
                "collateral_mn_vnd": coll_mn,
                "ltv_pct": ltv_pct,
            }
        )

        total_positions += len(positions)
        for p in positions:
            positions_by_exchange[p["exchange"]] = positions_by_exchange.get(p["exchange"], 0) + 1
        total_collateral_mn += coll_mn
        total_loan_mn += loan_mn

        for p in positions:
            tk = p["ticker"]
            share = p["market_value_mn_vnd"] / coll_mn if coll_mn > 0 else 0.0
            ticker_acc_count[tk] += 1
            ticker_coll_mn[tk] += p["market_value_mn_vnd"]
            ticker_loan_mn[tk] += loan_mn * share
            ticker_ltvs[tk].append(ltv_pct / 100.0)

    avg_ltv_pct = round((total_loan_mn / total_collateral_mn) * 100.0, 2) if total_collateral_mn > 0 else 0.0

    loan_book_by_ticker: List[Dict[str, Any]] = []
    for row in scorecard:
        tk = str(row["ticker"])
        c_bn = ticker_coll_mn[tk] / 1000.0
        l_bn = ticker_loan_mn[tk] / 1000.0
        ltvs = ticker_ltvs[tk]
        if ltvs:
            quantiles = [round(float(q), 3) for q in np.quantile(ltvs, [0.1, 0.3, 0.5, 0.7, 0.9])]
        else:
            quantiles = [0.0, 0.0, 0.0, 0.0, 0.0]

        loan_book_by_ticker.append(
            {
                "ticker": tk,
                "sector": str(row["sector"]),
                "exchange": str(row.get("exchange", "HNX")),
                "risk_tier": str(row["risk_tier"]),
                **{k: row[k] for k in ("trading_status", "last_trade_date") if k in row},
                "accounts_holding": int(ticker_acc_count[tk]),
                "collateral_bn_vnd": round(c_bn, 2),
                "loan_bn_vnd": round(l_bn, 2),
                "avg_ltv_pct": round((l_bn / c_bn) * 100.0, 2) if c_bn > 0 else 0.0,
                "adtv_20d_bn_vnd": round(float(row["adtv_20d_bn_vnd"]), 2),
                "ltv_distribution": quantiles,
            }
        )

    loan_book_by_ticker.sort(key=lambda r: r["loan_bn_vnd"], reverse=True)

    # Deterministic stratified sample across accounts for client-side interactive stress slider
    step = max(1, n_accounts // min(sample_size, n_accounts))
    account_sample = accounts[::step][:sample_size]

    book_summary = {
        "seed": seed_val,
        "total_accounts": n_accounts,
        "total_positions": total_positions,
        "total_collateral_bn_vnd": round(total_collateral_mn / 1000.0, 2),
        "total_loan_bn_vnd": round(total_loan_mn / 1000.0, 2),
        "avg_ltv_pct": avg_ltv_pct,
        "call_threshold_ltv_pct": round(call_ltv * 100.0, 1),
        "force_sell_threshold_ltv_pct": round(force_sell_ltv * 100.0, 1),
        "liquid_recovery_rate": float(st_cfg.get("liquid_recovery_rate", 0.97)),
        "locked_recovery_rate": float(st_cfg.get("locked_recovery_rate", 0.65)),
        # Floor-lock depth per session, from config (the client stress engine mirrors the server formula).
        "hnx_price_band_pct": round(price_bands.get("HNX", 0.10) * 100.0, 2),
        "hose_price_band_pct": round(price_bands.get("HOSE", 0.07) * 100.0, 2),
        "price_bands_pct": {k: round(v * 100.0, 2) for k, v in sorted(price_bands.items())},
        "positions_by_exchange": positions_by_exchange,
        "account_sample_size": len(account_sample),
    }

    return {
        "accounts": accounts,
        "book_summary": book_summary,
        "loan_book_by_ticker": loan_book_by_ticker,
        "account_sample": account_sample,
    }
