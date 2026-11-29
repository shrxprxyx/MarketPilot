"""Google connection, client links and analytics (FR-AUD-12, 13). Google is a mock transport, so
nothing touches the network: what is checked is what we send, what we store and what we show."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.config import settings
from app.core.crypto import decrypt_secret, encrypt_secret
from app.db.rls import set_rls_context
from app.google import oauth, service
from app.main import app
from app.models.document import Document
from app.models.google import GoogleLink, Integration
from app.models.membership import Membership
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "ggl-admin@example.com", "password": "gglspass12345", "tenant_name": "Ggl Co"}
_OTHER = {"email": "ggl-other@example.com", "password": "gglother12345", "tenant_name": "Ggl Two"}
REDIRECT = "http://localhost:3000/api/integrations/google/callback"
ALL_SCOPES = " ".join(oauth.SCOPES)


class FakeGoogle:
    """Answers the Google endpoints the app uses, and records every request."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.scope = ALL_SCOPES
        self.send_refresh_token = True
        self.refresh_rejected = False
        self.exchange_fails = False
        self.ga_error: int | None = None
        self.admin_error: int | None = None
        self.token_n = 0
        self.down = False
        self.userinfo_fails = False

    def form(self, request: httpx.Request) -> dict[str, str]:
        return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.down:
            raise httpx.ConnectError("no route to Google", request=request)
        url = str(request.url)
        if url.startswith(oauth.TOKEN_URL):
            return self.token(request)
        if url.startswith(oauth.USERINFO_URL):
            if self.userinfo_fails:
                return httpx.Response(500, text="oops")
            return httpx.Response(200, json={"email": "agency@gmail.com"})
        if url.startswith(oauth.REVOKE_URL):
            return httpx.Response(200)
        if url.startswith("https://analyticsadmin.googleapis.com"):
            if self.admin_error:
                return httpx.Response(self.admin_error, json={"error": {
                    "message": "Google Analytics Admin API has not been used in project 1."}})
            return httpx.Response(200, json={"accountSummaries": [{
                "displayName": "Acme Account",
                "propertySummaries": [{"property": "properties/123", "displayName": "Acme site"}],
            }]})
        if url.startswith("https://www.googleapis.com/webmasters/v3/sites?") or url.endswith(
            "/webmasters/v3/sites"
        ):
            return httpx.Response(200, json={"siteEntry": [
                {"siteUrl": "https://acme.test/", "permissionLevel": "siteOwner"},
                {"siteUrl": "https://other.test/", "permissionLevel": "siteUnverifiedUser"},
            ]})
        if "analyticsdata.googleapis.com" in url:
            return self.ga4(request)
        if "searchAnalytics/query" in url:
            return self.gsc(request)
        return httpx.Response(404)

    def token(self, request: httpx.Request) -> httpx.Response:
        form = self.form(request)
        self.token_n += 1
        if form["grant_type"] == "authorization_code":
            if self.exchange_fails:
                return httpx.Response(400, json={"error": "invalid_request",
                                                 "error_description": "Bad code"})
            body: dict[str, Any] = {
                "access_token": f"at{self.token_n}", "expires_in": 3600, "scope": self.scope,
            }
            if self.send_refresh_token:
                body["refresh_token"] = "rt-secret-1"
            return httpx.Response(200, json=body)
        if self.refresh_rejected:
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(200, json={"access_token": f"at{self.token_n}", "expires_in": 3600})

    def ga4(self, request: httpx.Request) -> httpx.Response:
        if self.ga_error:
            return httpx.Response(self.ga_error, json={"error": {"message": "boom"}})
        return httpx.Response(200, json={"reports": [
            {"rows": [{"metricValues": [{"value": "1200"}, {"value": "900"}, {"value": "30"}]}]},
            {"rows": [
                {"dimensionValues": [{"value": "Organic Search"}],
                 "metricValues": [{"value": "700"}]},
                {"dimensionValues": [{"value": "Direct"}], "metricValues": [{"value": "300"}]},
            ]},
            {"rows": [{"dimensionValues": [{"value": "/"}], "metricValues": [{"value": "500"}]}]},
        ]})

    def gsc(self, request: httpx.Request) -> httpx.Response:
        dims = json.loads(request.content).get("dimensions")
        row = {"clicks": 120, "impressions": 4000, "ctr": 0.03, "position": 8.46}
        if dims is None:
            return httpx.Response(200, json={"rows": [row]})
        key = "solar panels" if dims == ["query"] else "https://acme.test/"
        return httpx.Response(200, json={"rows": [{"keys": [key], **row}]})


google = FakeGoogle()


@pytest.fixture(autouse=True)
def _fake_google(monkeypatch: pytest.MonkeyPatch) -> FakeGoogle:
    global google
    google = FakeGoogle()
    monkeypatch.setattr(oauth, "TRANSPORT", httpx.MockTransport(google))
    monkeypatch.setattr(settings, "google_client_id", "client-id-123")
    monkeypatch.setattr(settings, "google_client_secret", "client-secret-xyz")
    monkeypatch.setattr(settings, "google_redirect_uri", REDIRECT)
    return google


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(creds: dict[str, str]) -> str:
    client.post("/api/v1/auth/register", json=creds)
    r = client.post(
        "/api/v1/auth/login", json={"email": creds["email"], "password": creds["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


async def _role_token(tenant_id: UUID, role: str) -> str:
    async with db_engine.AsyncSessionLocal() as session:
        user = User(
            email=f"ggl-{role}@example.com", hashed_password=hash_password("x-irrelevant-1")
        )
        session.add(user)
        await session.flush()
        await set_rls_context(session, tenant_id=tenant_id, user_id=user.id)
        session.add(Membership(user_id=user.id, tenant_id=tenant_id, role=role))
        await session.commit()
        return create_access_token(user.id, tenant_id, role)


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await session.execute(text("DELETE FROM tenants WHERE slug IN ('ggl-co', 'ggl-two')"))
            await session.execute(
                text(
                    "DELETE FROM users WHERE email IN ('ggl-admin@example.com', "
                    "'ggl-other@example.com', 'ggl-manager@example.com', 'ggl-member@example.com')"
                )
            )
            await session.commit()

    asyncio.run(_delete())
    yield  # type: ignore[misc]
    asyncio.run(_delete())


@pytest.fixture(scope="module")
def admin_token() -> str:
    return _register(_ADMIN)


@pytest.fixture(scope="module")
def other_token() -> str:
    return _register(_OTHER)


@pytest.fixture(scope="module")
def tenant_id(admin_token: str) -> UUID:
    return UUID(client.get("/api/v1/me", headers=_auth(admin_token)).json()["tenant_id"])


@pytest.fixture(scope="module")
def manager_token(tenant_id: UUID) -> str:
    return asyncio.run(_role_token(tenant_id, "manager"))


@pytest.fixture(scope="module")
def member_token(tenant_id: UUID) -> str:
    return asyncio.run(_role_token(tenant_id, "member"))


@pytest.fixture
def cid(admin_token: str) -> str:
    r = client.post("/api/v1/clients", json={"name": "Acme"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


@pytest.fixture(autouse=True)
def _disconnected(admin_token: str, tenant_id: UUID) -> None:
    """Every test starts with Google not connected for the tenant."""
    client.delete("/api/v1/integrations/google", headers=_auth(admin_token))


def _state(admin_token: str, client_id: str | None = None) -> str:
    params = {"client_id": client_id} if client_id else {}
    r = client.get(
        "/api/v1/integrations/google/authorize", params=params, headers=_auth(admin_token)
    )
    assert r.status_code == 200, r.text
    return parse_qs(urlsplit(r.json()["url"]).query)["state"][0]


def _callback(**params: str) -> httpx.Response:
    return client.get(
        "/api/v1/integrations/google/callback", params=params, follow_redirects=False
    )


def _connect(admin_token: str, client_id: str | None = None) -> None:
    r = _callback(code="abc", state=_state(admin_token, client_id))
    assert r.status_code == 303 and r.headers["location"].endswith("google=connected"), r.headers


def _status(token: str) -> dict[str, Any]:
    return dict(client.get("/api/v1/integrations/google", headers=_auth(token)).json())


async def _tamper(tenant_id: UUID, **changes: Any) -> None:
    """Edit the stored (encrypted) tokens, for example to make the access token expire."""
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        row = await session.scalar(select(Integration).where(Integration.tenant_id == tenant_id))
        assert row is not None
        config = json.loads(decrypt_secret(row.config_enc))
        config.update(changes)
        row.config_enc = encrypt_secret(json.dumps(config))
        await session.commit()


def _link(token: str, client_id: str, **body: Any) -> Any:
    return client.post(
        f"/api/v1/clients/{client_id}/google/link", json=body, headers=_auth(token)
    )


# ---------- connecting ----------


def test_without_a_google_client_it_says_so_and_does_not_start(
    admin_token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "google_client_id", "")
    assert _status(admin_token)["configured"] is False
    r = client.get("/api/v1/integrations/google/authorize", headers=_auth(admin_token))
    assert r.status_code == 409 and "not set up" in r.json()["detail"]


def test_the_consent_url_asks_for_read_only_access_and_a_refresh_token(
    admin_token: str, cid: str
) -> None:
    r = client.get(
        "/api/v1/integrations/google/authorize", params={"client_id": cid},
        headers=_auth(admin_token),
    )
    query = parse_qs(urlsplit(r.json()["url"]).query)
    assert r.json()["url"].startswith(oauth.AUTH_URL)
    assert query["client_id"] == ["client-id-123"] and query["redirect_uri"] == [REDIRECT]
    assert query["access_type"] == ["offline"] and query["prompt"] == ["consent"]
    scopes = query["scope"][0].split()
    assert oauth.ANALYTICS_SCOPE in scopes and oauth.SEARCH_CONSOLE_SCOPE in scopes
    assert all("readonly" in s or s in ("openid", "email") for s in scopes)  # nothing writable
    assert "client-secret-xyz" not in r.text


def test_only_admins_connect_and_unknown_clients_are_refused(
    admin_token: str, manager_token: str, member_token: str
) -> None:
    url = "/api/v1/integrations/google/authorize"
    assert client.get(url, headers=_auth(manager_token)).status_code == 403
    assert client.get(url, headers=_auth(member_token)).status_code == 403
    missing = client.get(
        url, params={"client_id": "00000000-0000-0000-0000-000000000000"},
        headers=_auth(admin_token),
    )
    assert missing.status_code == 404


def test_a_successful_callback_connects_and_stores_the_tokens_encrypted(
    admin_token: str, cid: str, tenant_id: UUID
) -> None:
    r = _callback(code="abc", state=_state(admin_token, cid))
    assert r.status_code == 303
    assert r.headers["location"] == (
        f"http://localhost:3000/clients/{cid}?tab=analytics&google=connected"
    )
    status = _status(admin_token)
    assert status["connected"] and status["status"] == "connected"
    assert status["email"] == "agency@gmail.com" and status["last_error"] is None
    assert "rt-secret-1" not in json.dumps(status)  # tokens are never returned

    exchange = [c for c in google.calls if str(c.url).startswith(oauth.TOKEN_URL)][0]
    form = google.form(exchange)
    assert form["code"] == "abc" and form["redirect_uri"] == REDIRECT
    assert form["client_secret"] == "client-secret-xyz"

    async def stored() -> Integration:
        async with db_engine.AsyncSessionLocal() as session:
            await set_rls_context(session, tenant_id=tenant_id)
            row = await session.scalar(
                select(Integration).where(Integration.tenant_id == tenant_id)
            )
            assert row is not None
            return row

    row = asyncio.run(stored())
    assert "rt-secret-1" not in row.config_enc and "at1" not in row.config_enc
    assert json.loads(decrypt_secret(row.config_enc))["refresh_token"] == "rt-secret-1"


@pytest.mark.parametrize(
    ("setup", "result"),
    [
        ("bad_state", "invalid"),
        ("denied", "denied"),
        ("missing_scope", "scopes"),
        ("exchange_fails", "failed"),
        ("no_refresh_token", "failed"),
    ],
)
def test_a_callback_that_cannot_connect_says_why_and_connects_nothing(
    admin_token: str, cid: str, setup: str, result: str
) -> None:
    state = _state(admin_token, cid)
    if setup == "bad_state":
        r = _callback(code="abc", state=state + "x")
        assert r.headers["location"] == "http://localhost:3000/clients?google=invalid"
    else:
        if setup == "missing_scope":
            google.scope = f"openid email {oauth.ANALYTICS_SCOPE}"  # Search Console unticked
        if setup == "exchange_fails":
            google.exchange_fails = True
        if setup == "no_refresh_token":
            google.send_refresh_token = False
        params = {"error": "access_denied"} if setup == "denied" else {"code": "abc"}
        r = _callback(state=state, **params)
        assert r.headers["location"].endswith(f"google={result}")
    assert r.status_code == 303
    assert _status(admin_token)["connected"] is False


def test_a_state_made_for_someone_who_is_no_longer_an_admin_is_refused(
    admin_token: str, tenant_id: UUID, cid: str
) -> None:
    async def member_state() -> str:
        async with db_engine.AsyncSessionLocal() as session:
            user = User(email="ggl-member@example.com", hashed_password=hash_password("x-1234567"))
            await set_rls_context(session, tenant_id=tenant_id)
            existing = await session.scalar(select(User).where(User.email == user.email))
            assert existing is not None
            return service.make_state(tenant_id, existing.id, UUID(cid))

    state = asyncio.run(member_state())
    r = _callback(code="abc", state=state)
    assert r.headers["location"].endswith("google=denied")
    assert _status(admin_token)["connected"] is False


def test_reconnecting_keeps_the_old_refresh_token_when_google_sends_none(
    admin_token: str, tenant_id: UUID
) -> None:
    _connect(admin_token)
    google.send_refresh_token = False
    _connect(admin_token)
    row = asyncio.run(_stored_config(tenant_id))
    assert row["refresh_token"] == "rt-secret-1"


async def _stored_config(tenant_id: UUID) -> dict[str, Any]:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        row = await session.scalar(select(Integration).where(Integration.tenant_id == tenant_id))
        assert row is not None
        return dict(json.loads(decrypt_secret(row.config_enc)))


# ---------- choosing the property and site ----------


def test_the_properties_and_sites_the_account_can_see(
    admin_token: str, manager_token: str, member_token: str
) -> None:
    url = "/api/v1/integrations/google/properties"
    assert client.get(url, headers=_auth(admin_token)).status_code == 409  # not connected yet
    _connect(admin_token)
    out = client.get(url, headers=_auth(manager_token)).json()
    assert out["ga4"] == [{"id": "properties/123", "name": "Acme site (Acme Account)"}]
    assert out["gsc"] == [{"url": "https://acme.test/", "permission": "siteOwner"}]  # no unverified
    assert out["errors"] == {}
    assert client.get(url, headers=_auth(member_token)).status_code == 403


def test_one_side_failing_does_not_hide_the_other(admin_token: str) -> None:
    _connect(admin_token)
    google.admin_error = 403
    out = client.get("/api/v1/integrations/google/properties", headers=_auth(admin_token)).json()
    assert out["ga4"] == [] and "Admin API has not been used" in out["errors"]["ga4"]
    assert out["gsc"] and "gsc" not in out["errors"]


def test_a_client_is_linked_to_a_property_and_a_site_and_can_be_unlinked(
    admin_token: str, manager_token: str, member_token: str, cid: str
) -> None:
    unconnected = _link(admin_token, cid, gsc_site="https://acme.test/")
    assert unconnected.status_code == 409
    _connect(admin_token)
    url = f"/api/v1/clients/{cid}/google/link"
    assert client.get(url, headers=_auth(member_token)).json()["ga4_property"] is None

    assert _link(manager_token, cid, ga4_property="123").status_code == 422  # not properties/<n>
    made = _link(
        manager_token, cid, ga4_property="properties/123", ga4_name="Acme site",
        gsc_site="sc-domain:acme.test",
    )
    assert made.status_code == 200
    assert client.get(url, headers=_auth(member_token)).json() == {
        "ga4_property": "properties/123", "ga4_name": "Acme site",
        "gsc_site": "sc-domain:acme.test", "fetched_at": None,
    }
    assert _link(member_token, cid, gsc_site="https://acme.test/").status_code == 403
    assert _link(manager_token, cid).json()["ga4_property"] is None  # both empty: unlinked
    assert client.get(url, headers=_auth(member_token)).json()["gsc_site"] is None


# ---------- the numbers ----------


def test_analytics_need_a_link_and_show_ga4_and_search_console(
    admin_token: str, member_token: str, cid: str
) -> None:
    url = f"/api/v1/clients/{cid}/analytics"
    assert client.get(url, headers=_auth(admin_token)).status_code == 409  # nothing linked
    _connect(admin_token)
    _link(admin_token, cid, ga4_property="properties/123", gsc_site="https://acme.test/")
    out = client.get(url, headers=_auth(member_token)).json()  # any role reads
    assert out["errors"] == {} and out["fetched_at"]
    assert out["ga4"] == {
        "totals": {"sessions": 1200, "users": 900, "conversions": 30},
        "channels": [{"channel": "Organic Search", "sessions": 700},
                     {"channel": "Direct", "sessions": 300}],
        "top_pages": [{"path": "/", "views": 500}],
    }
    totals = {"clicks": 120, "impressions": 4000, "ctr": 3.0, "position": 8.5}
    assert out["gsc"]["totals"] == totals
    assert out["gsc"]["queries"] == [{"query": "solar panels", **totals}]
    assert out["gsc"]["pages"] == [{"page": "https://acme.test/", **totals}]

    sent = [c for c in google.calls if "analyticsdata" in str(c.url)][0]
    assert sent.headers["authorization"] == "Bearer at1"
    assert "properties/123:batchRunReports" in str(sent.url)
    site_call = [c for c in google.calls if "searchAnalytics" in str(c.url)][0]
    assert "https%3A%2F%2Facme.test%2F" in str(site_call.url)  # the site is encoded in the path


def test_a_failing_source_keeps_the_last_numbers_and_says_why(
    admin_token: str, cid: str
) -> None:
    url = f"/api/v1/clients/{cid}/analytics"
    _connect(admin_token)
    _link(admin_token, cid, ga4_property="properties/123", gsc_site="https://acme.test/")
    first = client.get(url, headers=_auth(admin_token)).json()

    google.ga_error = 500
    again = client.get(url, headers=_auth(admin_token)).json()
    assert again["ga4"] == first["ga4"]  # the saved numbers, not nothing
    assert "boom" in again["errors"]["ga4"] and "gsc" not in again["errors"]
    assert again["fetched_at"] == first["fetched_at"] or again["fetched_at"] > first["fetched_at"]


def test_a_source_that_fails_before_any_success_has_no_numbers(
    admin_token: str, cid: str
) -> None:
    _connect(admin_token)
    google.ga_error = 403
    _link(admin_token, cid, ga4_property="properties/123")
    out = client.get(f"/api/v1/clients/{cid}/analytics", headers=_auth(admin_token)).json()
    assert out["ga4"] is None and out["gsc"] is None and out["fetched_at"] is None
    assert "403" in out["errors"]["ga4"]


def test_changing_the_link_drops_numbers_that_belonged_to_the_old_property(
    admin_token: str, cid: str
) -> None:
    _connect(admin_token)
    _link(admin_token, cid, ga4_property="properties/123")
    client.get(f"/api/v1/clients/{cid}/analytics", headers=_auth(admin_token))
    google.ga_error = 500
    _link(admin_token, cid, ga4_property="properties/999")
    out = client.get(f"/api/v1/clients/{cid}/analytics", headers=_auth(admin_token)).json()
    assert out["ga4"] is None  # not the old property's numbers


def test_an_expired_access_token_is_renewed_before_the_call(
    admin_token: str, cid: str, tenant_id: UUID
) -> None:
    _connect(admin_token)
    _link(admin_token, cid, ga4_property="properties/123")
    asyncio.run(_tamper(
        tenant_id, expires_at=(datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    ))
    client.get(f"/api/v1/clients/{cid}/analytics", headers=_auth(admin_token))
    refresh = [c for c in google.calls if google.form(c).get("grant_type") == "refresh_token"
               if str(c.url).startswith(oauth.TOKEN_URL)]
    assert len(refresh) == 1 and google.form(refresh[0])["refresh_token"] == "rt-secret-1"
    sent = [c for c in google.calls if "analyticsdata" in str(c.url)][0]
    assert sent.headers["authorization"] == f"Bearer at{google.token_n}"  # the renewed token
    assert asyncio.run(_stored_config(tenant_id))["access_token"] == f"at{google.token_n}"


# ---------- connection health and reconnecting (risk R-03) ----------


def test_a_rejected_refresh_token_marks_the_connection_and_the_page_keeps_old_numbers(
    admin_token: str, cid: str, tenant_id: UUID
) -> None:
    url = f"/api/v1/clients/{cid}/analytics"
    _connect(admin_token, cid)
    _link(admin_token, cid, ga4_property="properties/123", gsc_site="https://acme.test/")
    first = client.get(url, headers=_auth(admin_token)).json()

    google.refresh_rejected = True
    asyncio.run(_tamper(
        tenant_id, expires_at=(datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    ))
    out = client.get(url, headers=_auth(admin_token)).json()
    assert out["ga4"] == first["ga4"] and out["gsc"] == first["gsc"]  # last good numbers
    assert "Connect Google again" in out["errors"]["ga4"]
    status = _status(admin_token)
    assert status["connected"] and status["status"] == "needs_reconnect"
    assert "Connect Google again" in status["last_error"]

    refreshes = [c for c in google.calls if google.form(c).get("grant_type") == "refresh_token"
                 if str(c.url).startswith(oauth.TOKEN_URL)]
    client.get(url, headers=_auth(admin_token))
    assert len([c for c in google.calls if google.form(c).get("grant_type") == "refresh_token"
                if str(c.url).startswith(oauth.TOKEN_URL)]) == len(refreshes)  # no retry storm

    google.refresh_rejected = False
    _connect(admin_token, cid)  # the reconnect prompt leads here
    assert _status(admin_token)["status"] == "connected"
    again = client.get(url, headers=_auth(admin_token)).json()
    assert again["errors"] == {}


def test_google_refusing_the_access_token_also_asks_to_reconnect(
    admin_token: str, cid: str
) -> None:
    _connect(admin_token)
    _link(admin_token, cid, ga4_property="properties/123")
    google.ga_error = 401
    out = client.get(f"/api/v1/clients/{cid}/analytics", headers=_auth(admin_token)).json()
    assert "Connect Google again" in out["errors"]["ga4"]
    assert _status(admin_token)["status"] == "needs_reconnect"


# ---------- disconnecting and isolation ----------


def test_disconnecting_revokes_removes_the_links_and_is_admin_only(
    admin_token: str, manager_token: str, cid: str, tenant_id: UUID
) -> None:
    nothing = client.delete("/api/v1/integrations/google", headers=_auth(admin_token))
    assert nothing.status_code == 404
    _connect(admin_token)
    _link(admin_token, cid, gsc_site="https://acme.test/")
    assert client.delete(
        "/api/v1/integrations/google", headers=_auth(manager_token)
    ).status_code == 403

    removed = client.delete("/api/v1/integrations/google", headers=_auth(admin_token))
    assert removed.status_code == 204
    revoke = [c for c in google.calls if str(c.url).startswith(oauth.REVOKE_URL)]
    assert len(revoke) == 1 and google.form(revoke[0])["token"] == "rt-secret-1"
    assert _status(admin_token)["connected"] is False

    async def links() -> list[GoogleLink]:
        async with db_engine.AsyncSessionLocal() as session:
            await set_rls_context(session, tenant_id=tenant_id)
            return list(await session.scalars(select(GoogleLink)))

    assert asyncio.run(links()) == []


def test_another_agency_sees_nothing_of_this_connection(
    admin_token: str, other_token: str, cid: str
) -> None:
    _connect(admin_token)
    _link(admin_token, cid, gsc_site="https://acme.test/")
    assert _status(other_token)["connected"] is False
    for path in ("analytics", "google/link"):
        other = client.get(f"/api/v1/clients/{cid}/{path}", headers=_auth(other_token))
        assert other.status_code == 404
    assert _link(other_token, cid, gsc_site="https://x.test/").status_code in (404, 409)


# ---------- Google being unreachable or answering badly ----------


def test_google_being_unreachable_fails_the_connect_and_keeps_old_numbers_on_the_page(
    admin_token: str, cid: str
) -> None:
    url = f"/api/v1/clients/{cid}/analytics"
    _connect(admin_token)
    _link(admin_token, cid, ga4_property="properties/123")
    first = client.get(url, headers=_auth(admin_token)).json()

    google.down = True
    out = client.get(url, headers=_auth(admin_token)).json()
    assert out["ga4"] == first["ga4"] and "could not be reached" in out["errors"]["ga4"]
    assert _status(admin_token)["status"] == "connected"  # an outage is not a bad connection

    failed = _callback(code="abc", state=_state(admin_token, cid))
    assert failed.headers["location"].endswith("google=failed")
    removed = client.delete("/api/v1/integrations/google", headers=_auth(admin_token))
    assert removed.status_code == 204  # revoking is best effort: it is removed regardless


def test_a_missing_email_does_not_stop_the_connection(admin_token: str) -> None:
    google.userinfo_fails = True
    _connect(admin_token)
    assert _status(admin_token)["connected"] and _status(admin_token)["email"] is None


def test_the_property_list_asks_to_reconnect_when_google_rejects_the_token(
    admin_token: str,
) -> None:
    _connect(admin_token)
    google.admin_error = 401
    r = client.get("/api/v1/integrations/google/properties", headers=_auth(admin_token))
    assert r.status_code == 409 and "Connect Google again" in r.json()["detail"]
    assert _status(admin_token)["status"] == "needs_reconnect"
    again = client.get("/api/v1/integrations/google/properties", headers=_auth(admin_token))
    assert again.status_code == 409  # no further calls to Google until reconnected


def test_odd_answers_from_google_are_read_as_zero_not_a_crash(
    admin_token: str, cid: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _connect(admin_token)
    _link(admin_token, cid, ga4_property="properties/123")
    monkeypatch.setattr(
        FakeGoogle, "ga4",
        lambda self, request: httpx.Response(200, json={"reports": [
            {"rows": [{"metricValues": [{"value": "n/a"}, {}, {"value": None}]}]}, {}, {},
        ]}),
    )
    out = client.get(f"/api/v1/clients/{cid}/analytics", headers=_auth(admin_token)).json()
    assert out["ga4"] == {
        "totals": {"sessions": 0, "users": 0, "conversions": 0}, "channels": [], "top_pages": [],
    }


# ---------- the numbers in the client's RAG index (FR-AUD-14) ----------


async def _summary_text(tenant_id: UUID, client_id: str) -> str:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        doc = await session.scalar(select(Document).where(
            Document.client_id == UUID(client_id), Document.source_type == "audit_summary"
        ))
        return doc.content if doc else ""


async def _age_metrics(tenant_id: UUID, client_id: str, hours: int) -> None:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        link = await session.scalar(
            select(GoogleLink).where(GoogleLink.client_id == UUID(client_id))
        )
        assert link is not None
        link.fetched_at = datetime.now(timezone.utc) - timedelta(hours=hours)
        await session.commit()


def test_the_first_pull_writes_the_numbers_into_the_index_and_later_views_do_not_churn_it(
    admin_token: str, cid: str, tenant_id: UUID, index_queue: list[Any]
) -> None:
    url = f"/api/v1/clients/{cid}/analytics"
    _connect(admin_token)
    _link(admin_token, cid, ga4_property="properties/123", gsc_site="https://acme.test/")
    queued_before = len(index_queue)
    client.get(url, headers=_auth(admin_token))
    text_now = asyncio.run(_summary_text(tenant_id, cid))
    assert "1,200 sessions" in text_now and "120 clicks" in text_now
    assert len(index_queue) == queued_before + 1

    google.ga4 = lambda request: httpx.Response(200, json={"reports": [  # the numbers moved
        {"rows": [{"metricValues": [{"value": "5000"}, {"value": "4000"}, {"value": "90"}]}]},
        {}, {},
    ]})
    client.get(url, headers=_auth(admin_token))  # soon after: the index is left alone
    assert len(index_queue) == queued_before + 1
    assert "1,200 sessions" in asyncio.run(_summary_text(tenant_id, cid))

    asyncio.run(_age_metrics(tenant_id, cid, hours=7))  # a few hours later: refreshed
    client.get(url, headers=_auth(admin_token))
    assert "5,000 sessions" in asyncio.run(_summary_text(tenant_id, cid))
    assert len(index_queue) == queued_before + 2


def test_unlinking_or_disconnecting_takes_the_numbers_out_of_the_index(
    admin_token: str, cid: str, tenant_id: UUID
) -> None:
    _connect(admin_token)
    _link(admin_token, cid, gsc_site="https://acme.test/")
    client.get(f"/api/v1/clients/{cid}/analytics", headers=_auth(admin_token))
    assert "120 clicks" in asyncio.run(_summary_text(tenant_id, cid))

    _link(admin_token, cid)  # unlink
    assert "120 clicks" not in asyncio.run(_summary_text(tenant_id, cid))

    _link(admin_token, cid, gsc_site="https://acme.test/")
    client.get(f"/api/v1/clients/{cid}/analytics", headers=_auth(admin_token))
    assert "120 clicks" in asyncio.run(_summary_text(tenant_id, cid))
    client.delete("/api/v1/integrations/google", headers=_auth(admin_token))
    assert "120 clicks" not in asyncio.run(_summary_text(tenant_id, cid))


def test_a_changed_link_replaces_the_old_propertys_numbers_in_the_index(
    admin_token: str, cid: str, tenant_id: UUID
) -> None:
    _connect(admin_token)
    _link(admin_token, cid, gsc_site="https://acme.test/")
    client.get(f"/api/v1/clients/{cid}/analytics", headers=_auth(admin_token))
    assert "120 clicks" in asyncio.run(_summary_text(tenant_id, cid))
    _link(admin_token, cid, gsc_site="https://other.test/")  # numbers were dropped with the link
    assert "120 clicks" not in asyncio.run(_summary_text(tenant_id, cid))
