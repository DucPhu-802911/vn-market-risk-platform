"""Accents lost by OCR in HOSE's reasons are restored, and the reason code follows the restored text."""
import pandas as pd
import pytest

from ingestion.margin_lists.ocr_text import restore_accents
from ingestion.margin_lists.store import DEFAULT_LISTS_PATH, MARGIN_LIST_COLUMNS, load_lists, normalize_lists_df


@pytest.mark.parametrize(
    ("read", "printed"),
    [
        ("Chứng khoán thuộc diện hạn chê giao dịch", "Chứng khoán thuộc diện hạn chế giao dịch"),
        ("Chứng khoán thuộc điện kiêm soát", "Chứng khoán thuộc diện kiểm soát"),
        ("Chứng khoán thuộc diện cant báo", "Chứng khoán thuộc diện cảnh báo"),
        ("Thời gian niêm yết dưới 0€ tháng", "Thời gian niêm yết dưới 06 tháng"),
        (
            "Lợi nhuận sau thuê của cé đông công ty mẹ trên BCTC Hợp nhât kiêm toán năm 2022 là sô âm",
            "Lợi nhuận sau thuế của cổ đông công ty mẹ trên BCTC hợp nhất kiểm toán năm 2022 là số âm",
        ),
    ],
)
def test_fixed_phrases_get_their_accents_back(read: str, printed: str) -> None:
    assert restore_accents(read) == printed
    assert restore_accents(printed) == printed


@pytest.mark.parametrize("text", ["", "HOSE: Thông báo - AAN, ITD", "năm 2071", "kiểm soátx", "(niên độ tài chính 2022-2023)"])
def test_anything_else_stays_as_read(text: str) -> None:
    assert restore_accents(text) == text


def _row(ticker: str, text: str, method: str) -> dict[str, str]:
    row = dict.fromkeys(MARGIN_LIST_COLUMNS, "2026-10-02")
    return {**row, "exchange": "HOSE", "ticker": ticker, "list_type": "full_list", "reason_code": "other",
            "reason_text": text, "parse_method": method}


def test_reason_code_follows_the_restored_text_only_for_scans() -> None:
    text = "Chứng khoán thuộc diện hạn chê giao dịch"
    out = normalize_lists_df(pd.DataFrame([_row("AAA", text, "ocr"), _row("BBB", text, "xlsx")])).set_index("ticker")
    assert out.loc["AAA", "reason_code"] == "restriction"
    assert out.loc["BBB", ["reason_code", "reason_text"]].tolist() == ["other", text]


def test_the_stored_lists_keep_every_row_and_every_correctly_typed_reason() -> None:
    raw = pd.read_csv(DEFAULT_LISTS_PATH, dtype=str).fillna("")
    lists = load_lists()
    assert len(lists) == len(raw)
    # The exchanges' own files are typed, so the phrases must already be right there: at most a real typo changes.
    typed = lists.loc[lists["parse_method"] != "ocr", "reason_text"].drop_duplicates()
    assert (typed.map(restore_accents).str.lower() != typed.str.lower()).sum() <= 5
    scans = lists.loc[lists["parse_method"] == "ocr", "reason_text"]
    assert not scans.str.contains("hạn chê|kiêm soát|sô âm|Hợp nhât soát").any()
