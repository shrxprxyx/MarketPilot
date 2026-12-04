"""Who is told about what (FR-COL-02), in one place. The routes call these and add no rules.

| Event             | Notified                         | Not notified                              |
| Card assigned     | the new assignee                 | the person who assigned it                |
| @mention          | each mentioned user              | the author                                |
| Comment on a card | the card's assignee              | the author, anyone a mention already told |

Every function only adds rows to the caller's session; the caller commits, so a notice exists
only if the change that caused it does.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ProblemException
from app.models.membership import Membership
from app.models.notification import Notification
from app.models.task import Task
from app.models.user import User
from app.notifications import publish

_BODY_MAX = 500


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


async def _email(db: AsyncSession, user_id: UUID | None) -> str:
    email = await db.scalar(select(User.email).where(User.id == user_id)) if user_id else None
    return email or "Someone"


def notify(
    db: AsyncSession, *, tenant_id: UUID, user_id: UUID, kind: str, body: str, task_id: UUID | None
) -> Notification:
    row = Notification(
        id=uuid4(),
        created_at=datetime.now(UTC),
        tenant_id=tenant_id,
        user_id=user_id,
        type=kind,
        body=_clip(body, _BODY_MAX),
        task_id=task_id,
    )
    db.add(row)
    publish.queue(
        db.info,
        tenant_id,
        user_id,
        {
            "id": str(row.id),
            "type": kind,
            "body": row.body,
            "task_id": str(task_id) if task_id else None,
            "read_at": None,
            "created_at": row.created_at.isoformat(),
        },
    )
    return row


async def check_mentions(db: AsyncSession, tenant_id: UUID, user_ids: list[UUID]) -> list[UUID]:
    """The ids the client picked must all be active members of this workspace, or the whole
    comment is refused. Duplicates are collapsed, order kept."""
    unique = list(dict.fromkeys(user_ids))
    if not unique:
        return []
    active = set(
        await db.scalars(
            select(Membership.user_id).where(
                Membership.tenant_id == tenant_id,
                Membership.status == "active",
                Membership.user_id.in_(unique),
            )
        )
    )
    if active != set(unique):
        raise ProblemException(
            422, "Unprocessable Entity", "Only active members of this workspace can be mentioned."
        )
    return unique


async def on_assigned(db: AsyncSession, task: Task, *, assigned_by: UUID) -> None:
    """Tell the new assignee, unless they gave the card to themselves."""
    if task.assignee_id is None or task.assignee_id == assigned_by:
        return
    who = await _email(db, assigned_by)
    notify(
        db,
        tenant_id=task.tenant_id,
        user_id=task.assignee_id,
        kind="task_assigned",
        body=f"{who} assigned you “{_clip(task.title, 120)}”.",
        task_id=task.id,
    )


async def on_mentions(
    db: AsyncSession, task: Task, *, author_id: UUID, body: str, mentions: list[UUID]
) -> set[UUID]:
    """Tell each mentioned user, never the author. Returns everyone who was told, the author
    included, so a caller can leave them out of any further notice."""
    who = await _email(db, author_id)
    title = _clip(task.title, 120)
    told: set[UUID] = {author_id}
    for user_id in mentions:
        if user_id in told:
            continue
        told.add(user_id)
        notify(
            db,
            tenant_id=task.tenant_id,
            user_id=user_id,
            kind="mentioned",
            body=f"{who} mentioned you on “{title}”: {_clip(body, 200)}",
            task_id=task.id,
        )
    return told


async def on_comment(
    db: AsyncSession, task: Task, *, author_id: UUID, body: str, mentions: list[UUID]
) -> None:
    """Mentioned users hear about it as a mention. The assignee hears about the comment only if
    no mention already told them, so nobody gets two notices for one comment."""
    told = await on_mentions(db, task, author_id=author_id, body=body, mentions=mentions)
    if task.assignee_id is not None and task.assignee_id not in told:
        who = await _email(db, author_id)
        notify(
            db,
            tenant_id=task.tenant_id,
            user_id=task.assignee_id,
            kind="comment_on_my_task",
            body=f"{who} commented on “{_clip(task.title, 120)}”: {_clip(body, 200)}",
            task_id=task.id,
        )
