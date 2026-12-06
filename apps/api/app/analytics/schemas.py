from uuid import UUID

from pydantic import BaseModel


class WorkloadOut(BaseModel):
    cards: int
    hours: float
    todo: int
    doing: int
    review: int


class MemberRowOut(BaseModel):
    """One assignee; `user_id` None is the row for unassigned cards."""

    user_id: UUID | None
    email: str | None
    completed: int
    on_time_rate: float | None
    median_cycle_hours: float | None
    p90_cycle_hours: float | None
    workload: WorkloadOut


class ClientRowOut(BaseModel):
    client_id: UUID
    name: str
    completed: int
    open: int
    workload: WorkloadOut


class TeamAnalyticsOut(BaseModel):
    members: list[MemberRowOut]
    clients: list[ClientRowOut]
    timezone: str
