"""The integration routes (Part 6b): who may connect, test and disconnect, what is refused, and that
no secret is ever sent back, logged or audited. The provider is a fake whose `check()` answers as a
real one would; Google's own routes are covered by test_google."""

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any, ClassVar
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field
from sqlalchemy import text

import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.integrations import service
from app.integrations.service import ProviderError
from app.main import app
from app.models.membership import Membership
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "ia-admin@example.com", "password": "iapass123456789", "tenant_name": "Ia Co"}
_OTHER = {"email": "ia-other@example.com", "password": "iaother12345678", "tenant_name": "Ia B"}
_EMAILS = ("ia-admin@example.com", "ia-other@example.com", "ia-member@example.com",
           "ia-manager@example.com")
SECRET = "xxxx yyyy zzzz-app-password"
GOOD = {"site": "example.com", "password": SECRET}
BASE = "/api/v1/integrations"


class FakeCredentials(BaseModel):
    site: str = Field(min_length=3)
    password: str = Field(min_length=1)


class FakeProvider:
    name: ClassVar[str] = "fake"
    credentials: ClassVar[type[BaseModel]] = FakeCredentials
    outcome: ProviderError | None = None

    async def check(self, credentials: Any) -> str:
        if FakeProvider.outcome is not None:
            raise FakeProvider.outcome
        return str(credentials.site)


@pytest.fixture(autouse=True)
def _provider(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeProvider.outcome = None
    monkeypatch.setitem(service.PROVIDERS, "fake", FakeProvider())


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(creds: dict[str, str]) -> str:
    client.post("/api/v1/auth/register", json=creds)
    r = client.post(
        "/api/v1/auth/login", json={"email": creds["email"], "password": creds["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await s.execute(text("DELETE FROM tenants WHERE slug IN ('ia-co', 'ia-b')"))
            await s.execute(text("DELETE FROM users WHERE email = ANY(:e)"), {"e": list(_EMAILS)})
            await s.commit()

    asyncio.run(_delete())


@pytest.fixture(scope="module")
def admin(_cleanup: None) -> str:
    return _register(_ADMIN)


@pytest.fixture(scope="module")
def other(_cleanup: None) -> str:
    return _register(_OTHER)


@pytest.fixture(scope="module")
def tenant_id(admin: str) -> UUID:
    return UUID(client.get("/api/v1/me", headers=_auth(admin)).json()["tenant_id"])


def _with_role(tenant_id: UUID, email: str, role: str) -> str:
    async def _make() -> str:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(email=email, hashed_password=hash_password("x-pass-1234"))
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role=role, status="active"))
            await s.commit()
            return create_access_token(user.id, tenant_id, role)

    return asyncio.run(_make())


@pytest.fixture(scope="module")
def member(tenant_id: UUID) -> str:
    return _with_role(tenant_id, "ia-member@example.com", "member")


@pytest.fixture(scope="module")
def manager(tenant_id: UUID) -> str:
    return _with_role(tenant_id, "ia-manager@example.com", "manager")


def _sql(tenant_id: UUID, statement: str, **params: Any) -> list[Any]:
    async def _go() -> list[Any]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id, user_id=None)
            result = await s.execute(text(statement), params)
            rows = list(result.all()) if result.returns_rows else []
            await s.commit()
            return rows

    return asyncio.run(_go())


@pytest.fixture(autouse=True)
def _clean_connections(tenant_id: UUID) -> None:
    _sql(tenant_id, "DELETE FROM integrations")


def _connect(token: str, body: dict[str, Any] | None = None, provider: str = "fake") -> Any:
    return client.post(
        f"{BASE}/{provider}", json=GOOD if body is None else body, headers=_auth(token)
    )


def _count(tenant_id: UUID, action: str) -> int:
    rows = _sql(tenant_id, "SELECT count(*) FROM audit_log WHERE action = :a", a=action)
    return int(rows[0][0])


class TestRoles:
    def test_it_needs_a_login(self) -> None:
        assert client.get(BASE).status_code == 401
        assert client.post(f"{BASE}/fake", json=GOOD).status_code == 401
        assert client.post(f"{BASE}/fake/test").status_code == 401
        assert client.delete(f"{BASE}/fake").status_code == 401

    def test_a_member_can_do_none_of_it(self, admin: str, member: str) -> None:
        assert _connect(admin).status_code == 201
        h = _auth(member)
        assert client.get(BASE, headers=h).status_code == 403
        assert client.post(f"{BASE}/fake", json=GOOD, headers=h).status_code == 403
        assert client.post(f"{BASE}/fake/test", headers=h).status_code == 403
        assert client.delete(f"{BASE}/fake", headers=h).status_code == 403

    def test_a_manager_lists_and_tests_but_does_not_connect_or_disconnect(
        self, admin: str, manager: str
    ) -> None:
        assert _connect(manager).status_code == 403
        assert _connect(admin).status_code == 201
        h = _auth(manager)
        assert [i["provider"] for i in client.get(BASE, headers=h).json()] == ["fake"]
        assert client.post(f"{BASE}/fake/test", headers=h).status_code == 200
        assert client.delete(f"{BASE}/fake", headers=h).status_code == 403


class TestConnect:
    def test_a_good_connection_is_created_listed_and_audited_without_the_secret(
        self, admin: str, tenant_id: UUID
    ) -> None:
        before = _count(tenant_id, "integration.connected")
        r = _connect(admin)
        assert r.status_code == 201, r.text
        body = r.json()
        assert set(body) == {"provider", "status", "label", "last_error", "connected_at"}
        assert (body["provider"], body["status"], body["label"]) == (
            "fake", "connected", "example.com",
        )
        listed = client.get(BASE, headers=_auth(admin))
        assert listed.status_code == 200 and [i["provider"] for i in listed.json()] == ["fake"]
        assert _count(tenant_id, "integration.connected") == before + 1
        meta = _sql(
            tenant_id, "SELECT metadata::text FROM audit_log WHERE action = 'integration.connected'"
        )
        assert all(SECRET not in row[0] for row in meta)

    def test_bad_credentials_are_refused_with_the_reason_and_store_nothing(
        self, admin: str, tenant_id: UUID
    ) -> None:
        FakeProvider.outcome = ProviderError("The site said 401: wrong username or password.")
        r = _connect(admin)
        assert r.status_code == 422
        assert "401" in r.json()["detail"] and SECRET not in r.text
        assert client.get(BASE, headers=_auth(admin)).json() == []
        assert _sql(tenant_id, "SELECT count(*) FROM integrations")[0][0] == 0

    def test_a_malformed_request_names_the_fields_and_never_echoes_them(self, admin: str) -> None:
        r = _connect(admin, {"site": "x", "password": SECRET})
        assert r.status_code == 422
        assert "site" in r.json()["detail"] and SECRET not in r.text

    def test_connecting_again_replaces_the_old_connection(
        self, admin: str, tenant_id: UUID
    ) -> None:
        _connect(admin)
        again = _connect(admin, {"site": "other.com", "password": "new"})
        assert again.status_code == 201 and again.json()["label"] == "other.com"
        assert _sql(tenant_id, "SELECT count(*) FROM integrations")[0][0] == 1

    @pytest.mark.parametrize("provider", ["nope", "google"])
    def test_an_unknown_provider_is_404_and_google_is_not_reachable_here(
        self, admin: str, provider: str
    ) -> None:
        assert _connect(admin, provider=provider).status_code == 404
        assert client.post(f"{BASE}/{provider}/test", headers=_auth(admin)).status_code == 404


class TestTestAndDisconnect:
    def test_a_refusal_shows_as_needing_a_reconnect_and_a_good_check_clears_it(
        self, admin: str
    ) -> None:
        _connect(admin)
        FakeProvider.outcome = ProviderError("401 unauthorised", rejected=True)
        bad = client.post(f"{BASE}/fake/test", headers=_auth(admin)).json()
        assert (bad["status"], bad["last_error"]) == ("needs_reconnect", "401 unauthorised")
        FakeProvider.outcome = None
        good = client.post(f"{BASE}/fake/test", headers=_auth(admin)).json()
        assert (good["status"], good["last_error"]) == ("connected", None)

    def test_testing_something_not_connected_is_404(self, admin: str) -> None:
        assert client.post(f"{BASE}/fake/test", headers=_auth(admin)).status_code == 404

    def test_disconnecting_deletes_the_row_and_is_audited(
        self, admin: str, tenant_id: UUID
    ) -> None:
        _connect(admin)
        before = _count(tenant_id, "integration.disconnected")
        assert client.delete(f"{BASE}/fake", headers=_auth(admin)).status_code == 204
        assert _sql(tenant_id, "SELECT count(*) FROM integrations")[0][0] == 0
        assert client.get(BASE, headers=_auth(admin)).json() == []
        assert _count(tenant_id, "integration.disconnected") == before + 1
        assert client.delete(f"{BASE}/fake", headers=_auth(admin)).status_code == 404


class TestNoSecretLeaves:
    def test_no_response_holds_a_credential_or_its_ciphertext(
        self, admin: str, tenant_id: UUID
    ) -> None:
        responses = [
            _connect(admin), client.get(BASE, headers=_auth(admin)),
            client.post(f"{BASE}/fake/test", headers=_auth(admin)),
        ]
        ciphertext = _sql(tenant_id, "SELECT config_enc FROM integrations")[0][0]
        assert SECRET not in ciphertext
        for r in responses:
            lowered = r.text.lower()
            assert SECRET not in r.text and ciphertext not in r.text
            for word in ("password", "config_enc", "token", "secret"):
                assert word not in lowered

    def test_no_log_line_holds_a_credential(
        self, admin: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        _connect(admin)
        FakeProvider.outcome = ProviderError("401 unauthorised")
        client.post(f"{BASE}/fake/test", headers=_auth(admin))
        _connect(admin)  # refused
        client.delete(f"{BASE}/fake", headers=_auth(admin))
        assert SECRET not in caplog.text

    def test_google_appears_in_the_list_without_its_tokens(
        self, admin: str, tenant_id: UUID
    ) -> None:
        _sql(
            tenant_id,
            "INSERT INTO integrations (id, tenant_id, provider, email, scopes, config_enc, status, "
            "connected_at) VALUES (gen_random_uuid(), :t, 'google', 'owner@gmail.example', 'a b', "
            "'ciphertext-of-refresh-token', 'connected', :now)",
            t=tenant_id, now=datetime.now(UTC),
        )
        r = client.get(BASE, headers=_auth(admin))
        assert [(i["provider"], i["label"]) for i in r.json()] == [
            ("google", "owner@gmail.example")
        ]
        assert "ciphertext" not in r.text and "refresh" not in r.text.lower()
        assert json.loads(r.text)[0].keys() == {
            "provider", "status", "label", "last_error", "connected_at",
        }


def test_another_tenant_sees_and_touches_nothing(admin: str, other: str) -> None:
    assert _connect(admin).status_code == 201
    h = _auth(other)
    assert client.get(BASE, headers=h).json() == []
    assert client.post(f"{BASE}/fake/test", headers=h).status_code == 404
    assert client.delete(f"{BASE}/fake", headers=h).status_code == 404
    assert [i["provider"] for i in client.get(BASE, headers=_auth(admin)).json()] == ["fake"]
