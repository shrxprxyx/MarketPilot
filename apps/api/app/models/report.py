import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin

REPORT_STATUSES = ("queued", "building", "ready", "failed")


class Report(UUIDMixin, TimestampMixin, Base):
    """FR-REP-01: one monthly report for a client. `data` is the snapshot the build job
    writes once and nothing recomputes (Part 4), so a report opened later shows what was
    true when it was made. Regenerating a month makes a new row; old rows stay as history.
    The status is validated in code, like the other job-backed tables."""

    __tablename__ = "reports"
    __table_args__ = (
        Index("ix_reports_client_created", "client_id", "created_at"),
        Index("ix_reports_share_token_hash", "share_token_hash", unique=True),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    # A calendar month: the first and last day. The month before it is derived, not stored.
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(10), server_default="queued", nullable=False)
    sections: Mapped[list[str]] = mapped_column(ARRAY(String(30)), nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Part 5. `insights` is the grounded AI text. `pdf` is deferred: up to 5 MB, so no ordinary
    # report query loads it; only the download selects it. The share link keeps only the SHA-256
    # of its token (shown once); clearing the hash and expiry revokes it.
    insights: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    pdf: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    pdf_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    share_token_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    share_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    shared_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
