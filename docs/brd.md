# Business Requirements Document (BRD) — `vn-market-risk-platform`

## 1. Executive Summary
Vietnamese securities firms operating margin lending books on **HOSE (±7%)**, **HNX (±10%)**, and **UPCoM (±15%)** face acute tail risk during market drawdowns: price-band floor locks evaporate buy-side liquidity for consecutive sessions, preventing timely force-sell liquidation and exposing brokerage capital to unrecoverable loan shortfalls.

`vn-market-risk-platform` upgrades the legacy academic *HNX30 Financial Analytics Engine* into a production-style institutional **Quantitative Margin Risk Monitor, Collateral Stress Test Simulator, and Guarded Morning Market Brief** platform.

## 2. Target Users & Workflows
| Persona | Primary Need | Platform Module |
|---|---|---|
| **Margin Risk Committee / CRO** | Daily objective risk ranking (0–100) and margin ratio policy (`50% -> 0%`) across collateral tickers | Margin Risk Scorecard (`risk/scoring.py`) & Risk Alerts |
| **Credit / Brokerage Operations** | Quantify margin calls, force-sells, floor-locked collateral, and capital shortfall under crash scenarios | Margin Stress Test Engine (`risk/stress_test.py`) + `/api/stress-test` |
| **Quantitative Researcher** | Walk-forward empirical backtesting free of look-ahead bias and transaction-cost blindness | Walk-Forward Validation (`risk/validation.py`) & `portfolio_manager.py` |
| **Desk Analysts / Sales Traders** | Pre-open 07:30 ICT executive market summary with zero hallucinated numbers | Morning Brief (`brief/build_brief.py`, `brief/llm_summary.py`) |
| **Data Engineer** | Auditable Bronze -> Silver -> Gold pipeline with quarantine tables and CI guardrails | Medallion Pipeline (`databricks/`, `ingestion/`, `.github/workflows/`) |

## 3. Functional Requirements
1. **Point-in-Time Quantitative Risk Engine**:
   - Compute 6 risk/liquidity factors (`vol_20d`, `adtv_20d_inv`, `amihud_20d`, `floor_streak`, `max_drawdown_250d`, `beta_120d`) strictly from data `<= t`.
   - Externalize all weights, tier cutoffs, exchange price bands, and alert thresholds in `config/*.yml`.
   - Map composite risk scores (`0–100`) and ADTV eligibility floors (`2.5 bn VND`) into Tiers `A–E` with suggested margin ratios (`50% / 40% / 30% / 20% / 0%`).
2. **Collateral Stress Testing**:
   - Deterministic synthetic loan book (`seed=42`, `5,000` accounts, 1–5 positions/account, each position tagged with its listing exchange).
   - 3 canonical scenarios (`Broad Market -10%`, `Real Estate & Financials Floor Lock 3D`, `2022–2023 VN Market Crash Historical Replay`) plus parameterized live interactive stress testing.
3. **Walk-Forward Validation**:
   - Strictly point-in-time monthly walk-forward evaluation predicting forward 20D tail events (`drawdown <= -30%` or `>= 3` consecutive floor closes on the stock's own exchange band) against Volatility-Only and Random baselines.
   - Zero-look-ahead legacy Momentum & Low-Beta walk-forward evaluation net of 25 bps round-trip costs.
4. **Anti-Hallucination Morning Market Brief**:
   - 7-section institutional HTML email brief rendered via Jinja2 with stale-data banner support.
   - Numeric grounding guard (`verify_numeric_grounding`) rejecting any LLM summary containing unverified numbers and automatically falling back to a deterministic grounded template.

## 4. Non-Functional & Governance Requirements
- **Zero Look-Ahead Bias**: Enforced by automated pytest guardrails (`tests/test_lookahead.py`, `tests/test_legacy_walkforward.py`) on every push via GitHub Actions CI.
- **Data Quality Quarantine**: Zero-price fabrication (`GiaDongCua == 0 -> 1`) and `bfill()` leakage prohibited; invalid or band-breaching rows logged to `dq_quarantine`.
- **Transparent Data-Mode Disclosure**: every output carries `data_mode` (`ohlcv_live` on the real HOSE + HNX OHLCV dataset; `eod_close_proxy` on the legacy close-only fallback) and a `data_mode_note`; the UI shows a `LIVE OHLCV` badge only in `ohlcv_live`.
