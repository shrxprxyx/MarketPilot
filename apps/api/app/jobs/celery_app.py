from celery import Celery
from celery.schedules import crontab

from app.config import settings
from app.db import base_imports  # noqa: F401 — register every ORM model so FKs resolve in the worker

celery_app = Celery(
    "marketpilot",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=[
        "app.jobs.rag_tasks",
        "app.jobs.audit_tasks",
        "app.jobs.strategy_tasks",
        "app.jobs.content_tasks",
        "app.jobs.notification_tasks",
        "app.jobs.report_tasks",
        "app.jobs.push_tasks",
    ],
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    timezone="UTC",
    beat_schedule={
        "due-notices": {
            "task": "notifications.write_due_notices",
            "schedule": crontab(hour=7, minute=0),  # 07:00 UTC, once a day
        },
    },
)


@celery_app.task(name="jobs.ping")
def ping() -> str:
    return "pong"