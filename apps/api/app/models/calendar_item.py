import uuid
from datetime import date

from sqlalchemy import Date, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin

CHANNELS = ("blog", "linkedin", "facebook", "instagram", "x", "email")
FUNNEL_STAGES = ("awareness", "consideration", "conversion", "retention")
CALENDAR_STATUSES = ("planned", "drafted", "published")


class CalendarItem(UUIDMixin, TimestampMixin, Base):
    """FR-STR-03: one item of a strategy version's 30-day content calendar. Each version has
    its own items (FR-STR-06). Channel, funnel stage and status are validated in code."""

    __tablename__ = "calendar_items"
    __table_args__ = (
        UniqueConstraint("strategy_id", "position", name="uq_calendar_item_position"),
        # The month view of one client.
        Index("ix_calendar_items_client_date", "client_id", "publish_date"),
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
    publish_date: Mapped[date] = mapped_column(Date, nullable=False)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    format: Mapped[str] = mapped_column(String(60), nullable=False)
    topic: Mapped[str] = mapped_column(String(300), nullable=False)
    target_keyword: Mapped[str] = mapped_column(String(120), nullable=False)
    call_to_action: Mapped[str] = mapped_column(String(300), nullable=False)
    funnel_stage: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default="planned", nullable=False)
