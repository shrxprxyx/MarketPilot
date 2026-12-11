import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDMixin

GOOGLE = "google"
CONNECTED = "connected"
NEEDS_RECONNECT = "needs_reconnect"


class Integration(UUIDMixin, TimestampMixin, Base):
    """A third-party account the agency connected (FR-AUD-12, 13, FR-INT-01 to 05). `config_enc`
    is the Fernet-encrypted JSON of its credentials; it is never returned by the API or written to
    logs. `status` is "needs_reconnect" once the provider rejects them (risk R-03). The provider
    is validated in code (Google by its own flow, the rest by app.integrations)."""

    __tablename__ = "integrations"
    __table_args__ = (UniqueConstraint("tenant_id", "provider"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    # What a list shows for a connection without opening its secrets (the site host for
    # WordPress, the account name for Trello). Google keeps using `email`.
    label: Mapped[str | None] = mapped_column(String(320), nullable=True)
    scopes: Mapped[str] = mapped_column(String(1000), nullable=False)  # space-separated
    config_enc: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default=CONNECTED, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    connected_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GoogleLink(UUIDMixin, TimestampMixin, Base):
    """Which GA4 property and Search Console site belong to a client. `metrics` is the last
    successful pull, kept so the page still has numbers when Google is unreachable or the
    connection needs renewing."""

    __tablename__ = "google_links"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"),
        nullable=False, unique=True,
    )
    ga4_property: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ga4_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    gsc_site: Mapped[str | None] = mapped_column(String(500), nullable=True)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
