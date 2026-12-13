"""The Kanban board (FR-COL-01, FR-COL-02). Every role sees the board and works cards (moves
them between columns); admins and managers plan them (create, assign, reschedule, delete).
Concurrent edits are caught by `version` (decision D1): a stale write changes nothing and
returns 409 with the card as it is now."""

import base64
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import case, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user, require_role
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.request import client_ip
from app.db.session import get_db
from app.models.client import Client
from app.models.membership import Membership
from app.models.task import TASK_STATUSES, Task
from app.models.task_external_link import TaskExternalLink
from app.models.user import User
from app.realtime import events
from app.tasks import service
from app.tasks.schemas import (
    AssigneeListOut,
    AssigneeOut,
    TaskIn,
    TaskLinkOut,
    TaskListOut,
    TaskOut,
    TaskPatch,
    TaskStatus,
)

router = APIRouter(prefix="/tasks", tags=["tasks"])

DB = Annotated[AsyncSession, Depends(get_db)]
WRITER = require_role("admin", "manager")
READER = Depends(get_current_user)

# The columns, left to right: the order a list comes back in.
_RANK = case({status: rank for rank, status in enumerate(TASK_STATUSES)}, value=Task.status)
# These cannot be cleared, so an explicit null is a mistake, not a request.
_NOT_NULL = ("title", "description", "status", "priority", "client_id")


def _encode(task: Task) -> str:
    raw = f"{TASK_STATUSES.index(task.status)}|{task.position!r}|{task.id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode(cursor: str) -> tuple[int, float, UUID]:
    try:
        rank, position, row_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return int(rank), float(position), UUID(row_id)
    except ValueError as exc:
        raise ProblemException(422, "Unprocessable Entity", "Invalid cursor.") from exc


def _out(task: Task, links: list[TaskExternalLink] | None = None) -> TaskOut:
    out = TaskOut.model_validate(task)
    out.links = [TaskLinkOut.model_validate(link) for link in links or []]
    return out


def _hours(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(round(value, 1)))


async def _client_or_404(db: AsyncSession, client_id: UUID) -> None:
    if await db.scalar(select(Client.id).where(Client.id == client_id)) is None:
        raise ProblemException(404, "Not Found", "Client not found.")


async def _task_or_404(
    db: AsyncSession, current: CurrentUser, task_id: UUID, *, lock: bool = False
) -> Task:
    query = select(Task).where(Task.id == task_id, Task.tenant_id == current.tenant_id)
    task = await db.scalar(query.with_for_update() if lock else query)
    if not task:
        raise ProblemException(404, "Not Found", "Task not found.")
    return task


@router.get("", response_model=TaskListOut)
async def list_tasks(
    current: Annotated[CurrentUser, READER],
    db: DB,
    client_id: UUID | None = None,
    assignee_id: UUID | None = None,
    priority: Literal["p1", "p2", "p3", "p4"] | None = None,
    status: TaskStatus | None = None,
    strategy_id: UUID | None = None,
    due_before: date | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> TaskListOut:
    """Ordered by column, then by position. A board asks one column at a time with `status`."""
    query = select(Task).where(Task.tenant_id == current.tenant_id)
    for column, value in (
        (Task.client_id, client_id),
        (Task.assignee_id, assignee_id),
        (Task.priority, priority),
        (Task.status, status),
        (Task.strategy_id, strategy_id),
    ):
        if value is not None:
            query = query.where(column == value)
    if due_before is not None:
        query = query.where(Task.due_date < due_before)
    if cursor:
        rank, position, row_id = _decode(cursor)
        query = query.where(
            tuple_(_RANK, Task.position, Task.id)
            > tuple_(literal(rank), literal(position), literal(row_id))
        )
    rows = list(await db.scalars(query.order_by(_RANK, Task.position, Task.id).limit(limit + 1)))
    items = rows[:limit]
    next_cursor = _encode(items[-1]) if len(rows) > limit else None
    links = await service.links_of(db, [t.id for t in items])
    return TaskListOut(items=[_out(t, links.get(t.id)) for t in items], next_cursor=next_cursor)


@router.get("/assignees", response_model=AssigneeListOut)
async def list_assignees(current: Annotated[CurrentUser, READER], db: DB) -> AssigneeListOut:
    """Who a card can be given to, for the board's assignee filter and picker. The member list
    is admin-only, but managers assign cards and every role sees who a card belongs to."""
    rows = await db.execute(
        select(User.id, User.email, Membership.role)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.tenant_id == current.tenant_id, Membership.status == "active")
        .order_by(User.email)
    )
    return AssigneeListOut(
        items=[AssigneeOut(user_id=u, email=e, role=r) for u, e, r in rows.all()]
    )


@router.post("", response_model=TaskOut, status_code=201)
async def create_task(
    body: TaskIn, request: Request, current: Annotated[CurrentUser, WRITER], db: DB
) -> TaskOut:
    await _client_or_404(db, body.client_id)
    if body.assignee_id is not None:
        await service.check_assignee(db, current.tenant_id, body.assignee_id)
    task = Task(
        tenant_id=current.tenant_id,
        client_id=body.client_id,
        title=body.title,
        description=body.description,
        priority=body.priority,
        assignee_id=body.assignee_id,
        due_date=body.due_date,
        effort_hours=_hours(body.effort_hours),
        created_by=current.user.id,
        status="todo",
        position=await service.bottom_of(db, current.tenant_id, body.status, None),
    )
    service.apply_status(task, body.status)
    db.add(task)
    await db.flush()
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="task.created",
        entity="task",
        entity_id=task.id,
        meta={"client_id": str(task.client_id)},
        ip=client_ip(request),
    )
    if task.assignee_id is not None:
        await service.after_assign(
            db, task, assigned_by=current.user.id, previous_assignee=None
        )
    await db.refresh(task)
    out = _out(task)
    await db.commit()
    await events.task_saved(current.tenant_id, "task.created", out)
    return out


@router.patch("/{task_id}", response_model=TaskOut)
async def update_task(
    task_id: UUID,
    body: TaskPatch,
    request: Request,
    current: Annotated[CurrentUser, READER],
    db: DB,
) -> TaskOut:
    sent = body.model_fields_set - {"version"}
    if not sent:
        raise ProblemException(422, "Unprocessable Entity", "Send at least one field to change.")
    if any(getattr(body, name) is None for name in _NOT_NULL if name in sent):
        raise ProblemException(422, "Unprocessable Entity", "That field cannot be cleared.")
    if current.role == "member" and sent & service.PLANNING_FIELDS:
        raise ProblemException(
            403, "Forbidden", "Only an admin or manager can change a card's details."
        )
    task = await _task_or_404(db, current, task_id, lock=True)
    if task.version != body.version:
        raise ProblemException(
            409,
            "Conflict",
            "This card was changed by someone else. Review the current card and try again.",
            current=_out(task, (await service.links_of(db, [task.id])).get(task.id)).model_dump(
                mode="json"
            ),
        )

    if "client_id" in sent and body.client_id != task.client_id:
        await _client_or_404(db, body.client_id)  # type: ignore[arg-type]
    previous_assignee = task.assignee_id
    if "assignee_id" in sent and body.assignee_id is not None:
        await service.check_assignee(db, current.tenant_id, body.assignee_id)

    previous_status = task.status
    for field in ("title", "description", "priority", "assignee_id", "due_date", "client_id"):
        if field in sent:
            setattr(task, field, getattr(body, field))
    if "effort_hours" in sent:
        task.effort_hours = _hours(body.effort_hours)

    status = body.status if "status" in sent and body.status else task.status
    if status != task.status or "after_id" in sent:
        task.position = (
            await service.position_after(
                db, current.tenant_id, status, body.after_id, moving=task.id
            )
            if "after_id" in sent
            else await service.bottom_of(db, current.tenant_id, status, task.id)
        )
    service.apply_status(task, status)
    task.version += 1

    meta = {"client_id": str(task.client_id)}
    if task.status != previous_status:
        log_audit(
            db, tenant_id=current.tenant_id, actor_id=current.user.id, action="task.status_changed",
            entity="task", entity_id=task.id, ip=client_ip(request),
            meta=meta | {"from": previous_status, "to": task.status},
        )
    if task.assignee_id != previous_assignee:
        log_audit(
            db, tenant_id=current.tenant_id, actor_id=current.user.id, action="task.assigned",
            entity="task", entity_id=task.id, ip=client_ip(request),
            meta=meta | {
                "from": str(previous_assignee) if previous_assignee else None,
                "to": str(task.assignee_id) if task.assignee_id else None,
            },
        )
    await db.flush()
    if task.assignee_id is not None and task.assignee_id != previous_assignee:
        await service.after_assign(
            db, task, assigned_by=current.user.id, previous_assignee=previous_assignee
        )
    await db.refresh(task)
    out = _out(task, (await service.links_of(db, [task.id])).get(task.id))
    await db.commit()
    await events.task_saved(current.tenant_id, "task.updated", out)
    return out


@router.delete("/{task_id}", status_code=204)
async def delete_task(
    task_id: UUID, request: Request, current: Annotated[CurrentUser, WRITER], db: DB
) -> Response:
    task = await _task_or_404(db, current, task_id)
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="task.deleted",
        entity="task",
        entity_id=task.id,
        meta={"client_id": str(task.client_id), "title": task.title},
        ip=client_ip(request),
    )
    task_id = task.id
    await db.delete(task)
    await db.commit()
    await events.task_deleted(current.tenant_id, task_id)
    return Response(status_code=204)
