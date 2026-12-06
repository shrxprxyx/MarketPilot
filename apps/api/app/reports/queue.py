from uuid import UUID


def enqueue_report(tenant_id: UUID, job_id: UUID) -> None:
    from app.jobs.report_tasks import report_task

    report_task.delay(str(tenant_id), str(job_id))
