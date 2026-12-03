"""Turns the model's task and calendar plans into rows (FR-STR-02, FR-STR-03). The model
answers with relative days, so every date is made here, inside the strategy month: a day past
the month's end lands on its last day, never in the next month. The rows carry only column
values; the caller adds the tenant, client and strategy ids when it saves them."""
import calendar
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.models.calendar_item import CHANNELS
from app.strategy.schemas import CalendarPlan, StrategyPlan, TaskPlan

# Words a strategy uses for a channel that are not the channel's own name.
_ALIASES = {"twitter": "x", "newsletter": "email", "emails": "email"}


def _first_day(month: str) -> date:
    year, number = month.split("-")
    return date(int(year), int(number), 1)


def _in_month(month: str, days_after_first: int) -> date:
    first = _first_day(month)
    last = calendar.monthrange(first.year, first.month)[1]
    return first + timedelta(days=min(days_after_first, last - 1))


def allowed_channels(plan: StrategyPlan) -> frozenset[str]:
    """The calendar channels the strategy's own channel plan names ("LinkedIn", "Email
    marketing", "Twitter / X"). A plan that names none we can publish on does not narrow
    the calendar, so every channel stays allowed rather than leaving it empty."""
    found: set[str] = set()
    for channel in plan.channels:
        for word in re.findall(r"[a-z0-9]+", channel.name.lower()):
            word = _ALIASES.get(word, word)
            if word in CHANNELS:
                found.add(word)
    return frozenset(found or CHANNELS)


def task_rows(plan: TaskPlan, month: str) -> list[dict[str, Any]]:
    return [
        {
            "position": index,
            "title": task.title.strip(),
            "description": task.description.strip(),
            "priority": task.priority,
            "effort_hours": Decimal(str(round(task.effort_hours, 1))),
            "suggested_role": task.suggested_role,
            "due_date": _in_month(month, task.due_in_days),
            "depends_on": sorted(set(task.depends_on)),
        }
        for index, task in enumerate(plan.tasks)
    ]


def calendar_rows(plan: CalendarPlan, month: str) -> list[dict[str, Any]]:
    """Items in date order. An item with the same date, channel and topic as an earlier one is
    dropped: the model sometimes repeats itself, and a clamped day can collide with another."""
    seen: set[tuple[date, str, str]] = set()
    items: list[dict[str, Any]] = []
    for item in plan.items:
        publish_date = _in_month(month, item.day - 1)
        key: tuple[date, str, str] = (publish_date, item.channel, item.topic.strip().casefold())
        if key in seen:
            continue
        seen.add(key)
        items.append(
            {
                "publish_date": publish_date,
                "channel": item.channel,
                "format": item.format.strip(),
                "topic": item.topic.strip(),
                "target_keyword": item.target_keyword.strip(),
                "call_to_action": item.call_to_action.strip(),
                "funnel_stage": item.funnel_stage,
            }
        )
    items.sort(key=lambda row: row["publish_date"])  # stable: same-day items keep their order
    return [{"position": index, **row} for index, row in enumerate(items)]
