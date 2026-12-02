"""Runs one strategy generation as a background job (FR-STR-08, SRS §3.5): reports progress
to the job row so the UI can follow it over SSE, stops at the next checkpoint when the job
is cancelled, and stores a strategy only when generation finished."""
import logging
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.gateway import GatewayError, NoRouteError
from app.db.rls import set_rls_context
from app.jobs.progress import is_cancelled, update_job
from app.models.client import Client
from app.models.job import Job
from app.strategy.generator import generate_strategy

logger = logging.getLogger(__name__)

STRATEGY_JOB = "strategy"
NO_ROUTE_HINT = "Set up a model for the strategy task in AI models."


class _Cancelled(Exception):
    pass


async def run_strategy_job(db: AsyncSession, tenant_id: UUID, job_id: UUID) -> None:
    await set_rls_context(db, tenant_id=tenant_id)
    job = await db.scalar(select(Job).where(Job.id == job_id, Job.tenant_id == tenant_id))
    if job is None or job.status != "queued":  # cancelled before it started, or redelivered
        return
    client_id, month = UUID(job.payload["client_id"]), str(job.payload["month"])
    user_id = job.created_by
    client = await db.scalar(select(Client).where(Client.id == client_id))
    if client is None or user_id is None:
        await update_job(
            db, tenant_id, job_id, status="failed", error="The client no longer exists.",
            message="Strategy failed",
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

    try:
        strategy = await generate_strategy(
            db, tenant_id=tenant_id, user_id=user_id, client=client, month=month,
            checkpoint=checkpoint,
        )
        strategy_id = strategy.id
        await db.commit()
    except _Cancelled:
        return  # the job row already says cancelled
    except GatewayError as exc:
        await db.rollback()
        error = NO_ROUTE_HINT if isinstance(exc, NoRouteError) else str(exc)
        await update_job(
            db, tenant_id, job_id, status="failed", error=error, message="Strategy failed"
        )
        return
    except Exception:
        logger.exception("Strategy generation failed", extra={"client_id": str(client_id)})
        await db.rollback()
        await update_job(
            db, tenant_id, job_id, status="failed",
            error="The strategy failed unexpectedly. Try again.", message="Strategy failed",
        )
        return

    await update_job(
        db, tenant_id, job_id, status="succeeded", message="Strategy ready",
        result_ref={"strategy_id": str(strategy_id)},
    )
