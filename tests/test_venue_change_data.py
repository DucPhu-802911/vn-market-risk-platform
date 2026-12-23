"""HNX to HOSE move, data side: ingestion, universe history, margin lists, status feed, whole bundle per session."""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
from pathlib import Path

import pandas as pd
import pytest

from ingestion import update_ohlcv_incremental as uoi
from ingestion.crawl_expanded_universe import Symbol, process_symbol
from ingestion.disclosures import carry_missing_statuses
from ingestion.full_market import apply_universe_validity, reconcile_universe_history, ticker_valid_intervals
from ingestion.margin_lists import hnx
from ingestion.margin_lists.store import MARGIN_LIST_COLUMNS, ineligible_at
from risk.metrics import load_ohlcv_long
from risk.venues import listed_since, split_universe_intervals
from scripts import build_dashboard_data as bdd
from tests.test_venue_change import MOVED, ROOT, SESSIONS, SUSPENDED_DAYS, synthetic_market


def _ict(day: str, hour: int = 17) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour - 7:02d}:00:00").replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------------ bundle
@pytest.mark.parametrize("day", SESSIONS)
def test_bundle_builds_with_100_names_on_every_session(day: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = load_ohlcv_long(ROOT / "data" / "vn_market_ohlcv.csv.gz")
    dataset = tmp_path / "vn_market_ohlcv.csv.gz"
    synthetic_market(rows.loc[rows["date"] >= "2025-06-01"], day).to_csv(dataset, index=False)
    real_session = bdd.last_completed_session_date
    monkeypatch.setattr(bdd, "last_completed_session_date", lambda **kw: real_session(**{**kw, "clock": lambda: _ict(day)}))
    bundle = bdd.build_live_dashboard_bundle(
        ohlcv_path=dataset, bundle_output=tmp_path / "b.json", validation_report_output=tmp_path / "v.md",
        latest_brief_html_output=tmp_path / "brief.html", delisted_ohlcv_path=None,
    )
    moved_on, suspended = day >= "2026-12-28", day in SUSPENDED_DAYS
    meta, cards = bundle["meta"], {r["ticker"]: r for r in bundle["scorecard"]}
    assert (meta["as_of_date"], meta["is_stale"], len(cards)) == (day, False, 100)
    assert {cards[t]["exchange"] for t in MOVED} == {"HOSE" if moved_on else "HNX"}
    assert {cards[t]["trading_status"] for t in MOVED} == {"suspended_transfer" if suspended else "trading"}
    assert {cards[t]["last_trade_date"] for t in MOVED} == {"2026-12-23" if suspended else day}
    assert all((cards[t]["change_1d_pct"] is None) == suspended for t in MOVED)
    assert meta["suspended_tickers"] == (MOVED if suspended else [])
    assert bundle["market_overview"]["breadth"]["suspended"] == (30 if suspended else 0)
    hnx_index = next(i for i in bundle["market_overview"]["indices"] if i["code"] == "HNXINDEX")
    assert hnx_index.get("ended_on") == ("2026-12-23" if day > "2026-12-23" else None)
    assert (hnx_index["change_1d_pct"] is None) == (day > "2026-12-23")
    book = {r["ticker"]: r for r in bundle["stress_test"]["loan_book_by_ticker"]}
    assert all(book[t]["trading_status"] == cards[t]["trading_status"] for t in book)
    if day > "2026-12-23":
        assert "HNX-Index" not in (tmp_path / "brief.html").read_text(encoding="utf-8")
    json.loads((tmp_path / "b.json").read_text(encoding="utf-8"), parse_constant=pytest.fail)  # no NaN reaches the web


# ------------------------------------------------------------------------------------------------ ingestion
def _raw(days: pd.DatetimeIndex, close: float = 20.0) -> pd.DataFrame:
    return pd.DataFrame({
        "date": days, "open": close, "high": close, "low": close, "close": close, "raw_close": close,
        "volume": 100_000.0, "value_vnd": close * 1e8, "source": "cafef",
    })


@pytest.mark.parametrize("day", ["2026-12-24", "2026-12-25", "2026-12-28"])
def test_incremental_ingest_over_the_move(day: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    """The sources quote every day, the suspended ones included (placeholders), and FPT is really missing."""
    names = ["SHS", "FPT", "VCB", "VNINDEX", "HNXINDEX"]
    stored_days = pd.bdate_range("2026-11-02", "2026-12-23")
    frames = [
        _raw(stored_days).drop(columns="raw_close").assign(
            ticker=t, exchange="HNX" if t in ("SHS", "HNXINDEX") else "HOSE", adj_close=20.0) for t in names
    ]
    dataset = tmp_path / "vn_market_ohlcv.csv.gz"
    pd.concat(frames)[uoi.OUTPUT_COLUMNS].to_csv(dataset, index=False)
    asked: list[str] = []

    def fetch(sym: Symbol, start: datetime, end: datetime, *_: object) -> tuple[pd.DataFrame, pd.DataFrame]:
        asked.append(sym.ticker)
        last = "2026-12-23" if sym.ticker == "FPT" else day
        return _raw(pd.bdate_range("2026-11-10", last)), pd.DataFrame()

    monkeypatch.setattr(uoi, "fetch_symbol_raw", fetch)
    monkeypatch.setattr(uoi, "fetch_index_referee", lambda *_: pd.Series(dtype=float))
    summary = uoi.run_incremental(dataset, only=names, clock=lambda: _ict(day))
    saved = pd.read_csv(dataset)
    shs = saved.loc[(saved["ticker"] == "SHS") & (saved["date"] > "2026-12-23")]
    assert dict(zip(shs["date"], shs["exchange"])) == ({"2026-12-28": "HOSE"} if day == "2026-12-28" else {})
    assert set(saved.loc[(saved["ticker"] == "SHS") & (saved["date"] <= "2026-12-23"), "exchange"]) == {"HNX"}
    assert "HNXINDEX" not in asked and saved.loc[saved["ticker"] == "HNXINDEX", "date"].max() == "2026-12-23"
    assert summary["new_last_date"] == day and summary["rejected"] == {} and summary["status_counts"]["ended"] == 1
    assert summary["missing_last_session"] == ["FPT"]
    assert summary["expected_missing"] == (
        {"HNXINDEX": "index_ended"} if day == "2026-12-28" else {"SHS": "suspended_transfer", "HNXINDEX": "index_ended"})
    assert f"::warning::No row for {day}: FPT" in capsys.readouterr().out


def test_ended_index_is_still_fetched_until_its_last_session_is_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset = tmp_path / "vn_market_ohlcv.csv.gz"
    _raw(pd.bdate_range("2026-11-02", "2026-12-22")).drop(columns="raw_close").assign(
        ticker="HNXINDEX", exchange="HNX", adj_close=20.0)[uoi.OUTPUT_COLUMNS].to_csv(dataset, index=False)
    monkeypatch.setattr(uoi, "fetch_symbol_raw", lambda *_: (_raw(pd.bdate_range("2026-11-10", "2026-12-28")), pd.DataFrame()))
    monkeypatch.setattr(uoi, "fetch_index_referee", lambda *_: pd.Series(dtype=float))
    uoi.run_incremental(dataset, only=["HNXINDEX"], clock=lambda: _ict("2026-12-28"))
    assert pd.read_csv(dataset)["date"].max() == "2026-12-23"


def test_full_crawl_labels_each_session_with_its_venue() -> None:
    sym = Symbol("SHS", "HNX", "HNX30", "SHS", "SHS", False)
    clean, _, stats = process_symbol(sym, _raw(pd.bdate_range("2026-12-01", "2026-12-29")), pd.DataFrame(),
                                     datetime(2026, 12, 1), datetime(2026, 12, 29))
    venues = dict(zip(clean["date"].dt.strftime("%Y-%m-%d"), clean["exchange"]))
    assert (venues["2026-12-23"], venues["2026-12-28"]) == ("HNX", "HOSE") and not SUSPENDED_DAYS & set(venues)
    assert stats["exchange"] == "HOSE"


# ------------------------------------------------------------------------------------------------ universe history
def _universe() -> pd.DataFrame:
    rows = [("SHS", "HNX", "2009-06-25", ""), ("PVS", "HNX", "2007-09-20", ""), ("FPT", "HOSE", "2006-12-13", ""),
            ("OLD", "HNX", "2010-01-04", "2024-05-02")]
    return pd.DataFrame([{"ticker": t, "exchange": e, "valid_from": f, "valid_to": v, "source": "x"} for t, e, f, v in rows])


def _directory(**venues: str) -> pd.DataFrame:
    return pd.DataFrame([{"ticker": t, "exchange": e, "first_trade_date": "", "source": "live"} for t, e in venues.items()])


def test_open_hnx_intervals_continue_on_hose_and_keep_the_listing_age() -> None:
    split = split_universe_intervals(_universe())
    assert ticker_valid_intervals(split, "SHS") == [
        ("HNX", date(2009, 6, 25), date(2026, 12, 27)), ("HOSE", date(2026, 12, 28), None)]
    assert ticker_valid_intervals(split, "OLD") == [("HNX", date(2010, 1, 4), date(2024, 5, 2))]
    assert listed_since(split) == {("HOSE", "SHS"): "2009-06-25", ("HOSE", "PVS"): "2007-09-20"}
    pd.testing.assert_frame_equal(split_universe_intervals(split), split)
    rows = _raw(pd.bdate_range("2026-12-21", "2026-12-29")).assign(ticker="SHS", exchange="HOSE")
    kept = apply_universe_validity(rows, ticker_valid_intervals(split, "SHS"))
    assert dict(zip(kept["date"].dt.day, kept["exchange"])) == {21: "HNX", 22: "HNX", 23: "HNX", 28: "HOSE", 29: "HOSE"}


@pytest.mark.parametrize("as_of,directory", [
    (date(2026, 12, 24), _directory(SHS="HNX", PVS="HNX", FPT="HOSE")),  # HNX still lists them
    (date(2026, 12, 25), _directory(FPT="HOSE")),  # in neither directory for a while
    (date(2026, 12, 28), _directory(SHS="HOSE", PVS="HNX", FPT="HOSE")),  # one directory updated first
    (date(2026, 12, 29), _directory(SHS="HOSE", PVS="HOSE", FPT="HOSE")),
])
def test_late_directories_do_not_delist_or_move_anyone(as_of: date, directory: pd.DataFrame) -> None:
    out = reconcile_universe_history(_universe(), directory, as_of=as_of)
    for ticker in ("SHS", "PVS"):
        assert ticker_valid_intervals(out, ticker)[-1] == ("HOSE", date(2026, 12, 28), None), ticker
        assert len(ticker_valid_intervals(out, ticker)) == 2


def test_a_moved_name_missing_after_the_move_is_a_delisting() -> None:
    out = reconcile_universe_history(_universe(), _directory(SHS="HOSE", FPT="HOSE"), as_of=date(2027, 1, 11))
    assert ticker_valid_intervals(out, "PVS")[-1][2] == date(2027, 1, 10)
    assert ticker_valid_intervals(out, "SHS")[-1][2] is None


# ------------------------------------------------------------------------------------------------ margin lists
def _list(day: str, exchange: str, tickers: list[str], kind: str = "full_list") -> list[dict[str, str]]:
    base = dict.fromkeys(MARGIN_LIST_COLUMNS, "")
    return [{**base, "announce_date": day, "effective_date": day, "exchange": exchange, "ticker": t, "list_type": kind,
             "source_url": f"https://{exchange.lower()}.example/{day}"} for t in tickers]


def test_hnx_bars_hold_on_hose_until_a_hose_list_covers_the_name() -> None:
    old = _list("2026-10-05", "HNX", ["H1", "H2", "H3", "H4", "H5"]) + _list("2026-10-05", "HOSE", ["S1"])
    barred = {"H1", "H2", "H3", "H4", "H5"}
    lists = pd.DataFrame(old)
    assert ineligible_at(lists, date(2026, 12, 25), "HNX") == barred
    assert ineligible_at(lists, date(2026, 12, 25), "HOSE") == {"S1"}
    assert ineligible_at(lists, date(2026, 12, 28), "HOSE") == barred | {"S1"}
    assert ineligible_at(lists, date(2026, 12, 28), "HNX") == set()

    # A HOSE snapshot without the moved names says nothing about them; a removal row decides its own name only.
    lists = pd.DataFrame(old + _list("2026-12-29", "HOSE", ["S1", "S2"]) + _list("2026-12-30", "HOSE", ["H1"], "removal"))
    assert ineligible_at(lists, date(2026, 12, 29), "HOSE") == barred | {"S1", "S2"}
    assert ineligible_at(lists, date(2026, 12, 30), "HOSE") == (barred - {"H1"}) | {"S1", "S2"}

    # The quarterly HOSE list that has taken them over decides for all of them.
    lists = pd.DataFrame(old + _list("2027-01-05", "HOSE", ["S1", "H1", "H2", "H3"]))
    assert ineligible_at(lists, date(2027, 1, 4), "HOSE") == barred | {"S1"}
    assert ineligible_at(lists, date(2027, 1, 5), "HOSE") == {"S1", "H1", "H2", "H3"}


def test_hnx_list_crawler_ends_quietly_after_the_move(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def no_request(*_: object, **__: object) -> None:
        raise AssertionError("HNX must not be asked after the move")

    monkeypatch.setattr("requests.sessions.Session.request", no_request)
    assert hnx.main(["--incremental", "--until", "2026-12-28"]) == 0
    assert "HNX lists no stocks" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------------ status feed
def test_transfer_halt_and_the_new_feed_are_not_status_events() -> None:
    before = {"SHS": {"exchange": "HNX", "admin": "NORMAL"}, "PVS": {"exchange": "HNX", "admin": "WARNING"}}
    halted = {"SHS": {"exchange": "HNX", "admin": "HALTED"}}
    on_24 = carry_missing_statuses(halted, before, date(2026, 12, 24))
    assert on_24 == before
    # 28 Dec: the HOSE feed lists SHS already and PVS not yet.
    on_28 = carry_missing_statuses({"SHS": {"exchange": "HOSE", "admin": "NORMAL"}}, on_24, date(2026, 12, 28))
    assert on_28 == {"SHS": {"exchange": "HOSE", "admin": "NORMAL"}, "PVS": {"exchange": "HOSE", "admin": "WARNING"}}
    # Normal days: a ticker the feed drops is dropped.
    assert carry_missing_statuses({}, before, date(2026, 12, 22)) == {}


# ------------------------------------------------------------------------------------------------ assistant tools
def test_assistant_says_when_an_exchange_has_handed_its_stocks_over() -> None:
    from rag.tools import ToolBox

    def box(as_of: str, exchange: str, **extra: object) -> ToolBox:
        row = {"ticker": "SHS", "exchange": exchange, "sector": "Financials", "risk_score": 50.0, "reasons": [], **extra}
        return ToolBox(lambda: {"meta": {"as_of_date": as_of}, "scorecard": [row]}, list, {"HOSE": 0.07}, None)

    halted = box("2026-12-25", "HNX", trading_status="suspended_transfer", last_trade_date="2026-12-23")
    assert halted.get_scorecard("SHS")["last_trade_date"] == "2026-12-23"
    assert "note" not in halted.top_risk(exchange="HNX")
    moved = box("2026-12-28", "HOSE").top_risk(exchange="HNX")
    assert moved["tickers"] == [] and "HOSE since 2026-12-28" in moved["note"]
