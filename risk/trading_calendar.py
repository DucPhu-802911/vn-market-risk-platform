"""Trading-day calendar: weekends plus the closures in ``config/trading_holidays.yml``.

A year missing from the file falls back to Mon-Fri, and :func:`calendar_warning` says so.

Command line (GitHub Actions, run as a file so that only PyYAML is needed): prints a warning when the calendar is incomplete and writes
``trading_day=true|false`` to ``$GITHUB_OUTPUT``.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import os
from pathlib import Path
from typing import Dict, List, Optional

import yaml

_HOLIDAYS_PATH = Path(__file__).resolve().parent.parent / "config" / "trading_holidays.yml"
_VN_OFFSET = timedelta(hours=7)  # Vietnam has no DST


@lru_cache(maxsize=1)
def _calendar() -> Dict[str, object]:
    raw = yaml.safe_load(_HOLIDAYS_PATH.read_text(encoding="utf-8"))
    closed: Dict[date, str] = {}
    for year, block in raw["years"].items():
        for item in block["closed"]:
            day = item["date"]
            if not isinstance(day, date) or day.year != int(year) or day.weekday() >= 5 or day in closed:
                raise ValueError(f"trading_holidays.yml: bad or duplicate weekday closure {day!r} under {year}")
            closed[day] = str(item["name"])
    return {"closed": closed, "years": {int(y) for y in raw["years"]}, "warn_from": str(raw["warn_from_month_day"])}


def closed_weekdays() -> List[str]:
    """Every announced weekday closure as sorted ISO dates (also shipped to the web app in the bundle meta)."""
    return sorted(d.isoformat() for d in _calendar()["closed"])


def holiday_name(day: date) -> Optional[str]:
    return _calendar()["closed"].get(day)


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in _calendar()["closed"]


def trading_day_on_or_before(day: date) -> date:
    while not is_trading_day(day):
        day -= timedelta(days=1)
    return day


def previous_trading_day(day: date) -> date:
    return trading_day_on_or_before(day - timedelta(days=1))


def calendar_warning(today: date) -> Optional[str]:
    """Why the calendar cannot be trusted for the days ahead, or None."""
    cal = _calendar()
    needed = [today.year] + ([today.year + 1] if today.strftime("%m-%d") >= cal["warn_from"] else [])
    missing = [str(y) for y in needed if y not in cal["years"]]
    if not missing:
        return None
    return (f"config/trading_holidays.yml has no closures for {', '.join(missing)}; holidays there count as "
            "sessions. Add them from https://www.hsx.vn/vi/lich-giao-dich")


def scheduled_day_vn(now: datetime, cron: str = "") -> date:
    """The Vietnam date a run belongs to. GitHub starts crons hours late, possibly after midnight, so with a
    ``MIN HOUR ...`` UTC cron this is the date of its latest start time at or before ``now``."""
    start = now.astimezone(timezone.utc)
    if cron:
        minute, hour = (int(p) for p in cron.split()[:2])
        planned = start.replace(hour=hour, minute=minute, second=0, microsecond=0)
        start = planned if planned <= start else planned - timedelta(days=1)
    return (start + _VN_OFFSET).date()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cron", default="", help="UTC cron of a late scheduled run (github.event.schedule)")
    args = parser.parse_args(argv)
    day = scheduled_day_vn(datetime.now(timezone.utc), args.cron)
    warning = calendar_warning(day)
    if warning:
        print(f"::warning::{warning}")
    trading = is_trading_day(day)
    if not trading:
        print(f"::notice::{day.isoformat()} is not a trading day ({holiday_name(day) or 'weekend'}).")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"trading_day={'true' if trading else 'false'}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
