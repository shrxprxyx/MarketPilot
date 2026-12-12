"""Sending cards to Trello and Asana (FR-INT-02, FR-INT-03): what to choose from, and the push
itself. Admins and managers only. A card is sent once per provider; sending it again says where
it went. The card's row is locked for the push, so two clicks cannot make two cards."""

import logging
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.rate_limit import rate_limit
from app.core.request import client_ip
from app.db.rls import set_rls_context
from app.db.session import get_db
from app.integrations import asana, push, trello
from app.integrations.push_job import PUSH_JOB, enqueue_push
from app.integrations.service import NotConnected, ProviderError
from app.jobs.progress import update_job
from app.jobs.service import create_job
from app.models.task import Task

logger = logging.getLogger(__name__)
router = APIRouter(tags=["task-push"])

DB = Annotated[AsyncSession, Depends(get_db)]
WRITER = require_role("admin", "manager")
CALLS = rate_limit("integrations.calls", user=20, tenant=60)  # each one reaches the provider

Provider = Literal["trello", "asana"]


class NamedOut(BaseModel):
    id: str
    name: str


class PushIn(BaseModel):
    provider: Provider
    target: str = Field(pattern=r"^[A-Za-z0-9]{1,50}$")  # the Trello list or Asana project id


class PushOut(BaseModel):
    status: Literal["pushed", "already"]
    provider: str
    external_url: str


class BatchIn(PushIn):
    task_ids: list[UUID] = Field(min_length=1, max_length=50)

    @field_validator("task_ids")
    @classmethod
    def _once_each(cls, value: list[UUID]) -> list[UUID]:
        return list(dict.fromkeys(value))


class CardResultOut(BaseModel):
    task_id: UUID
    status: Literal["pushed", "already", "failed"]
    external_url: str | None
    error: str | None


class BatchOut(BaseModel):
    """`results` when the cards were sent while the request waited; `job_id` when a job is sending
    them (its results come on the job when it ends)."""

    job_id: UUID | None
    results: list[CardResultOut] | None


def _refused(exc: NotConnected | ProviderError) -> ProblemException:
    if isinstance(exc, NotConnected):
        return ProblemException(409, "Conflict", exc.message)
    if exc.status == 404:  # the board or list, not the sign-in
        return ProblemException(422, "Unprocessable Entity", exc.reason)
    return ProblemException(502, "Bad Gateway", exc.reason)


@router.get("/integrations/trello/boards", response_model=list[NamedOut], dependencies=[CALLS])
async def trello_boards(current: Annotated[CurrentUser, WRITER], db: DB) -> list[NamedOut]:
    try:
        client = await trello.connected_client(db, current.tenant_id)
        return [NamedOut(**b) for b in await client.boards()]
    except (NotConnected, ProviderError) as exc:
        raise _refused(exc) from None


@router.get(
    "/integrations/trello/boards/{board_id}/lists", response_model=list[NamedOut],
    dependencies=[CALLS],
)
async def trello_lists(
    board_id: str, current: Annotated[CurrentUser, WRITER], db: DB
) -> list[NamedOut]:
    try:
        client = await trello.connected_client(db, current.tenant_id)
        return [NamedOut(**x) for x in await client.lists(board_id)]
    except (NotConnected, ProviderError) as exc:
        raise _refused(exc) from None


@router.get("/integrations/asana/projects", response_model=list[NamedOut], dependencies=[CALLS])
async def asana_projects(current: Annotated[CurrentUser, WRITER], db: DB) -> list[NamedOut]:
    try:
        client = await asana.connected_client(db, current.tenant_id)
        return [NamedOut(**p) for p in await client.projects()]
    except (NotConnected, ProviderError) as exc:
        raise _refused(exc) from None


@router.post("/tasks/{task_id}/push", response_model=PushOut, dependencies=[CALLS])
async def push_task(
    task_id: UUID, body: PushIn, request: Request, current: Annotated[CurrentUser, WRITER],
    db: DB,
) -> PushOut:
    task = await db.scalar(
        select(Task)
        .where(Task.id == task_id, Task.tenant_id == current.tenant_id)
        .with_for_update()
    )
    if task is None:
        raise ProblemException(404, "Not Found", "Task not found.")
    try:
        result = await push.push_task(
            db, task, body.provider, body.target, user_id=current.user.id
        )
    except (NotConnected, ProviderError) as exc:
        raise _refused(exc) from None
    if result.status == "pushed":
        log_audit(
            db, tenant_id=current.tenant_id, actor_id=current.user.id, action="task.pushed",
            entity="task", entity_id=task.id,
            meta={"provider": body.provider, "pushed": 1, "already": 0, "failed": 0},
            ip=client_ip(request),
        )
    out = PushOut(
        status=result.status, provider=body.provider, external_url=result.link.external_url
    )
    await db.commit()
    return out


@router.post("/tasks/push", response_model=BatchOut, dependencies=[CALLS])
async def push_tasks(
    body: BatchIn, request: Request, response: Response,
    current: Annotated[CurrentUser, WRITER], db: DB,
) -> BatchOut:
    """Sends up to 50 cards. A few go while the request waits; more go by a job, with `202`. Either
    way a card that fails does not stop the others, and sending the batch again only sends the
    cards that have no link yet."""
    try:
        await push.CONNECTED[body.provider](db, current.tenant_id)
    except NotConnected as exc:
        raise _refused(exc) from None
    user_id = current.user.id  # read now: the commits below expire the loaded user
    if len(body.task_ids) <= push.INLINE_MAX:
        results = await push.push_many(
            db, tenant_id=current.tenant_id, user_id=user_id, task_ids=body.task_ids,
            provider=body.provider, target=body.target,
        )
        await set_rls_context(db, tenant_id=current.tenant_id, user_id=user_id)
        push.log_batch(
            db, tenant_id=current.tenant_id, user_id=user_id, provider=body.provider,
            results=results, ip=client_ip(request),
        )
        await db.commit()
        return BatchOut(
            job_id=None, results=[CardResultOut(**r.as_json()) for r in results]
        )

    job = await create_job(
        db, tenant_id=current.tenant_id, job_type=PUSH_JOB, created_by=user_id,
        payload={
            "provider": body.provider, "target": body.target,
            "task_ids": [str(t) for t in body.task_ids],
        },
    )
    await db.commit()
    try:
        enqueue_push(current.tenant_id, job.id)
    except Exception:
        logger.exception("Could not queue the batch")
        # A broken queue must not turn a saved job into a 500; the job shows as failed.
        await update_job(
            db, current.tenant_id, job.id, status="failed",
            error="The queue is unavailable. Try again.", message="Could not start sending",
        )
    response.status_code = 202
    return BatchOut(job_id=job.id, results=None)
