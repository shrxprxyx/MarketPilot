"""Real-time board events and presence (FR-COL-03).

Each API process subscribes once to Redis (not once per socket) and forwards what it hears to
its own sockets of that tenant, so several API containers fan out correctly and Redis
connections stay bounded. The channel name carries the tenant, and a socket belongs to exactly
one tenant for its whole life: that is the only isolation the events need.

Writes never travel over the socket. They go through the REST routes, which publish here after
the transaction commits."""

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from fastapi import WebSocket

from app.core.redis import get_redis

logger = logging.getLogger(__name__)

PRESENCE_TTL = 60  # seconds a user stays listed after the last ping or presence.set
BROADCAST_EVERY = 1.0  # presence goes out at most once a second per tenant
SEND_TIMEOUT = 5.0  # a client that cannot take a frame in this long is dropped

BOARD = "board:"
KICK = "kick:"


@dataclass(eq=False)
class Conn:
    ws: WebSocket
    user_id: UUID
    tenant_id: UUID
    name: str
    viewing: str = "board"
    last_set: float = 0.0
    closed: asyncio.Event = field(default_factory=asyncio.Event)  # set when the hub ends it


# Overridable in tests, so presence expiry can be checked without waiting a minute.
_now = time.time


def _zkey(tenant_id: UUID) -> str:
    return f"presence:{tenant_id}"


def _hkey(tenant_id: UUID) -> str:
    return f"presence_info:{tenant_id}"


async def publish(tenant_id: UUID, event: dict[str, Any]) -> None:
    """Sends an event to every socket of the tenant, on every API process. A lost publish only
    delays the update until the next event or refresh: the REST version check keeps the data
    correct either way, so a Redis hiccup never fails the request that caused it."""
    try:
        await get_redis().publish(BOARD + str(tenant_id), json.dumps(event, default=str))
    except Exception:
        logger.warning("realtime publish failed", exc_info=True)


async def publish_kick(tenant_id: UUID, user_id: UUID) -> None:
    try:
        await get_redis().publish(KICK + str(user_id), str(tenant_id))
    except Exception:
        logger.warning("realtime kick failed", exc_info=True)


async def presence_list(tenant_id: UUID) -> list[dict[str, str]]:
    """Who is on the board now: each user once, however many tabs, and only this tenant's."""
    redis = get_redis()
    zkey, hkey = _zkey(tenant_id), _hkey(tenant_id)
    expired = await redis.zrangebyscore(zkey, "-inf", _now())
    if expired:
        await redis.zrem(zkey, *expired)
        await redis.hdel(hkey, *expired)  # type: ignore[misc]
    ids = await redis.zrange(zkey, 0, -1)
    if not ids:
        return []
    infos = await redis.hmget(hkey, ids)  # type: ignore[misc]
    users: list[dict[str, str]] = []
    for user_id, info in zip(ids, infos, strict=True):
        if info:
            users.append({"user_id": user_id, **json.loads(info)})
    return sorted(users, key=lambda u: (u["name"], u["user_id"]))


class Hub:
    def __init__(self) -> None:
        self._conns: dict[UUID, set[Conn]] = {}
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._last_broadcast: dict[UUID, float] = {}
        self._pending: dict[UUID, asyncio.Task[None]] = {}
        self.unknown_frames = 0

    # -- Redis subscription, one per process ------------------------------------------------

    def ensure_running(self) -> None:
        loop = asyncio.get_running_loop()
        if self._task is None or self._task.done() or self._loop is not loop:
            self._loop = loop
            self._task = loop.create_task(self._listen())

    async def stop(self) -> None:
        for pending in self._pending.values():
            pending.cancel()
        self._pending.clear()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _listen(self) -> None:
        while True:
            pubsub = get_redis().pubsub()
            try:
                await pubsub.psubscribe(BOARD + "*", KICK + "*")
                async for message in pubsub.listen():
                    if message["type"] == "pmessage":
                        await self._dispatch(message["channel"], message["data"])
            except asyncio.CancelledError:
                await pubsub.aclose()  # type: ignore[no-untyped-call]
                raise
            except Exception:
                logger.warning("realtime subscription lost, retrying", exc_info=True)
                await asyncio.sleep(1)

    async def _dispatch(self, channel: str, data: str) -> None:
        try:
            if channel.startswith(BOARD):
                await self._fan_out(UUID(channel[len(BOARD):]), data)
            elif channel.startswith(KICK):
                await self._kick(UUID(channel[len(KICK):]), UUID(data))
        except ValueError:
            logger.warning("realtime message on a malformed channel %r", channel)

    async def _fan_out(self, tenant_id: UUID, text: str) -> None:
        await asyncio.gather(*(self._send(c, text) for c in list(self._conns.get(tenant_id, ()))))

    async def _send(self, conn: Conn, text: str) -> None:
        try:
            await asyncio.wait_for(conn.ws.send_text(text), SEND_TIMEOUT)
        except Exception:
            await self._drop(conn, 1013)

    async def _drop(self, conn: Conn, code: int) -> None:
        """Ends a socket from the server side, and lets its handler finish at once instead of
        waiting for the client to say goodbye."""
        self._discard(conn)
        conn.closed.set()
        try:
            await conn.ws.close(code=code)
        except Exception:
            pass

    async def _kick(self, user_id: UUID, tenant_id: UUID) -> None:
        for conn in [c for c in self._conns.get(tenant_id, ()) if c.user_id == user_id]:
            await self._drop(conn, 4403)
        await self._leave(tenant_id, user_id)

    # -- sockets ----------------------------------------------------------------------------

    def _discard(self, conn: Conn) -> None:
        sockets = self._conns.get(conn.tenant_id)
        if sockets is not None:
            sockets.discard(conn)
            if not sockets:
                del self._conns[conn.tenant_id]

    def count(self, tenant_id: UUID) -> int:
        return len(self._conns.get(tenant_id, ()))

    async def register(self, conn: Conn) -> None:
        self.ensure_running()
        self._conns.setdefault(conn.tenant_id, set()).add(conn)
        await self.touch(conn)
        self.request_broadcast(conn.tenant_id)

    async def unregister(self, conn: Conn) -> None:
        self._discard(conn)
        still_here = any(c.user_id == conn.user_id for c in self._conns.get(conn.tenant_id, ()))
        if not still_here:
            await self._leave(conn.tenant_id, conn.user_id)

    async def _leave(self, tenant_id: UUID, user_id: UUID) -> None:
        try:
            await get_redis().zrem(_zkey(tenant_id), str(user_id))
            await get_redis().hdel(_hkey(tenant_id), str(user_id))  # type: ignore[misc]
        except Exception:
            logger.warning("presence cleanup failed", exc_info=True)
        self.request_broadcast(tenant_id)

    # -- presence ---------------------------------------------------------------------------

    async def touch(self, conn: Conn) -> None:
        """Lists the user (once, however many tabs) for the next minute."""
        redis = get_redis()
        member = str(conn.user_id)
        await redis.zadd(_zkey(conn.tenant_id), {member: _now() + PRESENCE_TTL})
        await redis.hset(  # type: ignore[misc]
            _hkey(conn.tenant_id), member, json.dumps({"name": conn.name, "viewing": conn.viewing})
        )

    def request_broadcast(self, tenant_id: UUID) -> None:
        """Sends the presence list soon, but never more than once a second per tenant: a burst
        of joins and moves becomes one message."""
        if tenant_id in self._pending:
            return
        wait = max(0.0, self._last_broadcast.get(tenant_id, 0.0) + BROADCAST_EVERY - _now())
        self._pending[tenant_id] = asyncio.get_running_loop().create_task(
            self._broadcast_later(tenant_id, wait)
        )

    async def _broadcast_later(self, tenant_id: UUID, wait: float) -> None:
        try:
            await asyncio.sleep(wait)
            self._last_broadcast[tenant_id] = _now()
            self._pending.pop(tenant_id, None)
            await publish(tenant_id, {"type": "presence", "users": await presence_list(tenant_id)})
        finally:
            self._pending.pop(tenant_id, None)


hub = Hub()
