"""FR-COL-04: team performance for a period. Admins and managers see everyone; a member sees
only their own row, so the page is not a leaderboard (Part 3)."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import metrics, progress
from app.analytics.schemas import (
    BurndownPointOut,
    ClientRowOut,
    MemberRowOut,
    ProgressOut,
    TeamAnalyticsOut,
    WorkloadOut,
)
from app.auth.dependencies import CurrentUser, get_current_user
from app.core.errors import ProblemException
from app.db.session import get_db
from app.models.client import Client
from app.models.strategy import Strategy
from app.models.task import Task
from app.models.user import User

router = APIRouter(prefix="/analytics", tags=["analytics"])

DB = Annotated[AsyncSession, Depends(get_db)]
MAX_PERIOD_DAYS = 366
_EMPTY = metrics.Workload(cards=0, hours=0.0, by_status=dict.fromkeys(metrics.OPEN_STATUSES, 0))


def _workload_out(w: metrics.Workload) -> WorkloadOut:
    return WorkloadOut(cards=w.cards, hours=w.hours, **w.by_status)


@router.get("/team", response_model=TeamAnalyticsOut)
async def team_analytics(
    current: Annotated[CurrentUser, Depends(get_current_user)],
    db: DB,
    from_: Annotated[date | None, Query(alias="from")] = None,
    to: date | None = None,
    client_id: UUID | None = None,
) -> TeamAnalyticsOut:
    today = datetime.now(UTC).date()
    start = from_ or today.replace(day=1)
    end = to or today
    if end < start:
        raise ProblemException(422, "Invalid period", "`to` must not be before `from`.")
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise ProblemException(
            422, "Invalid period", f"A period is at most {MAX_PERIOD_DAYS} days."
        )
    since = datetime.combine(start, time.min, tzinfo=UTC)
    until = datetime.combine(end + timedelta(days=1), time.min, tzinfo=UTC)

    scope = []
    if client_id:
        scope.append(Task.client_id == client_id)
    if current.role == "member":
        scope.append(Task.assignee_id == current.user.id)

    done_rows = await db.execute(
        select(Task.assignee_id, Task.client_id, Task.started_at, Task.completed_at, Task.due_date)
        .where(Task.completed_at >= since, Task.completed_at < until, *scope)
    )
    done = [metrics.DoneCard(*row) for row in done_rows.all()]
    open_rows = await db.execute(
        select(Task.assignee_id, Task.client_id, Task.status, Task.effort_hours)
        .where(Task.status != "done", *scope)
    )
    open_cards = [metrics.OpenCard(*row) for row in open_rows.all()]

    perf = metrics.performance_by_assignee(done)
    member_load = metrics.workload_by(open_cards, "assignee_id")
    client_load = metrics.workload_by(open_cards, "client_id")
    client_done = metrics.completed_by_client(done)

    user_ids = {k for k in perf.keys() | member_load.keys() if k is not None}
    emails: dict[UUID | None, str] = {}
    if user_ids:
        found = await db.execute(select(User.id, User.email).where(User.id.in_(user_ids)))
        emails = {uid: email for uid, email in found.all()}
    names: dict[UUID | None, str] = {}
    client_ids = {k for k in client_done.keys() | client_load.keys() if k is not None}
    if client_ids:
        found = await db.execute(select(Client.id, Client.name).where(Client.id.in_(client_ids)))
        names = {cid: name for cid, name in found.all()}

    members = []
    for uid in perf.keys() | member_load.keys():
        p = perf.get(uid, metrics.performance([]))
        members.append(MemberRowOut(
            user_id=uid,
            email=emails.get(uid),
            completed=p.completed,
            on_time_rate=p.on_time_rate,
            median_cycle_hours=p.median_cycle_hours,
            p90_cycle_hours=p.p90_cycle_hours,
            workload=_workload_out(member_load.get(uid, _EMPTY)),
        ))
    members.sort(key=lambda m: (-m.completed, m.email or "￿"))

    clients = []
    for cid in client_done.keys() | client_load.keys():
        load = client_load.get(cid, _EMPTY)
        clients.append(ClientRowOut(
            client_id=cid, name=names.get(cid, ""), completed=client_done.get(cid, 0),
            open=load.cards, workload=_workload_out(load),
        ))
    clients.sort(key=lambda c: (-c.completed, c.name))
    return TeamAnalyticsOut(members=members, clients=clients, timezone="UTC")


@router.get("/progress", response_model=ProgressOut)
async def progress_analytics(
    current: Annotated[CurrentUser, Depends(get_current_user)],
    db: DB,
    client_id: UUID,
    month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")],
) -> ProgressOut:
    """FR-COL-05. The approved strategy for the month; a draft only if it has pushed cards."""
    found = await db.execute(
        select(Strategy)
        .where(
            Strategy.client_id == client_id,
            Strategy.month == month,
            Strategy.status.in_(("approved", "draft")),
        )
        .order_by(case((Strategy.status == "approved", 0), else_=1), Strategy.created_at.desc())
    )
    strategies = list(found.scalars())
    strategy = next((s for s in strategies if s.status == "approved"), None)
    cards: list[progress.StrategyCard] = []
    if strategies:
        rows = (await db.execute(
            select(Task.strategy_id, Task.status, Task.effort_hours, Task.created_at,
                   Task.completed_at)
            .where(Task.strategy_id.in_([s.id for s in strategies]))
        )).all()
        if strategy is None:
            with_cards = {r[0] for r in rows}
            strategy = next((s for s in strategies if s.id in with_cards), None)
        cards = [progress.StrategyCard(*r[1:]) for r in rows if strategy and r[0] == strategy.id]
    if strategy is None:
        raise ProblemException(404, "Not found", "No strategy with cards for that month.")
    by_status = dict.fromkeys(("todo", "doing", "review", "done"), 0)
    for card in cards:
        by_status[card.status] += 1
    done = progress.completion(cards)
    return ProgressOut(
        client_id=client_id, month=month, strategy_id=strategy.id,
        strategy_status=strategy.status, cards=len(cards), by_status=by_status,
        completion_percent=done.percent, completion_hours_percent=done.hours_percent,
        burndown=[BurndownPointOut(**vars(p)) for p in progress.burndown(cards, month)],
    )
