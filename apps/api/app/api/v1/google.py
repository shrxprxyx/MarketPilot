"""Google connection, client links and analytics (FR-AUD-12, 13). Admins connect the agency's
Google account once; admins and managers choose which GA4 property and Search Console site
belong to each client; every role can read the numbers."""
import logging
from datetime import date, datetime
from typing import Annotated, Any
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user, require_role
from app.config import settings
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.rate_limit import rate_limit
from app.core.request import client_ip
from app.db.rls import set_rls_context
from app.db.session import get_db
from app.google import data, oauth, service
from app.models.client import Client
from app.models.google import GoogleLink
from app.models.membership import Membership
from app.rag.audit_docs import refresh_audit_document

logger = logging.getLogger(__name__)
router = APIRouter(tags=["google"])
DB = Annotated[AsyncSession, Depends(get_db)]
ADMIN = require_role("admin")
WRITER = require_role("admin", "manager")
GOOGLE_CALLS = rate_limit("google.calls", user=30, tenant=120)  # each one reaches Google


class StatusOut(BaseModel):
    configured: bool
    connected: bool
    status: str | None
    email: str | None
    connected_at: datetime | None
    last_error: str | None


class LinkIn(BaseModel):
    ga4_property: str | None = Field(default=None, pattern=r"^properties/\d+$")
    ga4_name: str | None = Field(default=None, max_length=300)
    gsc_site: str | None = Field(default=None, min_length=1, max_length=500)


class LinkOut(BaseModel):
    ga4_property: str | None = None
    ga4_name: str | None = None
    gsc_site: str | None = None
    fetched_at: datetime | None = None


async def _client_or_404(db: AsyncSession, current: CurrentUser, client_id: UUID) -> Client:
    client = await db.scalar(
        select(Client).where(Client.id == client_id, Client.tenant_id == current.tenant_id)
    )
    if client is None:
        raise ProblemException(404, "Not Found", "Client not found.")
    return client


async def _link(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> GoogleLink | None:
    link: GoogleLink | None = await db.scalar(
        select(GoogleLink).where(
            GoogleLink.client_id == client_id, GoogleLink.tenant_id == tenant_id
        )
    )
    return link


@router.get("/integrations/google", response_model=StatusOut)
async def google_status(
    current: Annotated[CurrentUser, Depends(get_current_user)], db: DB
) -> StatusOut:
    integration = await service.get_integration(db, current.tenant_id)
    return StatusOut(
        configured=oauth.configured(),
        connected=integration is not None,
        status=integration.status if integration else None,
        email=integration.email if integration else None,
        connected_at=integration.connected_at if integration else None,
        last_error=integration.last_error if integration else None,
    )


@router.get("/integrations/google/authorize", dependencies=[GOOGLE_CALLS])
async def authorize(
    current: Annotated[CurrentUser, ADMIN], db: DB, client_id: UUID | None = None
) -> dict[str, str]:
    """The Google consent URL. `client_id` is where the user lands again afterwards."""
    if not oauth.configured():
        raise ProblemException(
            409, "Conflict",
            "Google is not set up on this server. Add the Google OAuth client to the settings.",
        )
    if client_id is not None:
        await _client_or_404(db, current, client_id)
    state = service.make_state(current.tenant_id, current.user.id, client_id)
    return {"url": oauth.authorize_url(state)}


def _back(client_id: UUID | None, result: str) -> RedirectResponse:
    """Google's redirect ends in the browser, so send it back into the web app."""
    parts = urlsplit(settings.google_redirect_uri)
    path = f"/clients/{client_id}?tab=analytics&" if client_id else "/clients?"
    target = f"{parts.scheme}://{parts.netloc}{path}google={result}"
    return RedirectResponse(target, status_code=303)


@router.get("/integrations/google/callback")
async def callback(
    request: Request,
    db: DB,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Google sends the browser here. There is no login on this request, so the signed state
    (made for an admin, valid for ten minutes) says who is connecting."""
    try:
        tenant_id, user_id, client_id = service.read_state(state or "")
    except ValueError:
        return _back(None, "invalid")
    if error or not code:
        return _back(client_id, "denied")

    await set_rls_context(db, tenant_id=tenant_id, user_id=user_id)
    role = await db.scalar(
        select(Membership.role).where(
            Membership.tenant_id == tenant_id, Membership.user_id == user_id
        )
    )
    if role != "admin":  # their role may have changed since they started
        return _back(client_id, "denied")
    try:
        tokens = await oauth.exchange_code(code)
        if not set(oauth.REQUIRED_SCOPES) <= set(tokens.scope.split()):
            return _back(client_id, "scopes")
        existing = await service.get_integration(db, tenant_id)
        await service.store_connection(
            db, tenant_id=tenant_id, user_id=user_id, tokens=tokens,
            email=await oauth.userinfo_email(tokens.access_token),
            previous_refresh_token=service.refresh_token_of(existing) if existing else None,
        )
        log_audit(
            db, tenant_id=tenant_id, actor_id=user_id, action="google.connected",
            entity="integration", meta={"scopes": tokens.scope}, ip=client_ip(request),
        )
        await db.commit()
    except oauth.GoogleError:
        logger.warning("Google connection failed", exc_info=True)
        await db.rollback()
        return _back(client_id, "failed")
    return _back(client_id, "connected")


@router.delete("/integrations/google", status_code=204)
async def disconnect(
    request: Request, current: Annotated[CurrentUser, ADMIN], db: DB
) -> None:
    integration = await service.get_integration(db, current.tenant_id)
    if integration is None:
        raise ProblemException(404, "Not Found", "Google is not connected.")
    linked = list(await db.scalars(
        select(GoogleLink.client_id).where(GoogleLink.tenant_id == current.tenant_id)
    ))
    await oauth.revoke(service.refresh_token_of(integration))
    await service.remove_connection(db, integration)
    log_audit(
        db, tenant_id=current.tenant_id, actor_id=current.user.id, action="google.disconnected",
        entity="integration", ip=client_ip(request),
    )
    await db.commit()
    for linked_client in linked:  # their Google numbers leave the index
        await refresh_audit_document(db, current.tenant_id, linked_client)


@router.get("/integrations/google/properties", dependencies=[GOOGLE_CALLS])
async def properties(current: Annotated[CurrentUser, WRITER], db: DB) -> dict[str, Any]:
    """What the connected account can see. Each side can fail on its own (for example when an
    API is not enabled in the Google Cloud project), so each reports its own error."""
    integration = await service.get_integration(db, current.tenant_id)
    if integration is None:
        raise ProblemException(409, "Conflict", "Connect Google first.")
    try:
        token = await service.access_token(db, integration)
    except oauth.GoogleError as exc:
        raise ProblemException(409, "Conflict", str(exc)) from exc
    out: dict[str, Any] = {"ga4": [], "gsc": [], "errors": {}}
    for key, fetch in (("ga4", data.list_ga4_properties), ("gsc", data.list_search_console_sites)):
        try:
            out[key] = await fetch(token)
        except oauth.ReconnectNeeded as exc:
            await service.mark_reconnect(db, integration, str(exc))
            raise ProblemException(409, "Conflict", str(exc)) from exc
        except oauth.GoogleError as exc:
            out["errors"][key] = str(exc)
    return out


@router.get("/clients/{client_id}/google/link", response_model=LinkOut)
async def get_link(
    client_id: UUID, current: Annotated[CurrentUser, Depends(get_current_user)], db: DB
) -> LinkOut:
    await _client_or_404(db, current, client_id)
    link = await _link(db, current.tenant_id, client_id)
    return LinkOut.model_validate(link, from_attributes=True) if link else LinkOut()


@router.post("/clients/{client_id}/google/link", response_model=LinkOut)
async def set_link(
    client_id: UUID,
    body: LinkIn,
    request: Request,
    current: Annotated[CurrentUser, WRITER],
    db: DB,
) -> LinkOut:
    """Both empty removes the link. Changing it drops the saved numbers, which belonged to
    the old property or site."""
    await _client_or_404(db, current, client_id)
    if await service.get_integration(db, current.tenant_id) is None:
        raise ProblemException(409, "Conflict", "Connect Google first.")
    link = await _link(db, current.tenant_id, client_id)
    if not body.ga4_property and not body.gsc_site:
        if link is not None:
            await db.delete(link)
            await db.commit()
            await refresh_audit_document(db, current.tenant_id, client_id)
        return LinkOut()
    if link is None:
        link = GoogleLink(tenant_id=current.tenant_id, client_id=client_id)
        db.add(link)
    changed = (link.ga4_property, link.gsc_site) != (body.ga4_property, body.gsc_site)
    link.ga4_property = body.ga4_property
    link.ga4_name = body.ga4_name if body.ga4_property else None
    link.gsc_site = body.gsc_site
    if changed:
        link.metrics, link.fetched_at = None, None
    log_audit(
        db, tenant_id=current.tenant_id, actor_id=current.user.id, action="google.linked",
        entity="client", entity_id=client_id,
        meta={"ga4_property": link.ga4_property, "gsc_site": link.gsc_site},
        ip=client_ip(request),
    )
    await db.commit()
    out = LinkOut.model_validate(link, from_attributes=True)
    if changed:  # numbers of the old property or site leave the index
        await refresh_audit_document(db, current.tenant_id, client_id)
    return out


@router.get("/clients/{client_id}/analytics", dependencies=[GOOGLE_CALLS])
async def analytics(
    client_id: UUID, current: Annotated[CurrentUser, Depends(get_current_user)], db: DB
) -> dict[str, Any]:
    await _client_or_404(db, current, client_id)
    link = await _link(db, current.tenant_id, client_id)
    if link is None:
        raise ProblemException(
            409, "Conflict", "Link a Google Analytics property or a Search Console site first."
        )
    return await service.client_metrics(db, current.tenant_id, link, date.today())

