"""Offline tests for Task 2: HNX non-marginable lists crawler (no network)."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys
from typing import Any
from unittest.mock import MagicMock

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ingestion.margin_lists.hnx import (
    HNX_ATTACH_URL,
    HNX_INDEX_URL,
    HNX_LANDING_URL,
    fetch_hnx_lists,
    parse_hnx_excel,
    parse_hnx_index_html,
)
from ingestion.margin_lists.store import MARGIN_LIST_COLUMNS

FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "phase1"
Q4_XLSX = FIXTURES_DIR / "hnx_kkq_q4.xlsx"
Q1_2019_XLS = FIXTURES_DIR / "hnx_kkq_2019q1.xls"
INDEX_JSON = FIXTURES_DIR / "hnx_index_page.json"


def _mock_response(status_code: int = 200, text: str = "", content: bytes = b"") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.content = content
    return resp


def test_parse_hnx_xlsx_fixture_schema_and_hbs() -> None:
    """Parses real HNX 2026Q4 .xlsx fixture into Task 1 schema; ticker set contains HBS."""
    assert Q4_XLSX.exists(), f"Missing fixture: {Q4_XLSX}"
    meta = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    source_url = meta["resolved_urls"]["60023577"]

    df = parse_hnx_excel(
        Q4_XLSX,
        announce_date="2026-10-08",
        source_url=source_url,
        fetched_at="2026-12-12T04:21:00Z",
    )

    assert list(df.columns) == MARGIN_LIST_COLUMNS
    assert len(df) == 67
    tickers = set(df["ticker"])
    assert "HBS" in tickers
    assert (df["exchange"] == "HNX").all()
    assert (df["parse_method"] == "xlsx").all()
    assert (df["announce_date"] == "2026-10-08").all()
    assert (df["source_url"] == source_url).all()
    assert (df["fetched_at"] != "").all()
    assert (df["reason_text"] != "").all()
    assert (df["reason_code"] != "").all()
    # Effective dates should be ISO YYYY-MM-DD
    assert df["effective_date"].str.match(r"^\d{4}-\d{2}-\d{2}$").all()


def test_parse_hnx_legacy_xls_fixture_schema() -> None:
    """Parses real HNX 2019Q1 legacy binary .xls fixture via xlrd into Task 1 schema."""
    assert Q1_2019_XLS.exists(), f"Missing fixture: {Q1_2019_XLS}"
    meta = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    source_url = meta["resolved_urls"]["60003508"]

    df = parse_hnx_excel(
        Q1_2019_XLS,
        announce_date="2019-01-08",
        source_url=source_url,
        fetched_at="2026-12-12T04:21:00Z",
    )

    assert list(df.columns) == MARGIN_LIST_COLUMNS
    assert len(df) == 112
    tickers = set(df["ticker"])
    assert {"ACM", "BLF", "PHP", "VTL"}.issubset(tickers)
    assert (df["exchange"] == "HNX").all()
    assert (df["parse_method"] == "xls").all()
    assert (df["announce_date"] == "2019-01-08").all()
    assert (df["effective_date"] == "2019-01-07").all()
    assert (df["source_url"] == source_url).all()
    assert (df["reason_text"] != "").all()


def test_parse_hnx_index_fixture_html() -> None:
    """Extracts notice metadata (article_id, symbol, announce_date, title) from real HNX HTML fixture."""
    meta = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    notices = parse_hnx_index_html(meta["html"])

    assert len(notices) >= 2
    by_id = {n.article_id: n for n in notices}
    assert 60023577 in by_id
    q4 = by_id[60023577]
    assert q4.symbol == "HNX"
    assert q4.announce_date == "2026-10-08"
    assert q4.has_attachment is True
    assert "Quý 4/2026" in q4.title


def test_cookie_refresh_on_first_403_mocked_session(tmp_path: Path) -> None:
    """First 403 triggers one landing-page cookie refresh and succeeds on retry (Review Focus 3)."""
    meta = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    q4_bytes = Q4_XLSX.read_bytes()
    q4_url = meta["resolved_urls"]["60023577"]

    landing_calls = 0
    index_calls = 0

    class MockSession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, **kwargs: Any) -> MagicMock:
            nonlocal landing_calls
            if url == HNX_LANDING_URL:
                landing_calls += 1
                return _mock_response(200, text="<html>ok</html>")
            if url == q4_url:
                return _mock_response(200, content=q4_bytes)
            raise AssertionError(f"Unexpected GET URL: {url}")

        def post(self, url: str, data: dict[str, Any] | None = None, **kwargs: Any) -> MagicMock:
            nonlocal index_calls
            if url == HNX_INDEX_URL:
                index_calls += 1
                if index_calls == 1:
                    # Simulate expired session cookie -> 403 on first POST
                    return _mock_response(403, text="Forbidden")
                return _mock_response(200, text=meta["html"])
            if url == HNX_ATTACH_URL:
                art_id = str((data or {}).get("pArticlesID"))
                if art_id in meta["attachments"]:
                    return _mock_response(200, text=meta["attachments"][art_id])
                return _mock_response(200, text="<div></div>")
            raise AssertionError(f"Unexpected POST URL: {url}")

    df = fetch_hnx_lists(
        since=date(2026, 10, 1),
        until=date(2026, 10, 31),
        bronze_dir=tmp_path / "bronze",
        session=MockSession(),
        sleep=lambda _: None,
    )

    # Initial bootstrap (1) + refresh after 403 (1) = 2 landing GETs
    assert landing_calls == 2
    assert index_calls == 2
    assert list(df.columns) == MARGIN_LIST_COLUMNS
    assert len(df) == 67
    assert "HBS" in set(df["ticker"])
    assert (df["list_type"] == "full_list").all()


def test_cookie_refresh_fails_soft_after_second_403(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """If 403 persists after one cookie refresh, client warns and fails soft without crashing."""
    landing_calls = 0
    index_calls = 0

    class Always403Session:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, **kwargs: Any) -> MagicMock:
            nonlocal landing_calls
            landing_calls += 1
            return _mock_response(200, text="<html>ok</html>")

        def post(self, url: str, **kwargs: Any) -> MagicMock:
            nonlocal index_calls
            index_calls += 1
            return _mock_response(403, text="Forbidden")

    with caplog.at_level("WARNING"):
        df = fetch_hnx_lists(
            since=date(2026, 10, 1),
            until=date(2026, 10, 31),
            bronze_dir=tmp_path / "bronze",
            session=Always403Session(),
            sleep=lambda _: None,
        )

    assert landing_calls == 2  # initial bootstrap + exactly ONE refresh
    assert index_calls == 2  # initial attempt + ONE retry
    assert df.empty
    assert list(df.columns) == MARGIN_LIST_COLUMNS
    assert any("403" in rec.message for rec in caplog.records)


def test_mislabelled_bo_sung_full_list_classified_by_content(tmp_path: Path) -> None:
    """A full quarterly .xlsx titled 'bổ sung' is still classified as full_list via classify_notice (Review Focus 2)."""
    q4_bytes = Q4_XLSX.read_bytes()
    url_q1 = "https://owa.hnx.vn/ftp/PORTALNEW/HEADER_IMAGES/20260709/q3.xlsx"
    url_q2 = "https://owa.hnx.vn/ftp/PORTALNEW/HEADER_IMAGES/20261008/q4.xlsx"

    html = """
    <table id="_tableDatasArticle"><tbody>
      <tr>
        <td>1</td><td>08/10/2026 11:08</td><td><a href="javascript:;">HNX</a></td>
        <td><a onclick="return funcViewDetailArticlesByID(90002,1)">Thông báo danh sách bổ sung chứng khoán không đủ điều kiện GDKQ</a></td>
        <td><a onclick="return funcShowFileAttach(90002,1);"></a></td>
      </tr>
      <tr>
        <td>2</td><td>09/07/2026 16:14</td><td><a href="javascript:;">HNX</a></td>
        <td><a onclick="return funcViewDetailArticlesByID(90001,1)">Danh sách chứng khoán không đủ điều kiện giao dịch ký quỹ Quý 3/2026</a></td>
        <td><a onclick="return funcShowFileAttach(90001,1);"></a></td>
      </tr>
    </tbody></table>
    """

    class MockSession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, **kwargs: Any) -> MagicMock:
            if url == HNX_LANDING_URL:
                return _mock_response(200, text="ok")
            if url in (url_q1, url_q2):
                return _mock_response(200, content=q4_bytes)
            raise AssertionError(f"Unexpected GET: {url}")

        def post(self, url: str, data: dict[str, Any] | None = None, **kwargs: Any) -> MagicMock:
            if url == HNX_INDEX_URL:
                return _mock_response(200, text=html)
            if url == HNX_ATTACH_URL:
                art_id = int((data or {}).get("pArticlesID", 0))
                href = url_q1 if art_id == 90001 else url_q2
                return _mock_response(200, text=f'<div class="divFileAttach"><a href="{href}">file.xlsx</a></div>')
            raise AssertionError(f"Unexpected POST: {url}")

    df = fetch_hnx_lists(
        since=date(2026, 7, 1),
        until=date(2026, 10, 31),
        bronze_dir=tmp_path / "bronze",
        session=MockSession(),
        sleep=lambda _: None,
    )

    oct_rows = df.loc[df["announce_date"] == "2026-10-08"]
    assert len(oct_rows) == 67
    assert (oct_rows["list_type"] == "full_list").all()
