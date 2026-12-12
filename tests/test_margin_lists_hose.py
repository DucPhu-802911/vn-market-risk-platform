"""Offline tests for Task 3: HOSE non-marginable lists OCR seed + daily JSON (no network)."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys
from typing import Any
from unittest.mock import MagicMock

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ingestion.margin_lists.hose import (
    HSX_MARGIN_TRADE_URL,
    HSX_MEDIA_URL_TEMPLATE,
    HSX_NEWS_CATE_URL,
    fetch_hose_notices,
    parse_adhoc_notice_title,
    parse_ocr_text,
    run_daily,
    run_seed_ocr,
    snapshot_margin_trade,
    verify_quarter_counts,
)
from ingestion.margin_lists.store import MARGIN_LIST_COLUMNS, load_lists, save_lists

FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "phase1"
MARGIN_TRADE_JSON = FIXTURES_DIR / "hose_margin_trade.json"
NOTICE_INDEX_JSON = FIXTURES_DIR / "hose_notice_index.json"
OCR_PAGE_TXT = FIXTURES_DIR / "hose_ocr_page.txt"


def _mock_response(
    status_code: int = 200,
    *,
    json_data: Any = None,
    text: str = "",
    content: bytes = b"",
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text if text else (json.dumps(json_data) if json_data is not None else "")
    resp.content = content if content else resp.text.encode("utf-8")
    resp.json.return_value = json_data
    return resp


def test_parse_ocr_text_fixture_accepts_known_and_rejects_unknown() -> None:
    """Real HOSE OCR page fixture yields all known tickers and rejects unknown tokens (Review Focus 1)."""
    assert OCR_PAGE_TXT.exists(), f"Missing fixture: {OCR_PAGE_TXT}"
    text = OCR_PAGE_TXT.read_text(encoding="utf-8")

    # Known tickers on page 1 of official HOSE 2022Q1 PDF, plus real HOSE tickers
    # that appear inside headers/reasons (NAV, HCM, VND) to ensure no false positives.
    expected_page1 = [
        "AAM",
        "AST",
        "BAF",
        "CHP",
        "CIG",
        "DAG",
        "DAH",
        "DHM",
        "DLG",
        "DXS",
        "DXV",
        "FTM",
        "FUCTVGF3",
    ]
    universe = set(expected_page1) | {"NAV", "HCM", "VND", "FPT", "VNM"}

    accepted, rejected = parse_ocr_text(text, universe)

    assert set(accepted) == set(expected_page1)
    assert len(accepted) == len(expected_page1)
    # Decoy tickers in headers/company names must not be falsely accepted
    assert "HCM" not in accepted
    assert "NAV" not in accepted
    assert "VND" not in accepted
    # Non-universe ticker-like tokens in the OCR page (e.g. COMA18) must not be accepted
    assert set(accepted).issubset(universe)
    assert len(rejected) >= 1


def test_parse_ocr_text_rejects_ocr_misreads_zero_vs_o() -> None:
    """OCR misreads such as 0GC (0 vs O) or H0T are rejected and never accepted (Review Focus 1)."""
    ocr_text = "\n".join(
        [
            "STT | Mã chứng khoán | Tên Tổ chức niêm yết | Lý do",
            "1. AAM Công ty Cổ phần Thủy sản Mekong Chứng khoán thuộc diện cảnh báo",
            "2. 0GC Công ty Cổ phần Tập đoàn Đại Dương Chứng khoán thuộc diện kiểm soát",
            "3. H0T Công ty Cổ phần Du lịch Dịch vụ Hội An Chứng khoán thuộc diện cảnh báo",
            "4. FUEKIV30 Quỹ ETF KIM Growth VN30 Giá trị tài sản ròng (NAV) nhỏ hơn mệnh giá",
            "5. CII Công ty Cổ phần Đầu tư Hạ tầng Kỹ thuật TP.HCM Lợi nhuận sau thuế là số âm",
        ]
    )
    universe = {"AAM", "OGC", "HOT", "FUEKIV30", "CII", "NAV", "HCM"}

    accepted, rejected = parse_ocr_text(ocr_text, universe)

    assert accepted == ["AAM", "FUEKIV30", "CII"]
    assert "0GC" in rejected
    assert "H0T" in rejected
    assert "0GC" not in accepted
    assert "H0T" not in accepted
    assert "NAV" not in accepted
    assert "HCM" not in accepted


def test_parse_ocr_text_handles_table_grid_pipes_and_row_anchored_ambiguous_tickers() -> None:
    """Tesseract table border pipes '|' still allow row-anchored NAV/HCM acceptance and ZUC rejection."""
    piped_ocr = "\n".join(
        [
            "| STT | Mã chứng khoán | Tên Tổ chức niêm yết | Lý do |",
            "| 1. | NAV | Công ty Cổ phần Nam Việt | Chứng khoán thuộc diện cảnh báo |",
            "| 2. | ZUC | Công ty Cổ phần Quốc tế Hoàng Gia | Chứng khoán thuộc diện kiểm soát |",
            "| 3. | FUEKIV30 | Quỹ ETF KIM Growth VN30 | Giá trị tài sản ròng (NAV) nhỏ hơn mệnh giá |",
        ]
    )
    universe = {"NAV", "RIC", "FUEKIV30", "HCM"}

    accepted, rejected = parse_ocr_text(piped_ocr, universe)

    assert accepted == ["NAV", "FUEKIV30"]
    assert "ZUC" in rejected
    assert "ZUC" not in accepted


def test_snapshot_margin_trade_fixture_parses_73_tickers() -> None:
    """Real hose_margin_trade.json fixture parses all 73 live HOSE tickers into Task 1 schema."""
    assert MARGIN_TRADE_JSON.exists(), f"Missing fixture: {MARGIN_TRADE_JSON}"
    payload = json.loads(MARGIN_TRADE_JSON.read_text(encoding="utf-8"))

    class MockSession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, params: dict[str, Any] | None = None, **kwargs: Any) -> MagicMock:
            assert url == HSX_MARGIN_TRADE_URL
            return _mock_response(200, json_data=payload)

    df = snapshot_margin_trade(
        as_of=date(2026, 12, 12),
        session=MockSession(),
        sleep=lambda _: None,
    )

    assert list(df.columns) == MARGIN_LIST_COLUMNS
    assert len(df) == 73
    assert (df["exchange"] == "HOSE").all()
    assert (df["parse_method"] == "json").all()
    assert (df["list_type"] == "full_list").all()
    assert (df["announce_date"] == "2026-12-12").all()
    assert df["effective_date"].str.match(r"^\d{4}-\d{2}-\d{2}$").all()
    assert (df["source_url"] == HSX_MARGIN_TRADE_URL).all()
    assert (df["fetched_at"] != "").all()
    assert (df["reason_text"] != "").all()
    assert not df["reason_text"].str.contains("<p>", regex=False).any()
    assert (df["reason_code"] != "").all()
    assert {"FUEVCDIV", "TDW", "AMY", "BMJ", "SGN", "FUCTVGF4"}.issubset(set(df["ticker"]))


def test_verify_quarter_counts_against_coverage_fixture(tmp_path: Path) -> None:
    """OCR ticker counts per quarter match Phase 0 n_tickers or are reported as ocr_mismatch."""
    cov_csv = tmp_path / "margin_lists_coverage.csv"
    cov_csv.write_text(
        "\n".join(
            [
                "exchange,quarter,found,list_type,n_tickers,format,source_url,unmatched_tickers",
                "HOSE,2021Q4,True,full_list,63,image,https://vietstock.vn/example,",
                "HOSE,2025Q4,True,full_list,63,pdf_scan,https://staticfile.hsx.vn/q4_2025.pdf,",
                "HOSE,2026Q1,True,full_list,70,pdf_scan,https://staticfile.hsx.vn/q1_2026.pdf,",
                "HOSE,2026Q4,True,full_list,65,pdf_scan,https://staticfile.hsx.vn/q4_2026.pdf,",
                "HNX,2026Q4,True,full_list,67,xlsx,https://owa.hnx.vn/q4_2026.xlsx,",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    ok_result = verify_quarter_counts({"2025Q4": 63, "2026Q1": 70, "2026Q4": 65}, coverage_csv=cov_csv)
    assert ok_result["all_matched"] is True
    assert ok_result["checked_quarters"] == 3
    assert ok_result["matched_quarters"] == ["2025Q4", "2026Q1", "2026Q4"]
    assert ok_result["ocr_mismatch"] == []

    bad_result = verify_quarter_counts({"2025Q4": 63, "2026Q1": 69, "2026Q4": 65}, coverage_csv=cov_csv)
    assert bad_result["all_matched"] is False
    assert bad_result["matched_quarters"] == ["2025Q4", "2026Q4"]
    assert bad_result["ocr_mismatch"] == [
        {"quarter": "2026Q1", "expected_n_tickers": 70, "observed_n_tickers": 69}
    ]


def test_fetch_hose_notices_fixture_parses_adhoc_additions_removals_and_combined(
    tmp_path: Path,
) -> None:
    """Real hose_notice_index.json parses ad-hoc additions, removals, hyphenated and combined notices."""
    assert NOTICE_INDEX_JSON.exists(), f"Missing fixture: {NOTICE_INDEX_JSON}"
    payload = json.loads(NOTICE_INDEX_JSON.read_text(encoding="utf-8"))

    class MockSession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, params: dict[str, Any] | None = None, **kwargs: Any) -> MagicMock:
            assert url == HSX_NEWS_CATE_URL
            return _mock_response(200, json_data=payload)

    df = fetch_hose_notices(
        since=date(2026, 8, 1),
        until=date(2026, 12, 31),
        include_full_lists=False,
        bronze_dir=tmp_path / "bronze",
        session=MockSession(),
        sleep=lambda _: None,
    )

    assert list(df.columns) == MARGIN_LIST_COLUMNS
    assert not df.empty
    assert (df["exchange"] == "HOSE").all()
    assert (df["parse_method"] == "json").all()

    by_key = {(r["announce_date"], r["ticker"]): r["list_type"] for _, r in df.iterrows()}
    # Pure removal: AAN, ITD on 2026-12-02
    assert by_key[("2026-12-02", "AAN")] == "removal"
    assert by_key[("2026-12-02", "ITD")] == "removal"
    # Pure addition: FUEVCDIV on 2026-12-01; comma-no-space GDA,SGN on 2026-11-16
    assert by_key[("2026-12-01", "FUEVCDIV")] == "addition"
    assert by_key[("2026-11-16", "GDA")] == "addition"
    assert by_key[("2026-11-16", "SGN")] == "addition"
    # Combined notice 2496267: "FUEPHVNS, ra GDT"
    assert by_key[("2026-09-11", "FUEPHVNS")] == "addition"
    assert by_key[("2026-09-11", "GDT")] == "removal"
    # Combined notice 2487750: "FUCVREIT - FUEABVND - FUETPVND - Ra GEL - TSA"
    assert by_key[("2026-08-11", "FUCVREIT")] == "addition"
    assert by_key[("2026-08-11", "FUEABVND")] == "addition"
    assert by_key[("2026-08-11", "FUETPVND")] == "addition"
    assert by_key[("2026-08-11", "GEL")] == "removal"
    assert by_key[("2026-08-11", "TSA")] == "removal"


def test_mislabelled_bo_sung_quarterly_pdf_classified_as_full_list_and_quarantines_unknown(
    tmp_path: Path,
) -> None:
    """Mislabelled 'bổ sung' quarterly PDF is classified as full_list (RF2) and unknown OCR tokens quarantined (RF1)."""
    # Use 20 synthetic-date/real-format notices: Q1 full list and Q2 mislabelled "bổ sung" full list
    notices_payload = {
        "data": {
            "list": [
                {
                    "id": 2450020,
                    "title": "HOSE: Thông báo danh sách bổ sung chứng khoán không đủ điều kiện giao dịch ký quỹ quý 2/2026",
                    "publishFrom": 1775088000,  # 2026-04-02
                    "postedDate": 1775174400,  # 2026-04-03
                },
                {
                    "id": 2429005,
                    "title": "HOSE: Thông báo danh sách chứng khoán không đủ điều kiện giao dịch ký quỹ quý 1/2026",
                    "publishFrom": 1767657600,  # 2026-01-06
                    "postedDate": 1767744000,  # 2026-01-07
                },
            ],
            "paging": {"pageIndex": 1, "pageSize": 50, "totalCount": 2, "totalPages": 1},
        },
        "success": True,
    }
    pdf_url_q1 = "https://staticfile.hsx.vn/Uploads/UploadDocuments/2429005/q1.pdf"
    pdf_url_q2 = "https://staticfile.hsx.vn/Uploads/UploadDocuments/2450020/q2.pdf"

    tickers_22 = [f"TK{i:02d}" for i in range(1, 23)]
    universe = set(tickers_22)
    ocr_lines_q1 = "\n".join(
        f"{i}. {tk} Công ty Cổ phần {tk} Chứng khoán thuộc diện cảnh báo"
        for i, tk in enumerate(tickers_22, 1)
    )
    ocr_lines_q2 = (
        ocr_lines_q1
        + "\n23. 0GC Công ty Cổ phần Đại Dương Chứng khoán thuộc diện kiểm soát"
    )

    class MockSession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, params: dict[str, Any] | None = None, **kwargs: Any) -> MagicMock:
            if url == HSX_NEWS_CATE_URL:
                return _mock_response(200, json_data=notices_payload)
            if url == HSX_MEDIA_URL_TEMPLATE.format(news_id=2429005):
                return _mock_response(
                    200,
                    json_data={
                        "data": {
                            "list": [
                                {
                                    "fileName": "q1.pdf",
                                    "fileType": ".pdf",
                                    "filePath": "~/Uploads/UploadDocuments/2429005/q1.pdf",
                                }
                            ]
                        }
                    },
                )
            if url == HSX_MEDIA_URL_TEMPLATE.format(news_id=2450020):
                return _mock_response(
                    200,
                    json_data={
                        "data": {
                            "list": [
                                {
                                    "fileName": "q2.pdf",
                                    "fileType": ".pdf",
                                    "filePath": "~/Uploads/UploadDocuments/2450020/q2.pdf",
                                }
                            ]
                        }
                    },
                )
            if url in (pdf_url_q1, pdf_url_q2):
                return _mock_response(200, content=b"%PDF-1.4 dummy")
            raise AssertionError(f"Unexpected GET URL: {url}")

    def fake_ocr(pdf_path: Path) -> str:
        return ocr_lines_q2 if "2450020" in pdf_path.name else ocr_lines_q1

    quarantine: list[dict[str, Any]] = []
    df = fetch_hose_notices(
        since=date(2026, 1, 1),
        until=date(2026, 6, 30),
        include_full_lists=True,
        universe=universe,
        ocr_fn=fake_ocr,
        bronze_dir=tmp_path / "bronze",
        session=MockSession(),
        quarantine_out=quarantine,
        sleep=lambda _: None,
    )

    q2_rows = df.loc[df["announce_date"] == "2026-04-03"]
    assert len(q2_rows) == 22
    assert (q2_rows["list_type"] == "full_list").all()
    assert "0GC" not in set(df["ticker"])
    assert any(q["token"] == "0GC" and q["reason"] == "unknown_ticker" for q in quarantine)


def test_daily_preserves_hnx_rows_updates_hose_audit_key_and_is_idempotent(
    tmp_path: Path,
) -> None:
    """--daily appends new HOSE notices + reconciles live JSON without touching HNX rows or HNX audit."""
    margin_payload = json.loads(MARGIN_TRADE_JSON.read_text(encoding="utf-8"))
    notice_payload = json.loads(NOTICE_INDEX_JSON.read_text(encoding="utf-8"))

    csv_path = tmp_path / "margin_ineligible_lists.csv"
    audit_path = tmp_path / "margin_lists_audit.json"

    seed_rows = pd.DataFrame(
        [
            {
                "announce_date": "2026-10-08",
                "effective_date": "2026-10-09",
                "exchange": "HNX",
                "ticker": "HBS",
                "list_type": "full_list",
                "reason_code": "restriction",
                "reason_text": "Chứng khoán thuộc diện bị hạn chế giao dịch",
                "source_url": "https://owa.hnx.vn/q4.xlsx",
                "fetched_at": "2026-12-12T04:26:30Z",
                "parse_method": "xlsx",
            },
            {
                "announce_date": "2026-11-20",
                "effective_date": "2026-11-20",
                "exchange": "HOSE",
                "ticker": "AMY",
                "list_type": "addition",
                "reason_code": "listing_lt_6m",
                "reason_text": "Thời gian niêm yết dưới 06 tháng.",
                "source_url": "https://api.hsx.vn/n/api/v1/1/news/2515660",
                "fetched_at": "2026-12-12T04:26:30Z",
                "parse_method": "json",
            },
        ]
    )
    save_lists(seed_rows, csv_path)
    audit_path.write_text(
        json.dumps({"exchange": "HNX", "total_rows": 2883, "full_list_quarters_count": 34}),
        encoding="utf-8",
    )

    class MockSession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, params: dict[str, Any] | None = None, **kwargs: Any) -> MagicMock:
            if url == HSX_MARGIN_TRADE_URL:
                return _mock_response(200, json_data=margin_payload)
            if url == HSX_NEWS_CATE_URL:
                return _mock_response(200, json_data=notice_payload)
            raise AssertionError(f"Unexpected GET URL: {url}")

    summary1 = run_daily(
        output_path=csv_path,
        audit_path=audit_path,
        bronze_dir=tmp_path / "bronze",
        as_of=date(2026, 12, 12),
        session=MockSession(),
        sleep=lambda _: None,
    )

    out_df = load_lists(csv_path)
    # HNX row untouched
    hnx_out = out_df.loc[out_df["exchange"] == "HNX"]
    assert len(hnx_out) == 1
    assert hnx_out.iloc[0]["ticker"] == "HBS"
    assert hnx_out.iloc[0]["source_url"] == "https://owa.hnx.vn/q4.xlsx"

    # New HOSE notices after 2026-11-20 appended (TDW 2026-11-23, FUEVCDIV 2026-12-01, AAN+ITD 2026-12-02)
    hose_out = out_df.loc[out_df["exchange"] == "HOSE"]
    notice_keys = {(r["announce_date"], r["ticker"], r["list_type"]) for _, r in hose_out.iterrows()}
    assert ("2026-11-23", "TDW", "addition") in notice_keys
    assert ("2026-12-01", "FUEVCDIV", "addition") in notice_keys
    assert ("2026-12-02", "AAN", "removal") in notice_keys
    assert ("2026-12-02", "ITD", "removal") in notice_keys

    # Audit JSON preserves HNX keys and adds "hose" key
    audit_data = json.loads(audit_path.read_text(encoding="utf-8"))
    assert audit_data["exchange"] == "HNX"
    assert audit_data["total_rows"] == 2883
    assert "hose" in audit_data
    assert audit_data["hose"]["mode"] == "daily"
    assert audit_data["hose"]["live_snapshot_count"] == 73
    assert summary1["live_snapshot_count"] == 73

    # Idempotency: re-running same day yields identical row count and content (excluding fetched_at)
    run_daily(
        output_path=csv_path,
        audit_path=audit_path,
        bronze_dir=tmp_path / "bronze",
        as_of=date(2026, 12, 12),
        session=MockSession(),
        sleep=lambda _: None,
    )
    out_df_2 = load_lists(csv_path)
    assert len(out_df_2) == len(out_df)
    compare_cols = [c for c in MARGIN_LIST_COLUMNS if c != "fetched_at"]
    pd.testing.assert_frame_equal(out_df[compare_cols], out_df_2[compare_cols])


def test_parse_adhoc_notice_title_handles_dashless_and_mixed_cues() -> None:
    """Handles historical 2022-2026 HOSE ad-hoc titles without dashes and with inline 'ra'/'hủy' cues."""
    assert parse_adhoc_notice_title(
        "HOSE: Thông báo danh sách bổ sung chứng khoán không đủ điều kiện giao dịch ký quỹ EVF & GMH"
    ) == [("EVF", "addition"), ("GMH", "addition")]
    assert parse_adhoc_notice_title(
        "HOSE: Thông báo danh sách bổ sung chứng khoán không đủ điều kiện giao dịch ký quỹ (vào GAB, ra CTR)"
    ) == [("GAB", "addition"), ("CTR", "removal")]
    assert parse_adhoc_notice_title(
        "HOSE: Thông báo danh sách bổ sung chứng khoán không đủ điều kiện giao dịch ký quỹ - ANT - Hủy BBC"
    ) == [("ANT", "addition"), ("BBC", "removal")]
    assert parse_adhoc_notice_title(
        "HOSE: Thông báo danh sách bổ sung chứng khoán không đủ điều kiện giao dịch ký quỹ - CRV (ra ORS)"
    ) == [("CRV", "addition"), ("ORS", "removal")]
    assert parse_adhoc_notice_title(
        "HOSE: Thông báo đưa chứng khoán ra khỏi danh sách chứng khoán không đủ điều kiện giao dịch ký quỹ (EVG) - Hủy (AGM, LEC,RDP)"
    ) == [("EVG", "removal"), ("AGM", "removal"), ("LEC", "removal"), ("RDP", "removal")]
    assert parse_adhoc_notice_title(
        "HOSE: Thông báo danh sách bổ sung chứng khoán không đủ điều kiện giao dịch ký quỹ (APG)- Hủy FLC"
    ) == [("APG", "addition"), ("FLC", "removal")]
    assert parse_adhoc_notice_title(
        "HOSE: Thông báo danh sách bổ sung chứng khoán không đủ điều kiện giao dịch ký quỹ - Đưa vào VCA - Đưa ra TCM"
    ) == [("VCA", "addition"), ("TCM", "removal")]
    # Quarterly mislabelled "bổ sung" notice must still return [] (handled via PDF attachment + classify_notice)
    assert parse_adhoc_notice_title(
        "HOSE: Thông báo danh sách bổ sung chứng khoán không đủ điều kiện giao dịch ký quỹ quý 2/2026"
    ) == []


def test_seed_ocr_appends_hose_preserves_hnx_and_writes_hose_audit_key(tmp_path: Path) -> None:
    """run_seed_ocr appends HOSE rows without touching HNX rows and writes audit under 'hose' key."""
    margin_payload = json.loads(MARGIN_TRADE_JSON.read_text(encoding="utf-8"))
    csv_path = tmp_path / "margin_ineligible_lists.csv"
    audit_path = tmp_path / "margin_lists_audit.json"
    cov_csv = tmp_path / "coverage.csv"

    # Seed existing HNX row and HNX audit
    save_lists(
        pd.DataFrame(
            [
                {
                    "announce_date": "2026-10-08",
                    "effective_date": "2026-10-09",
                    "exchange": "HNX",
                    "ticker": "HBS",
                    "list_type": "full_list",
                    "reason_code": "restriction",
                    "reason_text": "Chứng khoán thuộc diện bị hạn chế giao dịch",
                    "source_url": "https://owa.hnx.vn/q4.xlsx",
                    "fetched_at": "2026-12-12T04:26:30Z",
                    "parse_method": "xlsx",
                }
            ]
        ),
        csv_path,
    )
    audit_path.write_text(
        json.dumps({"exchange": "HNX", "total_rows": 2883, "full_list_quarters_count": 34}),
        encoding="utf-8",
    )
    cov_csv.write_text(
        "\n".join(
            [
                "exchange,quarter,found,list_type,n_tickers,format,source_url,unmatched_tickers",
                "HOSE,2022Q1,True,full_list,21,pdf_text,https://staticfile.hsx.vn/2022Q1.pdf,",
                "HOSE,2022Q2,True,full_list,66,pdf_scan,https://staticfile.hsx.vn/2022Q2.pdf,",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    extra_rows = "\n".join(
        [
            "14. FUEIP100 Quỹ ETF IPAAM VN100 Thời gian niêm yết dưới 06 tháng",
            "15. HAG Công ty Cổ phần Hoàng Anh Gia Lai Chứng khoán thuộc diện kiểm soát",
            "16. HAS Công ty Cổ phần HACISCO Chứng khoán thuộc diện cảnh báo",
            "17. HNG Công ty Cổ phần Nông nghiệp Quốc tế Hoàng Anh Gia Lai Chứng khoán thuộc diện cảnh báo",
            "18. HVN Tổng Công ty Hàng không Việt Nam Chứng khoán thuộc diện kiểm soát",
            "19. ITD Công ty Cổ phần Công Nghệ Tiên Phong Lợi nhuận sau thuế là số âm",
            "20. JVC Công ty Cổ phần Đầu tư và Phát triển Y tế Việt Nhật Chứng khoán thuộc diện kiểm soát",
            "21. KHG Công ty Cổ phần Bất động sản Khải Hoàn Land Thời gian niêm yết dưới 06 tháng",
        ]
    )
    ocr_page_text = OCR_PAGE_TXT.read_text(encoding="utf-8") + "\n" + extra_rows
    seed_universe = {
        "AAM", "AST", "BAF", "CHP", "CIG", "DAG", "DAH",
        "DHM", "DLG", "DXS", "DXV", "FTM", "FUCTVGF3",
        "FUEIP100", "HAG", "HAS", "HNG", "HVN", "ITD", "JVC", "KHG",
    }

    notices_payload = {
        "data": {
            "list": [
                {
                    "id": 1623820,
                    "title": "HOSE: Thông báo danh sách chứng khoán không đủ điều kiện giao dịch ký quỹ quý 1/2022",
                    "publishFrom": 1641340800,
                    "postedDate": 1641340800,
                }
            ],
            "paging": {"pageIndex": 1, "pageSize": 50, "totalCount": 1, "totalPages": 1},
        }
    }
    pdf_url = "https://staticfile.hsx.vn/Uploads/News/16f3cc/q1_2022.pdf"

    class MockSession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, params: dict[str, Any] | None = None, **kwargs: Any) -> MagicMock:
            if url == HSX_MARGIN_TRADE_URL:
                return _mock_response(200, json_data=margin_payload)
            if url == HSX_NEWS_CATE_URL:
                return _mock_response(200, json_data=notices_payload)
            if url == HSX_MEDIA_URL_TEMPLATE.format(news_id=1623820):
                return _mock_response(
                    200,
                    json_data={"data": {"list": [{"fileType": ".pdf", "filePath": "~/Uploads/News/16f3cc/q1_2022.pdf"}]}},
                )
            if url == pdf_url:
                return _mock_response(200, content=b"%PDF-1.4 dummy")
            raise AssertionError(f"Unexpected GET URL: {url}")

    hose_audit = run_seed_ocr(
        since=date(2022, 1, 1),
        until=date(2022, 6, 30),
        output_path=csv_path,
        audit_path=audit_path,
        bronze_dir=tmp_path / "bronze",
        coverage_csv=cov_csv,
        session=MockSession(),
        universe=seed_universe,
        ocr_fn=lambda _: (ocr_page_text, "ocr"),
        sleep=lambda _: None,
    )

    out_df = load_lists(csv_path)
    # HNX row untouched
    hnx_rows = out_df.loc[out_df["exchange"] == "HNX"]
    assert len(hnx_rows) == 1
    assert hnx_rows.iloc[0]["ticker"] == "HBS"

    # HOSE rows written
    hose_rows = out_df.loc[out_df["exchange"] == "HOSE"]
    assert len(hose_rows) == 21
    assert set(hose_rows["ticker"]) == seed_universe

    # Audit JSON preserves HNX top-level keys and writes HOSE under "hose"
    audit_all = json.loads(audit_path.read_text(encoding="utf-8"))
    assert audit_all["exchange"] == "HNX"
    assert audit_all["total_rows"] == 2883
    assert audit_all["hose"]["mode"] == "seed_ocr"
    assert audit_all["hose"]["rows_per_quarter"] == {"2022Q1": 21}
    assert audit_all["hose"]["matched_quarters"] == ["2022Q1"]
    assert audit_all["hose"]["ocr_mismatch"] == [
        {"quarter": "2022Q2", "expected_n_tickers": 66, "observed_n_tickers": 0}
    ]
    assert hose_audit["live_snapshot_count"] == 73


