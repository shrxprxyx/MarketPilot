"""What the board tells other windows. Each call goes after `db.commit()`, never inside the
transaction, so a rolled-back change is never broadcast."""

from typing import Literal
from uuid import UUID

from app.realtime.hub import publish, publish_kick
from app.tasks.schemas import TaskOut


async def task_saved(
    tenant_id: UUID, kind: Literal["task.created", "task.updated"], task: TaskOut
) -> None:
    await publish(tenant_id, {"type": kind, "task": task.model_dump(mode="json")})


async def task_deleted(tenant_id: UUID, task_id: UUID) -> None:
    await publish(tenant_id, {"type": "task.deleted", "id": str(task_id)})


async def comment_created(tenant_id: UUID, task_id: UUID, count: int) -> None:
    await publish(tenant_id, {"type": "comment.created", "task_id": str(task_id), "count": count})


async def member_removed(tenant_id: UUID, user_id: UUID) -> None:
    """Closes the removed member's open sockets at once, instead of at the next re-check."""
    await publish_kick(tenant_id, user_id)
