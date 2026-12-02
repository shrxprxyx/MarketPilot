from uuid import UUID


def enqueue_strategy(tenant_id: UUID, job_id: UUID) -> None:
    """Hands the strategy job to the Celery worker. Kept behind a function so tests can
    replace it without a broker."""
    from app.jobs.strategy_tasks import strategy_task

    strategy_task.delay(str(tenant_id), str(job_id))
