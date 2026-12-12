"""Sends a batch of cards as a background job (FR-INT-02, SRS §3.5), for batches too long to wait
for. Reports progress to the job row so the page can follow it over SSE, stops at the next card
when the job is cancelled (what was sent stays sent), and puts the result of every card on the job
when it ends."""

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.rls import set_rls_context
from app.integrations import push
from app.jobs.progress import is_cancelled, update_job
from app.models.job import Job

logger = logging.getLogger(__name__)

PUSH_JOB = "task_push"


class _Cancelled(Exception):
    pass


def enqueue_push(tenant_id: UUID, job_id: UUID) -> None:
    from app.jobs.push_tasks import push_task_job

    push_task_job.delay(str(tenant_id), str(job_id))


async def run_push_job(db: AsyncSession, tenant_id: UUID, job_id: UUID) -> None:
    await set_rls_context(db, tenant_id=tenant_id)
    job = await db.scalar(select(Job).where(Job.id == job_id, Job.tenant_id == tenant_id))
    if job is None or job.status != "queued":  # gone, cancelled before it started, or redelivered
        return
    payload: dict[str, Any] = dict(job.payload)
    user_id, provider = job.created_by, str(payload["provider"])
    if user_id is None:
        await update_job(
            db, tenant_id, job_id, status="failed", error="Nobody is recorded as sending this.",
            message="Sending failed",
        )
        return
    task_ids = [UUID(x) for x in payload["task_ids"]]

    await update_job(db, tenant_id, job_id, status="running", progress=1, message="Starting")

    async def step(done: int, total: int) -> None:
        if await is_cancelled(db, tenant_id, job_id):
            raise _Cancelled
        await update_job(
            db, tenant_id, job_id, progress=done * 100 // total, message=f"Sent {done} of {total}"
        )

    try:
        results = await push.push_many(
            db, tenant_id=tenant_id, user_id=user_id, task_ids=task_ids, provider=provider,
            target=str(payload["target"]), step=step,
        )
    except _Cancelled:
        return  # the job row already says cancelled
    except Exception:
        logger.exception("Sending cards failed", extra={"job_id": str(job_id)})
        await db.rollback()
        await update_job(
            db, tenant_id, job_id, status="failed",
            error="Sending failed unexpectedly. Send them again; cards already sent are kept.",
            message="Sending failed",
        )
        return

    await set_rls_context(db, tenant_id=tenant_id)
    push.log_batch(db, tenant_id=tenant_id, user_id=user_id, provider=provider, results=results)
    await db.commit()
    failed = sum(r.status == "failed" for r in results)
    await update_job(
        db, tenant_id, job_id, status="succeeded",
        message=f"{len(results) - failed} sent, {failed} failed" if failed else "All sent",
        result_ref={"results": [r.as_json() for r in results]},
    )
