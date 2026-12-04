"""Live notifications (decision D5): the stream needs a single-use ticket, only carries the
signed-in user's notices, and a notice is sent only once its change is saved."""

import asyncio
import json
import threading
import time
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.main import app
from app.models.membership import Membership
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {
    "email": "strm-admin@example.com",
    "password": "strmpass12345678",
    "tenant_name": "Strm Co",
}
_EMAILS = (_ADMIN["email"], "strm-sam@example.com", "strm-kim@example.com")


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _member(tenant_id: UUID, name: str) -> tuple[str, UUID]:
    async def _make() -> tuple[str, UUID]:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(email=f"strm-{name}@example.com", hashed_password=hash_password("x-pass-1"))
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role="member", status="active"))
            await s.commit()
            return create_access_token(user.id, tenant_id, "member"), user.id

    return asyncio.run(_make())


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await s.execute(text("DELETE FROM tenants WHERE slug = 'strm-co'"))
            await s.execute(text("DELETE FROM users WHERE email = ANY(:e)"), {"e": list(_EMAILS)})
            await s.commit()

    asyncio.run(_delete())


class World:
    def __init__(self) -> None:
        client.post("/api/v1/auth/register", json=_ADMIN)
        r = client.post("/api/v1/auth/login", json={k: _ADMIN[k] for k in ("email", "password")})
        self.admin = str(r.json()["access_token"])
        self.tenant = UUID(client.get("/api/v1/me", headers=_auth(self.admin)).json()["tenant_id"])
        self.sam, self.sam_id = _member(self.tenant, "sam")
        self.kim, self.kim_id = _member(self.tenant, "kim")
        self.client_id = client.post(
            "/api/v1/clients", json={"name": "Acme"}, headers=_auth(self.admin)
        ).json()["id"]

    def assign(self, user_id: UUID) -> None:
        r = client.post(
            "/api/v1/tasks",
            json={"client_id": self.client_id, "title": "Card", "assignee_id": str(user_id)},
            headers=_auth(self.admin),
        )
        assert r.status_code == 201, r.text


@pytest.fixture(scope="module")
def w() -> World:
    return World()


def _ticket(token: str) -> str:
    return str(client.post("/api/v1/auth/stream-ticket", headers=_auth(token)).json()["ticket"])


def _listen(ticket: str, got: list[dict[str, Any]], seen: threading.Event) -> threading.Thread:
    def run() -> None:
        with client.stream("GET", f"/api/v1/notifications/stream?ticket={ticket}") as r:
            seen.set()
            for line in r.iter_lines():
                if line.startswith("data:"):
                    got.append(json.loads(line[5:]))
                    return

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def test_a_new_notice_arrives_on_the_stream_of_the_person_it_is_for(w: World) -> None:
    got: list[dict[str, Any]] = []
    thread = _listen(_ticket(w.sam), got, threading.Event())
    time.sleep(1.5)  # let the stream attach first
    w.assign(w.sam_id)
    thread.join(10)
    assert [n["type"] for n in got] == ["task_assigned"]
    assert got[0]["read_at"] is None
    # What was pushed is what is stored.
    listed = client.get("/api/v1/notifications", headers=_auth(w.sam)).json()["items"]
    assert got[0]["id"] in [n["id"] for n in listed]


def test_another_users_stream_does_not_get_it(w: World) -> None:
    got: list[dict[str, Any]] = []
    thread = _listen(_ticket(w.kim), got, threading.Event())
    time.sleep(1.5)
    w.assign(w.sam_id)
    thread.join(3)
    assert got == []


def test_a_ticket_works_once(w: World) -> None:
    ticket = _ticket(w.sam)
    with client.stream("GET", f"/api/v1/notifications/stream?ticket={ticket}") as first:
        assert first.status_code == 200
        assert first.headers["content-type"].startswith("text/event-stream")
    second = client.get(f"/api/v1/notifications/stream?ticket={ticket}")
    assert second.status_code == 401


def test_the_stream_needs_a_ticket_or_a_token() -> None:
    assert client.get("/api/v1/notifications/stream").status_code == 401
    assert client.get("/api/v1/notifications/stream?ticket=junk").status_code == 401


def test_a_rolled_back_change_sends_nothing(w: World) -> None:
    got: list[dict[str, Any]] = []
    thread = _listen(_ticket(w.sam), got, threading.Event())
    time.sleep(1.5)
    # The assignee does not exist in this workspace, so the whole request is refused.
    r = client.post(
        "/api/v1/tasks",
        json={"client_id": w.client_id, "title": "X", "assignee_id": str(uuid4())},
        headers=_auth(w.admin),
    )
    assert r.status_code == 422
    thread.join(3)
    assert got == []


def test_a_notice_is_queued_until_commit_and_dropped_on_rollback(w: World) -> None:
    from app.notifications.service import notify

    async def _try() -> tuple[bool, bool]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=w.tenant)
            notify(
                s, tenant_id=w.tenant, user_id=w.sam_id, kind="mentioned", body="x", task_id=None
            )
            queued = "pending_notices" in s.info
            await s.rollback()
            return queued, "pending_notices" in s.info

    assert asyncio.run(_try()) == (True, False)
