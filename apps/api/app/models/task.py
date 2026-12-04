import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin

TASK_STATUSES = ("todo", "doing", "review", "done")


class Task(UUIDMixin, TimestampMixin, Base):
    """FR-COL-01: one card on the Kanban board. A card either was pushed from a strategy task
    (FR-STR-05, `strategy_task_id`) or was made by hand. `position` orders a column and is
    only ever set by the server; `version` is the optimistic-lock counter (decision D1).
    Status and priority are validated in code, like the strategy tables."""

    __tablename__ = "tasks"
    __table_args__ = (
        # The board: one column, in order.
        Index("ix_tasks_tenant_status_position", "tenant_id", "status", "position"),
        Index("ix_tasks_tenant_assignee", "tenant_id", "assignee_id"),
        Index("ix_tasks_client_status", "client_id", "status"),
        Index("ix_tasks_strategy", "strategy_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    # Both links to the strategy side are nullable and SET NULL, so deleting either side
    # never blocks the other. One card per generated task: the unique column allows many NULLs.
    strategy_task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("strategy_tasks.id", ondelete="SET NULL"),
        unique=True,
        nullable=True,
    )
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, server_default="", nullable=False)
    status: Mapped[str] = mapped_column(String(10), server_default="todo", nullable=False)
    priority: Mapped[str] = mapped_column(String(2), server_default="p3", nullable=False)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    effort_hours: Mapped[Decimal | None] = mapped_column(Numeric(5, 1), nullable=True)
    position: Mapped[float] = mapped_column(Float, nullable=False)
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
