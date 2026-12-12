"""HOSE official non-marginable securities lists crawler — OCR seed + daily JSON.

Verified endpoints (docs/phase0/FEASIBILITY_REPORT.md):
  - Notice index:     https://api.hsx.vn/n/api/v1/1/news/cate?aliasCate=tin-tuc/giao-dich-ky-quy
  - Attachments:      https://api.hsx.vn/m/api/v1/1/mediafiles/1/{news_id}
  - Attachment files: https://staticfile.hsx.vn/Uploads/...
  - Live snapshot:    https://api.hsx.vn/l/api/v1/1/securities/margin-trade

Constraints & review focus:
  - Strict <= 1.0 req/s per host with exponential backoff retries.
  - Raw responses cached under `data/bronze_margin_lists/hose/` (gitignored).
  - Review Focus 1: OCR tokens not in the universe are quarantined with
    `reason=unknown_ticker` and never written into the canonical dataset.
  - Review Focus 2: `list_type` for quarterly PDF attachments is classified from
    content via `classify_notice`, not notice title wording.
  - Preserves all HNX rows in `data/margin_ineligible_lists.csv` and writes HOSE
    audit metrics under the `"hose"` key in `data/margin_lists_audit.json`.

CLI:
  python -m ingestion.margin_lists.hose --seed-ocr
  python -m ingestion.margin_lists.hose --daily
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import io
import json
import logging
from pathlib import Path
import re
import sys
import time
from typing import Any, Callable
import unicodedata
from urllib.parse import quote, urlsplit, urlunsplit

import pandas as pd
import requests

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ingestion.margin_lists.store import (  # noqa: E402
    DEFAULT_LISTS_PATH,
    MARGIN_LIST_COLUMNS,
    classify_notice,
    classify_reason,
    ineligible_at,
    load_data_sources_config,
    load_lists,
    normalize_lists_df,
    save_lists,
)

logger = logging.getLogger(__name__)

HSX_NEWS_CATE_URL = "https://api.hsx.vn/n/api/v1/1/news/cate"
HSX_NEWS_ITEM_URL_TEMPLATE = "https://api.hsx.vn/n/api/v1/1/news/{news_id}"
HSX_MEDIA_URL_TEMPLATE = "https://api.hsx.vn/m/api/v1/1/mediafiles/1/{news_id}"
HSX_STATIC_BASE = "https://staticfile.hsx.vn"
HSX_MARGIN_TRADE_URL = "https://api.hsx.vn/l/api/v1/1/securities/margin-trade"
HSX_STOCKS_URL = "https://api.hsx.vn/l/api/v1/1/securities/stock"
HSX_ETFS_URL = "https://api.hsx.vn/l/api/v1/1/securities/etf"
SSI_IBOARD_BASE = "https://iboard-query.ssi.com.vn/stock/exchange"
HSX_MARGIN_ALIAS = "tin-tuc/giao-dich-ky-quy"

DEFAULT_BRONZE_DIR = _REPO_ROOT / "data" / "bronze_margin_lists" / "hose"
DEFAULT_AUDIT_PATH = _REPO_ROOT / "data" / "margin_lists_audit.json"
DEFAULT_COVERAGE_PATH = _REPO_ROOT / "docs" / "phase0" / "margin_lists_coverage.csv"
DEFAULT_UNIVERSE_CSV = _REPO_ROOT / "docs" / "phase0" / "full_market_universe.csv"
DEFAULT_SAMPLES_CSV = _REPO_ROOT / "docs" / "phase0" / "margin_lists_samples.csv"
DEFAULT_DELISTED_CSV = _REPO_ROOT / "data" / "delisted_ohlcv.csv.gz"
DEFAULT_UNIVERSE_HISTORY_CSV = _REPO_ROOT / "data" / "full_market" / "universe_history.csv"

ICT = timezone(timedelta(hours=7))

DEFAULT_HSX_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Origin": "https://www.hsx.vn",
    "Referer": "https://www.hsx.vn/",
}

DEFAULT_SSI_HEADERS: dict[str, str] = {
    "User-Agent": DEFAULT_HSX_HEADERS["User-Agent"],
    "Origin": "https://iboard.ssi.com.vn",
    "Referer": "https://iboard.ssi.com.vn/",
}

# Real HOSE tickers that also appear inside boilerplate headers/company names/reasons
# (e.g. "(NAV)", "TP.HCM", "VND"); only accept them when clearly in the ticker column.
_AMBIGUOUS_TICKERS = frozenset({"NAV", "HCM", "VND"})

# Non-ticker uppercase tokens / Vietnamese boilerplate commonly seen on HOSE PDFs
_BOILERPLATE_TOKENS = frozenset(
    {
        "STT",
        "MCK",
        "HOSE",
        "HNX",
        "UPCOM",
        "BCTC",
        "CTCP",
        "TNHH",
        "UBCK",
        "UBCKNN",
        "QLKD",
        "TTTT",
        "GDKQ",
        "SGDHCM",
        "CONG",
        "C6NG",
        "HOA",
        "VIET",
        "NAM",
        "THONG",
        "TH6NG",
        "BAO",
        "DANH",
        "SACH",
        "ETF",
        "LNST",
        "CBTT",
        "TCNY",
        "TPHCM",
        "QUY",
        "DOC",
        "LAP",
        "HANH",
        "PHUC",
        "CHUNG",
        "KHOAN",
        "KHONG",
        "DIEU",
        "KIEN",
        "GIAO",
        "DICH",
        "THANG",
        "TRANG",
        "NGAY",
        "TEN",
        "CHUC",
        "NIEM",
        "YET",
        "NOI",
        "NHAN",
        "LUU",
        "GIAM",
        "PHO",
        "TONG",
        "MST",
        "QUAN",
        "VN100",
        "VN30",
        "VN50",
        "IPAAM",
        "KIM",
        "VCAM",
        "LAND",
        "HOLDING",
        "CAPITAL",
        "GROUP",
        "CORP",
        "JSC",
        "BH3",
        "BH4",
        "IDICO",
        "HUD1",
        "HUD3",
        "TAICERA",
        "GTNFOODS",
    }
)

_BOILERPLATE_LINE_RE = re.compile(
    r"(?:cộng\s+hòa|cong\s+hoa|độc\s+lập|dqc\s+l[ia]p|doc\s+lap|"
    r"thành\s+phố\s+hồ\s+chí\s+minh|th[aà]nh\s+ph[oốii]\s+h[oồ]\s+ch[ií]|"
    r"căn\s+cứ\s+quyết\s+định|can\s+cu\s+quy[eê6]t|nơi\s+nhận|noi\s+nh[aąq]n|"
    r"ubcknn|hose[_\s]+bm|giám\s+đốc|giam\s+doc|thông\s+báo|th6ng\s+bao|"
    r"^[|¦\[\]\s]*stt\b.*(?:mã|me)\s*c)",
    re.IGNORECASE,
)

_QUARTER_TITLE_RE = re.compile(
    r"(?:qu[ýy]\s*0?[1-4]|q\s*0?[1-4])\s*(?:/|-|\.|năm\s*)?\s*20\d{2}",
    re.IGNORECASE,
)
_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9]{2,7}$")
_OCR_CANDIDATE_RE = re.compile(r"^[A-Z0-9]{3,8}$")
_YEAR_OR_CODE_RE = re.compile(r"^(?:19|20)\d{2}$|^Q[1-4]$|^BH\d+$|^BM\d+$|^T\d{1,2}$")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class HoseNotice:
    news_id: int
    announce_date: str  # YYYY-MM-DD (postedDate in ICT/UTC)
    effective_date: str  # YYYY-MM-DD (publishFrom)
    title: str
    year: int


class _HostPacer:
    """Enforces at most `max_rps` (hard-capped at 1.0 req/s) independently per host."""

    def __init__(
        self,
        max_rps: float = 1.0,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        effective_rps = min(max(float(max_rps), 0.1), 1.0)
        self.min_interval = 1.0 / effective_rps
        self._monotonic = monotonic
        self._sleep = sleep
        self._last_by_host: dict[str, float] = {}

    def wait(self, url: str) -> None:
        host = urlsplit(url).netloc.lower() or "default"
        now = self._monotonic()
        last = self._last_by_host.get(host)
        if last is not None:
            elapsed = now - last
            if elapsed < self.min_interval:
                self._sleep(self.min_interval - elapsed)
        self._last_by_host[host] = self._monotonic()


class HoseHttpClient:
    """Polite HTTP client for HSX/SSI endpoints (<= 1 req/s per host, backoff retries, soft-fail)."""

    def __init__(
        self,
        session: Any = None,
        *,
        max_rps: float = 1.0,
        timeout_s: float = 25.0,
        max_retries: int = 3,
        backoff_base_s: float = 1.5,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.session = session if session is not None else requests.Session()
        if hasattr(self.session, "headers") and isinstance(self.session.headers, dict):
            for k, v in DEFAULT_HSX_HEADERS.items():
                self.session.headers.setdefault(k, v)
        self.pacer = _HostPacer(max_rps=max_rps, monotonic=monotonic, sleep=sleep)
        self.timeout_s = float(timeout_s)
        self.max_retries = max(int(max_retries), 1)
        self.backoff_base_s = float(backoff_base_s)
        self._sleep = sleep
        self.warnings: list[str] = []

    def _warn(self, message: str) -> None:
        logger.warning(message)
        self.warnings.append(message)

    def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any | None:
        """Execute a throttled GET request with exponential backoff on transient failures."""
        for attempt in range(self.max_retries):
            self.pacer.wait(url)
            try:
                resp = self.session.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=self.timeout_s,
                )
            except requests.RequestException as exc:
                if attempt == self.max_retries - 1:
                    self._warn(f"HOSE request failed after {self.max_retries} attempts ({url}): {exc}")
                    return None
                self._sleep(self.backoff_base_s * (2 ** attempt))
                continue

            status = int(getattr(resp, "status_code", 0))
            if status == 200:
                return resp

            if status in (429, 500, 502, 503, 504):
                if attempt == self.max_retries - 1:
                    self._warn(f"HOSE endpoint returned HTTP {status} after retries ({url})")
                    return None
                self._sleep(self.backoff_base_s * (2 ** attempt))
                continue

            self._warn(f"HOSE endpoint returned unexpected HTTP {status} ({url})")
            return None

        return None


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFC", str(value))
    text = _HTML_TAG_RE.sub(" ", text)
    text = text.replace("\xa0", " ").replace("&nbsp;", " ")
    return re.sub(r"\s+", " ", text).strip()


def _encode_url(raw_url: str) -> str:
    parts = urlsplit(raw_url.strip())
    return urlunsplit(
        (parts.scheme, parts.netloc, quote(parts.path, safe="/%"), parts.query, parts.fragment)
    )


def _ts_to_iso_date(ts: Any) -> str:
    if ts is None or ts == "":
        return ""
    try:
        val = float(ts)
        if val <= 0:
            return ""
        # HSX timestamps are epoch seconds (UTC midnight for publishFrom/datePublish, ICT time for postedDate)
        return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return ""


def _quarter_of(iso_date: str) -> str:
    yr, mo = int(iso_date[:4]), int(iso_date[5:7])
    return f"{yr}Q{(mo - 1) // 3 + 1}"


def _extract_quarter_from_title(title: str, fallback_iso_date: str) -> str:
    m = re.search(
        r"(?:qu[ýy]|q)\s*0?([1-4])\s*(?:/|-|\.|năm\s*)?\s*(20\d{2})",
        unicodedata.normalize("NFC", title or ""),
        re.IGNORECASE,
    )
    if m:
        return f"{m.group(2)}Q{m.group(1)}"
    return _quarter_of(fallback_iso_date)


def _is_plausible_rejected_token(token: str, universe_upper: set[str]) -> bool:
    if not token or token in universe_upper or token in _BOILERPLATE_TOKENS:
        return False
    if not _OCR_CANDIDATE_RE.fullmatch(token):
        return False
    if token.isdigit() or _YEAR_OR_CODE_RE.fullmatch(token):
        return False
    if not any("A" <= ch <= "Z" for ch in token):
        return False
    # Exclude Vietnamese words accidentally uppercased in OCR prose if > 4 pure letters
    if token.isalpha() and len(token) > 4:
        return False
    return True


def _scrub_ocr_text(text: str, universe_upper: set[str]) -> str:
    s = unicodedata.normalize("NFC", text or "").replace("\r\n", "\n").replace("\r", "\n")

    # Join wrapped/spaced ETF & fund tickers (e.g. "FUCT VGF3" -> "FUCTVGF3", "FUEIP\n100" -> "FUEIP100")
    def _join_fund(match: re.Match[str]) -> str:
        joined = f"FU{match.group(1)}{match.group(2)}".upper()
        if joined in universe_upper:
            return joined
        return match.group(0)

    s = re.sub(r"\bFU([A-Z]{1,4})[\s\n]+([A-Z0-9]{2,5})\b", _join_fund, s)
    if "E1VFVN30" in universe_upper:
        s = re.sub(r"\bE1[\s\n]+VFVN30\b", "E1VFVN30", s)

    # Remove unambiguous non-ticker references that collide with real HOSE tickers (NAV, HCM)
    # Use horizontal whitespace [ \t] (never \s) so footer patterns never swallow the next page's first row!
    s = re.sub(r"\([ \t]*NAV[ \t]*\)", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\bTP\.?[ \t]*HCM\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:TB-)?SGDHCM\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\b\d+[ \t]*/[ \t]*Q[ĐD]-UBCK(?:NN)?\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\bHOSE[_ \t]+BM[-. \t0-9A-Za-z/]+\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\bTrang[ \t]*\d+[ \t]*/[ \t]*\d+\b", " ", s, flags=re.IGNORECASE)
    return s


def parse_ocr_rows(
    text: str,
    universe: set[str],
) -> tuple[list[tuple[str, str]], list[str]]:
    """Parse OCR text of a HOSE non-marginable list into ((ticker, reason_text), rejected_tokens).

    Review Focus 1: every accepted ticker MUST belong to `universe`; any candidate
    ticker-like token not in `universe` (e.g. `0GC` for `OGC`) is returned in
    `rejected_tokens` for quarantine and never emitted as an accepted row.
    """
    universe_upper = {str(u).strip().upper() for u in universe if str(u).strip()}
    cleaned = _scrub_ocr_text(text, universe_upper)
    lines = [ln.strip() for ln in cleaned.split("\n") if ln.strip()]

    accepted_order: list[str] = []
    accepted_set: set[str] = set()
    accepted_line_idx: dict[str, int] = {}
    rejected_order: list[str] = []
    rejected_set: set[str] = set()

    def _accept(tok: str, line_i: int) -> None:
        if tok in universe_upper and tok not in accepted_set:
            accepted_set.add(tok)
            accepted_order.append(tok)
            accepted_line_idx[tok] = line_i

    def _reject(tok: str) -> None:
        t = tok.upper()
        if t not in rejected_set and _is_plausible_rejected_token(t, universe_upper):
            rejected_set.add(t)
            rejected_order.append(t)

    # Row-anchored patterns:
    # 1) Start-of-line STT + token (tolerating OCR'd vertical table grid lines '|'):
    #    "1. AAN ...", "| 1. | NAV | ...", "2. 0GC ...", "t2 FTM ...", "13. FUCTVGF3 ..."
    row_start_re = re.compile(
        r"^[|¦\[\]\s]*(?:\d{1,3}|[tlI]\d|\d[lI])[.,:;)\s|¦\[\]]+([A-Za-z0-9]{3,8})(?=\s|$|[.,:;|¦\[\]])"
    )
    # 2) Wrapped reason + STT + token on same line (embedded OCR layer quirk in 2022Q1):
    #    "Chring kho6n thuQc di€n cdnh brio2 AST C6ng ty..." / "brio8 DHM"
    inline_stt_re = re.compile(
        r"(?:[a-zA-Z])\s*(\d{1,3})[.,]?\s+([A-Z0-9]{3,8})(?=\s|$)"
    )
    # 3) Glued ticker suffix on noisy embedded OCR (e.g. "AmCHP", "BCTCDAG")
    glued_re = re.compile(r"(?:(?<=[a-z])|(?<=BCTC))([A-Z]{3,4})\b")
    # 4) General uppercase alphanumeric tokens on a table line
    upper_tok_re = re.compile(r"\b([A-Z0-9]{3,8})\b")

    for idx, line in enumerate(lines):
        if _BOILERPLATE_LINE_RE.search(line):
            continue

        # Pass A: row-anchored start-of-line token
        m_start = row_start_re.match(line)
        if m_start:
            raw_cand = m_start.group(1)
            cand = raw_cand.upper()
            if cand in universe_upper:
                _accept(cand, idx)
            elif not raw_cand.islower():
                _reject(cand)

        # Pass B: inline wrapped STT + ticker
        for m_in in inline_stt_re.finditer(line):
            cand = m_in.group(2).upper()
            if cand in universe_upper:
                _accept(cand, idx)
            else:
                _reject(cand)

        # Pass C: standalone uppercase tokens on non-boilerplate lines
        standalone = line.strip().upper()
        for m_tok in upper_tok_re.finditer(line):
            tok = m_tok.group(1)
            if tok in universe_upper:
                if tok in _AMBIGUOUS_TICKERS and standalone != tok and not (
                    m_start and m_start.group(1).upper() == tok
                ):
                    continue
                _accept(tok, idx)
            elif any(ch.isdigit() for ch in tok) and any("A" <= ch <= "Z" for ch in tok):
                # Mixed letter+digit token (e.g. 0GC, H0T, COMA18) not in universe
                _reject(tok)
            elif standalone == tok:
                _reject(tok)

        # Pass D: glued 3-4 letter ticker at end of noisy OCR word (e.g. AmCHP, BCTCDAG)
        for m_gl in glued_re.finditer(line):
            tok = m_gl.group(1)
            if tok in universe_upper and tok not in _AMBIGUOUS_TICKERS:
                _accept(tok, idx)

    # Extract best-effort reason text per accepted ticker from its surrounding lines
    reason_cue_re = re.compile(
        r"(Chứng khoán|Ch[ứui]ng\s+kho|Lợi nhuận|L[ợo]i\s+nhu|Thời gian|Th[ờo]i\s+gian|"
        r"Chưa đủ|Báo cáo|B[áa]o\s+c|BCTC|Công ty chậm|Công ty nhận|Quỹ đầu tư|Giá trị tài sản|"
        r"Tổ chức niêm yết|Vi phạm)",
        re.IGNORECASE,
    )
    ordered_idx = sorted(accepted_line_idx.values())
    rows_out: list[tuple[str, str]] = []
    for tk in accepted_order:
        start_i = accepted_line_idx[tk]
        # Bound reason slice to at most 4 lines or before next accepted ticker's line
        next_indices = [i for i in ordered_idx if i > start_i]
        end_i = min(start_i + 4, next_indices[0] if next_indices else len(lines))
        chunk = " ".join(lines[start_i:end_i])
        m_cue = reason_cue_re.search(chunk)
        if m_cue:
            rsn = _clean_text(chunk[m_cue.start() :])[:400]
        else:
            rsn = _clean_text(lines[start_i])[:400]
        rows_out.append((tk, rsn or "Không đủ điều kiện giao dịch ký quỹ"))

    return rows_out, rejected_order


def parse_ocr_text(text: str, universe: set[str]) -> tuple[list[str], list[str]]:
    """Extract (accepted_tickers, rejected_tokens) from OCR text validated against `universe`.

    Every ticker in `accepted_tickers` is guaranteed to belong to `universe`.
    Candidate tokens absent from `universe` (e.g. OCR misreads like `0` vs `O`)
    are returned in `rejected_tokens` for quarantine (`reason=unknown_ticker`).
    """
    rows, rejected = parse_ocr_rows(text, universe)
    return [tk for tk, _ in rows], rejected


def parse_margin_trade_payload(
    payload: dict[str, Any] | list[dict[str, Any]],
    *,
    as_of: date | None = None,
    source_url: str = HSX_MARGIN_TRADE_URL,
    fetched_at: str | None = None,
) -> pd.DataFrame:
    """Parse HSX `securities/margin-trade` JSON payload into the Task 1 schema."""
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, dict):
            items = data.get("list") or []
        elif isinstance(data, list):
            items = data
        else:
            items = payload.get("list") or []
    else:
        items = []

    ann_date = (as_of or date.today()).isoformat()
    fetched = fetched_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    records: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        tk = _clean_text(item.get("securitiesCode") or item.get("code")).upper()
        if not tk or not _TICKER_RE.fullmatch(tk):
            continue
        rsn = _clean_text(item.get("reason"))
        eff = _ts_to_iso_date(item.get("datePublish")) or ann_date
        records.append(
            {
                "announce_date": ann_date,
                "effective_date": eff,
                "exchange": "HOSE",
                "ticker": tk,
                "list_type": "full_list",
                "reason_code": classify_reason(rsn),
                "reason_text": rsn or "Không đủ điều kiện giao dịch ký quỹ",
                "source_url": source_url,
                "fetched_at": fetched,
                "parse_method": "json",
            }
        )

    if not records:
        return pd.DataFrame(columns=MARGIN_LIST_COLUMNS)
    return normalize_lists_df(pd.DataFrame(records))


def snapshot_margin_trade(
    *,
    as_of: date | None = None,
    bronze_dir: Path | str | None = None,
    config_path: Path | str | None = None,
    session: Any = None,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> pd.DataFrame:
    """Fetch the live HOSE non-marginable list from `api.hsx.vn/l/api/v1/1/securities/margin-trade`."""
    cfg = load_data_sources_config(config_path)
    hose_cfg = (cfg.get("margin_lists") or {}).get("hose") or {}
    client = HoseHttpClient(
        session=session,
        max_rps=float(hose_cfg.get("max_rps", 1.0)),
        timeout_s=float(hose_cfg.get("timeout_s", 25.0)),
        max_retries=int(hose_cfg.get("max_retries", 3)),
        backoff_base_s=float(hose_cfg.get("backoff_base_s", 1.5)),
        monotonic=monotonic,
        sleep=sleep,
    )

    page_size = int(hose_cfg.get("margin_trade_page_size", 200))
    all_items: list[dict[str, Any]] = []
    page = 1
    while True:
        resp = client.get(
            HSX_MARGIN_TRADE_URL,
            params={"pageIndex": page, "pageSize": page_size},
        )
        if resp is None:
            break
        try:
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001
            client._warn(f"Failed to decode margin-trade JSON (page {page}): {exc}")
            break
        data = payload.get("data") if isinstance(payload, dict) else None
        items = (data.get("list") if isinstance(data, dict) else payload) or []
        if not isinstance(items, list) or not items:
            break
        all_items.extend(items)
        paging = data.get("paging") if isinstance(data, dict) else None
        total_pages = int((paging or {}).get("totalPages") or 1)
        if page >= total_pages or len(items) < page_size:
            break
        page += 1

    if bronze_dir is not None and all_items:
        b_dir = Path(bronze_dir)
        b_dir.mkdir(parents=True, exist_ok=True)
        snap_date = (as_of or date.today()).isoformat()
        (b_dir / f"margin_trade_{snap_date}.json").write_text(
            json.dumps(all_items, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return parse_margin_trade_payload(
        all_items,
        as_of=as_of,
        source_url=HSX_MARGIN_TRADE_URL,
    )


def parse_adhoc_notice_title(title: str) -> list[tuple[str, str]]:
    """Extract `[(ticker, list_type), ...]` from an ad-hoc HOSE notice title.

    Returns an empty list for quarterly full-list notices (which carry their
    tickers in the PDF attachment rather than in the title).
    """
    clean = _clean_text(title)
    if not clean:
        return []

    # Quarterly full-list notices (even when mislabelled "bổ sung") carry a quarter tag
    # and attach the full quarterly PDF rather than listing tickers in the title.
    if _QUARTER_TITLE_RE.search(clean):
        return []

    # Locate the ticker suffix after "giao dịch ký quỹ" (handles dash-less 2022-2024 titles too),
    # falling back to splitting on the first "-" if that phrase is absent.
    m_gdkq = re.search(r"giao\s+d[ịi]ch\s+k[ýy]\s+qu[ỹy]", clean, re.IGNORECASE)
    if m_gdkq:
        prefix = clean[: m_gdkq.start()]
        suffix = clean[m_gdkq.end() :]
    elif "-" in clean:
        prefix, suffix = clean.split("-", 1)
    else:
        return []

    pl = prefix.lower()
    has_add = any(kw in pl for kw in ("bổ sung", "đưa vào", "thêm vào"))
    has_rem = any(kw in pl for kw in ("ra khỏi", "đưa ra", "loại khỏi", "rút khỏi"))
    default_action = "removal" if (has_rem and not has_add) else "addition"

    # Left-to-right token scanner over the suffix: cues switch between addition and removal.
    token_re = re.compile(
        r"(?P<add>(?:đưa\s+vào|bổ\s+sung|\bvào\b))"
        r"|(?P<rem>(?:đưa\s+ra|\bra\b|h[ủu][yỷ]))"
        r"|(?P<tk>\b[A-Z][A-Z0-9]{2,7}\b)",
        re.IGNORECASE,
    )

    results: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    current_action = default_action

    for m in token_re.finditer(suffix):
        if m.group("add"):
            current_action = "addition"
        elif m.group("rem"):
            current_action = "removal"
        elif m.group("tk"):
            raw_tk = m.group("tk")
            # Tickers in HSX titles are always uppercase (avoid matching lowercase Vietnamese words)
            if raw_tk != raw_tk.upper():
                continue
            if raw_tk in _BOILERPLATE_TOKENS or _YEAR_OR_CODE_RE.fullmatch(raw_tk):
                continue
            key = (raw_tk, current_action)
            if key not in seen:
                seen.add(key)
                results.append(key)

    return results


def _ocr_pdf_default(pdf_path: Path) -> tuple[str, str]:
    """Extract text from a HOSE PDF using Tesseract OCR (vie+eng) or embedded PDF text.

    Returns `(text, parse_method)` where `parse_method` is `'ocr'` or `'pdf_text'`.
    Lazily imports `pytesseract` / `pdf2image` so core runtime and tests stay lightweight.
    """
    embedded_text = ""
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(pdf_path))
        embedded_text = "\n".join((p.extract_text() or "") for p in reader.pages).strip()
    except Exception as exc:  # noqa: BLE001
        logger.debug("pypdf text extraction skipped for %s: %s", pdf_path.name, exc)

    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        if len(embedded_text) >= 200:
            return embedded_text, "pdf_text"
        raise RuntimeError(
            "pytesseract/Pillow not installed; install OCR dependencies (tesseract-ocr, "
            "tesseract-ocr-vie, poppler-utils, pytesseract, pdf2image) to OCR scanned HOSE PDFs."
        )

    images: list[Any] = []
    try:
        from pdf2image import convert_from_path

        images = convert_from_path(str(pdf_path), dpi=300)
    except Exception as exc:  # noqa: BLE001
        logger.warning("pdf2image failed for %s (%s); falling back to embedded PDF images", pdf_path.name, exc)
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(pdf_path))
            for page in reader.pages:
                for img_obj in page.images:
                    images.append(Image.open(io.BytesIO(img_obj.data)))
        except Exception as img_exc:  # noqa: BLE001
            if len(embedded_text) >= 200:
                return embedded_text, "pdf_text"
            raise RuntimeError(f"Could not render PDF pages for {pdf_path.name}: {img_exc}") from exc

    if not images:
        if len(embedded_text) >= 200:
            return embedded_text, "pdf_text"
        return "", "ocr"

    page_texts: list[str] = []
    for img in images:
        # Taking the Red channel suppresses red official HOSE ink stamps while keeping black text dark.
        rgb = img.convert("RGB")
        red_channel = rgb.split()[0]
        full_txt = pytesseract.image_to_string(
            red_channel,
            lang="vie+eng",
            config="--oem 3 --psm 6",
        )
        page_texts.append(full_txt)

    return "\n".join(page_texts), "ocr"


def load_hose_universe(
    *,
    session: Any = None,
    include_live: bool = True,
    extra_notice_titles: list[str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> set[str]:
    """Build the HOSE ticker universe (listed stocks, ETFs, funds, delisted/UPCoM transfers).

    Combines committed repo CSVs with optional live official exchange/SSI directories so
    historical 2022-2026 HOSE securities are validated honestly without fabricating symbols.
    """
    universe: set[str] = set()

    if DEFAULT_UNIVERSE_CSV.exists():
        df_u = pd.read_csv(DEFAULT_UNIVERSE_CSV, dtype=str)
        if "ticker" in df_u.columns and "exchange" in df_u.columns:
            universe |= set(
                df_u.loc[df_u["exchange"].str.upper() == "HOSE", "ticker"]
                .dropna()
                .str.strip()
                .str.upper()
            )

    if DEFAULT_UNIVERSE_HISTORY_CSV.exists():
        df_uh = pd.read_csv(DEFAULT_UNIVERSE_HISTORY_CSV, dtype=str)
        if "ticker" in df_uh.columns:
            if "exchange" in df_uh.columns:
                universe |= set(
                    df_uh.loc[df_uh["exchange"].str.upper() == "HOSE", "ticker"]
                    .dropna()
                    .str.strip()
                    .str.upper()
                )
            else:
                universe |= set(df_uh["ticker"].dropna().str.strip().str.upper())

    if DEFAULT_DELISTED_CSV.exists():
        df_d = pd.read_csv(DEFAULT_DELISTED_CSV, dtype=str, usecols=["ticker", "exchange"])
        universe |= set(
            df_d.loc[df_d["exchange"].str.upper() == "HOSE", "ticker"]
            .dropna()
            .str.strip()
            .str.upper()
        )

    if DEFAULT_SAMPLES_CSV.exists():
        df_s = pd.read_csv(DEFAULT_SAMPLES_CSV, dtype=str, usecols=["ticker", "exchange"])
        universe |= set(
            df_s.loc[df_s["exchange"].str.upper() == "HOSE", "ticker"]
            .dropna()
            .str.strip()
            .str.upper()
        )

    if extra_notice_titles:
        for title in extra_notice_titles:
            for tk, _ in parse_adhoc_notice_title(title):
                universe.add(tk)

    if include_live:
        client = HoseHttpClient(session=session, max_rps=1.0, sleep=sleep, monotonic=monotonic)
        for ep_url, page_size in ((HSX_STOCKS_URL, 200), (HSX_ETFS_URL, 200), (HSX_MARGIN_TRADE_URL, 200)):
            page = 1
            while True:
                resp = client.get(ep_url, params={"pageIndex": page, "pageSize": page_size})
                if resp is None:
                    break
                try:
                    data = (resp.json() or {}).get("data") or {}
                except Exception:  # noqa: BLE001
                    break
                items = data.get("list") or []
                for it in items:
                    tk = _clean_text(it.get("code") or it.get("securitiesCode")).upper()
                    if tk and _TICKER_RE.fullmatch(tk):
                        universe.add(tk)
                total_pages = int(((data.get("paging") or {}).get("totalPages")) or 1)
                if page >= total_pages or not items:
                    break
                page += 1

        # SSI iBoard hose (includes closed-end funds) + upcom (captures HOSE->UPCoM transfers)
        for ex in ("hose", "upcom"):
            resp = client.get(f"{SSI_IBOARD_BASE}/{ex}", headers=DEFAULT_SSI_HEADERS)
            if resp is None:
                continue
            try:
                items = (resp.json() or {}).get("data") or []
            except Exception:  # noqa: BLE001
                continue
            for it in items:
                tk = _clean_text(it.get("stockSymbol")).upper()
                if tk and _TICKER_RE.fullmatch(tk):
                    universe.add(tk)

    return {t for t in universe if t and _TICKER_RE.fullmatch(t)}


def verify_quarter_counts(
    counts_by_quarter: dict[str, int],
    *,
    coverage_csv: Path | str = DEFAULT_COVERAGE_PATH,
    min_quarter: str = "2022Q1",
    max_quarter: str = "2026Q4",
) -> dict[str, Any]:
    """Compare OCR'd HOSE ticker counts per quarter against Phase 0 `margin_lists_coverage.csv`."""
    cov_path = Path(coverage_csv)
    if not cov_path.exists():
        return {
            "checked_quarters": 0,
            "matched_quarters": [],
            "ocr_mismatch": [],
            "all_matched": True,
            "warning": f"Coverage file not found: {cov_path}",
        }

    cov = pd.read_csv(cov_path)
    hose = cov.loc[
        (cov["exchange"].astype(str).str.upper() == "HOSE")
        & (cov["found"].astype(str).str.lower() == "true")
    ].copy()
    hose["n_tickers_num"] = pd.to_numeric(hose["n_tickers"], errors="coerce")
    hose = hose.loc[hose["n_tickers_num"].notna()].copy()
    hose["quarter"] = hose["quarter"].astype(str).str.strip()
    hose = hose.loc[(hose["quarter"] >= min_quarter) & (hose["quarter"] <= max_quarter)]
    hose = hose.sort_values("quarter")

    matched: list[str] = []
    mismatches: list[dict[str, Any]] = []
    for _, row in hose.iterrows():
        q = str(row["quarter"])
        expected = int(row["n_tickers_num"])
        observed = int(counts_by_quarter.get(q, 0))
        if observed == expected:
            matched.append(q)
        else:
            mismatches.append(
                {
                    "quarter": q,
                    "expected_n_tickers": expected,
                    "observed_n_tickers": observed,
                }
            )

    return {
        "checked_quarters": len(hose),
        "matched_quarters": matched,
        "ocr_mismatch": mismatches,
        "all_matched": len(mismatches) == 0,
    }


def fetch_hose_notices(
    since: date,
    *,
    until: date | None = None,
    include_full_lists: bool = True,
    bronze_dir: Path | str | None = None,
    config_path: Path | str | None = None,
    session: Any = None,
    use_cache: bool = False,
    universe: set[str] | None = None,
    live_reasons: dict[str, str] | None = None,
    ocr_fn: Callable[[Path], str | tuple[str, str]] | None = None,
    coverage_csv: Path | str = DEFAULT_COVERAGE_PATH,
    audit_out: dict[str, Any] | None = None,
    quarantine_out: list[dict[str, Any]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> pd.DataFrame:
    """Fetch HOSE margin-ineligibility notices from `since` through `until` (default today).

    - Ad-hoc notices with tickers in the title are parsed directly from the JSON index
      (`parse_method='json'`), including combined add+remove notices.
    - Quarterly/attachment notices (when `include_full_lists=True`) download their PDF
      attachment via `mediafiles/1/{id}`, run `ocr_fn` (or Tesseract/pypdf default),
      validate tickers against `universe` (quarantining unknown tokens with
      `reason='unknown_ticker'`), and classify `list_type` from content via `classify_notice`.
    """
    end_date = until or date.today()
    cfg = load_data_sources_config(config_path)
    hose_cfg = (cfg.get("margin_lists") or {}).get("hose") or {}
    page_size = int(hose_cfg.get("page_size", 50))

    b_dir = Path(bronze_dir) if bronze_dir is not None else DEFAULT_BRONZE_DIR
    b_dir.mkdir(parents=True, exist_ok=True)
    pdfs_dir = b_dir / "pdfs"
    pdfs_dir.mkdir(parents=True, exist_ok=True)

    client = HoseHttpClient(
        session=session,
        max_rps=float(hose_cfg.get("max_rps", 1.0)),
        timeout_s=float(hose_cfg.get("timeout_s", 25.0)),
        max_retries=int(hose_cfg.get("max_retries", 3)),
        backoff_base_s=float(hose_cfg.get("backoff_base_s", 1.5)),
        monotonic=monotonic,
        sleep=sleep,
    )

    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Paginate HSX news/cate for giao-dich-ky-quy
    all_raw: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    page = 1
    while True:
        idx_cache = b_dir / f"index_{since.isoformat()}_{end_date.isoformat()}_p{page}.json"
        if use_cache and idx_cache.exists():
            payload = json.loads(idx_cache.read_text(encoding="utf-8"))
        else:
            resp = client.get(
                HSX_NEWS_CATE_URL,
                params={
                    "pageIndex": page,
                    "pageSize": page_size,
                    "startDate": since.isoformat(),
                    "endDate": end_date.isoformat(),
                    "aliasCate": HSX_MARGIN_ALIAS,
                },
            )
            if resp is None:
                break
            try:
                payload = resp.json()
            except Exception as exc:  # noqa: BLE001
                client._warn(f"Failed to decode HOSE notice index JSON (page {page}): {exc}")
                break
            idx_cache.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        data = payload.get("data") if isinstance(payload, dict) else None
        items = (data.get("list") if isinstance(data, dict) else None) or []
        if not items:
            break
        new_in_page = 0
        for it in items:
            nid = int(it.get("id") or 0)
            if nid and nid not in seen_ids:
                seen_ids.add(nid)
                all_raw.append(it)
                new_in_page += 1

        paging = data.get("paging") if isinstance(data, dict) else None
        total_pages = int((paging or {}).get("totalPages") or 1)
        if page >= total_pages or len(items) < page_size or new_in_page == 0:
            break
        page += 1

    # Build chronological notice list within [since, end_date]
    notices: list[HoseNotice] = []
    for it in all_raw:
        nid = int(it.get("id") or 0)
        ann = _ts_to_iso_date(it.get("postedDate") or it.get("publishFrom"))
        eff = _ts_to_iso_date(it.get("publishFrom") or it.get("postedDate")) or ann
        title = _clean_text(it.get("title"))
        if not nid or not ann:
            continue
        if not (since.isoformat() <= ann <= end_date.isoformat()):
            continue
        notices.append(
            HoseNotice(
                news_id=nid,
                announce_date=ann,
                effective_date=eff,
                title=title,
                year=int(ann[:4]),
            )
        )
    notices.sort(key=lambda n: (n.announce_date, n.news_id))

    # Build/augment universe if full-list PDF parsing will run
    active_universe: set[str] | None = (
        {str(t).strip().upper() for t in universe if str(t).strip()}
        if universe is not None
        else None
    )
    if include_full_lists and active_universe is None:
        active_universe = load_hose_universe(
            session=session,
            include_live=(session is None),
            extra_notice_titles=[n.title for n in notices],
            sleep=sleep,
            monotonic=monotonic,
        )

    reasons_lookup = {k.upper(): v for k, v in (live_reasons or {}).items()}
    frames: list[pd.DataFrame] = []
    prev_full: set[str] = set()
    quarantine_rows: list[dict[str, Any]] = []
    per_notice: list[dict[str, Any]] = []
    unparsed_notices: list[dict[str, Any]] = []
    rows_per_quarter: dict[str, int] = {}
    parse_method_by_quarter: dict[str, str] = {}

    for notice in notices:
        adhoc_pairs = parse_adhoc_notice_title(notice.title)
        if adhoc_pairs:
            src_url = HSX_NEWS_ITEM_URL_TEMPLATE.format(news_id=notice.news_id)
            recs: list[dict[str, str]] = []
            for tk, ltype in adhoc_pairs:
                if ltype == "removal":
                    rsn = f"Đưa ra khỏi danh sách không đủ điều kiện GDKQ ({notice.title})"
                    rc = "eligible_restored"
                else:
                    rsn = reasons_lookup.get(tk) or notice.title
                    rc = classify_reason(rsn)
                recs.append(
                    {
                        "announce_date": notice.announce_date,
                        "effective_date": notice.effective_date,
                        "exchange": "HOSE",
                        "ticker": tk,
                        "list_type": ltype,
                        "reason_code": rc,
                        "reason_text": rsn,
                        "source_url": src_url,
                        "fetched_at": fetched_at,
                        "parse_method": "json",
                    }
                )
            df_adhoc = normalize_lists_df(pd.DataFrame(recs))
            frames.append(df_adhoc)
            per_notice.append(
                {
                    "news_id": notice.news_id,
                    "quarter": _quarter_of(notice.announce_date),
                    "announce_date": notice.announce_date,
                    "title": notice.title,
                    "list_type": "mixed" if len({lt for _, lt in adhoc_pairs}) > 1 else adhoc_pairs[0][1],
                    "parse_method": "json",
                    "rows": int(len(df_adhoc)),
                    "source_url": src_url,
                }
            )
            continue

        if not include_full_lists:
            continue

        # Attachment / quarterly PDF notice
        quarter = _extract_quarter_from_title(notice.title, notice.announce_date)
        meta_cache = pdfs_dir / f"{quarter}_{notice.news_id}_meta.json"
        if use_cache and meta_cache.exists():
            media_payload = json.loads(meta_cache.read_text(encoding="utf-8"))
        else:
            media_url = HSX_MEDIA_URL_TEMPLATE.format(news_id=notice.news_id)
            media_resp = client.get(
                media_url,
                params={"pageIndex": 1, "pageSize": 10, "year": notice.year},
            )
            if media_resp is None:
                unparsed_notices.append(
                    {
                        "news_id": notice.news_id,
                        "quarter": quarter,
                        "announce_date": notice.announce_date,
                        "title": notice.title,
                        "reason": "media_fetch_failed",
                    }
                )
                continue
            try:
                media_payload = media_resp.json()
            except Exception as exc:  # noqa: BLE001
                client._warn(f"Failed to decode mediafiles JSON for news {notice.news_id}: {exc}")
                unparsed_notices.append(
                    {
                        "news_id": notice.news_id,
                        "quarter": quarter,
                        "announce_date": notice.announce_date,
                        "title": notice.title,
                        "reason": "media_decode_failed",
                    }
                )
                continue
            meta_cache.write_text(json.dumps(media_payload, ensure_ascii=False, indent=2), encoding="utf-8")

        files = ((media_payload.get("data") or {}).get("list")) or []
        pdf_files = [
            f
            for f in files
            if str(f.get("fileType") or "").lower() == ".pdf"
            or str(f.get("filePath") or "").lower().endswith(".pdf")
        ]
        if not pdf_files:
            unparsed_notices.append(
                {
                    "news_id": notice.news_id,
                    "quarter": quarter,
                    "announce_date": notice.announce_date,
                    "title": notice.title,
                    "reason": "no_pdf_attachment",
                }
            )
            continue

        raw_path = str(pdf_files[0].get("filePath") or "").strip()
        if raw_path.startswith("~/"):
            pdf_url = _encode_url(f"{HSX_STATIC_BASE}/{raw_path[2:]}")
        elif raw_path.startswith("/"):
            pdf_url = _encode_url(f"{HSX_STATIC_BASE}{raw_path}")
        elif raw_path.startswith("http"):
            pdf_url = _encode_url(raw_path)
        else:
            pdf_url = _encode_url(f"{HSX_STATIC_BASE}/{raw_path}")

        pdf_cache = pdfs_dir / f"{quarter}_{notice.news_id}.pdf"
        if not (use_cache and pdf_cache.exists()):
            pdf_resp = client.get(pdf_url)
            if pdf_resp is None or not getattr(pdf_resp, "content", b""):
                unparsed_notices.append(
                    {
                        "news_id": notice.news_id,
                        "quarter": quarter,
                        "announce_date": notice.announce_date,
                        "title": notice.title,
                        "source_url": pdf_url,
                        "reason": "pdf_download_failed",
                    }
                )
                continue
            pdf_cache.write_bytes(pdf_resp.content)

        # OCR / extract text from PDF
        ocr_txt_cache = pdfs_dir / f"{quarter}_{notice.news_id}.ocr.txt"
        parse_method = "ocr"
        try:
            if ocr_fn is not None:
                res = ocr_fn(pdf_cache)
                if isinstance(res, tuple):
                    ocr_text, parse_method = res
                else:
                    ocr_text = str(res)
            elif use_cache and ocr_txt_cache.exists():
                ocr_text = ocr_txt_cache.read_text(encoding="utf-8")
            else:
                ocr_text, parse_method = _ocr_pdf_default(pdf_cache)
                ocr_txt_cache.write_text(ocr_text, encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            client._warn(f"OCR failed for {pdf_cache.name} ({pdf_url}): {exc}")
            unparsed_notices.append(
                {
                    "news_id": notice.news_id,
                    "quarter": quarter,
                    "announce_date": notice.announce_date,
                    "title": notice.title,
                    "source_url": pdf_url,
                    "reason": f"ocr_error: {type(exc).__name__}: {exc}",
                }
            )
            continue

        parsed_rows, rejected_tokens = parse_ocr_rows(ocr_text, active_universe or set())

        # Review Focus 1: quarantine every rejected OCR token with reason=unknown_ticker
        for bad_tok in rejected_tokens:
            quarantine_rows.append(
                {
                    "announce_date": notice.announce_date,
                    "quarter": quarter,
                    "exchange": "HOSE",
                    "news_id": notice.news_id,
                    "token": bad_tok,
                    "reason": "unknown_ticker",
                    "source_url": pdf_url,
                    "fetched_at": fetched_at,
                }
            )

        if not parsed_rows:
            unparsed_notices.append(
                {
                    "news_id": notice.news_id,
                    "quarter": quarter,
                    "announce_date": notice.announce_date,
                    "title": notice.title,
                    "source_url": pdf_url,
                    "reason": "zero_tickers_parsed",
                }
            )
            continue

        # Review Focus 2: classify from content (overlap vs prev_full), never title alone
        tickers = [tk for tk, _ in parsed_rows]
        list_type = classify_notice(
            tickers,
            prev_full,
            title=notice.title,
            config_path=config_path,
        )
        if list_type == "full_list":
            prev_full = set(tickers)
            rows_per_quarter[quarter] = len(tickers)
            parse_method_by_quarter[quarter] = parse_method

        pdf_records = [
            {
                "announce_date": notice.announce_date,
                "effective_date": notice.effective_date,
                "exchange": "HOSE",
                "ticker": tk,
                "list_type": list_type,
                "reason_code": classify_reason(rsn),
                "reason_text": rsn,
                "source_url": pdf_url,
                "fetched_at": fetched_at,
                "parse_method": parse_method,
            }
            for tk, rsn in parsed_rows
        ]
        df_pdf = normalize_lists_df(pd.DataFrame(pdf_records))
        frames.append(df_pdf)
        per_notice.append(
            {
                "news_id": notice.news_id,
                "quarter": quarter,
                "announce_date": notice.announce_date,
                "title": notice.title,
                "list_type": list_type,
                "parse_method": parse_method,
                "rows": int(len(df_pdf)),
                "rejected_tokens": len(rejected_tokens),
                "source_url": pdf_url,
            }
        )

    out = (
        normalize_lists_df(pd.concat(frames, ignore_index=True))
        if frames
        else pd.DataFrame(columns=MARGIN_LIST_COLUMNS)
    )

    if quarantine_out is not None:
        quarantine_out.extend(quarantine_rows)

    if quarantine_rows:
        q_path = b_dir / "quarantine.csv"
        pd.DataFrame(quarantine_rows).to_csv(q_path, index=False)

    if audit_out is not None:
        verification = verify_quarter_counts(rows_per_quarter, coverage_csv=coverage_csv)
        full_quarters = sorted(rows_per_quarter.keys())
        audit_out.clear()
        audit_out.update(
            {
                "generated_at_utc": fetched_at,
                "exchange": "HOSE",
                "since": since.isoformat(),
                "until": end_date.isoformat(),
                "total_rows": int(len(out)),
                "unique_tickers": int(out["ticker"].nunique()) if not out.empty else 0,
                "full_list_quarters_count": len(full_quarters),
                "full_list_quarters": full_quarters,
                "rows_per_quarter": rows_per_quarter,
                "parse_method_by_quarter": parse_method_by_quarter,
                "matched_quarters": verification["matched_quarters"],
                "ocr_mismatch": verification["ocr_mismatch"],
                "quarantine_count": len(quarantine_rows),
                "quarantine_sample": quarantine_rows[:50],
                "unparsed_notices": unparsed_notices,
                "warnings": client.warnings,
                "per_notice": per_notice,
            }
        )

    return out


def _write_hose_audit(audit_path: Path, hose_audit: dict[str, Any]) -> None:
    """Write HOSE audit payload under the `"hose"` key without disturbing existing HNX keys."""
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if audit_path.exists():
        try:
            loaded = json.loads(audit_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except json.JSONDecodeError:
            existing = {}
    existing["hose"] = hose_audit
    audit_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")


def run_seed_ocr(
    *,
    since: date = date(2022, 1, 1),
    until: date | None = None,
    output_path: Path | str = DEFAULT_LISTS_PATH,
    audit_path: Path | str = DEFAULT_AUDIT_PATH,
    bronze_dir: Path | str = DEFAULT_BRONZE_DIR,
    coverage_csv: Path | str = DEFAULT_COVERAGE_PATH,
    use_cache: bool = False,
    session: Any = None,
    universe: set[str] | None = None,
    ocr_fn: Callable[[Path], str | tuple[str, str]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Run full HOSE historical OCR seed + live JSON reconciliation without touching HNX rows."""
    end_date = until or date.today()
    out_p = Path(output_path)
    audit_p = Path(audit_path)

    live_df = snapshot_margin_trade(
        as_of=end_date,
        bronze_dir=bronze_dir,
        session=session,
        sleep=sleep,
        monotonic=monotonic,
    )
    live_reasons = (
        dict(zip(live_df["ticker"], live_df["reason_text"])) if not live_df.empty else {}
    )

    hose_audit: dict[str, Any] = {}
    hose_df = fetch_hose_notices(
        since=since,
        until=end_date,
        include_full_lists=True,
        bronze_dir=bronze_dir,
        session=session,
        use_cache=use_cache,
        universe=universe,
        live_reasons=live_reasons,
        ocr_fn=ocr_fn,
        coverage_csv=coverage_csv,
        audit_out=hose_audit,
        sleep=sleep,
        monotonic=monotonic,
    )

    # Preserve all non-HOSE (HNX) rows verbatim
    if out_p.exists():
        existing = load_lists(out_p)
        other_ex = existing.loc[existing["exchange"] != "HOSE"]
        combined = (
            pd.concat([other_ex, hose_df], ignore_index=True)
            if not other_ex.empty
            else hose_df
        )
    else:
        combined = hose_df

    save_lists(combined, out_p)

    # Reconcile seeded HOSE history against live margin-trade snapshot
    history_live = ineligible_at(hose_df, as_of=end_date, exchange="HOSE")
    api_live = set(live_df["ticker"]) if not live_df.empty else set()
    hose_audit["mode"] = "seed_ocr"
    hose_audit["live_snapshot_count"] = len(api_live)
    hose_audit["history_as_of_count"] = len(history_live)
    hose_audit["matches_live_snapshot"] = history_live == api_live
    hose_audit["live_only_tickers"] = sorted(api_live - history_live)
    hose_audit["history_only_tickers"] = sorted(history_live - api_live)

    _write_hose_audit(audit_p, hose_audit)
    return hose_audit


def run_daily(
    *,
    output_path: Path | str = DEFAULT_LISTS_PATH,
    audit_path: Path | str = DEFAULT_AUDIT_PATH,
    bronze_dir: Path | str = DEFAULT_BRONZE_DIR,
    as_of: date | None = None,
    fallback_lookback_days: int = 90,
    session: Any = None,
    use_cache: bool = False,
    ocr_fn: Callable[[Path], str | tuple[str, str]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Daily HOSE update: fetch live margin-trade JSON + new notices since last announce_date.

    Preserves all HNX rows and all historical HOSE rows; idempotent on same-day re-runs.
    """
    today = as_of or date.today()
    out_p = Path(output_path)
    audit_p = Path(audit_path)

    existing = load_lists(out_p) if out_p.exists() else pd.DataFrame(columns=MARGIN_LIST_COLUMNS)
    other_ex = existing.loc[existing["exchange"] != "HOSE"].copy()
    existing_hose = existing.loc[existing["exchange"] == "HOSE"].copy()

    if not existing_hose.empty:
        last_announce_str = str(existing_hose["announce_date"].max())
        last_announce = date.fromisoformat(last_announce_str)
        since_date = last_announce
    else:
        last_announce_str = ""
        last_announce = None
        since_date = today - timedelta(days=fallback_lookback_days)

    live_df = snapshot_margin_trade(
        as_of=today,
        bronze_dir=bronze_dir,
        session=session,
        sleep=sleep,
        monotonic=monotonic,
    )
    live_reasons = (
        dict(zip(live_df["ticker"], live_df["reason_text"])) if not live_df.empty else {}
    )

    notice_audit: dict[str, Any] = {}
    new_notices = fetch_hose_notices(
        since=since_date,
        until=today,
        include_full_lists=(ocr_fn is not None),
        bronze_dir=bronze_dir,
        session=session,
        use_cache=use_cache,
        live_reasons=live_reasons,
        ocr_fn=ocr_fn,
        audit_out=notice_audit,
        sleep=sleep,
        monotonic=monotonic,
    )

    if last_announce_str and not new_notices.empty:
        new_notices = new_notices.loc[new_notices["announce_date"] > last_announce_str].copy()

    hose_parts: list[pd.DataFrame] = []
    if not existing_hose.empty:
        hose_parts.append(existing_hose)
    if not new_notices.empty:
        hose_parts.append(new_notices)

    combined_hose = (
        normalize_lists_df(pd.concat(hose_parts, ignore_index=True))
        if hose_parts
        else pd.DataFrame(columns=MARGIN_LIST_COLUMNS)
    )

    # Reconcile against live margin-trade snapshot; only write live snapshot full_list
    # when no HOSE full_list exists yet or when live state drifts from historical replay.
    has_prior_full = (
        not combined_hose.empty and (combined_hose["list_type"] == "full_list").any()
    )
    history_as_of = ineligible_at(combined_hose, as_of=today, exchange="HOSE")
    api_live = set(live_df["ticker"]) if not live_df.empty else set()
    snapshot_written = False

    if not live_df.empty and (not has_prior_full or history_as_of != api_live):
        # Avoid re-writing if today's identical full_list snapshot is already present
        today_full = combined_hose.loc[
            (combined_hose["announce_date"] == today.isoformat())
            & (combined_hose["list_type"] == "full_list")
        ]
        if set(today_full["ticker"]) != api_live:
            combined_hose = normalize_lists_df(
                pd.concat([combined_hose, live_df], ignore_index=True)
            )
            snapshot_written = True

    combined_all = (
        pd.concat([other_ex, combined_hose], ignore_index=True)
        if not other_ex.empty
        else combined_hose
    )
    save_lists(combined_all, out_p)

    final_hose_set = ineligible_at(combined_hose, as_of=today, exchange="HOSE")
    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    daily_audit: dict[str, Any] = {
        "generated_at_utc": fetched_at,
        "mode": "daily",
        "exchange": "HOSE",
        "as_of": today.isoformat(),
        "since": since_date.isoformat(),
        "last_announce_date_before": last_announce_str or None,
        "new_notice_rows": int(len(new_notices)),
        "live_snapshot_count": len(api_live),
        "live_snapshot_written": snapshot_written,
        "total_hose_rows": int(len(combined_hose)),
        "unique_hose_tickers": int(combined_hose["ticker"].nunique()) if not combined_hose.empty else 0,
        "matches_live_snapshot": final_hose_set == api_live,
        "live_only_tickers": sorted(api_live - final_hose_set),
        "history_only_tickers": sorted(final_hose_set - api_live),
        "warnings": notice_audit.get("warnings", []),
    }

    # Preserve prior seed_ocr metrics (rows_per_quarter, ocr_mismatch, etc.) inside "hose" if present
    if audit_p.exists():
        try:
            prev_all = json.loads(audit_p.read_text(encoding="utf-8"))
            prev_hose = prev_all.get("hose") if isinstance(prev_all, dict) else None
            if isinstance(prev_hose, dict):
                for keep_key in (
                    "full_list_quarters_count",
                    "full_list_quarters",
                    "rows_per_quarter",
                    "parse_method_by_quarter",
                    "matched_quarters",
                    "ocr_mismatch",
                    "quarantine_count",
                ):
                    if keep_key in prev_hose and keep_key not in daily_audit:
                        daily_audit[keep_key] = prev_hose[keep_key]
        except json.JSONDecodeError:
            pass

    _write_hose_audit(audit_p, daily_audit)
    return daily_audit


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(
        description="Crawl HOSE official non-marginable securities lists (OCR seed + daily JSON)."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--seed-ocr",
        action="store_true",
        help="Seed historical HOSE quarterly lists via OCR + ad-hoc JSON notices",
    )
    mode.add_argument(
        "--daily",
        action="store_true",
        help="Run daily HOSE update (live margin-trade JSON + new notices since last announce_date)",
    )
    parser.add_argument(
        "--since",
        default="2022-01-01",
        help="Start date YYYY-MM-DD for --seed-ocr (default: 2022-01-01)",
    )
    parser.add_argument("--until", default=None, help="End date YYYY-MM-DD (default: today)")
    parser.add_argument("--output", default=str(DEFAULT_LISTS_PATH), help="Output canonical CSV path")
    parser.add_argument("--audit", default=str(DEFAULT_AUDIT_PATH), help="Output audit JSON path")
    parser.add_argument("--bronze-dir", default=str(DEFAULT_BRONZE_DIR), help="Raw cache directory")
    parser.add_argument(
        "--coverage",
        default=str(DEFAULT_COVERAGE_PATH),
        help="Phase 0 coverage CSV for quarter-count verification",
    )
    parser.add_argument("--use-cache", action="store_true", help="Reuse cached bronze files when available")
    args = parser.parse_args(argv)

    until_date = date.fromisoformat(args.until) if args.until else date.today()

    if args.seed_ocr:
        since_date = date.fromisoformat(args.since)
        audit = run_seed_ocr(
            since=since_date,
            until=until_date,
            output_path=Path(args.output),
            audit_path=Path(args.audit),
            bronze_dir=Path(args.bronze_dir),
            coverage_csv=Path(args.coverage),
            use_cache=args.use_cache,
        )
    else:
        audit = run_daily(
            output_path=Path(args.output),
            audit_path=Path(args.audit),
            bronze_dir=Path(args.bronze_dir),
            as_of=until_date,
            use_cache=args.use_cache,
        )

    summary = {
        "mode": audit.get("mode"),
        "output": str(args.output),
        "audit": str(args.audit),
        "live_snapshot_count": audit.get("live_snapshot_count"),
        "matches_live_snapshot": audit.get("matches_live_snapshot"),
        "total_rows": audit.get("total_rows", audit.get("total_hose_rows")),
        "full_list_quarters_count": audit.get("full_list_quarters_count"),
        "ocr_mismatch_count": len(audit.get("ocr_mismatch") or []),
        "quarantine_count": audit.get("quarantine_count", 0),
        "warnings": len(audit.get("warnings") or []),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
