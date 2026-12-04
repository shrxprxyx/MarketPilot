"""Single-use stream tickets (SRS §11 "Streaming auth").

Browsers cannot attach an Authorization header to EventSource or WebSocket connections, and
the Next.js proxy cannot carry them, so the page asks the API (with its bearer token) for a
ticket and opens the stream with it. A ticket lives 60 seconds, works once, and is stored
hashed, so a leaked access log or URL cannot be replayed.
"""
import hashlib
import secrets
from dataclasses import dataclass
from uuid import UUID

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.jwt import decode_access_token
from app.core.errors import ProblemException
from app.core.redis import get_redis
from app.db.rls import set_rls_context
from app.models.membership import Membership

TTL_SECONDS = 60


@dataclass
class TicketHolder:
    user_id: UUID
    tenant_id: UUID


def _key(ticket: str) -> str:
    return "stream_ticket:" + hashlib.sha256(ticket.encode()).hexdigest()


async def issue_ticket(user_id: UUID, tenant_id: UUID) -> str:
    ticket = secrets.token_urlsafe(32)
    await get_redis().set(_key(ticket), f"{user_id}:{tenant_id}", ex=TTL_SECONDS)
    return ticket


async def redeem_ticket(ticket: str) -> TicketHolder | None:
    """Returns who the ticket was issued to and destroys it, or None if it is unknown,
    expired or already used."""
    raw = await get_redis().getdel(_key(ticket))
    if not raw:
        return None
    try:
        user, tenant = str(raw).split(":", 1)
        return TicketHolder(UUID(user), UUID(tenant))
    except ValueError:
        return None


async def stream_identity(
    request: Request, ticket: str | None, db: AsyncSession
) -> tuple[UUID, UUID]:
    """Who is opening the stream: a single-use ticket (browsers), or a bearer token (API
    clients that can set headers). Returns (user_id, tenant_id) after the membership check."""
    if ticket:
        holder = await redeem_ticket(ticket)
        if holder is None:
            raise ProblemException(401, "Unauthorized", "Invalid, expired or used stream ticket.")
        user_id, tenant_id = holder.user_id, holder.tenant_id
    else:
        header = request.headers.get("authorization", "")
        payload = decode_access_token(header[7:]) if header.lower().startswith("bearer ") else None
        if payload is None:
            raise ProblemException(
                401, "Unauthorized", "A stream ticket or bearer token is required."
            )
        user_id, tenant_id = UUID(payload["sub"]), UUID(payload["tenant_id"])

    await set_rls_context(db, tenant_id=tenant_id, user_id=user_id)
    active = await db.scalar(
        select(Membership.id).where(
            Membership.user_id == user_id,
            Membership.tenant_id == tenant_id,
            Membership.status == "active",
        )
    )
    if active is None:
        raise ProblemException(403, "Forbidden", "Not an active member of this tenant.")
    return user_id, tenant_id
