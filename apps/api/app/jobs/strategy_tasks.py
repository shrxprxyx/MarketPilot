import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.core.logging import configure_logging, job_id_var, tenant_id_var
from app.jobs.celery_app import celery_app
from app.strategy.runner import run_strategy_job


async def _run(tenant_id: UUID, job_id: UUID) -> None:
    # Each task gets its own loop, so use a throwaway engine instead of the shared pool.
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            await run_strategy_job(session, tenant_id, job_id)
    finally:
        await engine.dispose()


# No automatic retry: a retry would bill the model again. The runner reports failures on the
# job, and the user can start a new generation.
@celery_app.task(name="strategy.generate")
def strategy_task(tenant_id: str, job_id: str) -> None:
    configure_logging()
    tenant_id_var.set(tenant_id)
    job_id_var.set(job_id)
    asyncio.run(_run(UUID(tenant_id), UUID(job_id)))
