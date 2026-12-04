"""Margin Collateral Stress Test Engine (canonical scenarios + custom interactive shocks)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Set

import numpy as np
import pandas as pd

from risk.config import load_risk_config


def _parse_target_sectors(target_sector: str | Sequence[str]) -> Optional[Set[str]]:
    """Return a normalized set of target sectors, or None when applying to ALL sectors."""
    if isinstance(target_sector, str):
        cleaned = target_sector.strip()
        if not cleaned or cleaned.upper() == "ALL":
            return None
        return {s.strip().lower() for s in cleaned.split(",") if s.strip()}
    sectors = {str(s).strip().lower() for s in target_sector if str(s).strip()}
    if not sectors or "all" in sectors:
        return None
    return sectors


def run_custom_stress_test(
    accounts: List[Dict[str, Any]],
    shock_pct: float = -15.0,
    floor_lock_days: int = 0,
    target_sector: str | Sequence[str] = "ALL",
    call_ltv: float = 0.70,
    force_sell_ltv: float = 0.85,
    ticker_shocks_pct: Optional[Dict[str, float]] = None,
    scenario_id: str = "custom",
    name: str = "Custom Stress Scenario",
    description: str = "Parameterized equity shock and floor-lock liquidity stress test.",
    hnx_band: float = 0.10,
) -> Dict[str, Any]:
    """Run a deterministic margin stress test across all accounts in `loan_book`.

    Mechanics:
    - For each position in an account:
      - If `ticker_shocks_pct` is supplied, uses that ticker's shock (%).
      - Else if the position's sector is in `target_sector` (or `ALL`):
        - Base shock = `shock_pct` (%).
        - If `floor_lock_days > 0`, applies at least `((1 - hnx_band)^floor_lock_days - 1) * 100`,
          and marks the remaining stressed collateral as **floor-locked** (illiquid during force-sell).
      - Non-targeted sectors experience 0% direct shock (unless `ticker_shocks_pct` is provided).
    - Stressed LTV = `loan / stressed_collateral`.
      - `accounts_called`: stressed LTV >= `call_ltv`.
      - `accounts_force_sell`: stressed LTV >= `force_sell_ltv` (or stressed collateral == 0).
      - `shortfall_bn_vnd`: for force-sell accounts, unrecoverable loss when loan exceeds
        liquidatable collateral (`liquid_collateral + 0.50 * locked_collateral` after floor-lock
        liquidation haircut, or `loan - stressed_collateral` when unlocked).
    """
    target_set = _parse_target_sectors(target_sector)
    floor_drop_pct = ((1.0 - hnx_band) ** max(int(floor_lock_days), 0) - 1.0) * 100.0 if floor_lock_days > 0 else 0.0

    accounts_called = 0
    accounts_force_sell = 0
    total_shortfall_mn = 0.0
    total_locked_mn = 0.0
    book_loan_mn = 0.0
    book_stressed_coll_mn = 0.0

    ticker_loan_exp: Dict[str, float] = {}
    ticker_shortfall: Dict[str, float] = {}
    ticker_accounts_hit: Dict[str, int] = {}

    for acc in accounts:
        loan_mn = float(acc["loan_mn_vnd"])
        orig_coll_mn = float(acc["collateral_mn_vnd"])
        if orig_coll_mn <= 0:
            continue

        stressed_coll_mn = 0.0
        locked_coll_mn = 0.0
        pos_details = []

        for pos in acc["positions"]:
            tk = str(pos["ticker"])
            sec = str(pos["sector"])
            mv_mn = float(pos["market_value_mn_vnd"])

            if ticker_shocks_pct is not None:
                eff_shock_pct = float(ticker_shocks_pct.get(tk, shock_pct))
                is_targeted = eff_shock_pct < 0
                is_locked = floor_lock_days > 0 and eff_shock_pct <= -18.0
            else:
                is_targeted = target_set is None or sec.lower() in target_set
                if is_targeted:
                    eff_shock_pct = min(float(shock_pct), floor_drop_pct) if floor_lock_days > 0 else float(shock_pct)
                    is_locked = floor_lock_days > 0
                else:
                    eff_shock_pct = 0.0
                    is_locked = False

            factor = max(0.0, 1.0 + eff_shock_pct / 100.0)
            stressed_mv = mv_mn * factor
            stressed_coll_mn += stressed_mv
            if is_locked:
                locked_coll_mn += stressed_mv
            pos_details.append((tk, mv_mn, stressed_mv, is_targeted))

        stressed_ltv = (loan_mn / stressed_coll_mn) if stressed_coll_mn > 1e-6 else 9.99
        book_loan_mn += loan_mn
        book_stressed_coll_mn += stressed_coll_mn
        is_called = stressed_ltv >= call_ltv
        is_force_sell = stressed_ltv >= force_sell_ltv

        if is_called:
            accounts_called += 1
        if is_force_sell:
            accounts_force_sell += 1
            total_locked_mn += locked_coll_mn
            # Recoverable proceeds under stress: liquid collateral at 97% execution, locked collateral at 65% haircut
            liquid_coll = stressed_coll_mn - locked_coll_mn
            recoverable = 0.97 * liquid_coll + 0.65 * locked_coll_mn
            acc_shortfall = max(0.0, loan_mn - recoverable)
            total_shortfall_mn += acc_shortfall

            # Attribute exposure & shortfall across account's positions proportionally
            for tk, mv_mn, _smv, _tgt in pos_details:
                weight = mv_mn / orig_coll_mn
                ticker_loan_exp[tk] = ticker_loan_exp.get(tk, 0.0) + loan_mn * weight
                ticker_shortfall[tk] = ticker_shortfall.get(tk, 0.0) + acc_shortfall * weight
                ticker_accounts_hit[tk] = ticker_accounts_hit.get(tk, 0) + 1
        elif is_called:
            for tk, mv_mn, _smv, _tgt in pos_details:
                weight = mv_mn / orig_coll_mn
                ticker_loan_exp[tk] = ticker_loan_exp.get(tk, 0.0) + loan_mn * weight
                ticker_accounts_hit[tk] = ticker_accounts_hit.get(tk, 0) + 1

    impacted = sorted(
        ticker_accounts_hit.keys(),
        key=lambda t: (ticker_shortfall.get(t, 0.0), ticker_loan_exp.get(t, 0.0)),
        reverse=True,
    )
    top_impacted = [
        {
            "ticker": tk,
            "loan_exposure_bn_vnd": round(ticker_loan_exp.get(tk, 0.0) / 1000.0, 2),
            "shortfall_bn_vnd": round(ticker_shortfall.get(tk, 0.0) / 1000.0, 2),
            "accounts_hit": int(ticker_accounts_hit.get(tk, 0)),
        }
        for tk in impacted[:8]
    ]

    target_label = target_sector if isinstance(target_sector, str) else ",".join(target_sector)
    result: Dict[str, Any] = {
        "id": scenario_id,
        "name": name,
        "description": description,
        "shock_pct": round(float(shock_pct), 2),
        "floor_lock_days": int(floor_lock_days),
        "target_sector": target_label,
        "accounts_called": int(accounts_called),
        "accounts_force_sell": int(accounts_force_sell),
        "shortfall_bn_vnd": round(total_shortfall_mn / 1000.0, 2),
        "locked_collateral_bn_vnd": round(total_locked_mn / 1000.0, 2),
        "stressed_avg_ltv_pct": (
            round(book_loan_mn / book_stressed_coll_mn * 100.0, 2) if book_stressed_coll_mn > 1e-6 else None
        ),
        "top_impacted_tickers": top_impacted,
    }
    if ticker_shocks_pct is not None:
        # Exposed so the workspace (client engine + POST /api/stress-test) can replay the exact
        # per-ticker scenario instead of approximating it with the average uniform shock.
        result["ticker_shocks_pct"] = {str(k): round(float(v), 2) for k, v in sorted(ticker_shocks_pct.items())}
    return result


def _compute_2022_crash_shocks(
    price_df: pd.DataFrame,
    benchmark_col: str = "HNXINDEX",
    window_days: int = 20,
) -> Dict[str, float]:
    """Extract each ticker's REAL worst 20-trading-day drawdown during the 2022 Vietnam crash."""
    df_2022 = price_df.loc[(price_df.index >= "2022-01-01") & (price_df.index <= "2022-12-31")]
    if df_2022.empty:
        df_2022 = price_df

    shocks: Dict[str, float] = {}
    for col in df_2022.columns:
        if col == benchmark_col:
            continue
        series = pd.to_numeric(df_2022[col], errors="coerce").dropna()
        if len(series) < 5:
            shocks[col] = -25.0
            continue
        rolling_ret = (series / series.shift(window_days) - 1.0).dropna()
        worst_20d = float(rolling_ret.min()) * 100.0 if not rolling_ret.empty else -25.0
        shocks[col] = round(float(np.clip(worst_20d, -75.0, -5.0)), 2)
    return shocks


def run_canonical_stress_tests(
    accounts: List[Dict[str, Any]],
    price_df: pd.DataFrame,
    risk_cfg: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Run the 3 canonical brokerage risk scenarios required by `docs/data_contract.md`."""
    risk_cfg = risk_cfg or load_risk_config()
    st_cfg = risk_cfg.get("stress_test", {})
    call_ltv = float(st_cfg.get("call_ltv", 0.70))
    force_sell_ltv = float(st_cfg.get("force_sell_ltv", 0.85))
    hnx_band = float(risk_cfg.get("price_bands", {}).get("HNX", 0.10))

    # Scenario 1: Broad Market -10% (3 Sessions)
    s1 = run_custom_stress_test(
        accounts=accounts,
        shock_pct=-10.0,
        floor_lock_days=0,
        target_sector="ALL",
        call_ltv=call_ltv,
        force_sell_ltv=force_sell_ltv,
        scenario_id="market_shock_10",
        name="Broad Market -10% (3 Sessions)",
        description="Uniform -10% equity drop across all HNX30 collateral over 3 liquid sessions.",
        hnx_band=hnx_band,
    )

    # Scenario 2: Real Estate & Financials Floor Lock (3 Sessions)
    floor_3d_pct = round(((1.0 - hnx_band) ** 3 - 1.0) * 100.0, 2)
    s2 = run_custom_stress_test(
        accounts=accounts,
        shock_pct=floor_3d_pct,
        floor_lock_days=3,
        target_sector="Real Estate,Financials",
        call_ltv=call_ltv,
        force_sell_ltv=force_sell_ltv,
        scenario_id="re_fin_floor_lock",
        name="Real Estate & Financials Floor Lock (3 Sessions)",
        description=(
            f"3 consecutive HNX -10% floor-limit sessions ({floor_3d_pct:.1f}%) with buyer evaporation "
            "on Real Estate & Financials collateral."
        ),
        hnx_band=hnx_band,
    )

    # Scenario 3: 2022 VN Market Crash Historical Replay (real per-ticker worst 20D shock in 2022)
    shocks_2022 = _compute_2022_crash_shocks(price_df)
    avg_2022_shock = round(float(np.mean(list(shocks_2022.values()))), 2) if shocks_2022 else -28.0
    s3 = run_custom_stress_test(
        accounts=accounts,
        shock_pct=avg_2022_shock,
        floor_lock_days=2,
        target_sector="ALL",
        call_ltv=call_ltv,
        force_sell_ltv=force_sell_ltv,
        ticker_shocks_pct=shocks_2022,
        scenario_id="vn_crash_2022",
        name="2022 VN Market Crash Historical Replay",
        description=(
            f"Historical replay applying each HNX30 ticker's actual worst 20-session drop in 2022 "
            f"(universe avg {avg_2022_shock:.1f}%) with 2-day floor-lock liquidity haircut."
        ),
        hnx_band=hnx_band,
    )

    return [s1, s2, s3]
