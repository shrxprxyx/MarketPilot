from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.strategy.schemas import Priority

TaskStatus = Literal["todo", "doing", "review", "done"]


class TaskLinkOut(BaseModel):
    """Where a card was sent in another tool (FR-INT-02, FR-INT-03)."""

    model_config = ConfigDict(from_attributes=True)

    provider: Literal["trello", "asana"]
    external_url: str


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    client_id: UUID
    strategy_id: UUID | None
    strategy_task_id: UUID | None
    title: str
    description: str
    status: TaskStatus
    priority: Priority
    assignee_id: UUID | None
    due_date: date | None
    effort_hours: float | None
    position: float
    version: int
    started_at: datetime | None
    completed_at: datetime | None
    created_by: UUID | None
    created_at: datetime
    updated_at: datetime
    links: list[TaskLinkOut] = Field(default_factory=list)


class AssigneeOut(BaseModel):
    user_id: UUID
    email: str
    role: str


class AssigneeListOut(BaseModel):
    items: list[AssigneeOut]


class TaskListOut(BaseModel):
    items: list[TaskOut]
    next_cursor: str | None


class TaskIn(BaseModel):
    client_id: UUID
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=5000)
    status: TaskStatus = "todo"
    priority: Priority = "p3"
    assignee_id: UUID | None = None
    due_date: date | None = None
    effort_hours: float | None = Field(default=None, ge=0, le=999)


class TaskPatch(BaseModel):
    """`version` is the one the caller read (decision D1). `after_id` is the card this one was
    dropped under, or null for the top of the column; the caller never sends a raw position."""

    version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=5000)
    status: TaskStatus | None = None
    priority: Priority | None = None
    assignee_id: UUID | None = None
    due_date: date | None = None
    effort_hours: float | None = Field(default=None, ge=0, le=999)
    client_id: UUID | None = None
    after_id: UUID | None = None
