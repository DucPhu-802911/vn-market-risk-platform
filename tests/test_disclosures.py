"""Offline tests for Task 5: Disclosures, status snapshots, and point-in-time financials."""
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

from ingestion.disclosures import (
    DISCLOSURE_EVENT_COLUMNS,
    FINANCIALS_PIT_COLUMNS,
    SSI_BROWSER_HEADERS,
    VALID_EVENT_TYPES,
    PoliteHttpClient,
    archive_ssi_status_snapshot,
    classify_event_title,
    events_known_at,
    fetch_ssi_status,
    fetch_vietcap_financials,
    financials_known_at,
    parse_hsx_news_items,
    parse_hsx_status_items,
    parse_vietcap_income_payload,
)

FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures" / "phase1"
VC_AAN_JSON = FIXTURES_DIR / "disclosures_vietcap_aan.json"
VC_MIC_JSON = FIXTURES_DIR / "disclosures_vietcap_mic.json"
VC_KLB_JSON = FIXTURES_DIR / "disclosures_vietcap_klb.json"
SSI_HOSE_JSON = FIXTURES_DIR / "disclosures_ssi_hose.json"
SSI_HNX_JSON = FIXTURES_DIR / "disclosures_ssi_hnx.json"
HSX_NEWS_PAGE_JSON = FIXTURES_DIR / "disclosures_hsx_news_page.json"
HSX_WARNING_PAGE_JSON = FIXTURES_DIR / "disclosures_hsx_warning_page.json"
HSX_STATUS_33_JSON = FIXTURES_DIR / "disclosures_hsx_status_33.json"
TITLES_PHASE0_CSV = FIXTURES_DIR / "disclosures_titles_phase0.csv"


def _mock_response(status_code: int = 200, payload: Any = None, text: str = "") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text if text else (json.dumps(payload, ensure_ascii=False) if payload is not None else "")
    resp.content = resp.text.encode("utf-8")
    resp.json.return_value = payload
    return resp


def test_financial_statement_invisible_before_public_date() -> None:
    """A financial statement (and any loss_after_tax event from it) must be invisible strictly before public_date."""
    assert VC_MIC_JSON.exists(), f"Missing fixture: {VC_MIC_JSON}"
    payload = json.loads(VC_MIC_JSON.read_text(encoding="utf-8"))
    source_url = "https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/MIC/financial-statement?section=INCOME_STATEMENT"

    fin_df, loss_df = parse_vietcap_income_payload(
        payload,
        ticker="MIC",
        exchange="HNX",
        source_url=source_url,
        fetched_at="2026-12-12T04:00:00Z",
        min_year=2018,
    )

    assert list(fin_df.columns) == FINANCIALS_PIT_COLUMNS
    assert list(loss_df.columns) == DISCLOSURE_EVENT_COLUMNS
    assert not fin_df.empty
    assert not loss_df.empty

    # Pick the latest quarterly statement (e.g. 2026Q3 published 2026-11-02, even though Q3 ended 2026-09-30)
    q_rows = fin_df.loc[fin_df["period"].str.contains("Q")].sort_values("public_date")
    latest = q_rows.iloc[-1]
    latest_period = str(latest["period"])
    pub_date = date.fromisoformat(str(latest["public_date"]))
    day_before = date.fromordinal(pub_date.toordinal() - 1)

    # Invisible one day before public_date
    known_before = financials_known_at(fin_df, day_before)
    assert latest_period not in set(known_before["period"])

    # Visible on public_date itself
    known_on = financials_known_at(fin_df, pub_date)
    assert latest_period in set(known_on["period"])

    # Derived loss_after_tax event also obeys strict public_date visibility
    latest_loss = loss_df.sort_values("event_date").iloc[-1]
    loss_pub = date.fromisoformat(str(latest_loss["event_date"]))
    loss_day_before = date.fromordinal(loss_pub.toordinal() - 1)

    ev_before = events_known_at(loss_df, loss_day_before, lookback_days=365)
    assert str(latest_loss["detail"]) not in set(ev_before["detail"])

    ev_on = events_known_at(loss_df, loss_pub, lookback_days=365)
    assert str(latest_loss["detail"]) in set(ev_on["detail"])


def test_events_known_at_enforces_lookback_and_no_lookahead() -> None:
    """events_known_at returns only events in [as_of - lookback_days, as_of] and rejects negative lookback."""
    events = pd.DataFrame(
        [
            {
                "event_date": "2026-01-01",
                "ticker": "AAA",
                "exchange": "HOSE",
                "event_type": "warning",
                "detail": "too old",
                "source_url": "https://api.hsx.vn/n/api/v1/1/news/1",
                "fetched_at": "2026-12-12T00:00:00Z",
            },
            {
                "event_date": "2026-09-01",
                "ticker": "BBB",
                "exchange": "HOSE",
                "event_type": "control",
                "detail": "on lower boundary",
                "source_url": "https://api.hsx.vn/n/api/v1/1/news/2",
                "fetched_at": "2026-12-12T00:00:00Z",
            },
            {
                "event_date": "2026-10-01",
                "ticker": "CCC",
                "exchange": "HOSE",
                "event_type": "restriction",
                "detail": "on as_of boundary",
                "source_url": "https://api.hsx.vn/n/api/v1/1/news/3",
                "fetched_at": "2026-12-12T00:00:00Z",
            },
            {
                "event_date": "2026-10-02",
                "ticker": "DDD",
                "exchange": "HOSE",
                "event_type": "suspension",
                "detail": "future leak",
                "source_url": "https://api.hsx.vn/n/api/v1/1/news/4",
                "fetched_at": "2026-12-12T00:00:00Z",
            },
        ]
    )

    known = events_known_at(events, date(2026, 10, 1), lookback_days=30)
    assert set(known["ticker"]) == {"BBB", "CCC"}
    assert "AAA" not in set(known["ticker"])
    assert "DDD" not in set(known["ticker"])

    with pytest.raises(ValueError):
        events_known_at(events, date(2026, 10, 1), lookback_days=-1)


def test_classify_event_title_real_phase0_titles_all_event_types() -> None:
    """Real titles from Phase 0 disclosure_samples.csv & HSX news classify cleanly for every event_type."""
    assert TITLES_PHASE0_CSV.exists(), f"Missing fixture: {TITLES_PHASE0_CSV}"
    assert HSX_WARNING_PAGE_JSON.exists(), f"Missing fixture: {HSX_WARNING_PAGE_JSON}"

    titles_df = pd.read_csv(TITLES_PHASE0_CSV)
    warning_items = json.loads(HSX_WARNING_PAGE_JSON.read_text(encoding="utf-8"))["data"]["list"]
    warning_titles = [it["title"] for it in warning_items]

    # 1. warning (real HSX warning entry) and exclusion of removal notice ("ra khỏi diện cảnh báo")
    assert any(
        "đưa cổ phiếu vào diện cảnh báo" in t.lower() and classify_event_title(t) == "warning"
        for t in warning_titles
    )
    assert any(
        "ra khỏi diện cảnh báo" in t.lower() and classify_event_title(t) is None
        for t in warning_titles
    )

    # 2. audit_qualified: every real audit_qualified title in Phase 0 fixture
    aq_titles = titles_df.loc[titles_df["event_type"] == "audit_qualified", "detail"].tolist()
    assert len(aq_titles) >= 10
    for title in aq_titles:
        assert classify_event_title(title) == "audit_qualified", f"Misclassified: {title}"

    # 3. audit_disclaimer: real TTF disclaimer title from Phase 0 fixture
    ad_titles = titles_df.loc[titles_df["event_type"] == "audit_disclaimer", "detail"].tolist()
    assert len(ad_titles) >= 1
    for title in ad_titles:
        assert classify_event_title(title) == "audit_disclaimer", f"Misclassified: {title}"

    # 4. audit_adverse (0 observed in Phase 0 2025-2026; verify Vietnamese regulatory phrasing)
    assert (
        classify_event_title("ABC: Giải trình ý kiến kiểm toán trái ngược tại BCTC kiểm toán năm 2025")
        == "audit_adverse"
    )

    # 5. late_filing: every real late_filing title in Phase 0 fixture
    lf_titles = titles_df.loc[titles_df["event_type"] == "late_filing", "detail"].tolist()
    assert len(lf_titles) >= 10
    for title in lf_titles:
        assert classify_event_title(title) == "late_filing", f"Misclassified: {title}"

    # 6. control, restriction, suspension (including escalation transitions "từ diện X sang diện Y")
    assert (
        classify_event_title(
            "SBV: Quyết định về việc chuyển cổ phiếu từ diện cảnh báo sang diện kiểm soát"
        )
        == "control"
    )
    assert (
        classify_event_title(
            "VPG: Thông báo nhận được Quyết định của HOSE về việc đưa cổ phiếu vào diện kiểm soát"
        )
        == "control"
    )
    assert (
        classify_event_title(
            "DRH: Quyết định về việc chuyển cổ phiếu từ diện kiểm soát sang diện hạn chế giao dịch"
        )
        == "restriction"
    )
    assert (
        classify_event_title("TTF: Quyết định về việc đưa cổ phiếu vào diện hạn chế giao dịch")
        == "restriction"
    )
    assert (
        classify_event_title(
            "DRH: Quyết định về việc chuyển cổ phiếu từ diện hạn chế giao dịch sang diện đình chỉ giao dịch"
        )
        == "suspension"
    )
    assert (
        classify_event_title("VMD: Quyết định về việc đưa cổ phiếu vào diện đình chỉ giao dịch")
        == "suspension"
    )

    # 7. loss_after_tax
    assert (
        classify_event_title("AMV: Vietcap IQ 2026Q3 NPAT=-21.98B VND (lợi nhuận sau thuế âm)")
        == "loss_after_tax"
    )

    # Non-audit "từ chối" notice must NOT be misclassified as audit_disclaimer
    assert classify_event_title("XYZ: Thông báo từ chối đơn từ nhiệm thành viên HĐQT") is None


def test_ssi_request_sends_browser_headers_or_403(tmp_path: Path) -> None:
    """SSI iBoard returns 403 without browser User-Agent/Origin/Referer; client must send them."""
    assert SSI_HOSE_JSON.exists() and SSI_HNX_JSON.exists()
    hose_payload = json.loads(SSI_HOSE_JSON.read_text(encoding="utf-8"))
    hnx_payload = json.loads(SSI_HNX_JSON.read_text(encoding="utf-8"))
    seen_headers: list[dict[str, str]] = []

    class HeaderEnforcingSsiSession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, headers: dict[str, str] | None = None, **kwargs: Any) -> MagicMock:
            merged = {**self.headers, **(headers or {})}
            seen_headers.append(merged)
            ua = merged.get("User-Agent", "")
            origin = merged.get("Origin", "")
            referer = merged.get("Referer", "")
            if "Mozilla" not in ua or "ssi.com.vn" not in origin or "ssi.com.vn" not in referer:
                return _mock_response(403, text="Forbidden")
            if url.endswith("/hose"):
                return _mock_response(200, payload=hose_payload)
            if url.endswith("/hnx"):
                return _mock_response(200, payload=hnx_payload)
            raise AssertionError(f"Unexpected SSI URL: {url}")

    client = PoliteHttpClient(session=HeaderEnforcingSsiSession(), sleep=lambda _: None)
    events_df, statuses, failures = fetch_ssi_status(
        client,
        snapshot_date=date(2026, 12, 12),
        bronze_dir=tmp_path / "bronze",
        use_cache=False,
        fetched_at="2026-12-12T04:00:00Z",
    )

    assert len(seen_headers) == 2
    assert all("Mozilla" in h.get("User-Agent", "") for h in seen_headers)
    assert all("ssi.com.vn" in h.get("Origin", "") for h in seen_headers)
    assert "User-Agent" in SSI_BROWSER_HEADERS and "Origin" in SSI_BROWSER_HEADERS
    assert failures == []
    assert list(events_df.columns) == DISCLOSURE_EVENT_COLUMNS
    assert not events_df.empty
    assert set(events_df["event_type"]).issubset(set(VALID_EVENT_TYPES))
    assert {"warning", "control", "restriction", "suspension"}.issubset(set(events_df["event_type"]))
    assert (events_df["source_url"].str.startswith("https://iboard-query.ssi.com.vn/")).all()
    assert len(statuses) > 0


def test_ssi_status_snapshot_archived_only_when_changed(tmp_path: Path) -> None:
    """Daily SSI adminStatus archive writes YYYY-MM-DD.json on first run and on changes only."""
    snap_dir = tmp_path / "status_snapshots"
    day1_statuses = {
        "AAA": {"exchange": "HOSE", "adminStatus": "NRM", "tradingStatus": "N", "stockType": "s"},
        "TTF": {"exchange": "HOSE", "adminStatus": "RES", "tradingStatus": "RT", "stockType": "s"},
    }

    p1, changed1 = archive_ssi_status_snapshot(
        day1_statuses,
        snapshot_date=date(2026, 12, 12),
        snapshots_dir=snap_dir,
        fetched_at="2026-12-12T04:00:00Z",
    )
    assert changed1 is True
    assert p1 == snap_dir / "2026-12-12.json"
    assert p1.exists()

    # Identical statuses next day -> MUST NOT create a new snapshot file
    p2, changed2 = archive_ssi_status_snapshot(
        day1_statuses,
        snapshot_date=date(2026, 12, 13),
        snapshots_dir=snap_dir,
        fetched_at="2026-12-13T04:00:00Z",
    )
    assert changed2 is False
    assert p2 is None
    assert not (snap_dir / "2026-12-13.json").exists()

    # Changed status on day 3 -> MUST write new snapshot file
    day3_statuses = {
        "AAA": {"exchange": "HOSE", "adminStatus": "WFR", "tradingStatus": "N", "stockType": "s"},
        "TTF": {"exchange": "HOSE", "adminStatus": "RES", "tradingStatus": "RT", "stockType": "s"},
    }
    p3, changed3 = archive_ssi_status_snapshot(
        day3_statuses,
        snapshot_date=date(2026, 12, 14),
        snapshots_dir=snap_dir,
        fetched_at="2026-12-14T04:00:00Z",
    )
    assert changed3 is True
    assert p3 == snap_dir / "2026-12-14.json"
    assert p3.exists()
    saved = json.loads(p3.read_text(encoding="utf-8"))
    assert saved["statuses"]["AAA"]["adminStatus"] == "WFR"


def test_parse_vietcap_corporate_and_bank_schema() -> None:
    """Real Vietcap IQ fixtures parse into canonical financials_pit schema for both corporate and bank tickers."""
    for path, ticker, exchange in [
        (VC_AAN_JSON, "AAN", "HOSE"),
        (VC_KLB_JSON, "KLB", "HOSE"),
    ]:
        payload = json.loads(path.read_text(encoding="utf-8"))
        url = f"https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/{ticker}/financial-statement?section=INCOME_STATEMENT"
        fin_df, _ = parse_vietcap_income_payload(
            payload,
            ticker=ticker,
            exchange=exchange,
            source_url=url,
            fetched_at="2026-12-12T04:00:00Z",
            min_year=2018,
        )
        assert list(fin_df.columns) == FINANCIALS_PIT_COLUMNS
        assert not fin_df.empty
        assert (fin_df["ticker"] == ticker).all()
        assert fin_df["period"].str.match(r"^\d{4}(Q[1-4])?$").all()
        assert fin_df["public_date"].str.match(r"^\d{4}-\d{2}-\d{2}$").all()
        assert (fin_df["source_url"] == url).all()
        assert not fin_df.duplicated(subset=["ticker", "period"]).any()
        # Both corporate (isa3) and bank (isb38) must have positive non-zero revenue on recent quarters
        recent = fin_df.sort_values("public_date").iloc[-1]
        assert pd.notna(recent["revenue"]) and float(recent["revenue"]) > 0
        assert pd.notna(recent["net_income"])
        assert pd.notna(recent["net_income_parent"])


def test_parse_hsx_news_and_status_fixtures_schema() -> None:
    """Real HSX news and stock-status JSON fixtures parse cleanly into DISCLOSURE_EVENT_COLUMNS."""
    news_items = json.loads(HSX_NEWS_PAGE_JSON.read_text(encoding="utf-8"))["data"]["list"]
    news_df = parse_hsx_news_items(
        news_items,
        alias_cate="tin-tuc/tin-to-chuc-niem-yet",
        fetched_at="2026-12-12T04:00:00Z",
    )
    assert list(news_df.columns) == DISCLOSURE_EVENT_COLUMNS
    assert not news_df.empty
    assert (news_df["exchange"] == "HOSE").all()
    assert set(news_df["event_type"]).issubset(set(VALID_EVENT_TYPES))
    assert (news_df["source_url"].str.startswith("https://api.hsx.vn/n/api/v1/1/news/")).all()
    assert news_df["event_date"].str.match(r"^\d{4}-\d{2}-\d{2}$").all()

    status_items = json.loads(HSX_STATUS_33_JSON.read_text(encoding="utf-8"))["data"]["list"]
    status_url = "https://api.hsx.vn/l/api/v1/1/securities/stock-status?pageIndex=1&pageSize=200&statusListId=33"
    status_df = parse_hsx_status_items(
        status_items,
        status_list_id=33,
        event_type="warning",
        source_url=status_url,
        fetched_at="2026-12-12T04:00:00Z",
    )
    assert list(status_df.columns) == DISCLOSURE_EVENT_COLUMNS
    assert len(status_df) >= 20
    assert (status_df["event_type"] == "warning").all()
    assert (status_df["source_url"] == status_url).all()
    assert "TTF" in set(status_df["ticker"])


def test_polite_http_client_enforces_rate_limit_per_host() -> None:
    """PoliteHttpClient paces consecutive requests to the same host at <= 1 req/s."""
    clock = [100.0]
    sleeps: list[float] = []

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(dt: float) -> None:
        sleeps.append(dt)
        clock[0] += dt

    class DummySession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, **kwargs: Any) -> MagicMock:
            return _mock_response(200, payload={"ok": True})

    client = PoliteHttpClient(
        session=DummySession(),
        max_rps=1.0,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert client.get("https://iq.vietcap.com.vn/a") is not None
    assert client.get("https://iq.vietcap.com.vn/b") is not None
    # Different host should not sleep
    assert client.get("https://api.hsx.vn/c") is not None

    assert len(sleeps) == 1
    assert sleeps[0] >= 1.0


def test_vietcap_resume_safe_cache_and_failure_recording(tmp_path: Path) -> None:
    """Cached tickers skip HTTP; transient 500 errors are not cached and are logged in failures."""
    aan_payload = json.loads(VC_AAN_JSON.read_text(encoding="utf-8"))
    mic_payload = json.loads(VC_MIC_JSON.read_text(encoding="utf-8"))

    # Pre-seed AAN in bronze cache to simulate a resumed crawl
    vc_cache = tmp_path / "bronze" / "vietcap_income"
    vc_cache.mkdir(parents=True, exist_ok=True)
    (vc_cache / "AAN.json").write_text(json.dumps(aan_payload), encoding="utf-8")

    requested_urls: list[str] = []

    class ResumeSession:
        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

        def get(self, url: str, **kwargs: Any) -> MagicMock:
            requested_urls.append(url)
            if "/MIC/" in url:
                return _mock_response(200, payload=mic_payload)
            if "/BAD/" in url:
                return _mock_response(500, text="Server Error")
            raise AssertionError(f"Should not have requested cached ticker URL: {url}")

    client = PoliteHttpClient(session=ResumeSession(), max_retries=2, sleep=lambda _: None)
    fin_df, loss_df, stats, failures = fetch_vietcap_financials(
        client,
        [("AAN", "HOSE"), ("MIC", "HNX"), ("BAD", "HNX")],
        min_year=2018,
        bronze_dir=tmp_path / "bronze",
        use_cache=True,
        fetched_at="2026-12-12T04:00:00Z",
        progress_every=0,
    )

    assert not any("/AAN/" in u for u in requested_urls)
    assert any("/MIC/" in u for u in requested_urls)
    assert (vc_cache / "MIC.json").exists()
    assert not (vc_cache / "BAD.json").exists()  # failed ticker must NOT be cached
    assert stats["cached_hits"] == 1
    assert stats["fetched_live"] == 1
    assert stats["tickers_with_statements"] == 2
    assert len(failures) == 1
    assert failures[0]["ticker"] == "BAD"
    assert set(fin_df["ticker"]) == {"AAN", "MIC"}
    assert "MIC" in set(loss_df["ticker"])



def test_standing_ssi_status_is_an_event_only_when_it_changes(tmp_path: Path) -> None:
    """The feed repeats every standing status daily; only a change may become a disclosure event (audit M10)."""
    from ingestion.disclosures import _latest_snapshot_statuses, keep_status_changes, parse_ssi_exchange_payload

    def day(iso: str, **admin: str) -> list[str]:
        items = [{"stockSymbol": t, "adminStatus": a, "tradingStatus": "N", "stockType": "s"} for t, a in admin.items()]
        when = date.fromisoformat(iso)
        events, statuses = parse_ssi_exchange_payload({"data": items}, exchange="HOSE", snapshot_date=when, source_url="u")
        events = keep_status_changes(events, statuses, _latest_snapshot_statuses(tmp_path, when))
        archive_ssi_status_snapshot(statuses, snapshot_date=when, snapshots_dir=tmp_path)
        return sorted(events["ticker"])

    assert day("2026-12-14", AAA="WFR", BBB="NRM") == ["AAA"]
    assert day("2026-12-15", AAA="WFR", BBB="NRM") == []
    assert day("2026-12-16", AAA="CTR", BBB="WFR") == ["AAA", "BBB"]
    assert day("2026-12-17", AAA="NRM", BBB="WFR") == []
    assert day("2026-12-18", AAA="WFR", BBB="WFR") == ["AAA"]


def test_a_venue_change_does_not_count_an_event_twice() -> None:
    """HNX stocks moved to HOSE on 2026-12-28: the next crawl labelled their 2018 events HOSE."""
    from ingestion.disclosures import _merge_events_preserving_fetched_at

    row = {"event_date": "2018-04-17", "ticker": "EBS", "exchange": "HNX", "event_type": "loss_after_tax",
           "detail": "Vietcap IQ 2018Q1 NPAT=-1.37B VND", "source_url": "https://example.com/EBS",
           "fetched_at": "2026-12-12T04:51:40Z"}
    again = {**row, "exchange": "HOSE", "fetched_at": "2026-12-28T13:43:08Z"}
    merged = _merge_events_preserving_fetched_at(pd.DataFrame([row]), pd.DataFrame([again]))
    assert merged[["exchange", "fetched_at"]].values.tolist() == [["HNX", "2026-12-12T04:51:40Z"]]
