"""WebSocket /ws/tasks (FR-COL-03, SRS section 8): live board events and presence.

Browsers cannot send an Authorization header on a WebSocket, so the page connects with the
60-second single-use stream ticket. The socket only carries events and presence; every write
still goes through the REST routes, so roles, audit and version checks stay in one place.

Close codes: 4401 not allowed in (bad origin, bad or used ticket), 4403 no longer a member,
4408 a frame over 4 KB or more than 20 a second."""

import asyncio
import json
import logging
import time
from collections import deque
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

import app.db.engine as db_engine
from app.auth.stream_ticket import redeem_ticket
from app.config import settings
from app.db.rls import set_rls_context
from app.models.membership import Membership
from app.models.user import User
from app.realtime.hub import Conn, hub

logger = logging.getLogger(__name__)
router = APIRouter(tags=["realtime"])

PING_EVERY = 25.0
RECHECK_EVERY = 300.0  # an open socket outlives the 15-minute access token, so ask again
MAX_FRAME_BYTES = 4096
MAX_FRAMES_PER_SECOND = 20
MIN_PRESENCE_GAP = 2.0


async def _member_name(tenant_id: UUID, user_id: UUID) -> str | None:
    """The name shown in presence if the user is still an active member, else None."""
    async with db_engine.AsyncSessionLocal() as db:
        await set_rls_context(db, tenant_id=tenant_id, user_id=user_id)
        email = await db.scalar(
            select(User.email)
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.user_id == user_id,
                Membership.tenant_id == tenant_id,
                Membership.status == "active",
            )
        )
    return email.split("@")[0] if email else None


def _valid_viewing(value: object) -> str | None:
    if value == "board":
        return "board"
    if isinstance(value, str):
        try:
            return str(UUID(value))
        except ValueError:
            return None
    return None


async def _handle(conn: Conn, text: str) -> None:
    try:
        frame = json.loads(text)
    except ValueError:
        frame = None
    kind = frame.get("type") if isinstance(frame, dict) else None
    if kind == "ping":
        await conn.ws.send_text('{"type":"pong"}')
        await hub.touch(conn)
    elif kind == "presence.set":
        viewing = _valid_viewing(frame.get("viewing"))
        now = time.monotonic()
        if viewing is None or now - conn.last_set < MIN_PRESENCE_GAP:
            return
        conn.last_set, conn.viewing = now, viewing
        await hub.touch(conn)
        hub.request_broadcast(conn.tenant_id)
    elif kind != "pong":
        hub.unknown_frames += 1


async def _receive(conn: Conn) -> None:
    recent: deque[float] = deque()
    while True:
        message = await conn.ws.receive()
        if message["type"] == "websocket.disconnect":
            return
        now = time.monotonic()
        recent.append(now)
        while recent and now - recent[0] > 1.0:
            recent.popleft()
        text = message.get("text")
        too_big = text is not None and len(text.encode()) > MAX_FRAME_BYTES
        if too_big or len(recent) > MAX_FRAMES_PER_SECOND:
            await conn.ws.close(code=4408)
            return
        if text is None:
            hub.unknown_frames += 1
            continue
        await _handle(conn, text)


async def _keep_alive(conn: Conn) -> None:
    """Pings every 25 seconds (which also keeps the user listed), and every 5 minutes checks
    the user is still a member."""
    since_check = 0.0
    while True:
        await asyncio.sleep(PING_EVERY)
        since_check += PING_EVERY
        if since_check >= RECHECK_EVERY:
            since_check = 0.0
            if await _member_name(conn.tenant_id, conn.user_id) is None:
                await conn.ws.close(code=4403)
                return
        await conn.ws.send_text('{"type":"ping"}')
        await hub.touch(conn)


@router.websocket("/ws/tasks")
async def board_socket(ws: WebSocket, ticket: str | None = None) -> None:
    # A cross-site page must not be able to open the socket, so the origin is checked before
    # the upgrade is accepted. Browsers always send it; other clients need a valid ticket anyway.
    origin = ws.headers.get("origin")
    holder = await redeem_ticket(ticket) if ticket else None
    if (origin is not None and origin not in settings.cors_origins) or holder is None:
        await ws.close(code=4401)
        return
    name = await _member_name(holder.tenant_id, holder.user_id)
    if name is None:
        await ws.close(code=4403)
        return

    await ws.accept()
    conn = Conn(ws=ws, user_id=holder.user_id, tenant_id=holder.tenant_id, name=name)
    await hub.register(conn)
    tasks = [
        asyncio.create_task(_receive(conn)),
        asyncio.create_task(_keep_alive(conn)),
        asyncio.create_task(conn.closed.wait()),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await hub.unregister(conn)
