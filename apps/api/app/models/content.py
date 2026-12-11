import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin

CONTENT_TYPES = ("blog", "social")
SOCIAL_PLATFORMS = ("linkedin", "facebook", "instagram", "x")
CONTENT_STATUSES = ("draft", "review", "approved", "published")
VARIATION_LABELS = ("A", "B", "C", "D", "E")


class ContentPiece(UUIDMixin, TimestampMixin, Base):
    """FR-CON-01: one blog post or one social post of a client. `sources` is a snapshot of the
    chunks the model was shown (FR-RAG-05), so it outlives deleted documents; cost_usd is NULL
    when no price is known for the model. The text lives in `content_variations`: variation A is
    the base draft. Type, platform and status are validated in code."""

    __tablename__ = "content_pieces"
    __table_args__ = (Index("ix_content_pieces_client_status", "client_id", "status"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    # The calendar item and strategy it was made from; both can go without taking the piece.
    calendar_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("calendar_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id", ondelete="SET NULL"), nullable=True
    )
    type: Mapped[str] = mapped_column(String(10), nullable=False)  # blog | social
    platform: Mapped[str | None] = mapped_column(String(20), nullable=True)  # social only
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default="draft", nullable=False)
    target_keyword: Mapped[str] = mapped_column(String(120), nullable=False)
    outline: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)  # blog only
    seo_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    voice_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # What WordPress answered when the piece was sent there (post id, links, status, warnings).
    publication: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sources: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    model_used: Mapped[str] = mapped_column(String(200), nullable=False)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    # SRS §10.4 grounding post-check: figures in the draft that the input never contained.
    warnings: Mapped[list[Any]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ContentVariation(UUIDMixin, TimestampMixin, Base):
    """FR-CON-04: one version of a piece's text, labelled A to E. A is the base draft, made
    with the piece. `meta` holds what goes with the text (meta description, hashtags, hook,
    tone, call to action)."""

    __tablename__ = "content_variations"
    __table_args__ = (
        UniqueConstraint("content_piece_id", "label", name="uq_content_variation_label"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    content_piece_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("content_pieces.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(1), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )
    is_selected: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), nullable=False
    )
    result_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
