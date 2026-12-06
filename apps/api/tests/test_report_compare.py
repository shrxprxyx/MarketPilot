"""FR-REP-02: the comparison rules, on fixed numbers and with no database."""

from datetime import date

import pytest

from app.reports.compare import (
    GA4_LAG_DAYS,
    SEARCH_CONSOLE_LAG_DAYS,
    compare,
    compare_all,
    is_future,
    is_partial,
    month_bounds,
    previous_bounds,
)


class TestCompare:
    @pytest.mark.parametrize(
        ("current", "previous", "delta", "pct"),
        [
            (1820, 1620, 200, 12.3),
            (50, 100, -50, -50.0),
            (100, 100, 0, 0.0),
            (0, 40, -40, -100.0),
            (3, 0, 3, None),  # was 0: no percent, never infinity
            (0, 0, 0, None),
        ],
    )
    def test_delta_and_percent(
        self, current: float, previous: float, delta: float, pct: float | None
    ) -> None:
        assert compare(current, previous) == {
            "current": current, "previous": previous, "delta": delta, "delta_pct": pct,
        }

    def test_a_missing_side_stays_missing_and_is_never_zero(self) -> None:
        missing = {"current": 5, "previous": None, "delta": None, "delta_pct": None}
        assert compare(5, None) == missing
        assert compare(None, 5)["delta"] is None
        assert compare(None, None)["current"] is None

    def test_a_fall_from_a_negative_value_uses_the_size_of_the_old_value(self) -> None:
        assert compare(-5, -10)["delta_pct"] == 50.0

    def test_compare_all_covers_a_metric_named_in_only_one_month(self) -> None:
        result = compare_all({"clicks": 10, "ctr": 0.5}, {"clicks": 8, "impressions": 100})
        assert set(result) == {"clicks", "ctr", "impressions"}
        assert result["clicks"]["delta"] == 2
        assert result["ctr"]["previous"] is None and result["ctr"]["delta"] is None
        assert result["impressions"]["current"] is None


class TestMonths:
    @pytest.mark.parametrize(
        ("month", "last"),
        [("2026-02", 28), ("2028-02", 29), ("2026-04", 30), ("2026-12", 31)],
    )
    def test_month_bounds_follow_the_length_of_the_month(self, month: str, last: int) -> None:
        start, end = month_bounds(month)
        assert start == date(int(month[:4]), int(month[5:]), 1) and end.day == last

    def test_the_previous_month_crosses_a_year_end(self) -> None:
        assert previous_bounds(date(2026, 1, 1)) == (date(2025, 12, 1), date(2025, 12, 31))
        assert previous_bounds(date(2026, 3, 1)) == (date(2026, 2, 1), date(2026, 2, 28))

    def test_only_a_month_that_has_begun_can_be_reported(self) -> None:
        assert not is_future(date(2026, 12, 1), date(2026, 12, 6))
        assert not is_future(date(2026, 12, 1), date(2026, 12, 1))
        assert is_future(date(2027, 1, 1), date(2026, 12, 6))


class TestPartialMonth:
    def test_the_current_month_is_partial_for_every_source(self) -> None:
        end, today = date(2026, 12, 31), date(2026, 12, 6)
        assert is_partial(end, today, GA4_LAG_DAYS)
        assert is_partial(end, today, SEARCH_CONSOLE_LAG_DAYS)

    def test_a_finished_month_is_complete_once_the_source_has_caught_up(self) -> None:
        end = date(2026, 11, 30)
        assert not is_partial(end, date(2026, 12, 6), SEARCH_CONSOLE_LAG_DAYS)
        # Search Console is three days behind: on 2 Dec it has data to 29 Nov only.
        assert is_partial(end, date(2026, 12, 2), SEARCH_CONSOLE_LAG_DAYS)
        assert not is_partial(end, date(2026, 12, 2), GA4_LAG_DAYS)

    def test_the_last_day_of_the_month_is_not_complete_until_the_lag_has_passed(self) -> None:
        end = date(2026, 11, 30)
        assert is_partial(end, end, GA4_LAG_DAYS)
        assert not is_partial(end, date(2026, 12, 1), GA4_LAG_DAYS)
