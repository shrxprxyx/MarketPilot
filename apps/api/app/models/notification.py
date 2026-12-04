import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin

NOTIFICATION_TYPES = ("task_assigned", "mentioned", "task_due", "comment_on_my_task")


class Notification(UUIDMixin, TimestampMixin, Base):
    """FR-COL-02: one in-app notice for one user. The tenant policy keeps workspaces apart;
    keeping one user's notices from another is the service's `user_id` filter. `notice_date`
    is set only on the daily due notice, so a rerun of that task cannot repeat it."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_read_created", "user_id", "read_at", text("created_at DESC")),
        Index(
            "uq_notifications_daily",
            "user_id",
            "type",
            "task_id",
            "notice_date",
            unique=True,
            postgresql_where=text("notice_date IS NOT NULL"),
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(24), nullable=False)
    body: Mapped[str] = mapped_column(String(500), nullable=False)
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    notice_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
