"""A user's own notifications (FR-COL-02). Row security keeps workspaces apart; every query
here also filters on the signed-in user, so one person never sees or changes another's."""

import asyncio
import time
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import func, literal, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.auth.stream_ticket import stream_identity
from app.core.errors import ProblemException
from app.core.pagination import decode_cursor, encode_cursor
from app.core.redis import get_redis
from app.db.session import get_db
from app.models.notification import Notification
from app.notifications.publish import channel
from app.notifications.schemas import NotificationListOut, NotificationOut, UnreadCountOut

router = APIRouter(prefix="/notifications", tags=["notifications"])

DB = Annotated[AsyncSession, Depends(get_db)]
READER = Depends(get_current_user)
HEARTBEAT_SECONDS = 25
MAX_STREAM_SECONDS = 30 * 60  # the browser reconnects on its own with a fresh ticket


def _mine(current: CurrentUser) -> tuple[object, ...]:
    return (Notification.tenant_id == current.tenant_id, Notification.user_id == current.user.id)


@router.get("", response_model=NotificationListOut)
async def list_notifications(
    current: Annotated[CurrentUser, READER],
    db: DB,
    unread_only: bool = False,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> NotificationListOut:
    """Newest first."""
    query = select(Notification).where(*_mine(current))  # type: ignore[arg-type]
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    if cursor:
        try:
            before_time, before_id = decode_cursor(cursor)
        except ValueError as exc:
            raise ProblemException(422, "Unprocessable Entity", "Invalid cursor.") from exc
        query = query.where(
            tuple_(Notification.created_at, Notification.id)
            < tuple_(literal(before_time), literal(before_id))
        )
    rows = list(
        await db.scalars(
            query.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit + 1)
        )
    )
    items = rows[:limit]
    next_cursor = encode_cursor(items[-1].created_at, items[-1].id) if len(rows) > limit else None
    return NotificationListOut(
        items=[NotificationOut.model_validate(n) for n in items], next_cursor=next_cursor
    )


@router.get("/stream")
async def stream_notifications(
    request: Request, db: DB, ticket: str | None = None
) -> StreamingResponse:
    """Server-Sent Events: each new notice for the signed-in user as it is written. Authorise
    with `?ticket=` from POST /auth/stream-ticket. A comment line every 25 seconds keeps
    proxies from closing an idle stream."""
    user_id, tenant_id = await stream_identity(request, ticket, db)
    pubsub = get_redis().pubsub()
    await pubsub.subscribe(channel(tenant_id, user_id))
    await db.rollback()  # nothing else needs this session while the stream is open

    async def stream() -> AsyncGenerator[str, None]:
        deadline = time.monotonic() + MAX_STREAM_SECONDS
        try:
            yield "retry: 3000\n\n"
            while time.monotonic() < deadline:
                msg = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=HEARTBEAT_SECONDS
                )
                if msg is None:
                    yield ": ping\n\n"
                    continue
                data = msg["data"]
                text = data if isinstance(data, str) else data.decode()
                yield f"event: notification\ndata: {text}\n\n"
        except asyncio.CancelledError:  # the client went away
            raise
        finally:
            await pubsub.aclose()  # type: ignore[no-untyped-call]

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.get("/unread-count", response_model=UnreadCountOut)
async def unread_count(current: Annotated[CurrentUser, READER], db: DB) -> UnreadCountOut:
    count = await db.scalar(
        select(func.count()).select_from(Notification).where(
            *_mine(current), Notification.read_at.is_(None)  # type: ignore[arg-type]
        )
    )
    return UnreadCountOut(count=count or 0)


@router.post("/read-all", status_code=204)
async def read_all(current: Annotated[CurrentUser, READER], db: DB) -> Response:
    await db.execute(
        update(Notification)
        .where(*_mine(current), Notification.read_at.is_(None))  # type: ignore[arg-type]
        .values(read_at=datetime.now(UTC))
    )
    await db.commit()
    return Response(status_code=204)


@router.post("/{notification_id}/read", response_model=NotificationOut)
async def read_one(
    notification_id: UUID, current: Annotated[CurrentUser, READER], db: DB
) -> NotificationOut:
    row = await db.scalar(
        select(Notification).where(
            Notification.id == notification_id, *_mine(current)  # type: ignore[arg-type]
        )
    )
    if not row:
        raise ProblemException(404, "Not Found", "Notification not found.")
    if row.read_at is None:
        row.read_at = datetime.now(UTC)
        await db.flush()
    await db.refresh(row)
    out = NotificationOut.model_validate(row)
    await db.commit()
    return out
