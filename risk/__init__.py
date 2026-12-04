"""Core Quantitative Margin Risk Engine for vn-market-risk-platform."""

from risk.config import (
    load_alerts_config,
    load_risk_config,
    load_universe_config,
)
from risk.metrics import compute_point_in_time_metrics
from risk.scoring import compute_risk_scores, generate_alerts
from risk.loan_book import generate_synthetic_loan_book
from risk.stress_test import run_canonical_stress_tests, run_custom_stress_test
from risk.validation import run_walkforward_validation

__all__ = [
    "load_risk_config",
    "load_universe_config",
    "load_alerts_config",
    "compute_point_in_time_metrics",
    "compute_risk_scores",
    "generate_alerts",
    "generate_synthetic_loan_book",
    "run_canonical_stress_tests",
    "run_custom_stress_test",
    "run_walkforward_validation",
]
