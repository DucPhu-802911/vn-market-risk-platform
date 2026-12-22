"""Regression tests for the regulation-corpus extractor (rag/corpus.py).

Covers two TT96/2020 defects: sample dates in Phụ lục III cut to "01/01/2" (digits split across table-cell
lines, then the tail eaten by bare-page-number stripping), and the website's "Tải biểu mẫu" download
control leaking into every annex.
"""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("bs4")

from rag import corpus  # noqa: E402

_BODY = """
<html><body>
<header>Site chrome</header>
<div class="content">
  <p>Điều 1. Phạm vi điều chỉnh</p>
  <p>Thông tư này hướng dẫn công bố thông tin.</p>
  <p>Điều 2. Đối tượng áp dụng</p>
  <p>Huỳnh Quang Hải</p>
  {annex}
</div>
</body></html>
"""


def _extract(tmp_path: Path, annex_html: str) -> str:
    path = tmp_path / "doc.html"
    path.write_text(_BODY.format(annex=annex_html), encoding="utf-8")
    return corpus.extract_html(path)


# --- dates broken across lines ---------------------------------------------------------------------------

def test_html_keeps_date_digits_split_across_cell_lines(tmp_path: Path) -> None:
    text = _extract(
        tmp_path,
        "<table><tr>"
        "<td><p>01/01/2</p><p>019</p></td>"
        "<td><p>17/12/</p><p>2015</p></td>"
        "<td><p>15/05/2020</p></td>"
        "</tr></table>",
    )
    assert "01/01/2019" in text
    assert "17/12/2015" in text
    assert "15/05/2020" in text
    assert "01/01/2\n" not in text


def test_html_keeps_numeric_only_cells(tmp_path: Path) -> None:
    """HTML has no page numbers: an STT/number cell must not be dropped as one."""
    text = _extract(tmp_path, "<table><tr><td>STT</td><td>Họ tên</td></tr><tr><td>12</td><td>Nguyễn Văn A</td></tr></table>")
    assert "\n12\n" in text


def test_pdf_page_numbers_still_stripped_but_not_number_tails() -> None:
    raw = "Điều 1. Phạm vi\nnội dung trang một\n12\nTrang 13\nngày cấp 01/01/2\n019\nhết"
    text = corpus.normalize_text(raw)
    assert "\n12\n" not in text and "Trang 13" not in text
    assert "01/01/2019" in text


def test_page_number_after_unfinished_number_is_kept() -> None:
    assert corpus.strip_page_numbers("số tiền 1.250.\n000\nđồng") == "số tiền 1.250.\n000\nđồng"
    assert corpus.strip_page_numbers("kết thúc điều\n7\nĐiều 8.") == "kết thúc điều\nĐiều 8."


def test_join_split_numbers_only_completes_four_digit_years() -> None:
    assert corpus.join_split_numbers("15/10/\n\n2014") == "15/10/2014"
    assert corpus.join_split_numbers("04/05/2\n021") == "04/05/2021"
    # not a year continuation: 2 + 4 digits would make a 5-digit year
    assert corpus.join_split_numbers("01/01/2\n2020") == "01/01/2\n2020"
    assert corpus.join_split_numbers("15/05/2020\n12") == "15/05/2020\n12"


# --- "Tải biểu mẫu" download control ---------------------------------------------------------------------

@pytest.mark.parametrize(
    "control",
    [
        '<p><a href="/download/pl1.doc" class="btn-download">Tải biểu mẫu</a></p>',
        '<div class="download"><a href="#"><img src="doc.png"/> <span>Tải</span> biểu mẫu</a></div>',
        '<p>Tải biểu mẫu</p>',
    ],
)
def test_html_drops_download_form_control(tmp_path: Path, control: str) -> None:
    text = _extract(tmp_path, control + "<p>Phụ lục I</p><p>Appendix I</p><p>GIẤY ỦY QUYỀN</p>")
    assert "Tải biểu mẫu" not in text
    assert "Tải" not in text.split("Phụ lục I")[0]
    assert "Huỳnh Quang Hải\n\nPhụ lục I\nAppendix I" in text


def test_html_keeps_sentences_that_mention_downloading(tmp_path: Path) -> None:
    sentence = "Nhà đầu tư có thể tải biểu mẫu tại trang thông tin điện tử của Sở."
    text = _extract(tmp_path, f"<p>{sentence}</p>")
    assert sentence in text


def test_repair_snapshot_fixes_committed_text_patterns() -> None:
    raw = "Huỳnh Quang Hải\n\nTải biểu mẫu\n\nPhụ lục I\n17/12/\n\n2015\nHCM"
    assert corpus.repair_snapshot(raw) == "Huỳnh Quang Hải\n\nPhụ lục I\n17/12/2015\nHCM"


def test_committed_tt96_snapshot_has_no_download_labels_or_split_dates() -> None:
    text = corpus.load_text("tt96_2020")
    assert "Tải biểu mẫu" not in text
    for date in ("17/12/2015", "11/05/2016", "11/02/2011", "15/10/2014"):
        assert date in text


def test_committed_corpus_has_no_truncated_dates() -> None:
    """The three Phụ lục III sample dates lost their year tails to old page-number stripping; they were
    restored from the raw luatvietnam HTML (cells `01/01/2|020`, `04/05/2|018`, `15/04/2|020`)."""
    import re

    text = corpus.load_text("tt96_2020")
    for date in ("01/01/2020", "04/05/2018", "15/04/2020"):
        assert date in text
    truncated = re.compile(r"(?m)(?<![\d/])\d{1,2}/\d{1,2}/\d{0,3}$")
    for path in sorted(corpus.TEXT_DIR.glob("*.txt")):
        assert not truncated.findall(path.read_text(encoding="utf-8")), path.name
