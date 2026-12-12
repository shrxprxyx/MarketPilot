import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.core.logging import configure_logging, job_id_var, tenant_id_var
from app.integrations.push_job import run_push_job
from app.jobs.celery_app import celery_app


async def _run(tenant_id: UUID, job_id: UUID) -> None:
    # Each task gets its own loop, so use a throwaway engine instead of the shared pool.
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            await run_push_job(session, tenant_id, job_id)
    finally:
        await engine.dispose()


# No automatic retry: sending the batch again skips every card that was sent.
@celery_app.task(name="tasks.push")
def push_task_job(tenant_id: str, job_id: str) -> None:
    configure_logging()
    tenant_id_var.set(tenant_id)
    job_id_var.set(job_id)
    asyncio.run(_run(UUID(tenant_id), UUID(job_id)))
