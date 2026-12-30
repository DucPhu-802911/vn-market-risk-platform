"""Point-in-time listing venue, from ``config/venue_changes.yml``.

A stored row keeps the venue the stock traded on that day. For any other day (today's label of a stock listed
in ``config/universe.yml``, a directory entry, a held position) ask :func:`venue_on`.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, NamedTuple, Optional, Tuple

import pandas as pd
import yaml

VENUE_CHANGES_PATH = Path(__file__).resolve().parent.parent / "config" / "venue_changes.yml"
SUSPENDED_TRANSFER = "suspended_transfer"
TRADING = "trading"


class VenueChange(NamedTuple):
    from_exchange: str
    to_exchange: str
    last_session: date
    suspended: FrozenSet[date]
    effective: date
    ended_indices: Tuple[str, ...]
    source: str  # first published source; marks the universe intervals this change opened


@lru_cache(maxsize=1)
def venue_changes() -> Tuple[VenueChange, ...]:
    raw = yaml.safe_load(VENUE_CHANGES_PATH.read_text(encoding="utf-8"))
    out: List[VenueChange] = []
    for item in raw["changes"]:
        change = VenueChange(
            str(item["from"]), str(item["to"]), item["last_session"],
            frozenset(item["suspended_sessions"]), item["effective"], tuple(item["ended_indices"]),
            str(item["sources"][0]),
        )
        if not all(change.last_session < d < change.effective for d in change.suspended):
            raise ValueError(f"venue_changes.yml: suspended sessions must lie between {change.last_session} and {change.effective}")
        out.append(change)
    return tuple(sorted(out, key=lambda c: c.effective))


def active_venue_changes(day: Any) -> Tuple[VenueChange, ...]:
    """Changes already in effect on ``day``."""
    return tuple(c for c in venue_changes() if _day(day) >= c.effective)


def _day(value: Any) -> date:
    if isinstance(value, datetime):  # includes pd.Timestamp
        return value.date()
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def venue_on(exchange: str, day: Any) -> str:
    """Venue on ``day`` of a stock whose last known label is ``exchange``."""
    d = _day(day)
    for change in venue_changes():
        if str(exchange).strip().upper() == change.from_exchange and d >= change.effective:
            exchange = change.to_exchange
    return exchange


def suspension(exchange: str, day: Any) -> Optional[VenueChange]:
    """The change that keeps a stock of ``exchange`` from trading on ``day``, or None."""
    d = _day(day)
    label = str(exchange).strip().upper()
    return next((c for c in venue_changes() if label == c.from_exchange and d in c.suspended), None)


def is_suspended(rows: pd.DataFrame) -> pd.Series:
    """Mask of metric rows carried through a venue change (`trading_status`), not from a session of their own."""
    if "trading_status" not in rows.columns:
        return pd.Series(False, index=rows.index)
    return rows["trading_status"] == SUSPENDED_TRANSFER


def index_ended_on(code: str) -> Optional[date]:
    """Last session of an index that no longer exists, or None."""
    return next((c.last_session for c in venue_changes() if str(code).upper() in c.ended_indices), None)


def index_is_live(code: str, day: Any) -> bool:
    ended = index_ended_on(code)
    return ended is None or _day(day) <= ended


def venue_series(exchange: pd.Series, dates: pd.Series) -> pd.Series:
    """:func:`venue_on` for a column of labels and a column of dates with the same index."""
    out = exchange.copy()
    when = pd.to_datetime(dates)
    for change in venue_changes():
        moved = (out.astype(str).str.upper() == change.from_exchange) & (when >= pd.Timestamp(change.effective))
        out = out.mask(moved, change.to_exchange)
    return out


def point_in_time_rows(rows: pd.DataFrame, exchange: Optional[str] = None) -> pd.DataFrame:
    """Fresh source rows (``date``, ``ticker``, and ``exchange`` unless given) as they may be stored.

    Labels each row with the venue of its own day, and drops the placeholder quotes that sources serve for
    stocks between two venues and for indices that have ended.
    """
    if rows.empty:
        return rows
    label = rows["exchange"] if exchange is None else pd.Series(exchange, index=rows.index)
    when = pd.to_datetime(rows["date"])
    drop = pd.Series(False, index=rows.index)
    for change in venue_changes():
        suspended = when.isin([pd.Timestamp(d) for d in change.suspended])
        drop |= (label.astype(str).str.upper() == change.from_exchange) & suspended
        ended = rows["ticker"].astype(str).str.upper().isin(change.ended_indices)
        drop |= ended & (when > pd.Timestamp(change.last_session))
    out = rows.loc[~drop]
    return out.assign(exchange=venue_series(label.loc[out.index], out["date"]))


def expected_missing(home_exchange: Dict[str, str], day: Any) -> Dict[str, str]:
    """Tickers that rightly have no price row on ``day`` -> reason. ``home_exchange`` holds stocks and indices."""
    out: Dict[str, str] = {}
    for ticker, exchange in home_exchange.items():
        if index_ended_on(ticker) is not None:
            if not index_is_live(ticker, day):
                out[ticker] = "index_ended"
        elif suspension(exchange, day):
            out[ticker] = SUSPENDED_TRANSFER
    return out


def universe_sources() -> FrozenSet[str]:
    """``source`` values of the intervals opened by a venue change."""
    return frozenset(c.source for c in venue_changes())


def split_universe_intervals(universe: pd.DataFrame) -> pd.DataFrame:
    """Listing intervals (``ticker, exchange, valid_from, valid_to, source``) cut at every venue change.

    An interval still open on the last session of its exchange ends the day before the change, and a new one
    on the other exchange starts with the change. Idempotent, so the result may be saved.
    """
    out = universe
    for change in venue_changes():
        start = change.effective.isoformat()
        known = set(out.loc[out["exchange"] == change.to_exchange, "ticker"] + "|" + out.loc[
            out["exchange"] == change.to_exchange, "valid_from"].astype(str))
        moving = (
            (out["exchange"] == change.from_exchange)
            & ((out["valid_to"] == "") | (out["valid_to"] >= start))
            & (out["valid_from"] <= change.last_session.isoformat())
        )
        if not moving.any():
            continue
        moved = out.loc[moving].assign(exchange=change.to_exchange, valid_from=start, source=change.source)
        moved = moved.loc[~(moved["ticker"] + "|" + start).isin(known)]
        out = out.copy()
        out.loc[moving, "valid_to"] = (change.effective - timedelta(days=1)).isoformat()
        out = pd.concat([out, moved], ignore_index=True)
    return out


def listed_since(universe: pd.DataFrame) -> Dict[Tuple[str, str], str]:
    """``(exchange, ticker) -> valid_from`` on the old venue, for stocks moved by a venue change.

    Being moved with the whole exchange is not a new listing, so the listing age goes on.
    """
    out: Dict[Tuple[str, str], str] = {}
    if universe is None or universe.empty or "source" not in universe.columns:
        return out
    moved = set(universe.loc[universe["source"].isin(universe_sources()), "ticker"])
    if not moved:
        return out
    for change in venue_changes():
        end = (change.effective - timedelta(days=1)).isoformat()
        old = universe.loc[
            (universe["exchange"] == change.from_exchange) & (universe["valid_to"] == end) & universe["ticker"].isin(moved)
        ]
        for ticker, valid_from in zip(old["ticker"], old["valid_from"]):
            out[(change.to_exchange, str(ticker))] = str(valid_from)
    return out


def rows_on_old_venue(as_of_label: pd.Series, stored_label: pd.Series, dates: pd.Series, as_of: Any) -> pd.Series:
    """Label a price window whose stocks carry their venue at the end of the window: rows from before a venue
    change keep the venue they traded on, so bands and benchmarks stay right in history."""
    out = as_of_label.copy()
    when = pd.to_datetime(dates)
    for change in venue_changes():
        if _day(as_of) < change.effective:
            continue
        old = (
            (out.astype(str).str.upper() == change.to_exchange)
            & (stored_label.astype(str).str.upper() == change.from_exchange)
            & (when < pd.Timestamp(change.effective))
        )
        out = out.mask(old, change.from_exchange)
    return out
