"""The number check for AI answers: names of measuring windows are not figures, and one bad sentence does not cost the
whole answer.

`brief.llm_summary.verify_numeric_grounding` stays the judge. Before this module, "the 250-session drawdown" failed it
(250 is part of the metric's name, not a value in the data) and the reader got a fixed summary instead of the answer.
"""
from __future__ import annotations

import re
from typing import Iterable, List, NamedTuple, Optional, Tuple

from brief.llm_summary import verify_numeric_grounding

#: Window length in sessions -> words of the metrics measured over it (`config/risk_weights.yml`: vol_20d, beta_120d, ...).
_WINDOWS = {
    "20": r"volatil|biến động|value|giá trị|liquidity|thanh khoản|average|trung bình|bình quân|volume|khối lượng|amihud|turnover",
    "60": r"floor|sàn",
    "120": r"beta",
    "250": r"drawdown|sụt|giảm|đỉnh|peak|\bhigh\b|fall|fell|drop|decline",
}
_WINDOW_RE = re.compile(r"(?<![\w.,\-\u2212])(20|60|120|250)(?=\s*-?\s*(?:D\b|days?\b|sessions?\b|trading|phiên|ngày))", re.IGNORECASE)
#: Close to these words a length of time is a value of its own: days needed to sell, sessions in a row.
_REAL_DURATION_RE = re.compile(r"sell|liquidat|exit|bán|thoát|liên tiếp|liên tục|consecutive|straight|in a row", re.IGNORECASE)
#: Names of the change columns (change_1d_pct, change_5d_pct, change_1m_pct): "5 phiên: -4.7%", "down 6.89% over 1 month".
_PERIOD_RE = re.compile(r"(?<![\w.,+\-\u2212])(?:[15]\s*-?\s*(?:D\b|days?\b|sessions?\b|phiên|ngày)|1\s*-?\s*(?:M\b|months?\b|tháng))",
                        re.IGNORECASE)
_CHANGE_RE = re.compile(r"change|\bup\b|down|gain|los[st]|lower|higher|\bris|rose|fall|fell|drop|declin|thay đổi|biến động|tăng|giảm|mất",
                        re.IGNORECASE)
_PERCENT_RE = re.compile(r"\d\s*%")
#: "5 days to add collateral" is a deadline, not a column name.
_DEADLINE_RE = re.compile(r"collateral|deadline|within|top.?up|\bmeet|\bpay|bổ sung|\bnộp|thời hạn|trong vòng|\bchậm nhất", re.IGNORECASE)
_SCALE_RE = re.compile(r"(?<![\w.,])0\s*(?:-|–|to|đến|tới)\s*100(?![\w%]|[.,]\d)|(?<=\d)\s*/\s*100(?![\w%]|[.,]\d)|(?:out of|trên thang(?: điểm)?)\s+100(?![\w%]|[.,]\d)",
                       re.IGNORECASE)
_VN_DECIMAL_RE = re.compile(r"(?<=\d),(?=\d{1,2}(?!\d))")
#: 1.571,11 and 1.234.567: points between thousands, a comma before the decimals.
_VN_THOUSANDS_RE = re.compile(r"(?<![\w.,])\d{1,3}(?:\.\d{3})+(?:,\d{1,4})?(?!\d|[.,]\d)")


class Grounded(NamedTuple):
    answer: str
    passed: bool
    checked: List[str]
    rejected: List[str]
    dropped: int = 0


def _sentences(line: str) -> List[str]:
    out: List[str] = []
    for part in re.split(r"(?<=[.!?])\s+", line.rstrip()):
        if out and not (part[:1].isupper() or part[:1] in "\"“("):
            out[-1] += f" {part}"
        else:
            out.append(part)
    return out


def _plain(text: str) -> str:
    """The text as the number check should see it: no window or period names, no "0-100" scale, 70,95 read as 70.95."""
    out = []
    for piece in re.split(r"(\n)", text):
        def window(m: "re.Match[str]", s: str = piece) -> str:
            near = s[max(0, m.start() - 40):m.end() + 40]
            named = re.search(_WINDOWS[m.group(1)], s, re.IGNORECASE)
            return "" if named and not _REAL_DURATION_RE.search(near) else m.group(0)

        def period(m: "re.Match[str]", s: str = piece) -> str:
            near = s[max(0, m.start() - 40):m.end() + 40]
            named = _PERCENT_RE.search(near) and (_CHANGE_RE.search(s) or s[m.end():m.end() + 1] == ":")
            return "" if named and not _REAL_DURATION_RE.search(near) and not _DEADLINE_RE.search(near) else m.group(0)

        # `period` first: it reads the text around the match in `piece`, which must still be the original.
        out.append(_WINDOW_RE.sub(lambda m: window(m, m.string), _PERIOD_RE.sub(period, piece)))
    return _VN_DECIMAL_RE.sub(".", _SCALE_RE.sub("", "".join(out)))


def _without_thousand_points(text: str, allowed: List[object]) -> str:
    """1.571,11 read as 1571.11. "4.927" alone may also be a decimal: it is read as 4927 only if the data has that."""
    known = {str(a).lstrip("+-\u2212").replace(",", "") for a in allowed}

    def read(m: "re.Match[str]") -> str:
        written = m.group(0)
        number = written.replace(".", "").replace(",", ".")
        sure = "," in written or written.count(".") > 1
        return number if sure or (number in known and written not in known) else written

    return _VN_THOUSANDS_RE.sub(read, text)


def verify(answer: str, allowed: Iterable[object]) -> Tuple[bool, List[str], List[str]]:
    allowed = list(allowed)
    return verify_numeric_grounding(_plain(_without_thousand_points(answer, allowed)), allowed)  # type: ignore[arg-type]


def without_bad_sentences(answer: str, allowed: List[str], min_share: float) -> Optional[Tuple[str, int]]:
    """The answer minus the sentences with unverified numbers, and how many went.

    None when the first sentence (the answer itself) would go, or less than `min_share` of the text would stay.
    """
    lines: List[str] = []
    dropped, first = 0, True
    emptied = False  # lines were dropped since the last one kept
    for line in answer.splitlines():
        if not line.strip():
            lines.append(line)
            continue
        kept = []
        for piece in _sentences(line):
            if verify(piece, allowed)[0]:
                kept.append(piece)
            elif first:
                return None
            else:
                dropped += 1
            first = False
        if not kept:
            emptied = True
            continue
        if emptied and line.rstrip().endswith(":") and lines and lines[-1].rstrip().endswith(":"):
            lines.pop()  # everything under the previous heading went
        emptied = False
        lines.append(" ".join(kept))
    # A heading whose list is gone says nothing.
    while lines and (not lines[-1].strip() or lines[-1].rstrip().endswith(":")):
        lines.pop()
    text = "\n".join(lines).strip()
    if not text or len(text) < min_share * len(answer.strip()) or not verify(text, allowed)[0]:
        return None
    return text, dropped


def check(answer: str, allowed: List[str], min_share: float = 0.6) -> Grounded:
    """Verify an answer; when only side sentences fail, keep the rest."""
    passed, checked, rejected = verify(answer, allowed)
    if answer and not passed:
        rest = without_bad_sentences(answer, allowed, min_share)
        if rest:
            return Grounded(rest[0], True, verify(rest[0], allowed)[1], rejected, rest[1])
    return Grounded(answer, passed, checked, rejected)


def rewrite_request(rejected: List[str]) -> str:
    return ("Your answer contains numbers that do not appear in the data: " + ", ".join(rejected[:12]) +
            ". Write it again with every figure copied exactly as given, with all its decimals: 80.82% stays 80.82%, never "
            "\"over 80%\". Leave a figure out when it is not in the data. Keep the language, the meaning and the citations.")
