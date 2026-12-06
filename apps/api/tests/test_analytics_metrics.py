"""FR-COL-04 definitions (decision D6) on fixed cards, no database."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from app.analytics import metrics
from app.analytics.metrics import DoneCard, OpenCard

CLIENT = uuid4()


def _done(
    completed: datetime, due: date | None = None, started: datetime | None = None
) -> DoneCard:
    return DoneCard(None, CLIENT, started, completed, due)


def _at(day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(2026, 3, day, hour, minute, tzinfo=UTC)


class TestOnTime:
    def test_none_not_zero_when_no_completed_card_has_a_due_date(self) -> None:
        assert metrics.on_time_rate([_done(_at(5))]) is None
        assert metrics.on_time_rate([]) is None

    def test_the_end_of_the_due_day_is_on_time_and_just_after_is_late(self) -> None:
        due = date(2026, 3, 10)
        assert metrics.on_time_rate([_done(_at(10, 23, 59), due)]) == 1.0
        assert metrics.on_time_rate([_done(_at(11, 0, 1), due)]) == 0.0

    def test_cards_without_a_due_date_are_left_out_of_the_share(self) -> None:
        cards = [_done(_at(9), date(2026, 3, 10)), _done(_at(12), date(2026, 3, 10)), _done(_at(3))]
        assert metrics.on_time_rate(cards) == 0.5


class TestCycleTime:
    def test_median_and_p90_interpolate_between_observed_values(self) -> None:
        cards = [_done(_at(2, h), started=_at(2)) for h in (1, 2, 3, 4, 10)]
        perf = metrics.performance(cards)
        assert perf.completed == 5
        assert perf.median_cycle_hours == 3.0
        assert perf.p90_cycle_hours == 7.6

    def test_a_card_dragged_straight_to_done_counts_as_zero_hours(self) -> None:
        perf = metrics.performance([_done(_at(2, 5), started=_at(2, 5)), _done(_at(2, 6))])
        assert perf.median_cycle_hours == 0.0

    def test_nothing_completed_gives_none_not_zero(self) -> None:
        perf = metrics.performance([])
        assert perf.completed == 0
        assert perf.median_cycle_hours is None and perf.p90_cycle_hours is None

    def test_one_card_is_its_own_median_and_p90(self) -> None:
        perf = metrics.performance([_done(_at(2, 4), started=_at(2))])
        assert perf.median_cycle_hours == perf.p90_cycle_hours == 4.0


class TestWorkload:
    def test_open_cards_are_counted_and_summed_by_status_and_done_cards_are_ignored(self) -> None:
        cards = [
            OpenCard(None, CLIENT, "todo", Decimal("2.5")),
            OpenCard(None, CLIENT, "doing", None),
            OpenCard(None, CLIENT, "doing", Decimal("1.0")),
            OpenCard(None, CLIENT, "done", Decimal("9")),
        ]
        load = metrics.workload_by(cards, "assignee_id")[None]
        assert (load.cards, load.hours) == (3, 3.5)
        assert load.by_status == {"todo": 1, "doing": 2, "review": 0}

    def test_no_open_cards_gives_no_rows(self) -> None:
        assert metrics.workload_by([], "client_id") == {}


def test_completed_by_client_and_assignee_group_separately() -> None:
    other = uuid4()
    cards = [_done(_at(2)), DoneCard(other, CLIENT, None, _at(3), None)]
    assert metrics.completed_by_client(cards) == {CLIENT: 2}
    assert {k: v.completed for k, v in metrics.performance_by_assignee(cards).items()} == {
        None: 1, other: 1,
    }
