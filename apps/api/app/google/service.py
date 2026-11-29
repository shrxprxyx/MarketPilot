"""Stores the agency's Google connection and uses it (FR-AUD-12, 13): signed OAuth state,
encrypted tokens, refreshing an expired access token, noticing a rejected refresh token, and
the last successful metrics kept for when Google cannot be reached."""
import json
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import jwt
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.crypto import decrypt_secret, encrypt_secret
from app.google import data
from app.google.oauth import GoogleError, ReconnectNeeded, Tokens, refresh
from app.models.google import CONNECTED, GOOGLE, NEEDS_RECONNECT, GoogleLink, Integration
from app.rag.audit_docs import refresh_audit_document

STATE_SECONDS = 600
EXPIRY_MARGIN = timedelta(seconds=60)
INDEX_REFRESH_AFTER = timedelta(hours=6)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- OAuth state: a short-lived signed token, because Google's redirect carries no login -------


def _state_key() -> str:
    return f"{settings.jwt_secret}:google-oauth-state"  # never valid as a login token


def make_state(tenant_id: UUID, user_id: UUID, client_id: UUID | None) -> str:
    claims = {
        "tid": str(tenant_id), "uid": str(user_id),
        "cid": str(client_id) if client_id else None,
        "exp": _now() + timedelta(seconds=STATE_SECONDS),
    }
    return jwt.encode(claims, _state_key(), algorithm="HS256")


def read_state(token: str) -> tuple[UUID, UUID, UUID | None]:
    """Raises ValueError when the state is forged, expired or malformed."""
    try:
        claims = jwt.decode(token, _state_key(), algorithms=["HS256"])
        cid = claims.get("cid")
        return UUID(claims["tid"]), UUID(claims["uid"]), UUID(cid) if cid else None
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise ValueError("invalid state") from None


# --- the stored connection ---------------------------------------------------------------------


async def get_integration(db: AsyncSession, tenant_id: UUID) -> Integration | None:
    row: Integration | None = await db.scalar(
        select(Integration).where(
            Integration.tenant_id == tenant_id, Integration.provider == GOOGLE
        )
    )
    return row


def _config(integration: Integration) -> dict[str, Any]:
    config: dict[str, Any] = json.loads(decrypt_secret(integration.config_enc))
    return config


def _seal(config: dict[str, Any]) -> str:
    return encrypt_secret(json.dumps(config))


async def store_connection(
    db: AsyncSession, *, tenant_id: UUID, user_id: UUID, tokens: Tokens, email: str | None,
    previous_refresh_token: str | None = None,
) -> Integration:
    """Connects or reconnects. Google returns a refresh token on every consent; if it ever does
    not, the one already stored is kept."""
    refresh_token = tokens.refresh_token or previous_refresh_token
    if not refresh_token:
        raise GoogleError("Google did not return a refresh token. Connect again.")
    config = {
        "access_token": tokens.access_token,
        "refresh_token": refresh_token,
        "expires_at": (_now() + timedelta(seconds=tokens.expires_in)).isoformat(),
    }
    integration = await get_integration(db, tenant_id)
    if integration is None:
        integration = Integration(tenant_id=tenant_id, provider=GOOGLE)
        db.add(integration)
    integration.email = email
    integration.scopes = tokens.scope
    integration.config_enc = _seal(config)
    integration.status = CONNECTED
    integration.last_error = None
    integration.connected_by = user_id
    integration.connected_at = _now()
    await db.flush()
    return integration


def refresh_token_of(integration: Integration) -> str:
    return str(_config(integration)["refresh_token"])


async def mark_reconnect(db: AsyncSession, integration: Integration, message: str) -> None:
    integration.status, integration.last_error = NEEDS_RECONNECT, message
    await db.commit()


async def access_token(db: AsyncSession, integration: Integration) -> str:
    """A valid access token, refreshing it when it is about to expire. A refresh token that
    Google rejects marks the connection as needing to be renewed (risk R-03)."""
    if integration.status == NEEDS_RECONNECT:
        raise ReconnectNeeded(integration.last_error or "Connect Google again.")
    config = _config(integration)
    if datetime.fromisoformat(config["expires_at"]) - _now() > EXPIRY_MARGIN:
        return str(config["access_token"])
    try:
        tokens = await refresh(config["refresh_token"])
    except ReconnectNeeded as exc:
        await mark_reconnect(db, integration, str(exc))
        raise
    config["access_token"] = tokens.access_token
    config["expires_at"] = (_now() + timedelta(seconds=tokens.expires_in)).isoformat()
    integration.config_enc = _seal(config)
    await db.commit()
    return tokens.access_token


async def remove_connection(db: AsyncSession, integration: Integration) -> None:
    """The links go with it: their properties belong to the account that was removed."""
    await db.execute(delete(GoogleLink).where(GoogleLink.tenant_id == integration.tenant_id))
    await db.delete(integration)


# --- metrics for one client --------------------------------------------------------------------


async def client_metrics(
    db: AsyncSession, tenant_id: UUID, link: GoogleLink, today: date
) -> dict[str, Any]:
    """Fresh numbers where Google answers; otherwise the last successful ones, with the reason
    in `errors` per source so the page can say they are old."""
    cached = link.metrics or {}
    wanted = [(k, v) for k, v in (("ga4", link.ga4_property), ("gsc", link.gsc_site)) if v]
    out: dict[str, Any] = {k: cached.get(k) if v else None
                           for k, v in (("ga4", link.ga4_property), ("gsc", link.gsc_site))}
    errors: dict[str, str] = {}
    fresh: set[str] = set()

    integration = await get_integration(db, tenant_id)
    if integration is None:
        errors = {k: "Google is not connected." for k, _ in wanted}
    else:
        try:
            token = await access_token(db, integration)
        except GoogleError as exc:
            errors = {k: str(exc) for k, _ in wanted}
        else:
            for key, value in wanted:
                try:
                    out[key] = await (
                        data.ga4_metrics(token, value) if key == "ga4"
                        else data.search_console_metrics(token, value, today)
                    )
                    fresh.add(key)
                except ReconnectNeeded as exc:
                    await mark_reconnect(db, integration, str(exc))
                    errors.update({k: str(exc) for k, _ in wanted if k not in fresh})
                    break
                except GoogleError as exc:
                    errors[key] = str(exc)

    if fresh:
        previous = link.fetched_at
        link.metrics = {"ga4": out["ga4"], "gsc": out["gsc"]}
        link.fetched_at = _now()
        await db.commit()
        # The index only needs numbers a few hours old, so viewing the page does not re-embed
        # the summary every time.
        if previous is None or _now() - previous > INDEX_REFRESH_AFTER:
            await refresh_audit_document(db, tenant_id, link.client_id)
    return {
        **out,
        "errors": errors,
        "fetched_at": link.fetched_at.isoformat() if link.fetched_at else None,
    }
