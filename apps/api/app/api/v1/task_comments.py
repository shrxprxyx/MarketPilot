"""Comments on cards (FR-COL-02). Everyone in the workspace can read and write them; the author,
or an admin or manager, can edit or delete. Comments are content, not settings, so there is no
audit row: the notifications they cause are the trail."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.core.errors import ProblemException
from app.core.pagination import decode_cursor, encode_cursor
from app.core.rate_limit import rate_limit
from app.db.session import get_db
from app.models.task import Task
from app.models.task_comment import TaskComment
from app.notifications import service
from app.notifications.schemas import CommentIn, CommentListOut, CommentOut, CommentPatch
from app.realtime import events

router = APIRouter(tags=["task comments"])

DB = Annotated[AsyncSession, Depends(get_db)]
READER = Depends(get_current_user)


async def _task_or_404(db: AsyncSession, current: CurrentUser, task_id: UUID) -> Task:
    task = await db.scalar(
        select(Task).where(Task.id == task_id, Task.tenant_id == current.tenant_id)
    )
    if not task:
        raise ProblemException(404, "Not Found", "Task not found.")
    return task


async def _comment_or_404(
    db: AsyncSession, current: CurrentUser, comment_id: UUID
) -> TaskComment:
    comment = await db.scalar(
        select(TaskComment).where(
            TaskComment.id == comment_id, TaskComment.tenant_id == current.tenant_id
        )
    )
    if not comment:
        raise ProblemException(404, "Not Found", "Comment not found.")
    return comment


def _may_change(current: CurrentUser, comment: TaskComment) -> None:
    if comment.author_id != current.user.id and current.role not in ("admin", "manager"):
        raise ProblemException(
            403, "Forbidden", "Only the author or a manager can change a comment."
        )


@router.get("/tasks/{task_id}/comments", response_model=CommentListOut)
async def list_comments(
    task_id: UUID,
    current: Annotated[CurrentUser, READER],
    db: DB,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> CommentListOut:
    """Oldest first, so a conversation reads top to bottom."""
    await _task_or_404(db, current, task_id)
    query = select(TaskComment).where(
        TaskComment.task_id == task_id, TaskComment.tenant_id == current.tenant_id
    )
    if cursor:
        try:
            after_time, after_id = decode_cursor(cursor)
        except ValueError as exc:
            raise ProblemException(422, "Unprocessable Entity", "Invalid cursor.") from exc
        query = query.where(
            tuple_(TaskComment.created_at, TaskComment.id)
            > tuple_(literal(after_time), literal(after_id))
        )
    rows = list(
        await db.scalars(query.order_by(TaskComment.created_at, TaskComment.id).limit(limit + 1))
    )
    items = rows[:limit]
    next_cursor = encode_cursor(items[-1].created_at, items[-1].id) if len(rows) > limit else None
    return CommentListOut(
        items=[CommentOut.model_validate(c) for c in items], next_cursor=next_cursor
    )


@router.post(
    "/tasks/{task_id}/comments",
    response_model=CommentOut,
    status_code=201,
    dependencies=[rate_limit("comments.create", user=30, tenant=300)],
)
async def create_comment(
    task_id: UUID, body: CommentIn, current: Annotated[CurrentUser, READER], db: DB
) -> CommentOut:
    task = await _task_or_404(db, current, task_id)
    mentions = await service.check_mentions(db, current.tenant_id, body.mentions)
    comment = TaskComment(
        tenant_id=current.tenant_id,
        task_id=task.id,
        author_id=current.user.id,
        body=body.body,
        mentions=[str(m) for m in mentions],
    )
    db.add(comment)
    await db.flush()
    await service.on_comment(
        db, task, author_id=current.user.id, body=body.body, mentions=mentions
    )
    await db.refresh(comment)
    out = CommentOut.model_validate(comment)
    count = await db.scalar(
        select(func.count()).select_from(TaskComment).where(TaskComment.task_id == task.id)
    )
    await db.commit()
    await events.comment_created(current.tenant_id, task.id, count or 0)
    return out


@router.patch("/task-comments/{comment_id}", response_model=CommentOut)
async def edit_comment(
    comment_id: UUID, body: CommentPatch, current: Annotated[CurrentUser, READER], db: DB
) -> CommentOut:
    comment = await _comment_or_404(db, current, comment_id)
    _may_change(current, comment)
    mentions = await service.check_mentions(db, current.tenant_id, body.mentions)
    already = {UUID(m) for m in comment.mentions}
    comment.body = body.body
    comment.mentions = [str(m) for m in mentions]
    comment.edited_at = datetime.now(UTC)
    # Only people added by the edit hear about it; an edit never tells anyone twice.
    added = [m for m in mentions if m not in already]
    if added:
        task = await _task_or_404(db, current, comment.task_id)
        await service.on_mentions(
            db, task, author_id=current.user.id, body=body.body, mentions=added
        )
    await db.flush()
    await db.refresh(comment)
    out = CommentOut.model_validate(comment)
    await db.commit()
    return out


@router.delete("/task-comments/{comment_id}", status_code=204)
async def delete_comment(
    comment_id: UUID, current: Annotated[CurrentUser, READER], db: DB
) -> Response:
    comment = await _comment_or_404(db, current, comment_id)
    _may_change(current, comment)
    await db.delete(comment)
    await db.commit()
    return Response(status_code=204)
