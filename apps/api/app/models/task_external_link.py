import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin

LINK_PROVIDERS = ("trello", "asana")


class TaskExternalLink(UUIDMixin, TimestampMixin, Base):
    """FR-INT-02, FR-INT-03: where a card was pushed. A card goes to a provider once, so a second
    push finds this row and reports it instead of making another card. One-way: nothing here is
    read back from the provider. The provider is validated in code, like the other tables."""

    __tablename__ = "task_external_links"
    __table_args__ = (UniqueConstraint("task_id", "provider", name="uq_task_external_links"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(10), nullable=False)
    external_id: Mapped[str] = mapped_column(String(100), nullable=False)
    external_url: Mapped[str] = mapped_column(Text, nullable=False)
    target: Mapped[str] = mapped_column(String(100), nullable=False)  # list or project id
    pushed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    pushed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
