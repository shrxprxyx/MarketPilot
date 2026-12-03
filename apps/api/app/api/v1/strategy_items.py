"""A strategy version's tasks and 30-day calendar (FR-STR-02, FR-STR-03). Every role can read
them; admins and managers fix model output and move calendar items (§2.2). Each version has
its own rows, and a superseded version is history, so its rows are read-only.

The lists are bounded by the generation schemas (25 tasks, 40 calendar items), so they are
returned whole instead of paged."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user, require_role
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.request import client_ip
from app.db.session import get_db
from app.models.calendar_item import CalendarItem
from app.models.strategy import Strategy
from app.models.strategy_task import StrategyTask
from app.strategy.schemas import CalendarChannel, Priority, TaskRole

router = APIRouter(tags=["strategies"])

DB = Annotated[AsyncSession, Depends(get_db)]
WRITER = require_role("admin", "manager")
READER = Depends(get_current_user)

ItemStatus = Literal["planned", "drafted", "published"]


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    strategy_id: UUID
    position: int
    title: str
    description: str
    priority: Priority
    effort_hours: float
    suggested_role: TaskRole
    due_date: date
    depends_on: list[UUID]  # the earlier tasks this one waits for


class CalendarItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    strategy_id: UUID
    position: int
    publish_date: date
    channel: CalendarChannel
    format: str
    topic: str
    target_keyword: str
    call_to_action: str
    funnel_stage: str
    status: ItemStatus


class TaskListOut(BaseModel):
    items: list[TaskOut]


class CalendarListOut(BaseModel):
    items: list[CalendarItemOut]


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, min_length=1)
    priority: Priority | None = None
    effort_hours: float | None = Field(default=None, ge=0.5, le=80)
    suggested_role: TaskRole | None = None
    due_date: date | None = None


class CalendarPatch(BaseModel):
    publish_date: date | None = None
    channel: CalendarChannel | None = None
    topic: str | None = Field(default=None, min_length=1, max_length=300)
    status: ItemStatus | None = None


async def _strategy_or_404(db: AsyncSession, current: CurrentUser, strategy_id: UUID) -> Strategy:
    strategy = await db.scalar(
        select(Strategy).where(Strategy.id == strategy_id, Strategy.tenant_id == current.tenant_id)
    )
    if not strategy:
        raise ProblemException(404, "Not Found", "Strategy not found.")
    return strategy


def _editable(strategy: Strategy) -> None:
    if strategy.status == "superseded":
        raise ProblemException(
            409, "Conflict", "This version was superseded. Edit the current version instead."
        )


def _inside_month(day: date, strategy: Strategy) -> None:
    if day.strftime("%Y-%m") != strategy.month:
        raise ProblemException(
            422, "Unprocessable Entity", f"The date must be inside {strategy.month}."
        )


def _changes(body: BaseModel) -> dict[str, object]:
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise ProblemException(422, "Unprocessable Entity", "Send at least one field to change.")
    return changes


async def _task_ids(db: AsyncSession, strategy_id: UUID) -> dict[int, UUID]:
    """Dependencies are stored as positions, because ids do not exist before the insert."""
    rows = await db.execute(
        select(StrategyTask.position, StrategyTask.id).where(
            StrategyTask.strategy_id == strategy_id
        )
    )
    return {position: task_id for position, task_id in rows.all()}


def _task_out(task: StrategyTask, ids: dict[int, UUID]) -> TaskOut:
    return TaskOut(
        id=task.id,
        strategy_id=task.strategy_id,
        position=task.position,
        title=task.title,
        description=task.description,
        priority=task.priority,
        effort_hours=float(task.effort_hours),
        suggested_role=task.suggested_role,
        due_date=task.due_date,
        depends_on=[ids[p] for p in task.depends_on if p in ids],
    )


@router.get("/strategies/{strategy_id}/tasks", response_model=TaskListOut)
async def list_tasks(
    strategy_id: UUID, current: Annotated[CurrentUser, READER], db: DB
) -> TaskListOut:
    await _strategy_or_404(db, current, strategy_id)
    tasks = list(
        await db.scalars(
            select(StrategyTask)
            .where(StrategyTask.strategy_id == strategy_id)
            .order_by(StrategyTask.position)
        )
    )
    ids = {t.position: t.id for t in tasks}
    return TaskListOut(items=[_task_out(t, ids) for t in tasks])


@router.get("/strategies/{strategy_id}/calendar", response_model=CalendarListOut)
async def list_calendar(
    strategy_id: UUID, current: Annotated[CurrentUser, READER], db: DB
) -> CalendarListOut:
    await _strategy_or_404(db, current, strategy_id)
    items = await db.scalars(
        select(CalendarItem)
        .where(CalendarItem.strategy_id == strategy_id)
        .order_by(CalendarItem.publish_date, CalendarItem.position)
    )
    return CalendarListOut(items=[CalendarItemOut.model_validate(i) for i in items])


@router.patch("/strategy-tasks/{task_id}", response_model=TaskOut)
async def update_task(
    task_id: UUID,
    body: TaskPatch,
    request: Request,
    current: Annotated[CurrentUser, WRITER],
    db: DB,
) -> TaskOut:
    """Fix a generated task before it goes anywhere else."""
    task = await db.scalar(
        select(StrategyTask).where(
            StrategyTask.id == task_id, StrategyTask.tenant_id == current.tenant_id
        )
    )
    if not task:
        raise ProblemException(404, "Not Found", "Task not found.")
    strategy = await _strategy_or_404(db, current, task.strategy_id)
    _editable(strategy)
    changes = _changes(body)
    if "due_date" in changes:
        _inside_month(body.due_date, strategy)  # type: ignore[arg-type]
    if "effort_hours" in changes:
        changes["effort_hours"] = Decimal(str(round(float(changes["effort_hours"]), 1)))  # type: ignore[arg-type]
    for field, value in changes.items():
        setattr(task, field, value)
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="strategy_task.updated",
        entity="strategy_task",
        entity_id=task.id,
        meta={"strategy_id": str(strategy.id), "fields": sorted(changes)},
        ip=client_ip(request),
    )
    await db.flush()
    await db.refresh(task)
    out = _task_out(task, await _task_ids(db, strategy.id))
    await db.commit()
    return out


@router.patch("/calendar-items/{item_id}", response_model=CalendarItemOut)
async def update_calendar_item(
    item_id: UUID,
    body: CalendarPatch,
    request: Request,
    current: Annotated[CurrentUser, WRITER],
    db: DB,
) -> CalendarItemOut:
    """Move an item to another date, or change its channel, topic or status."""
    item = await db.scalar(
        select(CalendarItem).where(
            CalendarItem.id == item_id, CalendarItem.tenant_id == current.tenant_id
        )
    )
    if not item:
        raise ProblemException(404, "Not Found", "Calendar item not found.")
    strategy = await _strategy_or_404(db, current, item.strategy_id)
    _editable(strategy)
    changes = _changes(body)
    moved_from = item.publish_date
    if "publish_date" in changes:
        _inside_month(body.publish_date, strategy)  # type: ignore[arg-type]
    for field, value in changes.items():
        setattr(item, field, value)
    meta: dict[str, object] = {"strategy_id": str(strategy.id), "fields": sorted(changes)}
    if "publish_date" in changes:
        meta |= {"from": moved_from.isoformat(), "to": item.publish_date.isoformat()}
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="calendar.moved" if "publish_date" in changes else "calendar.updated",
        entity="calendar_item",
        entity_id=item.id,
        meta=meta,
        ip=client_ip(request),
    )
    await db.flush()
    await db.refresh(item)
    out = CalendarItemOut.model_validate(item)
    await db.commit()
    return out
