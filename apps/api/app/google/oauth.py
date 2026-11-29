"""Google OAuth 2.0 for the read-only Analytics and Search Console scopes (FR-AUD-12, 13). Plain
HTTPS calls to Google's endpoints, so there is no Google client library to depend on."""
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import settings

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
SEARCH_CONSOLE_SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
REQUIRED_SCOPES = (ANALYTICS_SCOPE, SEARCH_CONSOLE_SCOPE)
SCOPES = ("openid", "email", *REQUIRED_SCOPES)

# Tests replace this with a mock transport, so nothing touches the network.
TRANSPORT: httpx.AsyncBaseTransport | None = None


class GoogleError(Exception):
    """A Google call failed; the message is safe to show to the user."""


class ReconnectNeeded(GoogleError):
    """Google rejected the stored credentials; the user has to connect again (risk R-03)."""


@dataclass
class Tokens:
    access_token: str
    refresh_token: str | None
    expires_in: int
    scope: str


def http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20.0, transport=TRANSPORT)


def configured() -> bool:
    return bool(
        settings.google_client_id and settings.google_client_secret and settings.google_redirect_uri
    )


def authorize_url(state: str) -> str:
    """`access_type=offline` and `prompt=consent` make Google return a refresh token every
    time, including when the user is reconnecting."""
    return AUTH_URL + "?" + urlencode({
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    })


def error_reason(body: Any) -> str:
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message", ""))[:300]
        if isinstance(error, str):
            return str(body.get("error_description") or error)[:300]
    return ""


async def _token_call(data: dict[str, str]) -> dict[str, Any]:
    payload = {
        "client_id": settings.google_client_id,
        "client_secret": settings.google_client_secret,
        **data,
    }
    try:
        async with http() as client:
            resp = await client.post(TOKEN_URL, data=payload)
    except httpx.HTTPError:
        raise GoogleError("Google could not be reached. Try again in a moment.") from None
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code == 200 and isinstance(body, dict) and body.get("access_token"):
        return body
    if isinstance(body, dict) and body.get("error") == "invalid_grant":
        raise ReconnectNeeded("Google no longer accepts this connection. Connect Google again.")
    raise GoogleError(error_reason(body) or "Google refused the sign-in.")


async def exchange_code(code: str) -> Tokens:
    body = await _token_call({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.google_redirect_uri,
    })
    return Tokens(
        access_token=body["access_token"],
        refresh_token=body.get("refresh_token"),
        expires_in=int(body.get("expires_in", 3600)),
        scope=str(body.get("scope", "")),
    )


async def refresh(refresh_token: str) -> Tokens:
    body = await _token_call({"grant_type": "refresh_token", "refresh_token": refresh_token})
    return Tokens(
        access_token=body["access_token"],
        refresh_token=None,
        expires_in=int(body.get("expires_in", 3600)),
        scope=str(body.get("scope", "")),
    )


async def userinfo_email(access_token: str) -> str | None:
    try:
        async with http() as client:
            resp = await client.get(
                USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"}
            )
        email = resp.json().get("email") if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    return str(email) if email else None


async def revoke(token: str) -> None:
    """Best effort: the connection is removed here whether or not Google answers."""
    try:
        async with http() as client:
            await client.post(REVOKE_URL, data={"token": token})
    except httpx.HTTPError:
        return
