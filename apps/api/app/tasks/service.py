"""The rules of the Kanban board (FR-COL-01, FR-COL-02), in one place: which status change
sets which timestamp, where a dropped card lands, who may be assigned. The routes call these
and add nothing of their own."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProblemException
from app.models.membership import Membership
from app.models.task import Task
from app.models.task_external_link import TaskExternalLink
from app.notifications import service as notifications

STEP = 1024.0  # distance between cards when a column is numbered, and at its ends
GAP = 1e-6  # below this, midpoints stop being distinct enough: the column is renumbered

# Members work cards; managers plan them (SRS 2.2). Only these fields need a manager.
PLANNING_FIELDS = frozenset(
    {"title", "description", "priority", "assignee_id", "due_date", "effort_hours", "client_id"}
)


def apply_status(task: Task, status: str, now: datetime | None = None) -> None:
    """`started_at` is set once, the first time a card leaves To do. `completed_at` follows
    Done and is cleared on reopen (Part 3 counts on exactly this)."""
    if status == task.status:
        return
    now = now or datetime.now(UTC)
    if task.started_at is None and status != "todo":
        task.started_at = now
    task.completed_at = now if status == "done" else None
    task.status = status


async def check_assignee(db: AsyncSession, tenant_id: UUID, user_id: UUID) -> None:
    """The assignee must be an active member of this tenant. Checked here, not left to the
    foreign key, which would accept a user of any tenant."""
    active = await db.scalar(
        select(Membership.id).where(
            Membership.user_id == user_id,
            Membership.tenant_id == tenant_id,
            Membership.status == "active",
        )
    )
    if active is None:
        raise ProblemException(
            422, "Unprocessable Entity", "The assignee is not an active member of this workspace."
        )


async def _column(
    db: AsyncSession, tenant_id: UUID, status: str, leaving: UUID | None
) -> list[tuple[UUID, float]]:
    query = select(Task.id, Task.position).where(Task.tenant_id == tenant_id, Task.status == status)
    if leaving is not None:
        query = query.where(Task.id != leaving)
    rows = await db.execute(query.order_by(Task.position, Task.id))
    return [(row_id, position) for row_id, position in rows.all()]


async def position_after(
    db: AsyncSession,
    tenant_id: UUID,
    status: str,
    after_id: UUID | None,
    *,
    moving: UUID | None = None,
) -> float:
    """Where a card dropped under `after_id` (null: at the top) goes in the `status` column:
    the midpoint of its two neighbours. When the neighbours are too close the column is
    renumbered first, so the order never depends on float precision. `moving` is the card
    being dragged, left out of the neighbours."""
    column = await _column(db, tenant_id, status, moving)
    ids = [row_id for row_id, _ in column]
    if after_id is not None and after_id not in ids:
        raise ProblemException(
            422, "Unprocessable Entity", "The card to drop after is not in that column."
        )
    index = ids.index(after_id) if after_id is not None else -1
    before = column[index][1] if index >= 0 else None
    after = column[index + 1][1] if index + 1 < len(column) else None
    if before is not None and after is not None and after - before < GAP:
        for number, row_id in enumerate(ids, start=1):
            await db.execute(update(Task).where(Task.id == row_id).values(position=number * STEP))
        column = await _column(db, tenant_id, status, moving)
        before = column[index][1]
        after = column[index + 1][1] if index + 1 < len(column) else None
    if before is None and after is None:
        return STEP
    if before is None:
        return float(after) - STEP  # type: ignore[arg-type]
    if after is None:
        return before + STEP
    return (before + after) / 2


async def bottom_of(db: AsyncSession, tenant_id: UUID, status: str, moving: UUID | None) -> float:
    column = await _column(db, tenant_id, status, moving)
    return column[-1][1] + STEP if column else STEP


async def after_assign(
    db: AsyncSession, task: Task, *, assigned_by: UUID, previous_assignee: UUID | None
) -> None:
    """Called after a card was given to someone: tells the new assignee (Part 2)."""
    await notifications.on_assigned(db, task, assigned_by=assigned_by)


async def links_of(db: AsyncSession, task_ids: list[UUID]) -> dict[UUID, list[TaskExternalLink]]:
    """Where each card was sent, in one query for the whole page of cards."""
    found: dict[UUID, list[TaskExternalLink]] = {}
    if task_ids:
        rows = await db.scalars(
            select(TaskExternalLink)
            .where(TaskExternalLink.task_id.in_(task_ids))
            .order_by(TaskExternalLink.provider)
        )
        for link in rows:
            found.setdefault(link.task_id, []).append(link)
    return found
