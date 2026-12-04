"""The Kanban board (FR-COL-01, FR-COL-02): every role works cards, admins and managers plan
them, a stale write is refused (decision D1), and a dropped card lands where it was dropped."""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.main import app
from app.models.membership import Membership
from app.models.task import Task
from app.models.user import User
from app.tasks.service import apply_status

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {
    "email": "board-admin@example.com", "password": "boardpass12345", "tenant_name": "Board Co"
}
_OTHER = {
    "email": "board-other@example.com", "password": "boardother12345", "tenant_name": "Board B"
}
_EMAILS = (
    "board-admin@example.com",
    "board-other@example.com",
    "board-member@example.com",
    "board-manager@example.com",
    "board-gone@example.com",
)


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
            await session.execute(
                text("DELETE FROM tenants WHERE slug IN ('board-co', 'board-b')")
            )
            await session.execute(
                text("DELETE FROM users WHERE email = ANY(:e)"), {"e": list(_EMAILS)}
            )
            await session.commit()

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


def _member(tenant_id: UUID, name: str, role: str, status: str = "active") -> tuple[str, UUID]:
    async def _make() -> tuple[str, UUID]:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(
                email=f"board-{name}@example.com", hashed_password=hash_password("x-pass-1234")
            )
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role=role, status=status))
            await s.commit()
            return create_access_token(user.id, tenant_id, role), user.id

    return asyncio.run(_make())


@pytest.fixture(scope="module")
def member(tenant_id: UUID) -> tuple[str, UUID]:
    return _member(tenant_id, "member", "member")


@pytest.fixture(scope="module")
def manager(tenant_id: UUID) -> tuple[str, UUID]:
    return _member(tenant_id, "manager", "manager")


@pytest.fixture(scope="module")
def gone(tenant_id: UUID) -> tuple[str, UUID]:
    return _member(tenant_id, "gone", "member", status="deactivated")


@pytest.fixture(scope="module")
def client_id(admin_token: str) -> str:
    r = client.post("/api/v1/clients", json={"name": "Board Client"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _make(token: str, cid: str, title: str = "Card", **extra: Any) -> dict[str, Any]:
    r = client.post(
        "/api/v1/tasks", json={"client_id": cid, "title": title, **extra}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def _patch(token: str, task: dict[str, Any], **body: Any) -> Any:
    return client.patch(
        f"/api/v1/tasks/{task['id']}",
        json={"version": task["version"], **body},
        headers=_auth(token),
    )


def _column(token: str, status: str, cid: str | None = None) -> list[dict[str, Any]]:
    params = {"status": status} | ({"client_id": cid} if cid else {})
    r = client.get("/api/v1/tasks", params=params, headers=_auth(token))
    assert r.status_code == 200, r.text
    return list(r.json()["items"])


class TestStatusRules:
    def _task(self) -> Task:
        return Task(status="todo", started_at=None, completed_at=None)

    def test_started_at_is_set_once_when_a_card_first_leaves_todo(self) -> None:
        task = self._task()
        first = datetime(2026, 1, 1, tzinfo=UTC)
        apply_status(task, "doing", first)
        apply_status(task, "review", datetime(2026, 1, 2, tzinfo=UTC))
        assert task.started_at == first

    def test_completed_at_follows_done_and_is_cleared_on_reopen(self) -> None:
        task = self._task()
        done = datetime(2026, 1, 3, tzinfo=UTC)
        apply_status(task, "done", done)
        assert task.completed_at == done and task.started_at == done
        apply_status(task, "doing", datetime(2026, 1, 4, tzinfo=UTC))
        assert task.completed_at is None and task.started_at == done

    def test_the_same_status_changes_nothing(self) -> None:
        task = self._task()
        apply_status(task, "todo")
        assert task.started_at is None


class TestWhoMayDoWhat:
    def test_a_manager_creates_and_a_member_does_not(
        self, admin_token: str, member: tuple[str, UUID], manager: tuple[str, UUID], client_id: str
    ) -> None:
        _make(manager[0], client_id)
        r = client.post(
            "/api/v1/tasks", json={"client_id": client_id, "title": "x"}, headers=_auth(member[0])
        )
        assert r.status_code == 403

    def test_a_member_moves_a_card_but_cannot_reassign_it(
        self, admin_token: str, member: tuple[str, UUID], client_id: str
    ) -> None:
        card = _make(admin_token, client_id)
        moved = _patch(member[0], card, status="doing")
        assert moved.status_code == 200 and moved.json()["status"] == "doing"
        refused = _patch(member[0], moved.json(), assignee_id=str(member[1]))
        assert refused.status_code == 403
        refused = _patch(member[0], moved.json(), title="Renamed")
        assert refused.status_code == 403

    def test_a_member_cannot_delete(
        self, admin_token: str, member: tuple[str, UUID], client_id: str
    ) -> None:
        card = _make(admin_token, client_id)
        r = client.delete(f"/api/v1/tasks/{card['id']}", headers=_auth(member[0]))
        assert r.status_code == 403

    def test_an_admin_deletes_and_it_is_audited(self, admin_token: str, client_id: str) -> None:
        card = _make(admin_token, client_id, title="Doomed")
        r = client.delete(f"/api/v1/tasks/{card['id']}", headers=_auth(admin_token))
        assert r.status_code == 204
        assert _patch(admin_token, card, title="x").status_code == 404
        log = client.get("/api/v1/audit-log?action=task.deleted", headers=_auth(admin_token))
        assert any(row["entity_id"] == card["id"] for row in log.json()["items"])

    def test_another_tenant_gets_404_everywhere(
        self, admin_token: str, other_token: str, client_id: str
    ) -> None:
        card = _make(admin_token, client_id)
        assert _patch(other_token, card, status="doing").status_code == 404
        gone = client.delete(f"/api/v1/tasks/{card['id']}", headers=_auth(other_token))
        assert gone.status_code == 404
        listed = client.get("/api/v1/tasks", headers=_auth(other_token)).json()["items"]
        assert all(t["id"] != card["id"] for t in listed)
        r = client.post(
            "/api/v1/tasks", json={"client_id": client_id, "title": "x"}, headers=_auth(other_token)
        )
        assert r.status_code == 404  # the client is not theirs


class TestVersions:
    def test_a_fresh_version_bumps_and_a_stale_one_changes_nothing(
        self, admin_token: str, client_id: str
    ) -> None:
        card = _make(admin_token, client_id)
        assert card["version"] == 1
        ok = _patch(admin_token, card, title="Second")
        assert ok.status_code == 200 and ok.json()["version"] == 2
        stale = _patch(admin_token, card, title="Third")  # still sends version 1
        assert stale.status_code == 409
        body = stale.json()
        assert body["current"]["title"] == "Second" and body["current"]["version"] == 2
        again = client.get("/api/v1/tasks", headers=_auth(admin_token)).json()["items"]
        assert next(t for t in again if t["id"] == card["id"])["title"] == "Second"

    def test_two_writers_with_the_same_version_leave_one_winner(
        self, admin_token: str, client_id: str
    ) -> None:
        card = _make(admin_token, client_id)
        first = _patch(admin_token, card, priority="p1")
        second = _patch(admin_token, card, priority="p4")
        assert (first.status_code, second.status_code) == (200, 409)

    def test_an_empty_patch_and_a_cleared_title_are_refused(
        self, admin_token: str, client_id: str
    ) -> None:
        card = _make(admin_token, client_id)
        assert _patch(admin_token, card).status_code == 422
        assert _patch(admin_token, card, title=None).status_code == 422


class TestTimestamps:
    def test_started_once_completed_on_done_cleared_on_reopen(
        self, admin_token: str, client_id: str
    ) -> None:
        card = _make(admin_token, client_id)
        assert card["started_at"] is None
        doing = _patch(admin_token, card, status="doing").json()
        started = doing["started_at"]
        assert started and doing["completed_at"] is None
        done = _patch(admin_token, doing, status="done").json()
        assert done["completed_at"] and done["started_at"] == started
        reopened = _patch(admin_token, done, status="review").json()
        assert reopened["completed_at"] is None and reopened["started_at"] == started


class TestAssignee:
    def test_assign_audits_and_clears(
        self, admin_token: str, member: tuple[str, UUID], client_id: str
    ) -> None:
        card = _make(admin_token, client_id)
        assigned = _patch(admin_token, card, assignee_id=str(member[1]), due_date="2030-01-05")
        assert assigned.status_code == 200
        assert assigned.json()["assignee_id"] == str(member[1])
        assert assigned.json()["due_date"] == "2030-01-05"
        log = client.get("/api/v1/audit-log?action=task.assigned", headers=_auth(admin_token))
        assert any(row["entity_id"] == card["id"] for row in log.json()["items"])
        cleared = _patch(admin_token, assigned.json(), assignee_id=None, due_date=None)
        assert cleared.json()["assignee_id"] is None and cleared.json()["due_date"] is None

    def test_an_assignee_from_another_tenant_or_a_deactivated_member_is_refused(
        self,
        admin_token: str,
        other_token: str,
        gone: tuple[str, UUID],
        client_id: str,
    ) -> None:
        stranger = UUID(client.get("/api/v1/me", headers=_auth(other_token)).json()["user_id"])
        card = _make(admin_token, client_id)
        assert _patch(admin_token, card, assignee_id=str(stranger)).status_code == 422
        assert _patch(admin_token, card, assignee_id=str(gone[1])).status_code == 422
        r = client.post(
            "/api/v1/tasks",
            json={"client_id": client_id, "title": "x", "assignee_id": str(stranger)},
            headers=_auth(admin_token),
        )
        assert r.status_code == 422


class TestOrdering:
    def _fresh_client(self, admin_token: str, name: str) -> str:
        r = client.post("/api/v1/clients", json={"name": name}, headers=_auth(admin_token))
        return str(r.json()["id"])

    def test_a_new_card_goes_to_the_bottom_and_a_drop_lands_between_two_others(
        self, admin_token: str
    ) -> None:
        cid = self._fresh_client(admin_token, "Order A")
        a, b, c = (_make(admin_token, cid, title=t, status="review") for t in "ABC")
        # A, B, C. Drop C under A: A, C, B.
        moved = _patch(admin_token, c, after_id=a["id"])
        assert moved.status_code == 200
        titles = [t["title"] for t in _column(admin_token, "review", cid)]
        assert titles == ["A", "C", "B"]
        # Drop B at the top.
        _patch(admin_token, b, after_id=None)
        titles = [t["title"] for t in _column(admin_token, "review", cid)]
        assert titles == ["B", "A", "C"]

    def test_a_card_moved_to_another_column_lands_after_the_card_it_was_dropped_on(
        self, admin_token: str
    ) -> None:
        cid = self._fresh_client(admin_token, "Order B")
        x, y = (_make(admin_token, cid, title=t, status="doing") for t in "XY")
        card = _make(admin_token, cid, title="Z")
        r = _patch(admin_token, card, status="doing", after_id=x["id"])
        assert r.status_code == 200
        assert [t["title"] for t in _column(admin_token, "doing", cid)] == ["X", "Z", "Y"]
        assert y  # the third card stayed at the bottom

    def test_dropping_after_a_card_in_another_column_is_refused(self, admin_token: str) -> None:
        cid = self._fresh_client(admin_token, "Order C")
        elsewhere = _make(admin_token, cid, status="done")
        card = _make(admin_token, cid)
        refused = _patch(admin_token, card, status="doing", after_id=elsewhere["id"])
        assert refused.status_code == 422

    def test_thirty_drops_into_the_same_gap_keep_their_order(self, admin_token: str) -> None:
        cid = self._fresh_client(admin_token, "Order D")
        first = _make(admin_token, cid, title="first", status="review")
        _make(admin_token, cid, title="last", status="review")
        dropped = []
        for i in range(32):
            card = _make(admin_token, cid, title=f"d{i}")
            moved = _patch(admin_token, card, status="review", after_id=first["id"])
            assert moved.status_code == 200, moved.text
            dropped.append(f"d{i}")
        titles = [t["title"] for t in _column(admin_token, "review", cid)]
        # Each drop goes straight under "first", so the last one dropped is nearest to it.
        assert titles == ["first", *reversed(dropped), "last"]
        positions = [t["position"] for t in _column(admin_token, "review", cid)]
        assert positions == sorted(set(positions))


class TestListing:
    def test_filters_and_paging(
        self, admin_token: str, member: tuple[str, UUID], client_id: str
    ) -> None:
        r = client.post("/api/v1/clients", json={"name": "Filter Co"}, headers=_auth(admin_token))
        cid = str(r.json()["id"])
        a = _make(admin_token, cid, title="a", priority="p1", due_date="2030-01-01")
        _make(admin_token, cid, title="b", priority="p2", due_date="2031-01-01")
        _make(admin_token, cid, title="c", priority="p2")
        _patch(admin_token, a, assignee_id=str(member[1]))
        get = lambda **p: client.get(  # noqa: E731
            "/api/v1/tasks", params={"client_id": cid} | p, headers=_auth(admin_token)
        ).json()["items"]
        assert [t["title"] for t in get(priority="p1")] == ["a"]
        assert [t["title"] for t in get(assignee_id=str(member[1]))] == ["a"]
        assert sorted(t["title"] for t in get(due_before="2030-06-01")) == ["a"]
        assert len(get()) == 3

        first = client.get(
            "/api/v1/tasks", params={"client_id": cid, "limit": 2}, headers=_auth(admin_token)
        ).json()
        assert len(first["items"]) == 2 and first["next_cursor"]
        rest = client.get(
            "/api/v1/tasks",
            params={"client_id": cid, "limit": 2, "cursor": first["next_cursor"]},
            headers=_auth(admin_token),
        ).json()
        assert len(rest["items"]) == 1 and rest["next_cursor"] is None
        bad = client.get("/api/v1/tasks", params={"cursor": "nonsense"}, headers=_auth(admin_token))
        assert bad.status_code == 422

    def test_every_role_sees_who_a_card_can_go_to_but_not_deactivated_members_or_other_tenants(
        self,
        admin_token: str,
        member: tuple[str, UUID],
        gone: tuple[str, UUID],
        other_token: str,
    ) -> None:
        for token in (member[0], admin_token):
            r = client.get("/api/v1/tasks/assignees", headers=_auth(token))
            assert r.status_code == 200
            emails = [row["email"] for row in r.json()["items"]]
            assert "board-member@example.com" in emails
            assert "board-gone@example.com" not in emails
            assert "board-other@example.com" not in emails

    def test_a_member_can_read_the_board(self, member: tuple[str, UUID]) -> None:
        assert client.get("/api/v1/tasks", headers=_auth(member[0])).status_code == 200

    def test_the_card_keeps_the_hours_it_was_given(self, admin_token: str, client_id: str) -> None:
        card = _make(admin_token, client_id, effort_hours=2.25)
        assert card["effort_hours"] in (2.2, 2.3)
