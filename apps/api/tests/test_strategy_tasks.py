"""The Celery entry point of a strategy generation and the enqueue hand-off, without a broker."""
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import app.jobs.strategy_tasks as tasks
import app.strategy.queue as queue
from app.core.logging import job_id_var, tenant_id_var


def test_the_task_runs_the_strategy_job_with_the_given_ids() -> None:
    t, j = uuid4(), uuid4()
    with patch.object(tasks, "run_strategy_job", new=AsyncMock()) as run:
        tasks.strategy_task(str(t), str(j))
    assert run.await_args.args[1:] == (t, j)


def test_the_task_tags_its_logs_with_the_tenant_and_job() -> None:
    t, j = uuid4(), uuid4()
    with patch.object(tasks, "run_strategy_job", new=AsyncMock()):
        tasks.strategy_task(str(t), str(j))
    assert tenant_id_var.get() == str(t) and job_id_var.get() == str(j)


def test_enqueue_sends_string_ids_to_celery() -> None:
    t, j = uuid4(), uuid4()
    with patch.object(tasks.strategy_task, "delay", new=MagicMock()) as delay:
        queue.enqueue_strategy(t, j)
    delay.assert_called_once_with(str(t), str(j))
