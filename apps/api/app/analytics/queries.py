"""The one place cards completed in a period are read, so the analytics page and the monthly
report cannot disagree about them (Part 3, Part 4)."""

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.analytics.metrics import DoneCard
from app.models.task import Task


async def completed_cards(
    db: AsyncSession, start: date, end: date, *scope: ColumnElement[bool]
) -> list[DoneCard]:
    """Cards completed from the start of `start` to the end of `end` (UTC, both inclusive)."""
    since = datetime.combine(start, time.min, tzinfo=UTC)
    until = datetime.combine(end + timedelta(days=1), time.min, tzinfo=UTC)
    rows = await db.execute(
        select(
            Task.assignee_id, Task.client_id, Task.started_at, Task.completed_at, Task.due_date,
            Task.priority,
        ).where(Task.completed_at >= since, Task.completed_at < until, *scope)
    )
    return [DoneCard(*row) for row in rows.all()]
