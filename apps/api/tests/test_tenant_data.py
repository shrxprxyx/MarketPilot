"""NFR-10: an admin can download everything the agency owns and can delete the agency."""
import asyncio
import secrets
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.config import settings
from app.db.rls import set_rls_context
from app.main import app
from app.models.membership import Membership
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)
API = "/api/v1"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _add_member(tenant_id: str, email: str, role: str, other_tenant: str | None = None) -> str:
    """Adds a user to `tenant_id` (and optionally to a second agency); returns their token."""

    async def _seed() -> str:
        async with db_engine.AsyncSessionLocal() as session:
            user = User(email=email, hashed_password=hash_password("irrelevant1234"))
            session.add(user)
            await session.flush()
            for tid, r in ((tenant_id, role), (other_tenant, "member")):
                if tid is None:
                    continue
                await set_rls_context(session, tenant_id=tid, user_id=user.id)
                session.add(Membership(user_id=user.id, tenant_id=tid, role=r))
                await session.flush()
            await session.commit()
            return create_access_token(user.id, tenant_id, role)

    return asyncio.run(_seed())


def _count(sql: str, **params: Any) -> int:
    engine = create_engine(settings.database_url_direct)
    with engine.begin() as conn:
        n = int(conn.execute(text(sql), params).scalar_one())
    engine.dispose()
    return n


@pytest.fixture
def agency() -> Iterator[dict[str, Any]]:
    tag = secrets.token_hex(4)
    name = f"Export Co {tag}"
    r = client.post(
        f"{API}/auth/register",
        json={
            "email": f"export-admin-{tag}@example.com",
            "password": "exportadmin1",
            "tenant_name": name,
        },
    )
    assert r.status_code == 201, r.text
    token = r.json()["access_token"]
    tenant_id = client.get(f"{API}/me", headers=_auth(token)).json()["tenant_id"]
    yield {"tag": tag, "name": name, "token": token, "tenant_id": tenant_id}

    engine = create_engine(settings.database_url_direct)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM tenants WHERE name LIKE :n"), {"n": f"%{tag}%"})
        conn.execute(text("DELETE FROM users WHERE email LIKE :e"), {"e": f"%{tag}@example.com"})
    engine.dispose()


def test_export_contains_the_agencys_data_and_no_secrets(agency: dict[str, Any]) -> None:
    h = _auth(agency["token"])
    assert client.post(f"{API}/clients", json={"name": "Acme Bakery"}, headers=h).status_code == 201

    r = client.get(f"{API}/tenant/export", headers=h)
    assert r.status_code == 200, r.text
    assert "attachment" in r.headers["content-disposition"]
    data = r.json()
    assert data["tenant"]["name"] == agency["name"]
    assert [m["role"] for m in data["members"]] == ["admin"]
    assert [c["name"] for c in data["clients"]] == ["Acme Bakery"]
    assert "api_key_enc" not in r.text and "config_enc" not in r.text
    # the export itself is on the record
    actions = [a["action"] for a in data["audit_log"]]
    assert "register" in actions


def test_export_never_includes_another_agencys_rows(agency: dict[str, Any]) -> None:
    other = client.post(
        f"{API}/auth/register",
        json={
            "email": f"export-other-{agency['tag']}@example.com",
            "password": "exportother1",
            "tenant_name": f"Other Co {agency['tag']}",
        },
    ).json()["access_token"]
    client.post(f"{API}/clients", json={"name": "Not Yours"}, headers=_auth(other))

    data = client.get(f"{API}/tenant/export", headers=_auth(agency["token"])).json()
    assert data["clients"] == []


def test_only_admins_can_export_or_delete(agency: dict[str, Any]) -> None:
    manager = _add_member(agency["tenant_id"], f"export-mgr-{agency['tag']}@example.com", "manager")
    h = _auth(manager)
    assert client.get(f"{API}/tenant/export", headers=h).status_code == 403
    r = client.request("DELETE", f"{API}/tenant", json={"confirm_name": agency["name"]}, headers=h)
    assert r.status_code == 403
    assert _count("SELECT count(*) FROM tenants WHERE id = :i", i=agency["tenant_id"]) == 1


def test_delete_needs_the_agency_name(agency: dict[str, Any]) -> None:
    r = client.request(
        "DELETE", f"{API}/tenant", json={"confirm_name": "wrong"}, headers=_auth(agency["token"])
    )
    assert r.status_code == 400
    assert _count("SELECT count(*) FROM tenants WHERE id = :i", i=agency["tenant_id"]) == 1


def test_delete_removes_the_agency_its_data_and_its_only_accounts(agency: dict[str, Any]) -> None:
    h = _auth(agency["token"])
    client.post(f"{API}/clients", json={"name": "Acme Bakery"}, headers=h)

    # a second agency that one of our members also belongs to must survive, with that member
    survivor_agency = client.post(
        f"{API}/auth/register",
        json={
            "email": f"export-keep-{agency['tag']}@example.com",
            "password": "exportkeep1",
            "tenant_name": f"Keep Co {agency['tag']}",
        },
    ).json()["access_token"]
    keep_tenant = client.get(f"{API}/me", headers=_auth(survivor_agency)).json()["tenant_id"]
    shared = f"export-shared-{agency['tag']}@example.com"
    _add_member(agency["tenant_id"], shared, "member", other_tenant=keep_tenant)
    _add_member(agency["tenant_id"], f"export-solo-{agency['tag']}@example.com", "member")

    r = client.request("DELETE", f"{API}/tenant", json={"confirm_name": agency["name"]}, headers=h)
    assert r.status_code == 204, r.text

    tid = agency["tenant_id"]
    assert _count("SELECT count(*) FROM tenants WHERE id = :i", i=tid) == 0
    assert _count("SELECT count(*) FROM clients WHERE tenant_id = :i", i=tid) == 0
    assert _count("SELECT count(*) FROM audit_log WHERE tenant_id = :i", i=tid) == 0
    tag = agency["tag"]
    users = "SELECT count(*) FROM users WHERE email = :e"
    assert _count(users, e=f"export-admin-{tag}@example.com") == 0
    assert _count(users, e=f"export-solo-{tag}@example.com") == 0
    assert _count(users, e=shared) == 1
    assert _count("SELECT count(*) FROM tenants WHERE id = :i", i=keep_tenant) == 1
    # the deleted agency's token is dead
    assert client.get(f"{API}/me", headers=h).status_code == 401

