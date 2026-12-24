"""Restore Vietnamese accents that OCR drops from the reasons printed in HOSE's scanned lists.

The exchange prints a small set of fixed phrases. A phrase is recognised by its letters without accents, and only
the phrase itself is rewritten ("hạn chê giao dịch" -> "hạn chế giao dịch"). Names, numbers, years and anything that
is not one of these phrases stay exactly as read.
"""
from __future__ import annotations

import re
import unicodedata

# Longer phrases come first where one contains another.
PHRASES: tuple[str, ...] = (
    "chứng khoán thuộc diện",
    "cảnh báo",
    "kiểm soát đặc biệt",
    "kiểm soát",
    "hạn chế giao dịch",
    "đình chỉ giao dịch",
    "tạm ngừng giao dịch",
    "hủy niêm yết",
    "thời gian niêm yết dưới",
    "lợi nhuận sau thuế",
    "cổ đông công ty mẹ",
    "của cổ đông",
    "chưa phân phối",
    "BCTC hợp nhất",
    "BCTC tổng hợp",
    "tài chính hợp nhất",
    "hợp nhất soát xét",
    "kiểm toán",
    "soát xét",
    "bán niên",
    "là số âm",
    "chấp nhận toàn phần",
    "của tổ chức",
    "công ty nhận được kết luận",
    "cơ quan thuế",
    "về việc công ty",
    "vi phạm pháp luật thuế",
    "không đủ điều kiện",
    "giao dịch ký quỹ",
    "chậm công bố thông tin",
    "kể từ ngày",
    "hết hạn công bố thông tin",
    "quỹ đầu tư đại chúng",
    "có tối thiểu một tháng",
    "giá trị tài sản ròng",
    "một đơn vị chứng chỉ quỹ",
    "nhỏ hơn mệnh giá",
    "căn cứ trên",
    "thay đổi giá trị",
    "hàng tháng",
    "tháng liên tiếp",
)

# Wrong letters, not only wrong accents, that recur in these scans.
_LETTERS: tuple[tuple[str, str], ...] = (
    (r"\bc(?:e|d) dong(?= cong ty)", "cổ đông"),
    (r"\bching khoan(?= thuoc)", "chứng khoán"),
    (r"(?<=\bthuoc dien )can[tk] bao\b", "cảnh báo"),
    (r"(?<=\bthuoc dien )kiem soai\b", "kiểm soát"),
    (r"\bla sa am\b|\bla se am\b", "là số âm"),
    (r"(?<=\bniem yet duoi )0\S (?=thang\b)", "06 "),
    (r"(?<=\bniem yet duoi 06 )thang\b", "tháng"),
    (r"(?<=\b6 )thang(?= nam\b)", "tháng"),
    (r"\bgiao dich k[yw] anv\b", "giao dịch ký quỹ"),
)


def _letters_only(text: str) -> str:
    """The text in lower case without accents, one character for one character."""
    out = []
    for ch in text:
        base = "d" if ch in "đĐ" else unicodedata.normalize("NFD", ch)[0].lower()
        out.append(base if len(base) == 1 else ch)
    return "".join(out)


_RULES = tuple(
    (re.compile(rf"(?<!\w){re.escape(_letters_only(p))}(?!\w)"), p) for p in PHRASES
)
_LETTER_RULES = tuple((re.compile(p), good) for p, good in _LETTERS)


def _apply(text: str, pattern: re.Pattern[str], good: str) -> str:
    parts, last = [], 0
    for m in pattern.finditer(_letters_only(text)):
        found = text[m.start() : m.end()]
        parts += [text[last : m.start()], good[0].upper() + good[1:] if found[0].isupper() else good]
        last = m.end()
    return "".join(parts) + text[last:]


def restore_accents(text: str) -> str:
    """Rewrite the exchange's fixed phrases with their proper accents; leave everything else as read."""
    out = unicodedata.normalize("NFC", text or "")
    for pattern, good in (*_LETTER_RULES, *_RULES):
        out = _apply(out, pattern, good)
    return out
