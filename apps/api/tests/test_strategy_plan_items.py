"""Task and calendar plans (FR-STR-02, FR-STR-03): the schemas' rules, and the conversion of the
model's relative days into dates inside the strategy month. No model and no database."""
from datetime import date
from decimal import Decimal
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from app.models.calendar_item import CALENDAR_STATUSES, CHANNELS, FUNNEL_STAGES
from app.models.strategy_task import PRIORITIES, TASK_ROLES
from app.strategy import schemas
from app.strategy.plan_items import allowed_channels, calendar_rows, task_rows
from app.strategy.schemas import CalendarPlan, StrategyPlan, TaskPlan, calendar_plan_for


def task(**over: Any) -> dict[str, Any]:
    return {
        "title": "Write the launch email",
        "description": "Draft and schedule it.",
        "priority": "p2",
        "effort_hours": 3,
        "suggested_role": "member",
        "due_in_days": 5,
        "depends_on": [],
    } | over


def item(**over: Any) -> dict[str, Any]:
    return {
        "day": 3,
        "channel": "blog",
        "format": "post",
        "topic": "Cold brew at home",
        "target_keyword": "cold brew",
        "call_to_action": "Subscribe",
        "funnel_stage": "awareness",
    } | over


def tasks(*each: dict[str, Any]) -> TaskPlan:
    return TaskPlan.model_validate({"tasks": list(each)})


def calendar(*each: dict[str, Any]) -> CalendarPlan:
    return CalendarPlan.model_validate({"items": list(each)})


def strategy_with(*channel_names: str) -> StrategyPlan:
    return StrategyPlan(
        summary="s",
        objectives=[],
        channels=[{"name": n, "rationale": "r"} for n in channel_names],  # type: ignore[misc]
        risks=[],
    )


def test_the_schemas_use_the_values_the_tables_are_validated_against() -> None:
    assert set(get_args(schemas.Priority)) == set(PRIORITIES)
    assert set(get_args(schemas.TaskRole)) == set(TASK_ROLES)
    assert set(get_args(schemas.CalendarChannel)) == set(CHANNELS)
    assert set(get_args(schemas.FunnelStage)) == set(FUNNEL_STAGES)
    assert "planned" in CALENDAR_STATUSES


class TestTaskPlan:
    def test_a_task_may_depend_on_earlier_tasks(self) -> None:
        plan = tasks(task(), task(depends_on=[0]), task(depends_on=[0, 1]))
        assert plan.tasks[2].depends_on == [0, 1]

    @pytest.mark.parametrize("deps", [[1], [2], [5], [-1]])
    def test_a_dependency_on_itself_a_later_or_a_missing_task_is_refused(
        self, deps: list[int]
    ) -> None:
        with pytest.raises(ValidationError) as caught:
            tasks(task(), task(depends_on=deps), task())
        # This is what the gateway quotes back to the model when it asks again.
        assert "task 1 depends on" in caught.value.errors()[0]["msg"]
        assert "earlier task" in caught.value.errors()[0]["msg"]

    @pytest.mark.parametrize(
        "bad",
        [
            {"effort_hours": 0.4},
            {"effort_hours": 81},
            {"due_in_days": 31},
            {"due_in_days": -1},
            {"priority": "p5"},
            {"suggested_role": "intern"},
            {"title": ""},
        ],
    )
    def test_out_of_range_values_are_refused(self, bad: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            tasks(task(**bad))

    def test_the_number_of_tasks_is_bounded(self) -> None:
        with pytest.raises(ValidationError):
            tasks()
        with pytest.raises(ValidationError):
            tasks(*[task() for _ in range(schemas.MAX_TASKS + 1)])
        assert len(tasks(*[task() for _ in range(schemas.MAX_TASKS)]).tasks) == schemas.MAX_TASKS


class TestCalendarPlan:
    def test_items_are_bounded_and_use_known_channels_and_stages(self) -> None:
        with pytest.raises(ValidationError):
            calendar()
        with pytest.raises(ValidationError):
            calendar(item(channel="tiktok"))
        with pytest.raises(ValidationError):
            calendar(item(funnel_stage="awareness-ish"))
        with pytest.raises(ValidationError):
            calendar(item(day=31))
        with pytest.raises(ValidationError):
            calendar(*[item() for _ in range(schemas.MAX_CALENDAR_ITEMS + 1)])

    def test_a_channel_outside_the_strategy_is_refused_and_named(self) -> None:
        schema = calendar_plan_for(frozenset({"blog", "email"}))
        schema.model_validate({"items": [item(), item(channel="email")]})
        with pytest.raises(ValidationError) as caught:
            schema.model_validate({"items": [item(), item(channel="instagram")]})
        message = caught.value.errors()[0]["msg"]
        assert "item 1 uses channel 'instagram'" in message
        assert "blog, email" in message

    def test_the_restricted_schema_keeps_the_name_the_gateway_shows(self) -> None:
        assert calendar_plan_for(frozenset({"blog"})).__name__ == "CalendarPlan"


class TestAllowedChannels:
    def test_channel_names_in_the_plan_map_to_calendar_channels(self) -> None:
        plan = strategy_with("LinkedIn", "Email marketing", "Twitter / X", "Podcast")
        assert allowed_channels(plan) == {"linkedin", "email", "x"}

    def test_aliases_are_understood(self) -> None:
        assert allowed_channels(strategy_with("Newsletter", "Blog")) == {"email", "blog"}

    def test_a_letter_x_inside_a_word_is_not_the_x_channel(self) -> None:
        assert allowed_channels(strategy_with("Instagram", "Boxing events")) == {"instagram"}

    def test_a_plan_naming_nothing_we_publish_on_does_not_narrow_the_calendar(self) -> None:
        assert allowed_channels(strategy_with("Podcast", "Billboards")) == set(CHANNELS)
        assert allowed_channels(strategy_with()) == set(CHANNELS)


MONTH_LENGTHS = [
    ("2026-02", 28),
    ("2028-02", 29),  # leap year
    ("2026-04", 30),
    ("2026-12", 31),
]


class TestDatesStayInsideTheMonth:
    @pytest.mark.parametrize(("month", "length"), MONTH_LENGTHS)
    def test_task_due_dates_run_from_the_first_to_the_last_day(
        self, month: str, length: int
    ) -> None:
        year, number = int(month[:4]), int(month[5:])
        plan = tasks(task(due_in_days=0), task(due_in_days=30), task(due_in_days=27))
        rows = task_rows(plan, month)
        assert rows[0]["due_date"] == date(year, number, 1)
        assert rows[1]["due_date"] == date(year, number, length)  # 30 days later is clamped
        assert rows[2]["due_date"] == date(year, number, min(28, length))

    @pytest.mark.parametrize(("month", "length"), MONTH_LENGTHS)
    def test_calendar_days_run_from_the_first_to_the_last_day(
        self, month: str, length: int
    ) -> None:
        year, number = int(month[:4]), int(month[5:])
        rows = calendar_rows(calendar(item(day=1), item(day=30, topic="b")), month)
        assert rows[0]["publish_date"] == date(year, number, 1)
        assert rows[-1]["publish_date"] == date(year, number, min(30, length))
        assert all(r["publish_date"].month == number for r in rows)


class TestRows:
    def test_task_rows_carry_positions_dependencies_and_one_decimal_hours(self) -> None:
        rows = task_rows(
            tasks(task(effort_hours=2.26), task(depends_on=[0, 0], title="  Review it  ")),
            "2026-12",
        )
        assert [r["position"] for r in rows] == [0, 1]
        assert rows[0]["effort_hours"] == Decimal("2.3")
        assert rows[1]["depends_on"] == [0]
        assert rows[1]["title"] == "Review it"

    def test_calendar_rows_are_in_date_order_with_positions(self) -> None:
        rows = calendar_rows(
            calendar(
                item(day=20, topic="late"),
                item(day=2, topic="early"),
                item(day=2, topic="same day"),
            ),
            "2026-12",
        )
        assert [r["topic"] for r in rows] == ["early", "same day", "late"]
        assert [r["position"] for r in rows] == [0, 1, 2]

    def test_a_repeated_date_channel_and_topic_is_dropped(self) -> None:
        rows = calendar_rows(
            calendar(
                item(day=4),
                item(day=4, topic="  cold BREW at home "),  # same topic, differently written
                item(day=4, channel="email"),  # another channel: kept
                item(day=5),  # another day: kept
            ),
            "2026-12",
        )
        assert len(rows) == 3

    def test_days_that_clamp_onto_each_other_become_one_item(self) -> None:
        rows = calendar_rows(calendar(item(day=29), item(day=30), item(day=28)), "2026-02")
        assert [r["publish_date"] for r in rows] == [date(2026, 2, 28)]
