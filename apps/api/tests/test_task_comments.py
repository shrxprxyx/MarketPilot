"""Comments and notifications over HTTP (FR-COL-02): who may write, edit and read what."""

import asyncio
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

_ADMIN = {"email": "cmt-admin@example.com", "password": "cmtpass12345678", "tenant_name": "Cmt Co"}
_OTHER = {"email": "cmt-other@example.com", "password": "cmtother12345678", "tenant_name": "Cmt B"}
_NAMES = ("sam", "kim", "gone")
_EMAILS = (_ADMIN["email"], _OTHER["email"], *(f"cmt-{n}@example.com" for n in _NAMES))


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(creds: dict[str, str]) -> str:
    client.post("/api/v1/auth/register", json=creds)
    r = client.post(
        "/api/v1/auth/login", json={"email": creds["email"], "password": creds["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


def _member(tenant_id: UUID, name: str, role: str, status: str = "active") -> tuple[str, UUID]:
    async def _make() -> tuple[str, UUID]:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(email=f"cmt-{name}@example.com", hashed_password=hash_password("x-pass-1"))
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role=role, status=status))
            await s.commit()
            return create_access_token(user.id, tenant_id, role), user.id

    return asyncio.run(_make())


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await s.execute(text("DELETE FROM tenants WHERE slug IN ('cmt-co', 'cmt-b')"))
            await s.execute(text("DELETE FROM users WHERE email = ANY(:e)"), {"e": list(_EMAILS)})
            await s.commit()

    asyncio.run(_delete())


class World:
    def __init__(self) -> None:
        self.admin = _register(_ADMIN)
        self.other = _register(_OTHER)
        self.tenant = UUID(client.get("/api/v1/me", headers=_auth(self.admin)).json()["tenant_id"])
        self.sam, self.sam_id = _member(self.tenant, "sam", "member")
        self.kim, self.kim_id = _member(self.tenant, "kim", "member")
        self.gone_id = _member(self.tenant, "gone", "member", "inactive")[1]
        cid = client.post("/api/v1/clients", json={"name": "Acme"}, headers=_auth(self.admin))
        self.client_id = cid.json()["id"]

    def card(self, **body: Any) -> str:
        r = client.post(
            "/api/v1/tasks",
            json={"client_id": self.client_id, "title": "Launch post"} | body,
            headers=_auth(self.admin),
        )
        assert r.status_code == 201, r.text
        return str(r.json()["id"])


@pytest.fixture(scope="module")
def w() -> World:
    return World()


def _say(
    w: World, token: str, card: str, body: str = "Hello", mentions: list[UUID] | None = None
) -> Any:
    return client.post(
        f"/api/v1/tasks/{card}/comments",
        json={"body": body, "mentions": [str(m) for m in mentions or []]},
        headers=_auth(token),
    )


def _inbox(token: str, **params: Any) -> list[dict[str, Any]]:
    r = client.get("/api/v1/notifications", params=params, headers=_auth(token))
    assert r.status_code == 200, r.text
    return list(r.json()["items"])


def test_anyone_can_comment_and_the_thread_reads_oldest_first(w: World) -> None:
    card = w.card()
    assert _say(w, w.sam, card, "first").status_code == 201
    assert _say(w, w.kim, card, "second").status_code == 201
    r = client.get(f"/api/v1/tasks/{card}/comments", headers=_auth(w.admin))
    assert [c["body"] for c in r.json()["items"]] == ["first", "second"]
    assert r.json()["items"][0]["author_id"] == str(w.sam_id)


def test_the_thread_pages_with_a_cursor(w: World) -> None:
    card = w.card()
    for n in range(3):
        _say(w, w.admin, card, f"c{n}")
    first = client.get(f"/api/v1/tasks/{card}/comments?limit=2", headers=_auth(w.admin)).json()
    assert [c["body"] for c in first["items"]] == ["c0", "c1"]
    rest = client.get(
        f"/api/v1/tasks/{card}/comments?limit=2&cursor={first['next_cursor']}",
        headers=_auth(w.admin),
    ).json()
    assert [c["body"] for c in rest["items"]] == ["c2"]
    assert rest["next_cursor"] is None


def test_markup_and_everyone_are_stored_as_text_and_tell_nobody(w: World) -> None:
    card = w.card()
    before = len(_inbox(w.sam))
    body = "<script>alert(1)</script> @everyone"
    r = _say(w, w.admin, card, body)
    assert r.status_code == 201
    assert r.json()["body"] == body
    assert len(_inbox(w.sam)) == before


def test_bad_bodies_are_refused(w: World) -> None:
    card = w.card()
    assert _say(w, w.admin, card, "   ").status_code == 422
    assert _say(w, w.admin, card, "x" * 4001).status_code == 422


def test_mentioning_outsiders_or_a_deactivated_member_is_refused(w: World) -> None:
    card = w.card()
    other = client.get("/api/v1/me", headers=_auth(w.other)).json()["user_id"]
    for who in (UUID(other), w.gone_id, uuid4()):
        assert _say(w, w.admin, card, "hi", [who]).status_code == 422
    r = client.get(f"/api/v1/tasks/{card}/comments", headers=_auth(w.admin))
    assert r.json()["items"] == []


def test_a_valid_mention_notifies_once_and_the_comment_tells_the_assignee(w: World) -> None:
    card = w.card(assignee_id=str(w.sam_id))
    _say(w, w.admin, card, "ping", [w.kim_id])
    kim = [n for n in _inbox(w.kim) if n["task_id"] == card]
    sam = [n for n in _inbox(w.sam) if n["task_id"] == card]
    assert [n["type"] for n in kim] == ["mentioned"]
    assert sorted(n["type"] for n in sam) == ["comment_on_my_task", "task_assigned"]


def test_another_workspace_cannot_see_or_write_comments(w: World) -> None:
    card = w.card()
    assert client.get(f"/api/v1/tasks/{card}/comments", headers=_auth(w.other)).status_code == 404
    assert _say(w, w.other, card).status_code == 404


def test_only_the_author_or_a_manager_can_edit_or_delete(w: World) -> None:
    card = w.card()
    cid = _say(w, w.sam, card, "mine").json()["id"]
    url = f"/api/v1/task-comments/{cid}"
    assert client.patch(url, json={"body": "hack"}, headers=_auth(w.kim)).status_code == 403
    assert client.delete(url, headers=_auth(w.kim)).status_code == 403
    edited = client.patch(url, json={"body": "better"}, headers=_auth(w.sam))
    assert edited.status_code == 200
    assert edited.json()["body"] == "better"
    assert edited.json()["edited_at"] is not None
    assert client.patch(url, json={"body": "ok"}, headers=_auth(w.admin)).status_code == 200
    assert client.delete(url, headers=_auth(w.admin)).status_code == 204
    assert client.delete(url, headers=_auth(w.admin)).status_code == 404


def test_an_edit_tells_only_people_it_newly_mentions(w: World) -> None:
    card = w.card()
    cid = _say(w, w.admin, card, "hi", [w.sam_id]).json()["id"]
    url = f"/api/v1/task-comments/{cid}"
    client.patch(
        url, json={"body": "hi again", "mentions": [str(w.sam_id), str(w.kim_id)]},
        headers=_auth(w.admin),
    )
    assert [n["type"] for n in _inbox(w.sam) if n["task_id"] == card] == ["mentioned"]
    assert [n["type"] for n in _inbox(w.kim) if n["task_id"] == card] == ["mentioned"]


def test_a_user_reads_and_marks_only_their_own_notifications(w: World) -> None:
    card = w.card(assignee_id=str(w.sam_id))
    mine = [n for n in _inbox(w.sam) if n["task_id"] == card][0]
    assert mine["read_at"] is None
    count = client.get("/api/v1/notifications/unread-count", headers=_auth(w.sam)).json()["count"]
    assert count >= 1
    # A colleague cannot see it in their list nor mark it read.
    assert mine["id"] not in [n["id"] for n in _inbox(w.kim)]
    read = f"/api/v1/notifications/{mine['id']}/read"
    assert client.post(read, headers=_auth(w.kim)).status_code == 404
    assert client.post(read, headers=_auth(w.admin)).status_code == 404
    again = [n for n in _inbox(w.sam) if n["id"] == mine["id"]][0]
    assert again["read_at"] is None

    done = client.post(f"/api/v1/notifications/{mine['id']}/read", headers=_auth(w.sam))
    assert done.status_code == 200
    assert done.json()["read_at"] is not None
    assert mine["id"] not in [n["id"] for n in _inbox(w.sam, unread_only=True)]


def test_read_all_clears_the_count_for_that_user_only(w: World) -> None:
    w.card(assignee_id=str(w.sam_id))
    w.card(assignee_id=str(w.kim_id))
    assert client.post("/api/v1/notifications/read-all", headers=_auth(w.sam)).status_code == 204

    def count(token: str) -> int:
        r = client.get("/api/v1/notifications/unread-count", headers=_auth(token))
        return int(r.json()["count"])

    assert count(w.sam) == 0
    assert count(w.kim) >= 1


def test_notifications_page_newest_first(w: World) -> None:
    for _ in range(3):
        w.card(assignee_id=str(w.kim_id))
    page = client.get("/api/v1/notifications?limit=2", headers=_auth(w.kim)).json()
    assert len(page["items"]) == 2
    assert page["next_cursor"]
    assert page["items"][0]["created_at"] >= page["items"][1]["created_at"]
    nxt = client.get(
        f"/api/v1/notifications?limit=2&cursor={page['next_cursor']}", headers=_auth(w.kim)
    ).json()
    assert {n["id"] for n in nxt["items"]}.isdisjoint({n["id"] for n in page["items"]})
