"""FR-REP-02: month-over-month comparison, computed from stored numbers and nothing else.
Every metric a report shows is a block of `current`, `previous`, `delta` and `delta_pct`
(Part 4). A number that is missing stays None; it is never turned into 0, and a previous
value of 0 gives a null percent, never infinity."""

from calendar import monthrange
from collections.abc import Mapping
from datetime import date, timedelta
from typing import TypedDict

# Days behind today that the newest complete data is. GA4 has finished yesterday; Search
# Console is about three days behind (Part 4).
GA4_LAG_DAYS = 1
SEARCH_CONSOLE_LAG_DAYS = 3


class Delta(TypedDict):
    current: float | None
    previous: float | None
    delta: float | None
    delta_pct: float | None


def compare(current: float | None, previous: float | None) -> Delta:
    """One metric against the month before it."""
    if current is None or previous is None:
        return {"current": current, "previous": previous, "delta": None, "delta_pct": None}
    change = current - previous
    return {
        "current": current,
        "previous": previous,
        "delta": round(change, 4),
        "delta_pct": None if previous == 0 else round(change / abs(previous) * 100, 1),
    }


def compare_all(
    current: Mapping[str, float | None], previous: Mapping[str, float | None]
) -> dict[str, Delta]:
    """Every metric named in either month; one absent from a month compares as None."""
    return {k: compare(current.get(k), previous.get(k)) for k in {*current, *previous}}


def month_bounds(month: str) -> tuple[date, date]:
    """The first and last day of a 'YYYY-MM' month."""
    year, mon = int(month[:4]), int(month[5:7])
    return date(year, mon, 1), date(year, mon, monthrange(year, mon)[1])


def previous_bounds(start: date) -> tuple[date, date]:
    """The first and last day of the month before the one starting on `start`."""
    last = start - timedelta(days=1)
    return last.replace(day=1), last


def is_future(start: date, today: date) -> bool:
    """A month that has not begun cannot be reported on."""
    return start > today


def is_partial(period_end: date, today: date, lag_days: int) -> bool:
    """True when the source has no complete data for the whole month yet."""
    return period_end > today - timedelta(days=lag_days)
