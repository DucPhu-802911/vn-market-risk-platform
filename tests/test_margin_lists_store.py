"""Tests for Task 1: Point-in-time non-marginable list store and classification helper."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import sys

import pandas as pd
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ingestion.margin_lists.store import (
    MARGIN_LIST_COLUMNS,
    VALID_LIST_TYPES,
    VALID_PARSE_METHODS,
    classify_notice,
    ineligible_at,
    load_lists,
    save_lists,
)


def _make_row(
    announce_date: str,
    ticker: str,
    list_type: str = "full_list",
    exchange: str = "HNX",
    effective_date: str | None = None,
    reason_code: str = "warning",
    reason_text: str = "Chứng khoán thuộc diện bị cảnh báo.",
    source_url: str = "https://owa.hnx.vn/ftp/sample.xlsx",
    fetched_at: str = "2026-12-12T04:00:00Z",
    parse_method: str = "xlsx",
) -> dict[str, str]:
    return {
        "announce_date": announce_date,
        "effective_date": effective_date or announce_date,
        "exchange": exchange,
        "ticker": ticker,
        "list_type": list_type,
        "reason_code": reason_code,
        "reason_text": reason_text,
        "source_url": source_url,
        "fetched_at": fetched_at,
        "parse_method": parse_method,
    }


def test_ineligible_at_ignores_future_announcements() -> None:
    """A list announced on 2026-04-03 must NOT be visible on 2026-04-02 (even if effective_date is 2026-04-02)."""
    df = pd.DataFrame(
        [
            _make_row("2026-01-09", "AAA", "full_list", exchange="HOSE", effective_date="2026-01-09"),
            _make_row("2026-01-09", "BBB", "full_list", exchange="HOSE", effective_date="2026-01-09"),
            # Announced 2026-04-03, effective_date 2026-04-02 (as seen on HOSE PDFs):
            _make_row("2026-04-03", "CCC", "full_list", exchange="HOSE", effective_date="2026-04-02"),
            _make_row("2026-04-03", "DDD", "full_list", exchange="HOSE", effective_date="2026-04-02"),
        ]
    )

    assert ineligible_at(df, date(2026, 1, 8), exchange="HOSE") == set()
    assert ineligible_at(df, date(2026, 4, 2), exchange="HOSE") == {"AAA", "BBB"}
    assert ineligible_at(df, date(2026, 4, 3), exchange="HOSE") == {"CCC", "DDD"}


def test_additions_and_removals_apply_in_order() -> None:
    """Latest full_list <= as_of is the base; subsequent additions/removals apply chronologically."""
    df = pd.DataFrame(
        [
            _make_row("2026-01-09", "AAA", "full_list", exchange="HNX"),
            _make_row("2026-01-09", "BBB", "full_list", exchange="HNX"),
            _make_row("2026-01-09", "CCC", "full_list", exchange="HNX"),
            _make_row("2026-01-15", "DDD", "addition", exchange="HNX"),
            _make_row("2026-02-01", "BBB", "removal", exchange="HNX"),
            _make_row("2026-02-20", "BBB", "addition", exchange="HNX"),
            _make_row("2026-03-01", "DDD", "removal", exchange="HNX"),
            # Newer quarterly full list supersedes prior state
            _make_row("2026-04-09", "EEE", "full_list", exchange="HNX"),
            # Separate exchange with its own full_list schedule
            _make_row("2026-04-03", "HOSE1", "full_list", exchange="HOSE"),
        ]
    )

    assert ineligible_at(df, date(2026, 1, 14), exchange="HNX") == {"AAA", "BBB", "CCC"}
    assert ineligible_at(df, date(2026, 1, 15), exchange="HNX") == {"AAA", "BBB", "CCC", "DDD"}
    assert ineligible_at(df, date(2026, 2, 1), exchange="HNX") == {"AAA", "CCC", "DDD"}
    assert ineligible_at(df, date(2026, 2, 20), exchange="HNX") == {"AAA", "BBB", "CCC", "DDD"}
    assert ineligible_at(df, date(2026, 3, 1), exchange="HNX") == {"AAA", "BBB", "CCC"}
    assert ineligible_at(df, date(2026, 4, 9), exchange="HNX") == {"EEE"}

    # When exchange=None, both exchanges are evaluated independently and unioned
    assert ineligible_at(df, date(2026, 4, 9), exchange=None) == {"EEE", "HOSE1"}
    assert ineligible_at(df, date(2026, 4, 8), exchange=None) == {"AAA", "BBB", "CCC", "HOSE1"}


def test_classify_full_list_mislabelled_as_addition(tmp_path: Path) -> None:
    """Content overlap >= config margin_lists.full_list_overlap_min classifies as full_list even if titled 'bổ sung'."""
    cfg_path = Path(__file__).resolve().parent.parent / "config" / "data_sources.yml"
    assert cfg_path.exists(), "config/data_sources.yml must exist"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert cfg["margin_lists"]["full_list_overlap_min"] == pytest.approx(0.60)

    prev_full = {f"T{i:02d}" for i in range(1, 11)}  # 10 tickers
    # 6/10 = 60% overlap -> full_list even with mislabelled title
    six_overlap = [f"T{i:02d}" for i in range(1, 7)] + ["NEW1", "NEW2"]
    assert classify_notice(six_overlap, prev_full) == "full_list"
    assert (
        classify_notice(
            six_overlap,
            prev_full,
            title="Thông báo danh sách bổ sung chứng khoán không đủ điều kiện GDKQ",
        )
        == "full_list"
    )

    # 5/10 = 50% overlap -> below 0.60 threshold -> addition
    five_overlap = [f"T{i:02d}" for i in range(1, 6)] + ["NEW1"]
    assert (
        classify_notice(
            five_overlap,
            prev_full,
            title="Thông báo bổ sung cổ phiếu vào danh sách không đủ điều kiện GDKQ",
        )
        == "addition"
    )

    # Verify threshold is read from config, not hardcoded
    custom_cfg = tmp_path / "data_sources.yml"
    custom_cfg.write_text(
        yaml.safe_dump({"margin_lists": {"full_list_overlap_min": 0.80}}),
        encoding="utf-8",
    )
    assert classify_notice(six_overlap, prev_full, config_path=custom_cfg) == "addition"
    eight_overlap = [f"T{i:02d}" for i in range(1, 9)]
    assert classify_notice(eight_overlap, prev_full, config_path=custom_cfg) == "full_list"


def test_classify_notice_removal_and_initial_full_list() -> None:
    """Removal notices are recognized and initial large lists (empty prev_full) classify as full_list."""
    prev_full = {"AAA", "BBB", "CCC", "DDD", "EEE"}
    assert (
        classify_notice(
            ["AAA"],
            prev_full,
            title="Thông báo đưa cổ phiếu AAA ra khỏi danh sách không đủ điều kiện GDKQ",
        )
        == "removal"
    )
    assert classify_notice(["AAA"], prev_full) == "removal"
    assert classify_notice(["ZZZ"], prev_full) == "addition"

    # First-ever full list with empty prev_full
    initial_rows = [f"S{i:02d}" for i in range(30)]
    assert classify_notice(initial_rows, set()) == "full_list"


def test_classify_shrinking_full_list_after_missing_quarter() -> None:
    """A full quarterly list that shrinks across a missing quarter (e.g. 89 -> 72, 53 shared) is still full_list."""
    prev_full = {f"P{i:02d}" for i in range(89)}
    # 53 shared + 19 new = 72 tickers: 53/89 = 59.55% (<60%), but 53/72 = 73.61% and 72/89 = 80.90%
    shrunk_full = [f"P{i:02d}" for i in range(53)] + [f"N{i:02d}" for i in range(19)]
    assert classify_notice(shrunk_full, prev_full) == "full_list"

    # A 10-ticker subset (100% in prev, but 10 < 60% of 89) must NOT be misclassified as full_list
    small_removal = [f"P{i:02d}" for i in range(10)]
    assert classify_notice(small_removal, prev_full) == "removal"

    # A 30-ticker batch of brand-new tickers (0% overlap) must NOT be misclassified as full_list
    large_addition = [f"X{i:02d}" for i in range(30)]
    assert classify_notice(large_addition, prev_full) == "addition"


def test_store_schema_and_roundtrip(tmp_path: Path) -> None:
    """save_lists and load_lists enforce exact Task 1 columns and valid enum values."""
    assert MARGIN_LIST_COLUMNS == [
        "announce_date",
        "effective_date",
        "exchange",
        "ticker",
        "list_type",
        "reason_code",
        "reason_text",
        "source_url",
        "fetched_at",
        "parse_method",
    ]
    assert set(VALID_LIST_TYPES) == {"full_list", "addition", "removal"}
    assert set(VALID_PARSE_METHODS) == {"xlsx", "xls", "json", "pdf_text", "ocr"}

    df = pd.DataFrame(
        [
            _make_row("2026-04-09", "HBS", "full_list", exchange="HNX", parse_method="xlsx"),
            _make_row("2026-01-09", "AAV", "full_list", exchange="HNX", parse_method="xls"),
        ]
    )
    out_csv = tmp_path / "margin_ineligible_lists.csv"
    save_lists(df, out_csv)
    loaded = load_lists(out_csv)
    assert list(loaded.columns) == MARGIN_LIST_COLUMNS
    assert len(loaded) == 2
    assert loaded.iloc[0]["announce_date"] == "2026-01-09"
    assert loaded.iloc[1]["ticker"] == "HBS"
