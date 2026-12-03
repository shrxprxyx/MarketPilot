"""Runs one content generation as a background job (FR-CON-01, SRS §3.5): reports progress to
the job row so the UI can follow it over SSE, stops at the next checkpoint when the job is
cancelled, and saves the piece with its first variation only when generation finished. A piece
made from a calendar item flips that item to `drafted` (FR-CON-06)."""
import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.gateway import GatewayError, NoRouteError
from app.content import platforms
from app.content.generator import Brief, GeneratedContent, generate_blog, generate_social
from app.db.rls import set_rls_context
from app.jobs.progress import is_cancelled, update_job
from app.models.calendar_item import CalendarItem
from app.models.client import Client
from app.models.content import ContentPiece, ContentVariation
from app.models.job import Job

logger = logging.getLogger(__name__)

CONTENT_JOB = "content"
NO_ROUTE_HINT = "Set up a model for the content task in AI models."


class _Cancelled(Exception):
    pass


def kind_for_channel(channel: str) -> tuple[str, str | None] | None:
    """The content type and platform a calendar channel is written as: a blog post for the blog,
    a social post for a social platform. Email has no content type yet, so None."""
    if channel == "blog":
        return "blog", None
    if channel in platforms.PLATFORMS:
        return "social", channel
    return None


def _save(
    db: AsyncSession, *, tenant_id: UUID, user_id: UUID, client_id: UUID, payload: dict[str, Any],
    made: GeneratedContent,
) -> ContentPiece:
    item_id, strategy_id = payload.get("calendar_item_id"), payload.get("strategy_id")
    piece = ContentPiece(
        tenant_id=tenant_id,
        client_id=client_id,
        calendar_item_id=UUID(item_id) if item_id else None,
        strategy_id=UUID(strategy_id) if strategy_id else None,
        type=payload["type"],
        platform=payload.get("platform"),
        title=made.title,
        target_keyword=payload["target_keyword"],
        outline=made.outline,
        sources=made.sources,
        provider=made.provider,
        model_used=made.model,
        tokens_in=made.tokens_in,
        tokens_out=made.tokens_out,
        cost_usd=made.cost_usd,
        voice_score=made.voice_score,
        warnings=made.warnings,
        created_by=user_id,
    )
    db.add(piece)
    return piece


async def run_content_job(db: AsyncSession, tenant_id: UUID, job_id: UUID) -> None:
    await set_rls_context(db, tenant_id=tenant_id)
    job = await db.scalar(select(Job).where(Job.id == job_id, Job.tenant_id == tenant_id))
    if job is None or job.status != "queued":  # cancelled before it started, or redelivered
        return
    payload: dict[str, Any] = dict(job.payload)
    client_id = UUID(payload["client_id"])
    user_id = job.created_by
    client = await db.scalar(select(Client).where(Client.id == client_id))
    if client is None or user_id is None:
        await update_job(
            db, tenant_id, job_id, status="failed", error="The client no longer exists.",
            message="Content failed",
        )
        return

    await update_job(db, tenant_id, job_id, status="running", progress=1, message="Starting")
    await set_rls_context(db, tenant_id=tenant_id)  # the commit ended the transaction

    async def checkpoint(percent: int, message: str) -> None:
        await db.commit()  # keep the usage rows of the calls already made, even if we stop now
        if await is_cancelled(db, tenant_id, job_id):
            raise _Cancelled
        await update_job(db, tenant_id, job_id, progress=percent, message=message)
        await set_rls_context(db, tenant_id=tenant_id)  # the commit ended the transaction

    brief = Brief(
        topic=payload["topic"],
        target_keyword=payload["target_keyword"],
        notes=payload.get("notes", ""),
        call_to_action=payload.get("call_to_action", ""),
        funnel_stage=payload.get("funnel_stage", ""),
        channel_plan=payload.get("channel_plan", ""),
    )
    try:
        if payload["type"] == "blog":
            made = await generate_blog(
                db, tenant_id=tenant_id, user_id=user_id, client=client, brief=brief,
                checkpoint=checkpoint,
            )
        else:
            made = await generate_social(
                db, tenant_id=tenant_id, user_id=user_id, client=client, brief=brief,
                platform=platforms.platform_for(payload["platform"]), checkpoint=checkpoint,
            )
        piece = _save(
            db, tenant_id=tenant_id, user_id=user_id, client_id=client_id, payload=payload,
            made=made,
        )
        await db.flush()
        db.add(
            ContentVariation(
                tenant_id=tenant_id,
                content_piece_id=piece.id,
                label="A",
                body=made.body,
                meta={**made.meta, "keywords": made.keywords, "voice": made.voice},
                is_selected=True,
            )
        )
        if piece.calendar_item_id is not None:
            item = await db.scalar(
                select(CalendarItem).where(CalendarItem.id == piece.calendar_item_id)
            )
            if item is not None and item.status == "planned":
                item.status = "drafted"
        content_id = piece.id
        await db.commit()
    except _Cancelled:
        return  # the job row already says cancelled
    except GatewayError as exc:
        await db.rollback()
        error = NO_ROUTE_HINT if isinstance(exc, NoRouteError) else str(exc)
        await update_job(
            db, tenant_id, job_id, status="failed", error=error, message="Content failed"
        )
        return
    except Exception:
        logger.exception("Content generation failed", extra={"client_id": str(client_id)})
        await db.rollback()
        await update_job(
            db, tenant_id, job_id, status="failed",
            error="The content failed unexpectedly. Try again.", message="Content failed",
        )
        return

    await update_job(
        db, tenant_id, job_id, status="succeeded", message="Content ready",
        result_ref={"content_id": str(content_id)},
    )
