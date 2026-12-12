"""Third-party connections (FR-INT-05, SRS §8). Admins connect and disconnect; admins and managers
list and test. The answer never holds a credential: the list is the provider, its status, a label
and the last reason it failed. Google keeps its own routes (registered first, so
`/integrations/google` is theirs) and appears in the list like any other connection."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.core.errors import ProblemException
from app.core.rate_limit import rate_limit
from app.core.request import client_ip
from app.db.session import get_db
from app.integrations import (
    service,
    trello,  # noqa: F401  (registers Trello as a provider)
)
from app.integrations.service import (
    IntegrationError,
    NotConnected,
    ProviderError,
    UnknownProvider,
)
from app.integrations.wordpress import connected_client
from app.models.google import Integration

router = APIRouter(tags=["integrations"])

DB = Annotated[AsyncSession, Depends(get_db)]
ADMIN = require_role("admin")
WRITER = require_role("admin", "manager")
CALLS = rate_limit("integrations.calls", user=20, tenant=60)  # each one reaches the provider


class IntegrationOut(BaseModel):
    provider: str
    status: str
    label: str | None
    last_error: str | None
    connected_at: datetime

    @classmethod
    def of(cls, row: Integration) -> "IntegrationOut":
        return cls(
            provider=row.provider, status=row.status, label=row.label or row.email,
            last_error=row.last_error, connected_at=row.connected_at,
        )


def _refused(exc: IntegrationError) -> ProblemException:
    if isinstance(exc, UnknownProvider):
        return ProblemException(404, "Not Found", exc.message)
    if isinstance(exc, NotConnected):
        return ProblemException(409, "Conflict", exc.message)
    return ProblemException(422, "Unprocessable Entity", exc.message)


async def _connected_or_404(db: AsyncSession, current: CurrentUser, provider: str) -> Integration:
    if provider not in service.PROVIDERS:
        raise _refused(UnknownProvider())
    row = await service.get(db, current.tenant_id, provider)
    if row is None:
        raise ProblemException(404, "Not Found", "This integration is not connected.")
    return row


@router.get("/integrations", response_model=list[IntegrationOut])
async def list_integrations(
    current: Annotated[CurrentUser, WRITER], db: DB
) -> list[IntegrationOut]:
    rows = await db.scalars(
        select(Integration)
        .where(Integration.tenant_id == current.tenant_id)
        .order_by(Integration.provider)
    )
    return [IntegrationOut.of(r) for r in rows]


class CategoryOut(BaseModel):
    id: int
    name: str


@router.get(
    "/integrations/wordpress/categories", response_model=list[CategoryOut], dependencies=[CALLS]
)
async def wordpress_categories(
    current: Annotated[CurrentUser, WRITER], db: DB
) -> list[CategoryOut]:
    """The categories of the connected WordPress site, for choosing where a post goes."""
    try:
        wordpress = await connected_client(db, current.tenant_id)
        return [CategoryOut(**c) for c in await wordpress.categories()]
    except IntegrationError as exc:
        raise _refused(exc) from None
    except ProviderError as exc:
        raise ProblemException(502, "Bad Gateway", exc.reason) from None


@router.post(
    "/integrations/{provider}", response_model=IntegrationOut, status_code=201,
    dependencies=[CALLS],
)
async def connect_integration(
    provider: str, body: dict[str, Any], request: Request,
    current: Annotated[CurrentUser, ADMIN], db: DB,
) -> IntegrationOut:
    try:
        row = await service.connect(
            db, tenant_id=current.tenant_id, user_id=current.user.id, provider=provider,
            raw=body, ip=client_ip(request),
        )
    except IntegrationError as exc:
        raise _refused(exc) from None
    out = IntegrationOut.of(row)
    await db.commit()
    return out


@router.post(
    "/integrations/{provider}/test", response_model=IntegrationOut, dependencies=[CALLS]
)
async def test_integration(
    provider: str, current: Annotated[CurrentUser, WRITER], db: DB
) -> IntegrationOut:
    row = await _connected_or_404(db, current, provider)
    out = IntegrationOut.of(await service.recheck(db, row))
    await db.commit()
    return out


@router.delete("/integrations/{provider}", status_code=204)
async def disconnect_integration(
    provider: str, request: Request, current: Annotated[CurrentUser, ADMIN], db: DB
) -> Response:
    row = await _connected_or_404(db, current, provider)
    await service.disconnect(db, row, user_id=current.user.id, ip=client_ip(request))
    await db.commit()
    return Response(status_code=204)
