"""Variations of a piece of content (FR-CON-04): up to four more versions of the text, labelled
B to E beside the base draft A, that differ in hook, tone or call to action. One of them is the
winner, which is the piece's text from then on; results are typed in by hand. See
app.content.workflow for who may do what."""

import logging
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.content import ContentDetailOut, detail_out
from app.auth.dependencies import CurrentUser, get_current_user
from app.content import generator, platforms, workflow
from app.content.rescore import rescore
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.request import client_ip
from app.db.session import get_db
from app.models.client import Client
from app.models.content import VARIATION_LABELS, ContentPiece, ContentVariation
from app.rag.queue import enqueue_ingest

logger = logging.getLogger(__name__)
router = APIRouter(tags=["content"])

DB = Annotated[AsyncSession, Depends(get_db)]
USER = Annotated[CurrentUser, Depends(get_current_user)]
Label = Literal["A", "B", "C", "D", "E"]


class VariationsIn(BaseModel):
    count: int = Field(default=1, ge=1, le=len(generator.VARIATION_ANGLES))


class VariationsOut(BaseModel):
    """The piece as it is now. `note` says why fewer variations were made than asked for."""

    content: ContentDetailOut
    note: str | None


class ResultsIn(BaseModel):
    result_notes: str | None = Field(max_length=2000)  # null clears it


def _audit(
    db: AsyncSession, request: Request, current: CurrentUser, piece: ContentPiece, action: str,
    **meta: object,
) -> None:
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action=f"content.{action}",
        entity="content",
        entity_id=piece.id,
        meta={"client_id": str(piece.client_id), "title": piece.title, **meta},
        ip=client_ip(request),
    )


async def _taken(db: AsyncSession, piece: ContentPiece) -> set[str]:
    rows = await db.scalars(
        select(ContentVariation.label).where(ContentVariation.content_piece_id == piece.id)
    )
    return set(rows)


@router.post("/content/{content_id}/variations", response_model=VariationsOut)
async def create_variations(
    content_id: UUID, body: VariationsIn, request: Request, current: USER, db: DB
) -> VariationsOut:
    """Write `count` more versions of the selected text, each with its own angle, in the next
    free labels. If the model stops part way, the ones made are kept."""
    piece = await db.scalar(
        select(ContentPiece).where(
            ContentPiece.id == content_id, ContentPiece.tenant_id == current.tenant_id
        )
    )
    if not piece:
        raise ProblemException(404, "Not Found", "Content not found.")
    workflow.can_edit(piece, current)
    free = len(VARIATION_LABELS) - len(await _taken(db, piece))
    if body.count > free:
        raise ProblemException(
            409, "Conflict", f"There is room for {free} more variation(s); a piece has up to 5."
        )
    client = await db.get(Client, piece.client_id)
    assert client is not None  # the piece's foreign key
    base = await workflow.selected_variation(db, piece)
    drafts, note = await generator.generate_variations(
        db,
        tenant_id=current.tenant_id,
        user_id=current.user.id,
        client=client,
        piece_title=piece.title,
        keyword=piece.target_keyword,
        base_body=base.body,
        platform=platforms.PLATFORMS.get(piece.platform or "") if piece.type == "social" else None,
        angles=list(generator.VARIATION_ANGLES[: body.count]),
    )
    # Labels are taken under the piece's lock: someone may have added some while the model wrote.
    piece = await workflow.load_piece(db, current, content_id)
    free_labels = [x for x in VARIATION_LABELS if x not in await _taken(db, piece)]
    if len(drafts) > len(free_labels):
        drafts = drafts[: len(free_labels)]
        note = "Some variations were dropped: another person added variations at the same time."
    for label, draft in zip(free_labels, drafts, strict=False):
        db.add(
            ContentVariation(
                tenant_id=piece.tenant_id, content_piece_id=piece.id, label=label,
                body=draft.body, meta=draft.meta,
            )
        )
    _audit(db, request, current, piece, "variations_created", labels=free_labels[: len(drafts)])
    await db.flush()
    out = VariationsOut(content=await detail_out(db, piece), note=note)
    await db.commit()
    return out


@router.post("/content/{content_id}/variations/{label}/select", response_model=ContentDetailOut)
async def select_winner(
    content_id: UUID, label: Label, request: Request, current: USER, db: DB
) -> ContentDetailOut:
    """Mark a variation as the winner: it becomes the piece's text, and the old winner is
    unmarked in the same step. An approved piece goes back to review, as it does when edited."""
    user_id = current.user.id  # read now: the commit below expires the loaded user
    piece = await workflow.load_piece(db, current, content_id)
    before = piece.status
    doc_id = await workflow.select_winner(db, current, piece, label)
    _audit(db, request, current, piece, "winner_selected", label=label, status_from=before)
    unscored = piece.voice_score is None  # a variation is not voice-scored until it is chosen
    await db.commit()
    if doc_id is not None:
        try:
            enqueue_ingest(current.tenant_id, doc_id)
        except Exception:
            logger.exception("Could not queue content indexing")
    # The winner is saved first: the voice judge is a model call and must not hold the lock.
    piece = await rescore(db, current, user_id, content_id, voice=unscored)
    out = await detail_out(db, piece)
    await db.commit()
    return out


@router.patch("/content/{content_id}/variations/{label}", response_model=ContentDetailOut)
async def record_results(
    content_id: UUID, label: Label, body: ResultsIn, request: Request, current: USER, db: DB
) -> ContentDetailOut:
    """Type in how a variation did (clicks, replies, a note), for the reports to come."""
    piece = await workflow.load_piece(db, current, content_id)
    workflow.can_record_results(piece, current)
    variation = await db.scalar(
        select(ContentVariation).where(
            ContentVariation.content_piece_id == piece.id, ContentVariation.label == label
        )
    )
    if variation is None:
        raise ProblemException(404, "Not Found", "Variation not found.")
    notes = (body.result_notes or "").strip()
    variation.result_notes = notes or None
    _audit(db, request, current, piece, "results_recorded", label=label)
    await db.flush()
    out = await detail_out(db, piece)
    await db.commit()
    return out
