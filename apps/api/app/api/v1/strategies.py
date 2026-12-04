"""Strategy endpoints (FR-STR-01/04/07, FR-RAG-05). Admins and managers generate
(§2.2); every role can read."""

import hashlib
import logging
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.gateway import BudgetExceededError, NoRouteError, UnpricedModelError, preflight
from app.auth.dependencies import CurrentUser, get_current_user, require_role
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.pagination import decode_cursor, encode_cursor
from app.core.rate_limit import rate_limit
from app.core.request import client_ip
from app.db.session import get_db
from app.jobs.progress import update_job
from app.jobs.service import create_job, replay_or_none, validate_idempotency_key
from app.models.client import Client
from app.models.job import Job
from app.models.strategy import Strategy
from app.rag.queue import enqueue_ingest
from app.strategy.approval import approve_strategy
from app.strategy.queue import enqueue_strategy
from app.strategy.runner import NO_ROUTE_HINT, STRATEGY_JOB
from app.tasks.push import push_strategy_tasks

logger = logging.getLogger(__name__)
router = APIRouter(tags=["strategies"])

DB = Annotated[AsyncSession, Depends(get_db)]
WRITER = require_role("admin", "manager")


class GenerateIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class GenerateStartedOut(BaseModel):
    job_id: UUID
    strategy_id: UUID | None  # set once the job has finished, so a replayed request can open it


class StrategyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    client_id: UUID
    month: str
    version: int
    status: str
    plan: dict[str, Any]
    provider: str
    model_used: str
    sources: list[dict[str, Any]]
    warnings: list[str]
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal | None
    created_at: datetime
    approved_by: UUID | None
    approved_at: datetime | None


class StrategyListOut(BaseModel):
    items: list[StrategyOut]
    next_cursor: str | None


async def _client_or_404(db: AsyncSession, current: CurrentUser, client_id: UUID) -> Client:
    client = await db.scalar(
        select(Client).where(Client.id == client_id, Client.tenant_id == current.tenant_id)
    )
    if not client:
        raise ProblemException(404, "Not Found", "Client not found.")
    return client


async def _strategy_or_404(db: AsyncSession, current: CurrentUser, strategy_id: UUID) -> Strategy:
    strategy = await db.scalar(
        select(Strategy).where(Strategy.id == strategy_id, Strategy.tenant_id == current.tenant_id)
    )
    if not strategy:
        raise ProblemException(404, "Not Found", "Strategy not found.")
    return strategy


@router.post(
    "/clients/{client_id}/strategies",
    response_model=GenerateStartedOut,
    status_code=202,
    dependencies=[rate_limit("strategy.generate", user=10, tenant=30)],
)
async def create_strategy(
    client_id: UUID,
    body: GenerateIn,
    request: Request,
    current: Annotated[CurrentUser, WRITER],
    db: DB,
) -> GenerateStartedOut:
    """Queue a new version. Follow it with `GET /jobs/{job_id}` or its SSE stream; the job's
    `result_ref.strategy_id` is the new version. With an `Idempotency-Key` header, a retried
    request returns the first job instead of calling (and billing) the model again."""
    client = await _client_or_404(db, current, client_id)
    if client.status == "archived":
        raise ProblemException(409, "Conflict", "Restore this client before generating.")
    key = validate_idempotency_key(request.headers.get("Idempotency-Key"))
    request_hash = hashlib.sha256(f"strategy|{client_id}|{body.month}".encode()).hexdigest()
    replay = await replay_or_none(
        db, current.tenant_id, key, job_type=STRATEGY_JOB, request_hash=request_hash
    )
    if replay is not None:
        return _started(replay)
    # Refuse what the worker would refuse, now, instead of after a queued job fails.
    try:
        await preflight(db, tenant_id=current.tenant_id, task="strategy")
    except BudgetExceededError as exc:
        raise ProblemException(402, "Payment Required", str(exc)) from exc
    except UnpricedModelError as exc:
        raise ProblemException(409, "Conflict", str(exc)) from exc
    except NoRouteError as exc:
        raise ProblemException(409, "Conflict", NO_ROUTE_HINT) from exc

    job = await create_job(
        db,
        tenant_id=current.tenant_id,
        job_type=STRATEGY_JOB,
        created_by=current.user.id,
        payload={"client_id": str(client_id), "month": body.month, "request_hash": request_hash},
        idempotency_key=key,
    )
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="strategy.generation_started",
        entity="client",
        entity_id=client_id,
        meta={"month": body.month, "job_id": str(job.id)},
        ip=client_ip(request),
    )
    await db.commit()
    out = _started(job)
    try:
        enqueue_strategy(current.tenant_id, job.id)
    except Exception:
        logger.exception("Could not queue the strategy")
        # A broken queue must not turn a saved job into a 500; the job shows as failed.
        await update_job(
            db, current.tenant_id, job.id, status="failed",
            error="The strategy queue is unavailable. Try again.",
            message="Could not start the strategy",
        )
    return out


def _started(job: Job) -> GenerateStartedOut:
    ref = job.result_ref or {}
    sid = ref.get("strategy_id")
    return GenerateStartedOut(job_id=job.id, strategy_id=UUID(sid) if sid else None)


@router.get("/clients/{client_id}/strategies", response_model=StrategyListOut)
async def list_strategies(
    client_id: UUID,
    current: Annotated[CurrentUser, Depends(get_current_user)],
    db: DB,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
    status: Annotated[str | None, Query(pattern="^(draft|approved|superseded)$")] = None,
) -> StrategyListOut:
    """Newest month first, then newest version. The cursor is the last strategy returned."""
    await _client_or_404(db, current, client_id)
    stmt = (
        select(Strategy)
        .where(Strategy.client_id == client_id, Strategy.tenant_id == current.tenant_id)
        .order_by(Strategy.month.desc(), Strategy.version.desc())
        .limit(limit + 1)
    )
    if status:
        stmt = stmt.where(Strategy.status == status)
    if cursor:
        try:
            _, last_id = decode_cursor(cursor)
        except ValueError as exc:
            raise ProblemException(400, "Bad Request", "Invalid cursor.") from exc
        last = (
            await db.execute(
                select(Strategy.month, Strategy.version).where(
                    Strategy.id == last_id,
                    Strategy.client_id == client_id,
                    Strategy.tenant_id == current.tenant_id,
                )
            )
        ).one_or_none()
        if last is None:
            raise ProblemException(400, "Bad Request", "Invalid cursor.")
        stmt = stmt.where(tuple_(Strategy.month, Strategy.version) < (last.month, last.version))
    rows = list(await db.scalars(stmt))
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
    return StrategyListOut(
        items=[StrategyOut.model_validate(r) for r in page], next_cursor=next_cursor
    )


@router.get("/strategies/{strategy_id}", response_model=StrategyOut)
async def get_strategy(
    strategy_id: UUID, current: Annotated[CurrentUser, Depends(get_current_user)], db: DB
) -> Strategy:
    return await _strategy_or_404(db, current, strategy_id)


class PushedOut(BaseModel):
    created: int
    skipped: int


@router.post("/strategies/{strategy_id}/push-tasks", response_model=PushedOut)
async def push_tasks(
    strategy_id: UUID,
    request: Request,
    current: Annotated[CurrentUser, WRITER],
    db: DB,
) -> PushedOut:
    """FR-STR-05: put the strategy's tasks on the board. Safe to repeat: tasks that already
    have a card are skipped. A superseded version is history and is refused."""
    strategy = await _strategy_or_404(db, current, strategy_id)
    if strategy.status == "superseded":
        raise ProblemException(
            409, "Conflict", "This version was superseded. Push the current version instead."
        )
    pushed = await push_strategy_tasks(db, strategy, current.user.id)
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="strategy.tasks_pushed",
        entity="strategy",
        entity_id=strategy.id,
        meta={"created": pushed.created, "skipped": pushed.skipped},
        ip=client_ip(request),
    )
    await db.commit()
    return PushedOut(created=pushed.created, skipped=pushed.skipped)


@router.post("/strategies/{strategy_id}/approve", response_model=StrategyOut)
async def approve(
    strategy_id: UUID,
    request: Request,
    current: Annotated[CurrentUser, WRITER],
    db: DB,
) -> StrategyOut:
    """Approve a version; the month's previously approved version is superseded.
    Approving the approved version again changes nothing."""
    strategy = await _strategy_or_404(db, current, strategy_id)
    try:
        doc_id = await approve_strategy(
            db, tenant_id=current.tenant_id, user_id=current.user.id, strategy=strategy
        )
        if doc_id is not None:
            log_audit(
                db,
                tenant_id=current.tenant_id,
                actor_id=current.user.id,
                action="strategy.approved",
                entity="strategy",
                entity_id=strategy.id,
                meta={
                    "client_id": str(strategy.client_id),
                    "month": strategy.month,
                    "version": strategy.version,
                },
                ip=client_ip(request),
            )
        await db.flush()
    except IntegrityError as exc:  # the one-approved index caught a race we lost
        await db.rollback()
        raise ProblemException(
            409, "Conflict", "Another version was approved at the same time. Try again."
        ) from exc
    await db.refresh(strategy)
    out = StrategyOut.model_validate(strategy)
    await db.commit()
    if doc_id is not None:
        try:
            enqueue_ingest(current.tenant_id, doc_id)
        except Exception:
            # A broken queue must never fail an approval; the document stays "pending".
            logger.exception("Could not queue strategy indexing")
    return out
