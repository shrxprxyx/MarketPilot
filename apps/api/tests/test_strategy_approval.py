"""Strategy approval (FR-STR-06, FR-RAG-02): one approved version per client and month,
superseding, audit trail, roles, and the auto-indexed strategy document."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.ai.providers as providers
import app.api.v1.strategies as strategies_api
import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.main import app
from app.models.membership import Membership
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "appr-admin@example.com", "password": "apprpass12345", "tenant_name": "Appr Co"}
_OTHER = {"email": "appr-other@example.com", "password": "approther12345", "tenant_name": "Appr B"}

PLAN = {
    "summary": "Grow subscriptions through local SEO.",
    "objectives": [{"title": "More subscribers", "kpis": [{"name": "Subs", "target": "200"}]}],
    "channels": [{"name": "Email", "rationale": "Highest retention."}],
    "risks": [{"risk": "Supply delays", "mitigation": "Buffer stock."}],
}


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
        async with db_engine.AsyncSessionLocal() as session:
            await session.execute(text("DELETE FROM tenants WHERE slug IN ('appr-co', 'appr-b')"))
            await session.execute(
                text(
                    "DELETE FROM users WHERE email IN ('appr-admin@example.com', "
                    "'appr-other@example.com', 'appr-member@example.com')"
                )
            )
            await session.commit()

    asyncio.run(_delete())


@pytest.fixture(scope="module")
def admin_token() -> str:
    return _register(_ADMIN)


@pytest.fixture(scope="module")
def other_token() -> str:
    return _register(_OTHER)


@pytest.fixture(autouse=True)
def _queue(monkeypatch: pytest.MonkeyPatch) -> list[UUID]:
    """Indexing is queued after commit; capture the ids instead of running a worker."""
    queued: list[UUID] = []
    monkeypatch.setattr(
        strategies_api, "enqueue_ingest", lambda t, d, job_id=None: queued.append(d)
    )
    return queued


@pytest.fixture(autouse=True)
def _model(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        return {
            "choices": [{"message": {"content": json.dumps(PLAN)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 10},
        }

    monkeypatch.setattr(providers, "_post_json", fake_post)


@pytest.fixture(scope="module")
def routed(admin_token: str) -> None:
    r = client.post(
        "/api/v1/ai/connections",
        json={"provider": "openai", "label": "appr", "api_key": "sk-approval-key-1234"},
        headers=_auth(admin_token),
    )
    body = [{"task_type": "strategy", "connection_id": r.json()["id"], "model": "gpt-4o-mini"}]
    assert client.put("/api/v1/ai/routes", json=body, headers=_auth(admin_token)).status_code == 200


def _versions(token: str, n: int, month: str = "2026-12") -> tuple[str, list[str]]:
    cid = client.post(
        "/api/v1/clients", json={"name": "Brew", "industry": "Coffee"}, headers=_auth(token)
    ).json()["id"]
    ids = []
    for _ in range(n):
        r = client.post(
            f"/api/v1/clients/{cid}/strategies", json={"month": month}, headers=_auth(token)
        )
        assert r.status_code in (201, 202), r.text
        ids.append(r.json()["id"])
    return cid, ids


def _tid(token: str) -> UUID:
    return UUID(client.get("/api/v1/me", headers=_auth(token)).json()["tenant_id"])


def _approve(token: str, sid: str) -> Any:
    return client.post(f"/api/v1/strategies/{sid}/approve", headers=_auth(token))


def _statuses(token: str, cid: str) -> dict[int, str]:
    items = client.get(f"/api/v1/clients/{cid}/strategies", headers=_auth(token)).json()["items"]
    return {i["version"]: i["status"] for i in items}


def _strategy_docs(cid: str, tid: UUID) -> list[str]:
    async def _q() -> list[str]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tid)
            rows = await s.execute(
                text("SELECT content FROM documents WHERE client_id = :c AND source_type = :t"),
                {"c": cid, "t": "strategy:2026-12"},
            )
            return [r[0] for r in rows]

    return asyncio.run(_q())


def test_approving_v2_supersedes_v1(admin_token: str, routed: None) -> None:
    cid, (v1, v2) = _versions(admin_token, 2)
    assert _approve(admin_token, v1).json()["status"] == "approved"
    r = _approve(admin_token, v2)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["approved_at"] and r.json()["approved_by"]
    assert _statuses(admin_token, cid) == {1: "superseded", 2: "approved"}


def test_reapproving_is_a_noop_and_superseded_can_return(admin_token: str, routed: None) -> None:
    cid, (v1, v2) = _versions(admin_token, 2)
    first = _approve(admin_token, v1).json()
    again = _approve(admin_token, v1).json()
    assert again["approved_at"] == first["approved_at"]
    _approve(admin_token, v2)
    assert _approve(admin_token, v1).status_code == 200
    assert _statuses(admin_token, cid) == {1: "approved", 2: "superseded"}


def test_months_are_independent_and_list_filters_by_status(admin_token: str, routed: None) -> None:
    cid, (dec,) = _versions(admin_token, 1, "2026-12")
    jan = client.post(
        f"/api/v1/clients/{cid}/strategies", json={"month": "2027-01"}, headers=_auth(admin_token)
    ).json()["id"]
    _approve(admin_token, dec)
    _approve(admin_token, jan)
    url = f"/api/v1/clients/{cid}/strategies?status=approved"
    assert len(client.get(url, headers=_auth(admin_token)).json()["items"]) == 2
    bad = client.get(f"/api/v1/clients/{cid}/strategies?status=bogus", headers=_auth(admin_token))
    assert bad.status_code == 422


def test_concurrent_approvals_leave_exactly_one(admin_token: str, routed: None) -> None:
    cid, (v1, v2) = _versions(admin_token, 2)
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(_approve, admin_token, v) for v in (v1, v2)]
        codes = [f.result().status_code for f in futures]
    assert all(c in (200, 409) for c in codes) and 200 in codes
    assert list(_statuses(admin_token, cid).values()).count("approved") == 1


def test_member_gets_403_and_other_tenant_404(
    admin_token: str, other_token: str, routed: None
) -> None:
    _, (sid,) = _versions(admin_token, 1)
    tid = UUID(client.get("/api/v1/me", headers=_auth(admin_token)).json()["tenant_id"])

    async def _member() -> str:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(
                email="appr-member@example.com", hashed_password=hash_password("x-pass-1234")
            )
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tid, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tid, role="member"))
            await s.commit()
            return create_access_token(user.id, tid, "member")

    assert _approve(asyncio.run(_member()), sid).status_code == 403
    assert _approve(other_token, sid).status_code == 404
    assert _approve(admin_token, str(uuid4())).status_code == 404


def test_approval_writes_one_audit_row(admin_token: str, routed: None) -> None:
    _, (sid,) = _versions(admin_token, 1)
    _approve(admin_token, sid)
    _approve(admin_token, sid)  # no-op: no second row

    entries = client.get(
        "/api/v1/audit-log",
        params={"action": "strategy.approved", "limit": 50},
        headers=_auth(admin_token),
    ).json()["items"]
    metas = [e["meta"] for e in entries if e["entity_id"] == sid]
    assert len(metas) == 1 and metas[0]["month"] == "2026-12" and metas[0]["version"] == 1


def test_approved_strategy_is_one_document_per_month(
    admin_token: str, routed: None, _queue: list[UUID]
) -> None:
    cid, (v1, v2) = _versions(admin_token, 2)
    _approve(admin_token, v1)
    docs = _strategy_docs(cid, _tid(admin_token))
    assert len(docs) == 1 and "Grow subscriptions" in docs[0] and "Subs: 200" in docs[0]
    assert len(_queue) == 1
    _approve(admin_token, v2)  # same text: still a single document
    assert len(_strategy_docs(cid, _tid(admin_token))) == 1


def test_strategy_document_cannot_be_deleted_by_hand(admin_token: str, routed: None) -> None:
    cid, (sid,) = _versions(admin_token, 1)
    _approve(admin_token, sid)
    docs = client.get(f"/api/v1/clients/{cid}/documents", headers=_auth(admin_token)).json()
    doc = next(d for d in docs["items"] if d["source_type"] == "strategy:2026-12")
    gone = client.delete(f"/api/v1/documents/{doc['id']}", headers=_auth(admin_token))
    assert gone.status_code == 409
