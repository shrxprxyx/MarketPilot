"""Pushing a new notice to the browser (decision D5). A notice is queued on the session when it
is added and published to Redis only after that session commits, so the bell never shows a
notice for a change that was rolled back. A lost message is harmless: the bell also polls the
unread count, and the list is always read from the database."""

import json
import logging
from typing import Any
from uuid import UUID

from redis import Redis
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.config import settings

logger = logging.getLogger(__name__)
_PENDING = "pending_notices"
_sync: Redis | None = None


def _client() -> Redis:
    global _sync
    if _sync is None:
        _sync = Redis.from_url(settings.redis_url, socket_timeout=2)
    return _sync


def channel(tenant_id: UUID, user_id: UUID) -> str:
    return f"notify:{tenant_id}:{user_id}"


def queue(info: dict[Any, Any], tenant_id: UUID, user_id: UUID, notice: dict[str, Any]) -> None:
    info.setdefault(_PENDING, []).append((channel(tenant_id, user_id), json.dumps(notice)))


def _after_commit(session: Session) -> None:
    """A plain (blocking) Redis call: it is a single local publish, and unlike a background
    task it still runs when the request or the Celery task ends right after the commit."""
    messages = session.info.pop(_PENDING, None)
    if not messages:
        return
    try:
        for name, message in messages:
            _client().publish(name, message)
    except Exception:  # the bell falls back to polling, so a Redis outage must not break a save
        logger.warning("Could not publish a notification", exc_info=True)


def _after_rollback(session: Session) -> None:
    session.info.pop(_PENDING, None)


event.listen(Session, "after_commit", _after_commit)
event.listen(Session, "after_rollback", _after_rollback)
