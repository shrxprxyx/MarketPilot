"""The daily "due today or overdue" notice (FR-COL-02): the assignee of every card that is not
done and whose due date has come. One notice per person, card and day: the partial unique index
on `notice_date` makes a rerun write nothing new."""

from datetime import date
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.rls import set_rls_context
from app.models.membership import Membership
from app.models.notification import Notification
from app.models.task import Task
from app.models.tenant import Tenant
from app.notifications import publish
from app.notifications.service import clip


def _body(title: str, due: date, today: date) -> str:
    when = "is due today" if due == today else f"is overdue (due {due.isoformat()})"
    return f"“{clip(title, 120)}” {when}."


async def write_due_notices(db: AsyncSession, today: date) -> int:
    """Writes today's notices for every workspace and returns how many were new."""
    tenant_ids = list(await db.scalars(select(Tenant.id)))
    created = 0
    for tenant_id in tenant_ids:
        await set_rls_context(db, tenant_id=tenant_id)
        cards = (
            await db.execute(
                select(Task.id, Task.title, Task.due_date, Task.assignee_id)
                .join(
                    Membership,
                    (Membership.user_id == Task.assignee_id)
                    & (Membership.tenant_id == Task.tenant_id),
                )
                .where(
                    Task.tenant_id == tenant_id,
                    Task.status != "done",
                    Task.due_date <= today,
                    Membership.status == "active",
                )
            )
        ).all()
        for task_id, title, due, assignee_id in cards:
            created += await _write_one(db, tenant_id, task_id, title, due, assignee_id, today)
        await db.commit()
    return created


async def _write_one(
    db: AsyncSession,
    tenant_id: UUID,
    task_id: UUID,
    title: str,
    due: date,
    user_id: UUID,
    today: date,
) -> int:
    body = _body(title, due, today)
    row = await db.execute(
        insert(Notification)
        .values(
            tenant_id=tenant_id,
            user_id=user_id,
            type="task_due",
            body=body,
            task_id=task_id,
            notice_date=today,
        )
        .on_conflict_do_nothing(
            index_elements=["user_id", "type", "task_id", "notice_date"],
            index_where=text("notice_date IS NOT NULL"),
        )
        .returning(Notification.id, Notification.created_at)
    )
    made = row.first()
    if made is None:
        return 0
    publish.queue(
        db.info,
        tenant_id,
        user_id,
        {
            "id": str(made[0]),
            "type": "task_due",
            "body": body,
            "task_id": str(task_id),
            "read_at": None,
            "created_at": made[1].isoformat(),
        },
    )
    return 1
