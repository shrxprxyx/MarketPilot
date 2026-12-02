"""Strategy generation is a background job now (FR-STR-08). These helpers queue one through
the API, run it inline instead of in a Celery worker, and return what a user would see."""
import asyncio
import threading
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

import app.api.v1.strategies as strategies_api
import app.db.engine as db_engine
from app.strategy.runner import run_strategy_job

# Patching a module attribute is process-wide, so callers on several threads take turns.
_QUEUE_PATCH = threading.Lock()


@dataclass
class Generated:
    post: Any  # the 202 response (or the refusal, when nothing was queued)
    job: dict[str, Any] | None  # the finished job, None when nothing was queued
    strategy: dict[str, Any] | None  # the new version, None unless the job succeeded

    @property
    def ok(self) -> bool:
        return self.job is not None and self.job["status"] == "succeeded"

    @property
    def error(self) -> str:
        if self.job is None:  # refused before a job was queued
            return str(self.post.json().get("detail") or "")
        return str(self.job.get("error") or "")


def run_queued(queued: list[tuple[UUID, UUID]]) -> None:
    async def _go() -> None:
        for tenant_id, job_id in queued:
            async with db_engine.AsyncSessionLocal() as session:
                await run_strategy_job(session, tenant_id, job_id)

    asyncio.run(_go())


def generate(
    client: TestClient,
    token: str,
    cid: str,
    month: str = "2026-12",
    key: str | None = None,
    run: bool = True,
) -> Generated:
    headers = {"Authorization": f"Bearer {token}"} | ({"Idempotency-Key": key} if key else {})
    queued: list[tuple[UUID, UUID]] = []
    with _QUEUE_PATCH:
        mp = pytest.MonkeyPatch()
        mp.setattr(strategies_api, "enqueue_strategy", lambda t, j: queued.append((t, j)))
        try:
            post = client.post(
                f"/api/v1/clients/{cid}/strategies", json={"month": month}, headers=headers
            )
        finally:
            mp.undo()
    if post.status_code != 202:
        return Generated(post, None, None)
    if run:
        run_queued(queued)
    job = client.get(f"/api/v1/jobs/{post.json()['job_id']}", headers=headers).json()
    strategy = None
    if job["status"] == "succeeded":
        sid = job["result_ref"]["strategy_id"]
        strategy = client.get(f"/api/v1/strategies/{sid}", headers=headers).json()
    return Generated(post, job, strategy)
