"""Sending cards to Trello (FR-INT-02): the boards and lists to choose from, and the push itself.
Admins and managers only. A card is sent once per provider; sending it again says where it went.
The card's row is locked for the push, so two clicks cannot make two cards."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.rate_limit import rate_limit
from app.core.request import client_ip
from app.db.session import get_db
from app.integrations import push, trello
from app.integrations.service import NotConnected, ProviderError
from app.models.task import Task

router = APIRouter(tags=["task-push"])

DB = Annotated[AsyncSession, Depends(get_db)]
WRITER = require_role("admin", "manager")
CALLS = rate_limit("integrations.calls", user=20, tenant=60)  # each one reaches the provider

Provider = Literal["trello"]


class NamedOut(BaseModel):
    id: str
    name: str


class PushIn(BaseModel):
    provider: Provider
    target: str = Field(pattern=r"^[A-Za-z0-9]{1,50}$")  # the Trello list id


class PushOut(BaseModel):
    status: Literal["pushed", "already"]
    provider: str
    external_url: str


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
