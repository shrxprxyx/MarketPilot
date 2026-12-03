"""The Celery entry point of a content generation and the enqueue hand-off, without a broker."""
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import app.content.queue as queue
import app.jobs.content_tasks as tasks
from app.core.logging import job_id_var, tenant_id_var
from app.jobs.celery_app import celery_app


def test_the_task_runs_the_content_job_with_the_given_ids() -> None:
    t, j = uuid4(), uuid4()
    with patch.object(tasks, "run_content_job", new=AsyncMock()) as run:
        tasks.content_task(str(t), str(j))
    assert run.await_args.args[1:] == (t, j)


def test_the_task_tags_its_logs_with_the_tenant_and_job() -> None:
    t, j = uuid4(), uuid4()
    with patch.object(tasks, "run_content_job", new=AsyncMock()):
        tasks.content_task(str(t), str(j))
    assert tenant_id_var.get() == str(t) and job_id_var.get() == str(j)


def test_enqueue_sends_string_ids_to_celery() -> None:
    t, j = uuid4(), uuid4()
    with patch.object(tasks.content_task, "delay", new=MagicMock()) as delay:
        queue.enqueue_content(t, j)
    delay.assert_called_once_with(str(t), str(j))


def test_the_worker_knows_the_task() -> None:
    celery_app.loader.import_default_modules()
    assert "content.generate" in celery_app.tasks
