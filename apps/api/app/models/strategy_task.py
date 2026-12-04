import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin

PRIORITIES = ("p1", "p2", "p3", "p4")
TASK_ROLES = ("admin", "manager", "member")


class StrategyTask(UUIDMixin, TimestampMixin, Base):
    """FR-STR-02: one task of a strategy version. Each version has its own rows, so
    regenerating never alters an older version's tasks (FR-STR-06). `depends_on` lists the
    `position` of earlier sibling tasks: ids do not exist before the insert, and positions
    resolve to ids on read. Priority and role are validated in code."""

    __tablename__ = "strategy_tasks"
    __table_args__ = (
        UniqueConstraint("strategy_id", "position", name="uq_strategy_task_position"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    strategy_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[str] = mapped_column(String(2), nullable=False)  # p1 (highest) to p4
    effort_hours: Mapped[Decimal] = mapped_column(Numeric(5, 1), nullable=False)
    suggested_role: Mapped[str] = mapped_column(String(20), nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    depends_on: Mapped[list[Any]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), nullable=False
    )
    # FR-STR-05: the board card made from this task, once it was pushed. `use_alter` because
    # tasks.strategy_task_id points back here.
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL", use_alter=True, name="fk_strategy_tasks_task"),
        nullable=True,
    )
