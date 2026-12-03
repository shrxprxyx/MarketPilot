"""Editing a piece of content and moving it through review (FR-CON-05). Every role can edit and
submit its own drafts; approving, asking for changes and publishing are for admins and managers,
checked here on the server (§2.2). See app.content.workflow for the rules."""

import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.content import ContentDetailOut, detail_out
from app.auth.dependencies import CurrentUser, get_current_user, require_role
from app.content import workflow
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.request import client_ip
from app.db.session import get_db
from app.models.content import ContentPiece
from app.rag.queue import enqueue_ingest

logger = logging.getLogger(__name__)
router = APIRouter(tags=["content"])

DB = Annotated[AsyncSession, Depends(get_db)]
USER = Annotated[CurrentUser, Depends(get_current_user)]
MANAGER = Annotated[CurrentUser, require_role("admin", "manager")]


class ContentPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    body: str | None = Field(default=None, min_length=1)  # the selected variation's text
    target_keyword: str | None = Field(default=None, min_length=1, max_length=120)


class PublishIn(BaseModel):
    """Where it was published, when a person did it by hand (WordPress will fill this in)."""

    published_url: str | None = Field(default=None, max_length=2000, pattern=r"^https?://\S+$")


async def _finish(
    db: AsyncSession,
    request: Request,
    current: CurrentUser,
    piece: ContentPiece,
    action: str,
    before: str,
    doc_id: UUID | None,
    **meta: Any,
) -> ContentDetailOut:
    """Writes the audit row, commits, and queues the indexing the change called for."""
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action=f"content.{action}",
        entity="content",
        entity_id=piece.id,
        meta={
            "client_id": str(piece.client_id), "title": piece.title,
            "from": before, "to": piece.status, **meta,
        },
        ip=client_ip(request),
    )
    await db.flush()
    out = await detail_out(db, piece)
    await db.commit()
    if doc_id is not None:
        try:
            enqueue_ingest(current.tenant_id, doc_id)
        except Exception:
            # A broken queue must never fail a transition; the document stays "pending".
            logger.exception("Could not queue content indexing")
    return out


@router.patch("/content/{content_id}", response_model=ContentDetailOut)
async def update_content(
    content_id: UUID, body: ContentPatch, request: Request, current: USER, db: DB
) -> ContentDetailOut:
    """Edit the title, the keyword or the text of the selected variation. Authors edit their own
    drafts, managers any piece that is not published. Editing an approved piece sends it back to
    review."""
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise ProblemException(422, "Unprocessable Entity", "Send at least one field to change.")
    piece = await workflow.load_piece(db, current, content_id)
    before = piece.status
    doc_id = await workflow.edit(
        db, current, piece,
        title=changes.get("title"), body=changes.get("body"),
        target_keyword=changes.get("target_keyword"),
    )
    return await _finish(
        db, request, current, piece, "edited", before, doc_id, fields=sorted(changes)
    )


@router.post("/content/{content_id}/submit", response_model=ContentDetailOut)
async def submit_content(
    content_id: UUID, request: Request, current: USER, db: DB
) -> ContentDetailOut:
    piece = await workflow.load_piece(db, current, content_id)
    before = piece.status
    workflow.submit(piece, current)
    return await _finish(db, request, current, piece, "submitted", before, None)


@router.post("/content/{content_id}/request-changes", response_model=ContentDetailOut)
async def request_content_changes(
    content_id: UUID, request: Request, current: MANAGER, db: DB
) -> ContentDetailOut:
    piece = await workflow.load_piece(db, current, content_id)
    before = piece.status
    workflow.request_changes(piece)
    return await _finish(db, request, current, piece, "changes_requested", before, None)


@router.post("/content/{content_id}/approve", response_model=ContentDetailOut)
async def approve_content(
    content_id: UUID, request: Request, current: MANAGER, db: DB
) -> ContentDetailOut:
    """Approves a piece in review and adds its text to the client's knowledge index."""
    piece = await workflow.load_piece(db, current, content_id)
    before = piece.status
    doc_id = await workflow.approve(db, current, piece)
    return await _finish(db, request, current, piece, "approved", before, doc_id)


@router.post("/content/{content_id}/publish", response_model=ContentDetailOut)
async def publish_content(
    content_id: UUID, request: Request, current: MANAGER, db: DB, body: PublishIn | None = None
) -> ContentDetailOut:
    """Marks an approved piece published, with the address it went to if a person knows it."""
    piece = await workflow.load_piece(db, current, content_id)
    before = piece.status
    workflow.publish(piece, body.published_url if body else None)
    return await _finish(
        db, request, current, piece, "published", before, None, url=piece.published_url
    )
