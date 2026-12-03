"""SRS §10.1: the `strategy` task's output schemas, one per stage: StrategyPlan, TaskPlan and
CalendarPlan. The model answers with relative days, not dates; app.strategy.plan_items turns
them into real dates inside the strategy month. Rules the model can break (a task depending on
a later one, a channel outside the plan) are validators here, so the gateway's repair retry
quotes them back to the model."""
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class Kpi(BaseModel):
    name: str
    target: str


class Objective(BaseModel):
    title: str
    kpis: list[Kpi]


class Channel(BaseModel):
    name: str
    rationale: str


class Risk(BaseModel):
    risk: str
    mitigation: str


class StrategyPlan(BaseModel):
    summary: str
    objectives: list[Objective]
    channels: list[Channel]
    risks: list[Risk]


# Kept in step with the values in app.models.strategy_task and app.models.calendar_item
# (a test compares them).
Priority = Literal["p1", "p2", "p3", "p4"]
TaskRole = Literal["admin", "manager", "member"]
CalendarChannel = Literal["blog", "linkedin", "facebook", "instagram", "x", "email"]
FunnelStage = Literal["awareness", "consideration", "conversion", "retention"]

MAX_TASKS = 25
MAX_CALENDAR_ITEMS = 40


class TaskItem(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1)
    priority: Priority
    effort_hours: float = Field(ge=0.5, le=80)
    suggested_role: TaskRole
    due_in_days: int = Field(ge=0, le=30)  # days after the first day of the month
    depends_on: list[int] = []  # 0-based indexes of earlier tasks in this list


class TaskPlan(BaseModel):
    tasks: list[TaskItem] = Field(min_length=1, max_length=MAX_TASKS)

    @model_validator(mode="after")
    def _depend_on_earlier_tasks_only(self) -> "TaskPlan":
        for index, task in enumerate(self.tasks):
            for dep in task.depends_on:
                if not 0 <= dep < index:
                    raise ValueError(
                        f"task {index} depends on {dep}, which is not an earlier task; "
                        "depends_on may only list indexes lower than the task's own"
                    )
        return self


class CalendarItem(BaseModel):
    day: int = Field(ge=1, le=30)  # day of the month; the server clamps it to the month's length
    channel: CalendarChannel
    format: str = Field(min_length=1, max_length=60)
    topic: str = Field(min_length=1, max_length=300)
    target_keyword: str = Field(min_length=1, max_length=120)
    call_to_action: str = Field(min_length=1, max_length=300)
    funnel_stage: FunnelStage


class CalendarPlan(BaseModel):
    items: list[CalendarItem] = Field(min_length=1, max_length=MAX_CALENDAR_ITEMS)


def calendar_plan_for(allowed: frozenset[str]) -> type[CalendarPlan]:
    """CalendarPlan that also refuses channels outside `allowed` (the strategy's own channels),
    so the calendar matches the plan. The model is asked again with the offending channel named."""

    class _PlanChannels(CalendarPlan):
        @model_validator(mode="after")
        def _only_the_plans_channels(self) -> "_PlanChannels":
            for index, item in enumerate(self.items):
                if item.channel not in allowed:
                    raise ValueError(
                        f"item {index} uses channel '{item.channel}', which is not in the "
                        f"strategy; use one of: {', '.join(sorted(allowed))}"
                    )
            return self

    _PlanChannels.__name__ = "CalendarPlan"  # the name the gateway shows and caches by
    return _PlanChannels
