"""Editing a piece of content and moving it through review (FR-CON-05). Every role can edit and
submit its own drafts; approving, asking for changes and publishing are for admins and managers,
checked here on the server (§2.2). See app.content.workflow for the rules."""

import logging
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.content import ContentDetailOut, detail_out
from app.auth.dependencies import CurrentUser, get_current_user, require_role
from app.content import publishing, seo_analysis, workflow
from app.content.rescore import rescore
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.request import client_ip
from app.db.rls import set_rls_context
from app.db.session import get_db
from app.models.client import Client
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
    meta_description: str | None = Field(default=None, max_length=320)  # of the selected variation


class SeoCheckOut(BaseModel):
    name: str
    weight: int
    earned: int
    reason: str


class LinkSuggestionOut(BaseModel):
    url: str
    title: str
    reason: str


class SeoAnalysisOut(BaseModel):
    """The SEO score with the reasons behind it, and what to change (FR-CON-03). `note` says why
    the title and meta description proposals are missing, when they are."""

    score: int
    checks: list[SeoCheckOut]
    titles: list[str]
    meta_descriptions: list[str]
    internal_links: list[LinkSuggestionOut]
    note: str | None


class PublishIn(BaseModel):
    """How a piece is published. `manual` records that a person did it, with the address if they
    know it. `wordpress` sends it to the agency's connected site, as a draft or live, in the
    categories chosen."""

    destination: Literal["manual", "wordpress"] = "manual"
    mode: Literal["draft", "publish"] = "publish"
    category_ids: list[int] = Field(default_factory=list, max_length=20)
    published_url: str | None = Field(default=None, max_length=2000, pattern=r"^https?://\S+$")

    @model_validator(mode="after")
    def _fits_the_destination(self) -> "PublishIn":
        if self.destination == "wordpress" and self.published_url:
            raise ValueError("WordPress gives the address itself.")
        if self.destination == "manual" and (self.mode == "draft" or self.category_ids):
            raise ValueError("A manual publish has no draft and no categories.")
        return self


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
    """Edit the title, the keyword, the meta description or the text of the selected variation.
    Authors edit their own drafts, managers any piece that is not published. Editing an approved
    piece sends it back to review."""
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise ProblemException(422, "Unprocessable Entity", "Send at least one field to change.")
    user_id = current.user.id  # read now: the commit in _finish expires the loaded user
    piece = await workflow.load_piece(db, current, content_id)
    before = piece.status
    doc_id = await workflow.edit(
        db, current, piece,
        title=changes.get("title"), body=changes.get("body"),
        target_keyword=changes.get("target_keyword"),
        meta_description=changes.get("meta_description"),
    )
    await _finish(db, request, current, piece, "edited", before, doc_id, fields=sorted(changes))
    # The edit is saved first: the voice judge is a model call and must not hold the lock.
    piece = await rescore(db, current, user_id, content_id, voice="body" in changes)
    out = await detail_out(db, piece)
    await db.commit()
    return out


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
    """Publishes an approved piece. By hand, it records the address a person gives. To WordPress,
    it sends the post as a draft or live: only a post WordPress says is live makes the piece
    published, and a draft leaves it approved with the post's edit address saved on it."""
    body = body or PublishIn()
    piece = await workflow.load_piece(db, current, content_id)
    before = piece.status
    if body.destination == "manual":
        workflow.publish(piece, body.published_url)
        return await _finish(
            db, request, current, piece, "published", before, None, url=piece.published_url
        )
    workflow.ensure_publishable(piece)
    post, warnings = await publishing.to_wordpress(
        db, piece, mode=body.mode, category_ids=body.category_ids
    )
    live = post.status == "publish"
    if body.mode == "publish" and not live:
        warnings.append(f"WordPress saved the post as {post.status}, not live.")
    piece.publication = {
        "destination": "wordpress", "mode": body.mode, "status": post.status,
        "post_id": post.id, "link": post.link, "edit_url": post.edit_url,
        "warnings": warnings, "at": datetime.now(UTC).isoformat(),
    }
    if live:
        workflow.publish(piece, post.link or None)
    return await _finish(
        db, request, current, piece, "published" if live else "sent_to_wordpress", before, None,
        destination="wordpress", mode=body.mode, post_id=post.id, url=piece.published_url,
    )


@router.post("/content/{content_id}/seo-analysis", response_model=SeoAnalysisOut)
async def analyse_content_seo(
    content_id: UUID, request: Request, current: USER, db: DB
) -> SeoAnalysisOut:
    """Score the selected text and suggest titles, meta descriptions and internal links. The
    score and the report are saved with the piece. Every role can run it; it does not change the
    text or the status."""
    piece = await db.scalar(
        select(ContentPiece).where(
            ContentPiece.id == content_id, ContentPiece.tenant_id == current.tenant_id
        )
    )
    if not piece:
        raise ProblemException(404, "Not Found", "Content not found.")
    user_id = current.user.id  # read now: the commit below expires the loaded user
    client = await db.get(Client, piece.client_id)
    host = seo_analysis.site_host(client.website_url if client else None)
    variation = await workflow.selected_variation(db, piece)

    titles: list[str] = []
    metas: list[str] = []
    links: list[seo_analysis.LinkSuggestion] = []
    note: str | None = None
    if piece.type == "blog":
        links = seo_analysis.suggest_links(
            await seo_analysis.crawled_pages(db, piece.client_id),
            keyword=piece.target_keyword, title=piece.title, body=variation.body,
            own_url=piece.published_url,
        )
        proposals, note = await seo_analysis.suggest_copy(
            db,
            tenant_id=current.tenant_id, user_id=user_id, client_id=piece.client_id,
            keyword=piece.target_keyword, title=piece.title,
            meta_description=str(variation.meta.get("meta_description") or ""),
            body=variation.body, report=seo_analysis.score_piece(piece, variation, host),
        )
        if proposals:
            titles, metas = proposals.titles, proposals.meta_descriptions
        # Keep the usage of the call. The text is read again below under a lock, in case someone
        # edited it while the model was thinking.
        await db.commit()
        await set_rls_context(db, tenant_id=current.tenant_id)  # the commit ended the transaction

    piece = await workflow.load_piece(db, current, content_id)
    variation = await workflow.selected_variation(db, piece)
    report = seo_analysis.score_piece(piece, variation, host)
    out = SeoAnalysisOut(
        score=report.score,
        checks=[SeoCheckOut(**c) for c in report.as_dict()["checks"]],
        titles=titles,
        meta_descriptions=metas,
        internal_links=[LinkSuggestionOut(**vars(link)) for link in links],
        note=note,
    )
    piece.seo_score = report.score
    variation.meta = {**variation.meta, "seo": out.model_dump()}
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=user_id,
        action="content.seo_analysed",
        entity="content",
        entity_id=piece.id,
        meta={"client_id": str(piece.client_id), "title": piece.title, "score": report.score},
        ip=client_ip(request),
    )
    await db.commit()
    return out
