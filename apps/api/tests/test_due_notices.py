"""The daily due notice (FR-COL-02): written once per person, card and day."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import app.db.engine as db_engine
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.jobs.notification_tasks import due_notices_task
from app.main import app
from app.models.membership import Membership
from app.models.notification import Notification
from app.models.user import User
from app.notifications.due import write_due_notices

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {
    "email": "due-admin@example.com",
    "password": "duepass1234567",
    "tenant_name": "Due Co",
}
_EMAILS = (_ADMIN["email"], "due-sam@example.com", "due-gone@example.com")
TODAY = datetime.now(UTC).date()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _deactivate(tenant_id: UUID, user_id: UUID) -> None:
    async def _go() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            await s.execute(
                text("UPDATE memberships SET status = 'inactive' WHERE user_id = :u"),
                {"u": user_id},
            )
            await s.commit()

    asyncio.run(_go())


def _member(tenant_id: UUID, name: str, status: str = "active") -> UUID:
    async def _make() -> UUID:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(email=f"due-{name}@example.com", hashed_password=hash_password("x-pass-1"))
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role="member", status=status))
            await s.commit()
            return user.id

    return asyncio.run(_make())


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await s.execute(text("DELETE FROM tenants WHERE slug = 'due-co'"))
            await s.execute(text("DELETE FROM users WHERE email = ANY(:e)"), {"e": list(_EMAILS)})
            await s.commit()

    asyncio.run(_delete())


class World:
    def __init__(self) -> None:
        client.post("/api/v1/auth/register", json=_ADMIN)
        r = client.post("/api/v1/auth/login", json={k: _ADMIN[k] for k in ("email", "password")})
        self.admin = str(r.json()["access_token"])
        me = client.get("/api/v1/me", headers=_auth(self.admin)).json()
        self.tenant = UUID(me["tenant_id"])
        self.sam = _member(self.tenant, "sam")
        self.gone = _member(self.tenant, "gone")
        self.client_id = client.post(
            "/api/v1/clients", json={"name": "Acme"}, headers=_auth(self.admin)
        ).json()["id"]

    def card(self, who: UUID | None, due: date | None, status: str = "todo") -> str:
        body: dict[str, Any] = {
            "client_id": self.client_id,
            "title": f"Card due {due}",
            "status": status,
        }
        if who:
            body["assignee_id"] = str(who)
        if due:
            body["due_date"] = due.isoformat()
        r = client.post("/api/v1/tasks", json=body, headers=_auth(self.admin))
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    def due_for(self, who: UUID) -> list[Notification]:
        async def _read() -> list[Notification]:
            async with db_engine.AsyncSessionLocal() as s:
                await set_rls_context(s, tenant_id=self.tenant)
                rows = await s.scalars(
                    select(Notification).where(
                        Notification.user_id == who, Notification.type == "task_due"
                    )
                )
                return list(rows)

        return list(asyncio.run(_read()))


@pytest.fixture(scope="module")
def w() -> World:
    return World()


def _run(today: date) -> int:
    async def _go() -> int:
        async with db_engine.AsyncSessionLocal() as s:
            return await write_due_notices(s, today)

    return asyncio.run(_go())


def test_due_and_overdue_cards_notify_the_assignee_once_even_if_it_runs_twice(w: World) -> None:
    today = w.card(w.sam, TODAY)
    late = w.card(w.sam, TODAY - timedelta(days=3))
    _run(TODAY)
    again = _run(TODAY)
    notices = {str(n.task_id): n for n in w.due_for(w.sam)}
    assert set(notices) >= {today, late}
    assert "is due today" in notices[today].body
    assert "is overdue" in notices[late].body
    assert notices[today].notice_date == TODAY
    assert again == 0
    assert len([n for n in w.due_for(w.sam) if str(n.task_id) == today]) == 1


def test_the_next_day_writes_a_fresh_notice(w: World) -> None:
    card = w.card(w.sam, TODAY - timedelta(days=1))
    _run(TODAY)
    _run(TODAY + timedelta(days=1))
    assert len([n for n in w.due_for(w.sam) if str(n.task_id) == card]) == 2


def test_done_future_unassigned_and_deactivated_cards_are_skipped(w: World) -> None:
    done = w.card(w.sam, TODAY, status="done")
    future = w.card(w.sam, TODAY + timedelta(days=1))
    nobody = w.card(None, TODAY)
    gone = w.card(w.gone, TODAY)
    _deactivate(w.tenant, w.gone)
    undated = w.card(w.sam, None)
    _run(TODAY)
    seen = {str(n.task_id) for n in w.due_for(w.sam)} | {str(n.task_id) for n in w.due_for(w.gone)}
    assert seen.isdisjoint({done, future, nobody, gone, undated})


def test_the_celery_task_runs_the_same_thing() -> None:
    assert isinstance(due_notices_task.run(), int)
