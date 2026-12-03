from uuid import UUID


def enqueue_content(tenant_id: UUID, job_id: UUID) -> None:
    """Hands the content job to the Celery worker. Kept behind a function so tests can
    replace it without a broker."""
    from app.jobs.content_tasks import content_task

    content_task.delay(str(tenant_id), str(job_id))
