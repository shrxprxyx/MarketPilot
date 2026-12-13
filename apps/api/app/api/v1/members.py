import hashlib
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.auth.jwt import invite_token_expiry, make_invite_token
from app.core.audit import log_audit
from app.core.email import NormalizedEmail
from app.core.errors import ProblemException
from app.core.pagination import decode_cursor, encode_cursor
from app.core.request import client_ip
from app.db.session import get_db
from app.models.invite import Invite
from app.models.membership import Membership
from app.models.user import User
from app.realtime import events

router = APIRouter(prefix="/members", tags=["members"])

DB = Annotated[AsyncSession, Depends(get_db)]
# FR-TEN-01: "Admins list members, change roles, deactivate members" — admin-only,
# unlike clients (FR-TEN-02) where managers can write too.
ADMIN = require_role("admin")

Role = Literal["admin", "manager", "member"]
Status = Literal["active", "deactivated"]


class MemberOut(BaseModel):
    id: UUID
    user_id: UUID
    email: str
    role: str
    status: str
    created_at: datetime


class MemberListOut(BaseModel):
    items: list[MemberOut]
    next_cursor: str | None


class MemberPatch(BaseModel):
    role: Role | None = None
    status: Status | None = None


class InviteIn(BaseModel):
    email: NormalizedEmail
    role: Role


class InviteOut(BaseModel):
    id: UUID
    email: str
    role: str
    # Shown once, here, so the admin can copy it — FR-AUTH-04 ("the invitation
    # link is also shown in the UI"). Only the hash is ever stored, so this is
    # the one and only time the raw token is retrievable.
    invite_token: str
    expires_at: datetime


class PendingInviteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    role: str
    expires_at: datetime
    created_at: datetime


class PendingInviteListOut(BaseModel):
    items: list[PendingInviteOut]
    next_cursor: str | None


def _cursor_or_400(cursor: str) -> tuple[datetime, UUID]:
    try:
        return decode_cursor(cursor)
    except ValueError as exc:
        raise ProblemException(400, "Bad Request", "Invalid cursor.") from exc


async def _get_membership_or_404(
    db: AsyncSession, current: CurrentUser, membership_id: UUID
) -> Membership:
    membership = await db.scalar(
        select(Membership).where(
            Membership.id == membership_id, Membership.tenant_id == current.tenant_id
        )
    )
    if not membership:
        raise ProblemException(404, "Not Found", "Member not found.")
    return membership


async def _is_last_active_admin(db: AsyncSession, tenant_id: UUID, membership: Membership) -> bool:
    if membership.role != "admin" or membership.status != "active":
        return False
    # Lock every active admin row (in a fixed order, so two requests cannot deadlock) before
    # counting. Without the lock, two admins demoting each other at once would each see the
    # other as still active and both succeed. The second request waits here, then re-reads
    # the rows the first one changed.
    active_admin_ids = await db.scalars(
        select(Membership.id)
        .where(
            Membership.tenant_id == tenant_id,
            Membership.role == "admin",
            Membership.status == "active",
        )
        .order_by(Membership.id)
        .with_for_update()
    )
    return all(admin_id == membership.id for admin_id in active_admin_ids)


@router.get("", response_model=MemberListOut)
async def list_members(
    current: Annotated[CurrentUser, ADMIN],
    db: DB,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> MemberListOut:
    stmt = (
        select(Membership, User.email)
        .join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id == current.tenant_id)
        .order_by(Membership.created_at.asc(), Membership.id.asc())
        .limit(limit + 1)
    )
    if cursor:
        created_at, row_id = _cursor_or_400(cursor)
        stmt = stmt.where(tuple_(Membership.created_at, Membership.id) > (created_at, row_id))
    rows = (await db.execute(stmt)).all()
    page = rows[:limit]
    next_cursor = (
        encode_cursor(page[-1][0].created_at, page[-1][0].id) if len(rows) > limit else None
    )
    return MemberListOut(
        items=[
            MemberOut(
                id=m.id,
                user_id=m.user_id,
                email=email,
                role=m.role,
                status=m.status,
                created_at=m.created_at,
            )
            for m, email in page
        ],
        next_cursor=next_cursor,
    )


@router.patch("/{membership_id}", response_model=MemberOut)
async def update_member(
    membership_id: UUID,
    body: MemberPatch,
    request: Request,
    current: Annotated[CurrentUser, ADMIN],
    db: DB,
) -> MemberOut:
    membership = await _get_membership_or_404(db, current, membership_id)

    demoting = body.role is not None and body.role != "admin"
    deactivating = body.status is not None and body.status != "active"
    if (demoting or deactivating) and await _is_last_active_admin(
        db, current.tenant_id, membership
    ):
        raise ProblemException(
            409, "Conflict", "The last admin of a tenant cannot be demoted or deactivated."
        )

    changes: dict[str, str] = {}
    if body.role is not None and body.role != membership.role:
        changes["role_from"], changes["role_to"] = membership.role, body.role
        membership.role = body.role
    if body.status is not None and body.status != membership.status:
        changes["status_from"], changes["status_to"] = membership.status, body.status
        membership.status = body.status

    if changes:
        log_audit(
            db,
            tenant_id=current.tenant_id,
            actor_id=current.user.id,
            action="member.updated",
            entity="membership",
            entity_id=membership.id,
            meta=changes,
            ip=client_ip(request),
        )
    await db.commit()

    email = await db.scalar(select(User.email).where(User.id == membership.user_id))
    return MemberOut(
        id=membership.id,
        user_id=membership.user_id,
        email=email or "",
        role=membership.role,
        status=membership.status,
        created_at=membership.created_at,
    )


@router.delete("/{membership_id}", status_code=204)
async def remove_member(
    membership_id: UUID,
    request: Request,
    current: Annotated[CurrentUser, ADMIN],
    db: DB,
) -> None:
    membership = await _get_membership_or_404(db, current, membership_id)
    if await _is_last_active_admin(db, current.tenant_id, membership):
        raise ProblemException(409, "Conflict", "The last admin of a tenant cannot be removed.")

    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="member.removed",
        entity="membership",
        entity_id=membership.id,
        meta={"removed_user_id": str(membership.user_id), "role": membership.role},
        ip=client_ip(request),
    )
    removed_user = membership.user_id
    await db.delete(membership)
    await db.commit()
    await events.member_removed(current.tenant_id, removed_user)


@router.post("/invite", response_model=InviteOut, status_code=201)
async def create_invite(
    body: InviteIn,
    request: Request,
    current: Annotated[CurrentUser, ADMIN],
    db: DB,
) -> InviteOut:
    existing = await db.scalar(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id == current.tenant_id, func.lower(User.email) == body.email)
    )
    if existing:
        raise ProblemException(
            409,
            "Conflict",
            "This email already has a membership in this tenant — "
            "update it instead of inviting again.",
        )

    # One live invite per email: inviting again replaces the old link, so a lost link can be
    # reissued and an old one cannot be used to join with a role that was since changed.
    stale = await db.scalars(
        select(Invite).where(
            Invite.tenant_id == current.tenant_id,
            Invite.status == "pending",
            func.lower(Invite.email) == body.email,
        )
    )
    replaced = 0
    for old in stale:
        await db.delete(old)
        replaced += 1

    raw = make_invite_token()
    invite = Invite(
        tenant_id=current.tenant_id,
        email=body.email,
        role=body.role,
        token_hash=hashlib.sha256(raw.encode()).hexdigest(),
        invited_by=current.user.id,
        expires_at=invite_token_expiry(),
    )
    db.add(invite)
    await db.flush()  # assigns invite.id so the audit row can reference it

    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="invite.created",
        entity="invite",
        entity_id=invite.id,
        meta={"email": invite.email, "role": invite.role, "replaced": replaced},
        ip=client_ip(request),
    )
    await db.commit()

    return InviteOut(
        id=invite.id,
        email=invite.email,
        role=invite.role,
        invite_token=raw,
        expires_at=invite.expires_at,
    )


@router.get("/invites", response_model=PendingInviteListOut)
async def list_invites(
    current: Annotated[CurrentUser, ADMIN],
    db: DB,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> PendingInviteListOut:
    stmt = (
        select(Invite)
        .where(Invite.tenant_id == current.tenant_id, Invite.status == "pending")
        .order_by(Invite.created_at.desc(), Invite.id.desc())
        .limit(limit + 1)
    )
    if cursor:
        created_at, row_id = _cursor_or_400(cursor)
        stmt = stmt.where(tuple_(Invite.created_at, Invite.id) < (created_at, row_id))
    rows = list((await db.execute(stmt)).scalars().all())
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
    return PendingInviteListOut(
        items=[PendingInviteOut.model_validate(i) for i in page], next_cursor=next_cursor
    )


@router.delete("/invites/{invite_id}", status_code=204)
async def revoke_invite(
    invite_id: UUID,
    request: Request,
    current: Annotated[CurrentUser, ADMIN],
    db: DB,
) -> None:
    invite = await db.scalar(
        select(Invite).where(Invite.id == invite_id, Invite.tenant_id == current.tenant_id)
    )
    if not invite:
        raise ProblemException(404, "Not Found", "Invite not found.")

    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="invite.revoked",
        entity="invite",
        entity_id=invite.id,
        meta={"email": invite.email},
        ip=client_ip(request),
    )
    await db.delete(invite)
    await db.commit()
