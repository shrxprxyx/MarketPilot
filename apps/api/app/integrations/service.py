"""Connecting, testing and disconnecting a third-party account (FR-INT-05, SRS §11). One service
for every provider except Google, which keeps its own OAuth flow. A provider is a small class with
the shape of its credentials and a `check()` that proves them against the real service; adding one
is one entry in PROVIDERS. Credentials are checked before they are stored, kept only as Fernet
ciphertext, and decrypted in memory for the one call that needs them. Nothing here logs them, and
the audit trail names the provider and the label, never a secret.

The caller owns the transaction: these functions flush and the route commits."""

import json
from datetime import UTC, datetime
from typing import Any, ClassVar, Protocol
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import log_audit
from app.core.crypto import decrypt_secret, encrypt_secret
from app.models.google import CONNECTED, NEEDS_RECONNECT, Integration

MAX_ERROR = 200


class ProviderError(Exception):
    """A provider call that failed, as a short reason a person can act on (never a response body).
    `rejected` is True when the provider refused the credentials, False when it could not be
    reached; only a refusal means the connection needs renewing."""

    def __init__(self, reason: str, *, rejected: bool = True, status: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason[:MAX_ERROR]
        self.rejected = rejected
        self.status = status  # the HTTP status the provider answered with, when it did


class IntegrationError(Exception):
    """A request the service refuses; `message` is safe to show."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotConnected(IntegrationError):
    """The agency has not connected this provider, or its connection needs renewing."""


class UnknownProvider(IntegrationError):
    """No such integration here (Google has its own routes)."""

    def __init__(self) -> None:
        super().__init__("Unknown integration.")


class Provider(Protocol):
    name: ClassVar[str]
    credentials: ClassVar[type[BaseModel]]

    async def check(self, credentials: Any) -> str:
        """Proves the credentials and returns the label to show. Raises ProviderError."""
        ...


# Name to provider. WordPress, Trello and Asana register here; Google is not in it.
PROVIDERS: dict[str, Provider] = {}


def _provider(name: str) -> Provider:
    provider = PROVIDERS.get(name)
    if provider is None:
        raise UnknownProvider
    return provider


def _now() -> datetime:
    return datetime.now(UTC)


def _shape(provider: Provider, raw: dict[str, Any]) -> BaseModel:
    try:
        return provider.credentials.model_validate(raw)
    except ValidationError as exc:
        # The names of the fields that are wrong, never what was typed into them.
        fields = ", ".join(sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]}))
        raise IntegrationError(f"Check these fields: {fields}.") from None


async def get(db: AsyncSession, tenant_id: UUID, provider: str) -> Integration | None:
    row: Integration | None = await db.scalar(
        select(Integration).where(
            Integration.tenant_id == tenant_id, Integration.provider == provider
        )
    )
    return row


def credentials_of(integration: Integration) -> dict[str, Any]:
    """The decrypted credentials, for the one call that needs them. Never logged."""
    credentials: dict[str, Any] = json.loads(decrypt_secret(integration.config_enc))
    return credentials


async def connected_credentials(
    db: AsyncSession, tenant_id: UUID, provider: str, title: str
) -> dict[str, Any]:
    """The agency's stored credentials for `provider`, decrypted for the one call that needs them.
    Raises NotConnected, with a message naming `title`, when there are none to use."""
    row = await get(db, tenant_id, provider)
    if row is None:
        raise NotConnected(f"Connect {title} in the integration settings first.")
    if row.status == NEEDS_RECONNECT:
        raise NotConnected(f"{title} needs to be connected again in the integration settings.")
    return credentials_of(row)


async def connect(
    db: AsyncSession, *, tenant_id: UUID, user_id: UUID, provider: str, raw: dict[str, Any],
    ip: str | None = None,
) -> Integration:
    """Checks the credentials with the provider, then stores them. Bad credentials store nothing.
    Connecting again replaces the old ones."""
    impl = _provider(provider)
    credentials = _shape(impl, raw)
    try:
        label = await impl.check(credentials)
    except ProviderError as exc:
        raise IntegrationError(exc.reason) from None
    row = await get(db, tenant_id, provider)
    if row is None:
        row = Integration(tenant_id=tenant_id, provider=provider, scopes="")
        db.add(row)
    row.label = label
    row.config_enc = encrypt_secret(json.dumps(credentials.model_dump()))
    row.status, row.last_error = CONNECTED, None
    row.connected_by, row.connected_at = user_id, _now()
    await db.flush()
    log_audit(
        db, tenant_id=tenant_id, actor_id=user_id, action="integration.connected",
        entity="integration", entity_id=row.id, meta={"provider": provider, "label": label}, ip=ip,
    )
    return row


async def recheck(db: AsyncSession, integration: Integration) -> Integration:
    """Runs the provider's check again and records the outcome. A refusal marks the connection as
    needing renewal; an outage only records the reason, so a provider's bad hour does not make a
    working connection look broken."""
    impl = _provider(integration.provider)
    try:
        credentials = impl.credentials.model_validate(credentials_of(integration))
        integration.label = await impl.check(credentials)
    except ProviderError as exc:
        integration.last_error = exc.reason
        if exc.rejected:
            integration.status = NEEDS_RECONNECT
    else:
        integration.status, integration.last_error = CONNECTED, None
    await db.flush()
    return integration


async def disconnect(
    db: AsyncSession, integration: Integration, *, user_id: UUID, ip: str | None = None
) -> None:
    """Deletes the row, and with it the ciphertext: there is no soft flag to undo."""
    log_audit(
        db, tenant_id=integration.tenant_id, actor_id=user_id, action="integration.disconnected",
        entity="integration", entity_id=integration.id,
        meta={"provider": integration.provider, "label": integration.label}, ip=ip,
    )
    await db.delete(integration)
    await db.flush()
