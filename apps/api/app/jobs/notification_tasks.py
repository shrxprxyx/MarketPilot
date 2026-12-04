import asyncio
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.jobs.celery_app import celery_app
from app.notifications.due import write_due_notices


async def _run() -> int:
    # Each task gets its own loop, so use a throwaway engine instead of the shared pool.
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            return await write_due_notices(session, datetime.now(UTC).date())
    finally:
        await engine.dispose()


# Run by Celery beat once a day (see celery_app). Safe to run again: it writes no duplicates.
@celery_app.task(name="notifications.write_due_notices")
def due_notices_task() -> int:
    return asyncio.run(_run())
