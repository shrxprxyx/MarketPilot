"""Content endpoints (FR-CON-01, FR-CON-06). Every role can generate and read (§2.2). A piece is
written by a background job, like a strategy: `202` with a job id, progress over SSE, and the
piece's id in the job's result. Editing and the review workflow are separate endpoints."""

import hashlib
import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.gateway import BudgetExceededError, NoRouteError, UnpricedModelError, preflight
from app.auth.dependencies import CurrentUser, get_current_user
from app.content.export import file_name, render_html, render_markdown
from app.content.queue import enqueue_content
from app.content.runner import CONTENT_JOB, NO_ROUTE_HINT, kind_for_channel
from app.content.workflow import selected_variation
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.pagination import decode_cursor, encode_cursor
from app.core.rate_limit import rate_limit
from app.core.request import client_ip
from app.db.session import get_db
from app.jobs.progress import update_job
from app.jobs.service import create_job, replay_or_none, validate_idempotency_key
from app.models.calendar_item import CalendarItem
from app.models.client import Client
from app.models.content import ContentPiece, ContentVariation
from app.models.job import Job
from app.models.strategy import Strategy

logger = logging.getLogger(__name__)
router = APIRouter(tags=["content"])

DB = Annotated[AsyncSession, Depends(get_db)]
READER = Depends(get_current_user)


class GenerateIn(BaseModel):
    """Either a calendar item (its channel, topic, keyword and call to action are used), or a
    free-form request with a type, a topic and a keyword."""

    calendar_item_id: UUID | None = None
    type: Literal["blog", "social"] | None = None
    platform: Literal["linkedin", "facebook", "instagram", "x"] | None = None
    topic: str | None = Field(default=None, min_length=1, max_length=300)
    target_keyword: str | None = Field(default=None, min_length=1, max_length=120)
    notes: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def _complete(self) -> "GenerateIn":
        if self.calendar_item_id is not None:
            return self  # the item supplies the rest
        if self.type is None or not self.topic or not self.target_keyword:
            raise ValueError("Send a calendar_item_id, or a type, a topic and a target_keyword.")
        if self.type == "social" and self.platform is None:
            raise ValueError("A social post needs a platform.")
        if self.type == "blog" and self.platform is not None:
            raise ValueError("A blog post has no platform.")
        return self


class GenerateStartedOut(BaseModel):
    job_id: UUID
    content_id: UUID | None  # set once the job has finished, so a replayed request can open it


class VariationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    label: str
    body: str
    meta: dict[str, Any]
    is_selected: bool
    result_notes: str | None


class ContentOut(BaseModel):
    """What a list shows; the detail adds the text, sources and cost."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    client_id: UUID
    calendar_item_id: UUID | None
    strategy_id: UUID | None
    type: str
    platform: str | None
    title: str
    status: str
    target_keyword: str
    seo_score: int | None
    voice_score: int | None
    created_by: UUID | None
    created_at: datetime


class ContentDetailOut(ContentOut):
    outline: dict[str, Any] | None
    published_url: str | None
    published_at: datetime | None
    publication: dict[str, Any] | None
    approved_by: UUID | None
    approved_at: datetime | None
    sources: list[dict[str, Any]]
    warnings: list[str]
    provider: str
    model_used: str
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal | None
    variations: list[VariationOut] = []


class ContentListOut(BaseModel):
    items: list[ContentOut]
    next_cursor: str | None


async def _client_or_404(db: AsyncSession, current: CurrentUser, client_id: UUID) -> Client:
    client = await db.scalar(
        select(Client).where(Client.id == client_id, Client.tenant_id == current.tenant_id)
    )
    if not client:
        raise ProblemException(404, "Not Found", "Client not found.")
    return client


def _channel_plan(strategy: Strategy) -> str:
    channels = strategy.plan.get("channels") or []
    return "; ".join(f"{c.get('name', '')}: {c.get('rationale', '')}" for c in channels)


async def _resolve(
    db: AsyncSession, current: CurrentUser, client_id: UUID, body: GenerateIn
) -> dict[str, Any]:
    """What the job needs, with a calendar item turned into its type, platform and brief."""
    if body.calendar_item_id is None:
        return {
            "type": body.type, "platform": body.platform, "topic": body.topic,
            "target_keyword": body.target_keyword, "notes": body.notes,
        }
    item = await db.scalar(
        select(CalendarItem).where(
            CalendarItem.id == body.calendar_item_id,
            CalendarItem.client_id == client_id,
            CalendarItem.tenant_id == current.tenant_id,
        )
    )
    if not item:
        raise ProblemException(404, "Not Found", "Calendar item not found.")
    kind = kind_for_channel(item.channel)
    if kind is None:
        raise ProblemException(
            422, "Unprocessable Entity",
            f"A {item.channel} item cannot be written as content yet; "
            "only blog and social items can.",
        )
    strategy = await db.scalar(select(Strategy).where(Strategy.id == item.strategy_id))
    return {
        "type": kind[0], "platform": kind[1], "topic": item.topic,
        "target_keyword": item.target_keyword, "notes": body.notes,
        "call_to_action": item.call_to_action, "funnel_stage": item.funnel_stage,
        "calendar_item_id": str(item.id), "strategy_id": str(item.strategy_id),
        "channel_plan": _channel_plan(strategy) if strategy else "",
    }


async def detail_out(db: AsyncSession, piece: ContentPiece) -> ContentDetailOut:
    variations = await db.scalars(
        select(ContentVariation)
        .where(ContentVariation.content_piece_id == piece.id)
        .order_by(ContentVariation.label)
    )
    out = ContentDetailOut.model_validate(piece)
    out.variations = [VariationOut.model_validate(v) for v in variations]
    return out


def _started(job: Job) -> GenerateStartedOut:
    ref = job.result_ref or {}
    cid = ref.get("content_id")
    return GenerateStartedOut(job_id=job.id, content_id=UUID(cid) if cid else None)


@router.post(
    "/clients/{client_id}/content",
    response_model=GenerateStartedOut,
    status_code=202,
    dependencies=[rate_limit("content.generate", user=10, tenant=30)],
)
async def create_content(
    client_id: UUID,
    body: GenerateIn,
    request: Request,
    current: Annotated[CurrentUser, READER],
    db: DB,
) -> GenerateStartedOut:
    """Queue a piece. Follow it with `GET /jobs/{job_id}` or its SSE stream; the job's
    `result_ref.content_id` is the new piece. With an `Idempotency-Key` header, a retried
    request returns the first job instead of calling (and billing) the model again."""
    client = await _client_or_404(db, current, client_id)
    if client.status == "archived":
        raise ProblemException(409, "Conflict", "Restore this client before generating.")
    key = validate_idempotency_key(request.headers.get("Idempotency-Key"))
    payload = {"client_id": str(client_id), **await _resolve(db, current, client_id, body)}
    digest = json.dumps(payload, sort_keys=True)
    request_hash = hashlib.sha256(f"content|{digest}".encode()).hexdigest()
    replay = await replay_or_none(
        db, current.tenant_id, key, job_type=CONTENT_JOB, request_hash=request_hash
    )
    if replay is not None:
        return _started(replay)
    # Refuse what the worker would refuse, now, instead of after a queued job fails.
    try:
        await preflight(db, tenant_id=current.tenant_id, task="content")
    except BudgetExceededError as exc:
        raise ProblemException(402, "Payment Required", str(exc)) from exc
    except UnpricedModelError as exc:
        raise ProblemException(409, "Conflict", str(exc)) from exc
    except NoRouteError as exc:
        raise ProblemException(409, "Conflict", NO_ROUTE_HINT) from exc

    job = await create_job(
        db,
        tenant_id=current.tenant_id,
        job_type=CONTENT_JOB,
        created_by=current.user.id,
        payload={**payload, "request_hash": request_hash},
        idempotency_key=key,
    )
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="content.generation_started",
        entity="client",
        entity_id=client_id,
        meta={
            "type": payload["type"], "platform": payload["platform"],
            "calendar_item_id": payload.get("calendar_item_id"), "job_id": str(job.id),
        },
        ip=client_ip(request),
    )
    await db.commit()
    out = _started(job)
    try:
        enqueue_content(current.tenant_id, job.id)
    except Exception:
        logger.exception("Could not queue the content")
        # A broken queue must not turn a saved job into a 500; the job shows as failed.
        await update_job(
            db, current.tenant_id, job.id, status="failed",
            error="The content queue is unavailable. Try again.",
            message="Could not start the content",
        )
    return out


@router.get("/clients/{client_id}/content", response_model=ContentListOut)
async def list_content(
    client_id: UUID,
    current: Annotated[CurrentUser, READER],
    db: DB,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
    status: Annotated[
        str | None, Query(pattern="^(draft|review|approved|published)$")
    ] = None,
    type: Annotated[str | None, Query(pattern="^(blog|social)$")] = None,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")] = None,
) -> ContentListOut:
    """Newest first. `month` is the month the piece was created in (UTC)."""
    await _client_or_404(db, current, client_id)
    stmt = (
        select(ContentPiece)
        .where(ContentPiece.client_id == client_id, ContentPiece.tenant_id == current.tenant_id)
        .order_by(ContentPiece.created_at.desc(), ContentPiece.id.desc())
        .limit(limit + 1)
    )
    if status:
        stmt = stmt.where(ContentPiece.status == status)
    if type:
        stmt = stmt.where(ContentPiece.type == type)
    if month:
        year, number = int(month[:4]), int(month[5:])
        first = datetime(year, number, 1, tzinfo=UTC)
        after = datetime(year + (number == 12), number % 12 + 1, 1, tzinfo=UTC)
        stmt = stmt.where(ContentPiece.created_at >= first, ContentPiece.created_at < after)
    if cursor:
        try:
            created_at, last_id = decode_cursor(cursor)
        except ValueError as exc:
            raise ProblemException(400, "Bad Request", "Invalid cursor.") from exc
        stmt = stmt.where(tuple_(ContentPiece.created_at, ContentPiece.id) < (created_at, last_id))
    rows = list(await db.scalars(stmt))
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
    return ContentListOut(
        items=[ContentOut.model_validate(r) for r in page], next_cursor=next_cursor
    )


@router.get("/content/{content_id}", response_model=ContentDetailOut)
async def get_content(
    content_id: UUID, current: Annotated[CurrentUser, READER], db: DB
) -> ContentDetailOut:
    piece = await db.scalar(
        select(ContentPiece).where(
            ContentPiece.id == content_id, ContentPiece.tenant_id == current.tenant_id
        )
    )
    if not piece:
        raise ProblemException(404, "Not Found", "Content not found.")
    return await detail_out(db, piece)


@router.get("/content/{content_id}/export")
async def export_content(
    content_id: UUID,
    current: Annotated[CurrentUser, READER],
    db: DB,
    fmt: Annotated[Literal["md", "html"], Query(alias="format")] = "md",
) -> Response:
    """The selected variation as a download: Markdown with a front matter block, or an HTML page
    made safe by an allow-list (FR-CON-07). Any role that can see the piece can export it."""
    piece = await db.scalar(
        select(ContentPiece).where(
            ContentPiece.id == content_id, ContentPiece.tenant_id == current.tenant_id
        )
    )
    if not piece:
        raise ProblemException(404, "Not Found", "Content not found.")
    variation = await selected_variation(db, piece)
    description = str(variation.meta.get("meta_description") or "")
    if fmt == "md":
        content = render_markdown(
            title=piece.title, body=variation.body, description=description,
            keyword=piece.target_keyword, platform=piece.platform,
        )
        media_type = "text/markdown; charset=utf-8"
    else:
        content = render_html(
            title=piece.title, body=variation.body, description=description,
            heading=piece.type == "blog", breaks=piece.type == "social",
        )
        media_type = "text/html; charset=utf-8"
    return Response(
        content,
        media_type=media_type,
        headers={
            # A download, never a page of the API's own origin; and if a browser were to show
            # it anyway, it may run nothing and load nothing.
            "Content-Disposition": f'attachment; filename="{file_name(piece.title, fmt)}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )
