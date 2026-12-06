import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.core.logging import configure_logging, job_id_var, tenant_id_var
from app.jobs.celery_app import celery_app
from app.reports.runner import run_report_job


async def _run(tenant_id: UUID, job_id: UUID) -> None:
    # Each task gets its own loop, so use a throwaway engine instead of the shared pool.
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            await run_report_job(session, tenant_id, job_id)
    finally:
        await engine.dispose()


# No automatic retry: the runner reports a failure on the report and the job, and a manager
# can generate it again, which makes a new row.
@celery_app.task(name="reports.build")
def report_task(tenant_id: str, job_id: str) -> None:
    configure_logging()
    tenant_id_var.set(tenant_id)
    job_id_var.set(job_id)
    asyncio.run(_run(UUID(tenant_id), UUID(job_id)))
