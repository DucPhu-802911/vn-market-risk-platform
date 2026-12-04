# Shared Data Contract: `web/public/data/dashboard_bundle.json`

Both `scripts/build_dashboard_data.py` (producer) and `web/src/types/market.ts` (consumer) MUST adhere strictly to this JSON schema.

```json
{
  "meta": {
    "as_of_date": "2025-11-21",
    "generated_at": "2026-12-04T15:40:00Z",
    "universe_name": "HNX30 (HOSE/HNX Pipeline Ready)",
    "total_tickers": 30,
    "date_range": { "start": "2020-01-02", "end": "2025-11-21", "trading_days": 1467 },
    "data_mode": "eod_close_proxy",
    "data_mode_note": "Computed from real historical EOD adjusted close prices (hnx30_daily_prices.csv, 2020-01-02 to 2025-11-21). Liquidity (ADTV/Amihud) uses deterministic proxy estimates until live OHLCV ingestion backfill runs.",
    "is_stale": false,
    "weights": {
      "vol_20d": 0.20,
      "adtv_20d_inv": 0.25,
      "amihud_20d": 0.15,
      "floor_streak": 0.20,
      "max_drawdown_250d": 0.10,
      "beta_120d": 0.10
    }
  },
  "market_overview": {
    "indices": [
      {
        "code": "HNXINDEX",
        "name": "HNX-Index",
        "close": 225.4,
        "change_1d_pct": -0.82,
        "change_5d_pct": -1.45,
        "change_1m_pct": 2.10,
        "change_ytd_pct": 8.40
      },
      {
        "code": "HNX30_EW",
        "name": "HNX30 Equal-Wt",
        "close": 148.2,
        "change_1d_pct": -0.64,
        "change_5d_pct": -1.10,
        "change_1m_pct": 1.85,
        "change_ytd_pct": 11.20
      }
    ],
    "breadth": {
      "advances": 11,
      "declines": 17,
      "unchanged": 2,
      "ceiling_count": 0,
      "floor_count": 1,
      "avg_risk_score": 49.8,
      "high_risk_count": 5,
      "tier_counts": { "A": 10, "B": 9, "C": 6, "D": 3, "E": 2 }
    }
  },
  "sectors": [
    {
      "sector": "Financials",
      "ticker_count": 4,
      "change_1d_pct": -1.12,
      "change_5d_pct": -2.40,
      "change_1m_pct": 3.15,
      "avg_risk_score": 62.4,
      "avg_vol_20d": 38.5,
      "avg_margin_ratio": 35.0,
      "top_risk_ticker": "SHS"
    }
  ],
  "factor_heatmap": {
    "rows": ["Low Vol", "Mid Vol", "High Vol"],
    "cols": ["High Liq", "Mid Liq", "Low Liq"],
    "cells": [
      {
        "row": "Low Vol",
        "col": "High Liq",
        "count": 4,
        "avg_change_1d_pct": 0.42,
        "avg_risk_score": 28.4,
        "tickers": ["PVI", "NTP"]
      }
    ]
  },
  "scorecard": [
    {
      "ticker": "SHS",
      "company_name": "Saigon - Hanoi Securities JSC",
      "exchange": "HNX",
      "sector": "Financials",
      "close": 15.2,
      "change_1d_pct": -2.56,
      "change_5d_pct": -6.17,
      "change_1m_pct": -4.20,
      "vol_20d": 42.3,
      "vol_60d": 39.1,
      "beta_120d": 1.48,
      "adtv_20d_bn_vnd": 118.4,
      "amihud_20d": 0.0412,
      "days_to_liquidate": 1.85,
      "max_drawdown_250d": -31.4,
      "floor_streak": 0,
      "floor_days_60d": 2,
      "is_floor_close": false,
      "is_ceiling_close": false,
      "risk_score": 76.8,
      "prev_risk_score_5d": 64.2,
      "score_change_5d": 12.6,
      "risk_tier": "D",
      "prev_tier_5d": "C",
      "suggested_margin_ratio": 20,
      "reasons": ["High 20D Volatility (Pct 89)", "High Beta 1.48 (Pct 93)", "Floor Days 60D: 2"],
      "pct_ranks": {
        "vol_20d": 89.0,
        "adtv_20d_inv": 20.0,
        "amihud_20d": 54.0,
        "floor_streak": 78.0,
        "max_drawdown_250d": 84.0,
        "beta_120d": 93.0
      }
    }
  ],
  "alerts": [
    {
      "id": "ALRT-20251121-SHS-01",
      "date": "2025-11-21",
      "ticker": "SHS",
      "sector": "Financials",
      "alert_type": "TIER_DOWNGRADE",
      "severity": "HIGH",
      "title": "SHS downgraded C -> D (Margin cut 30% -> 20%)",
      "value": 76.8,
      "threshold": 75.0,
      "metric_label": "Risk Score"
    }
  ],
  "price_series": {
    "HNXINDEX": [
      { "time": "2020-01-02", "value": 102.34 }
    ],
    "SHS": [
      { "time": "2020-01-02", "value": 4.21 }
    ]
  },
  "ticker_risk_history": {
    "SHS": [
      { "time": "2024-11-22", "risk_score": 61.2, "drawdown_pct": -14.2, "vol_20d": 35.1 }
    ]
  },
  "stress_test": {
    "book_summary": {
      "seed": 42,
      "total_accounts": 2000,
      "total_positions": 5984,
      "total_collateral_bn_vnd": 1850.4,
      "total_loan_bn_vnd": 692.8,
      "avg_ltv_pct": 37.4,
      "call_threshold_ltv_pct": 70.0,
      "force_sell_threshold_ltv_pct": 85.0
    },
    "scenarios": [
      {
        "id": "market_shock_10",
        "name": "Broad Market -10% (3 Sessions)",
        "description": "Uniform -10% equity drop across all HNX30 collateral over 3 sessions.",
        "shock_pct": -10.0,
        "floor_lock_days": 0,
        "target_sector": "ALL",
        "accounts_called": 142,
        "accounts_force_sell": 28,
        "shortfall_bn_vnd": 4.12,
        "locked_collateral_bn_vnd": 0.0,
        "stressed_avg_ltv_pct": 50.98,
        "top_impacted_tickers": [
          { "ticker": "SHS", "loan_exposure_bn_vnd": 48.2, "shortfall_bn_vnd": 1.15, "accounts_hit": 34 }
        ]
      }
    ],
    "loan_book_by_ticker": [
      {
        "ticker": "SHS",
        "sector": "Financials",
        "risk_tier": "D",
        "accounts_holding": 215,
        "collateral_bn_vnd": 92.5,
        "loan_bn_vnd": 38.4,
        "avg_ltv_pct": 41.5,
        "adtv_20d_bn_vnd": 118.4,
        "ltv_distribution": [0.25, 0.35, 0.45, 0.55, 0.65]
      }
    ],
    "account_sample": [
      {
        "account_id": "ACC-0001",
        "positions": [
          { "ticker": "SHS", "sector": "Financials", "market_value_mn_vnd": 420.0 }
        ],
        "loan_mn_vnd": 210.0,
        "collateral_mn_vnd": 420.0,
        "ltv_pct": 50.0
      }
    ]
  },
  "validation": {
    "methodology": {
      "horizon_days": 20,
      "bad_event_rule": "Forward 20D drawdown <= -30% OR >= 3 consecutive floor-limit closes (daily return <= -9.5% on HNX)",
      "top_k_pct": 10,
      "rebalance_freq": "Monthly Walk-Forward (strictly point-in-time <= t)",
      "evaluation_periods": 60,
      "total_stock_months": 1800,
      "total_bad_events": 94
    },
    "summary": [
      {
        "model": "Margin Risk Scorecard (6-Factor)",
        "precision_at_k_pct": 18.4,
        "recall_pct": 29.8,
        "lift_vs_random": 3.52,
        "bad_events_caught": 28,
        "flagged_count": 152
      },
      {
        "model": "Baseline 1: Volatility-Only (20D)",
        "precision_at_k_pct": 14.1,
        "recall_pct": 22.3,
        "lift_vs_random": 2.70,
        "bad_events_caught": 21,
        "flagged_count": 149
      },
      {
        "model": "Baseline 2: Random Selection (Top 10%)",
        "precision_at_k_pct": 5.2,
        "recall_pct": 10.0,
        "lift_vs_random": 1.0,
        "bad_events_caught": 9,
        "flagged_count": 180
      }
    ],
    "monthly_series": [
      {
        "time": "2021-01-29",
        "scorecard_precision": 33.3,
        "vol_precision": 0.0,
        "bad_event_rate": 6.7
      }
    ],
    "legacy_walkforward": {
      "transaction_cost_bps": 25,
      "strategies": [
        { "name": "Walk-Forward Momentum (12M, net)", "cagr_pct": 12.4, "sharpe": 0.72, "max_drawdown_pct": -38.1 },
        { "name": "Walk-Forward Low-Beta (net)", "cagr_pct": 9.8, "sharpe": 0.68, "max_drawdown_pct": -29.4 },
        { "name": "HNX-Index Benchmark", "cagr_pct": 14.1, "sharpe": 0.64, "max_drawdown_pct": -61.2 }
      ]
    }
  },
  "briefs": [
    {
      "date": "2025-11-21",
      "generated_at": "2025-11-22T07:30:00+07:00",
      "status": "FRESH",
      "headline": "HNX-Index -0.82% | Breadth 11/17 | 3 New Risk Alerts",
      "indices_summary": [
        { "code": "HNXINDEX", "close": 225.4, "change_pct": -0.82 }
      ],
      "breadth": { "advances": 11, "declines": 17, "unchanged": 2, "ceiling": 0, "floor": 1 },
      "top_sectors": [{ "sector": "Energy", "change_pct": 1.24 }],
      "bottom_sectors": [{ "sector": "Real Estate", "change_pct": -2.18 }],
      "top_turnover": [{ "ticker": "SHS", "value_bn_vnd": 142.5, "change_pct": -2.56 }],
      "unusual_signals": [
        { "ticker": "CEO", "signal": "52W_LOW_APPROACH", "detail": "Within 3.2% of 52W low; Vol 20D 48.2%" }
      ],
      "risk_alerts": [
        { "ticker": "SHS", "alert_type": "TIER_DOWNGRADE", "detail": "Downgraded C -> D (Score 76.8)" }
      ],
      "guarded_summary": {
        "text": "HNX-Index declined -0.82% to 225.40 with negative breadth (11 advancers vs 17 decliners)...",
        "guard_passed": true,
        "checked_numbers": ["0.82", "225.40", "11", "17"],
        "rejected_numbers": []
      },
      "html": "<!doctype html>..."
    }
  ],
  "pipeline": {
    "runs": [
      {
        "run_id": "run-20251121-1630",
        "date": "2025-11-21",
        "step": "gold_build",
        "rows_in": 44010,
        "rows_out": 43998,
        "rows_quarantined": 12,
        "duration_s": 3.42,
        "status": "SUCCESS"
      }
    ],
    "quarantine_sample": [
      {
        "source_table": "silver.fact_price_daily",
        "key": "L14|2022-05-12",
        "check_name": "price_band_breach",
        "observed_value": "-10.42%",
        "run_date": "2025-11-21"
      }
    ],
    "summary": {
      "success_rate_pct": 100.0,
      "avg_duration_s": 3.18,
      "total_rows_processed": 44010,
      "total_quarantined": 12
    }
  }
}
```
