"""Regression: month-end resampling must work on both pandas < 2.2 (Databricks Serverless) and >= 2.2."""
from pathlib import Path

import pandas as pd

from utils import MONTH_END_FREQ

ROOT = Path(__file__).resolve().parents[1]


def test_month_end_freq_is_valid_for_installed_pandas():
    idx = pd.date_range("2024-01-01", "2024-03-31", freq="D")
    out = pd.Series(range(len(idx)), index=idx).resample(MONTH_END_FREQ).last()
    assert [d.strftime("%Y-%m-%d") for d in out.index] == ["2024-01-31", "2024-02-29", "2024-03-31"]


def test_no_hardcoded_pandas22_month_end_alias_in_databricks_path():
    """Live Serverless run 518045009423086 failed with `Invalid frequency: ME`; keep the alias centralized."""
    for rel in ["databricks/silver_transform.py", "risk/validation.py"]:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert 'resample("ME")' not in src and "resample('ME')" not in src, rel
