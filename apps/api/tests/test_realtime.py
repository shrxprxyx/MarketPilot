"""Live board updates and presence (FR-COL-03): a card moved in one window reaches the others of
the same tenant, never another tenant's; a rolled-back change is never broadcast; tickets work
once; a removed member is cut off; presence lists a user once and expires."""

import asyncio
import json
from collections.abc import Iterator
from concurrent.futures import CancelledError
from contextlib import contextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from starlette.websockets import WebSocketDisconnect

import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.auth.stream_ticket import issue_ticket
from app.db.rls import set_rls_context
from app.main import app
from app.models.membership import Membership
from app.models.user import User
from app.realtime import events
from app.realtime import hub as hub_module
from app.realtime.hub import Conn, Hub, presence_list

_ADMIN = {"email": "rt-admin@example.com", "password": "realtime12345", "tenant_name": "Rt Co"}
_OTHER = {"email": "rt-other@example.com", "password": "realother12345", "tenant_name": "Rt B"}
_EMAILS = ("rt-admin@example.com", "rt-other@example.com", "rt-member@example.com",
           "rt-gone@example.com")
ORIGIN = "http://localhost:3000"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await session.execute(text("DELETE FROM tenants WHERE slug IN ('rt-co', 'rt-b')"))
            await session.execute(
                text("DELETE FROM users WHERE email = ANY(:e)"), {"e": list(_EMAILS)}
            )
            await session.commit()

    asyncio.run(_delete())


@pytest.fixture(scope="module")
def http() -> Any:
    # One client for the module, entered as a context, so every request and socket shares the
    # event loop the Redis subscription lives on.
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def _register(http: TestClient, creds: dict[str, str]) -> str:
    http.post("/api/v1/auth/register", json=creds)
    r = http.post(
        "/api/v1/auth/login", json={"email": creds["email"], "password": creds["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


@pytest.fixture(scope="module")
def admin(http: TestClient) -> str:
    return _register(http, _ADMIN)


@pytest.fixture(scope="module")
def other(http: TestClient) -> str:
    return _register(http, _OTHER)


@pytest.fixture(scope="module")
def tenant_id(http: TestClient, admin: str) -> UUID:
    return UUID(http.get("/api/v1/me", headers=_auth(admin)).json()["tenant_id"])


def _member(tenant_id: UUID, name: str, status: str = "active") -> tuple[str, UUID]:
    async def _make() -> tuple[str, UUID]:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(
                email=f"rt-{name}@example.com", hashed_password=hash_password("x-pass-1234")
            )
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role="member", status=status))
            await s.commit()
            return create_access_token(user.id, tenant_id, "member"), user.id

    return asyncio.run(_make())


def _client(http: TestClient, token: str, name: str) -> str:
    r = http.post("/api/v1/clients", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _card(http: TestClient, token: str, cid: str, title: str = "Card") -> dict[str, Any]:
    r = http.post(
        "/api/v1/tasks", json={"client_id": cid, "title": title}, headers=_auth(token)
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def _ticket(http: TestClient, token: str) -> str:
    r = http.post("/api/v1/auth/stream-ticket", headers=_auth(token))
    assert r.status_code == 200, r.text
    return str(r.json()["ticket"])


@contextmanager
def _connect(http: TestClient, token: str) -> Iterator[Any]:
    """An open socket. The test client cancels the app the moment it hangs up, so a handler that
    still has its Redis clean-up to do can be cut short; a real server does not do that, so the
    cancellation is not a failure here."""
    session = http.websocket_connect(
        f"/api/v1/ws/tasks?ticket={_ticket(http, token)}", headers={"origin": ORIGIN}
    )
    ws = session.__enter__()
    try:
        yield ws
    finally:
        try:
            session.__exit__(None, None, None)
        except CancelledError:
            pass


def _event(ws: Any) -> dict[str, Any]:
    """The next board event, skipping presence and pings."""
    while True:
        frame = dict(ws.receive_json())
        if frame["type"] not in ("presence", "ping"):
            return frame


def _refused(http: TestClient, url: str, headers: dict[str, str] | None = None) -> int:
    with pytest.raises(WebSocketDisconnect) as gone:
        with http.websocket_connect(url, headers=headers or {"origin": ORIGIN}):
            pass
    return int(gone.value.code)


class TestAuthentication:
    def test_a_ticket_works_once(self, http: TestClient, admin: str) -> None:
        url = f"/api/v1/ws/tasks?ticket={_ticket(http, admin)}"
        with http.websocket_connect(url, headers={"origin": ORIGIN}) as ws:
            ws.send_text('{"type":"ping"}')
            assert ws.receive_json()["type"] in ("pong", "presence")
        assert _refused(http, url) == 4401

    def test_no_ticket_or_a_made_up_one_is_refused(self, http: TestClient) -> None:
        assert _refused(http, "/api/v1/ws/tasks") == 4401
        assert _refused(http, "/api/v1/ws/tasks?ticket=nope") == 4401

    def test_a_page_from_another_site_is_refused(
        self, http: TestClient, admin: str
    ) -> None:
        url = f"/api/v1/ws/tasks?ticket={_ticket(http, admin)}"
        assert _refused(http, url, {"origin": "https://evil.example"}) == 4401

    def test_a_deactivated_member_is_refused(self, http: TestClient, tenant_id: UUID) -> None:
        _, user_id = _member(tenant_id, "gone", status="deactivated")
        ticket = asyncio.run(issue_ticket(user_id, tenant_id))
        assert _refused(http, f"/api/v1/ws/tasks?ticket={ticket}") == 4403


class TestEvents:
    def test_a_move_reaches_the_other_window_of_the_same_tenant_only(
        self, http: TestClient, admin: str, other: str
    ) -> None:
        cid = _client(http, admin, "Live Client")
        card = _card(http, admin, cid)
        with _connect(http, admin) as a, _connect(http, admin) as b, _connect(http, other) as c:
            r = http.patch(
                f"/api/v1/tasks/{card['id']}",
                json={"version": card["version"], "status": "doing"},
                headers=_auth(admin),
            )
            assert r.status_code == 200
            for window in (a, b):
                got = _event(window)
                assert got["type"] == "task.updated"
                assert got["task"]["id"] == card["id"] and got["task"]["status"] == "doing"
                assert got["task"]["version"] > card["version"]
            # The other tenant's next event is its own card, so ours never reached it.
            their = _card(http, other, _client(http, other, "Their Client"), "Theirs")
            assert _event(c)["task"]["id"] == their["id"]

    def test_created_and_deleted_cards_are_announced(self, http: TestClient, admin: str) -> None:
        cid = _client(http, admin, "Live Client 2")
        with _connect(http, admin) as ws:
            card = _card(http, admin, cid, "Fresh")
            assert _event(ws)["type"] == "task.created"
            http.delete(f"/api/v1/tasks/{card['id']}", headers=_auth(admin))
            assert _event(ws) == {"type": "task.deleted", "id": card["id"]}

    def test_a_refused_change_is_not_announced(self, http: TestClient, admin: str) -> None:
        cid = _client(http, admin, "Live Client 3")
        card = _card(http, admin, cid)
        with _connect(http, admin) as ws:
            stale = http.patch(
                f"/api/v1/tasks/{card['id']}",
                json={"version": card["version"] + 5, "status": "review"},
                headers=_auth(admin),
            )
            assert stale.status_code == 409
            good = http.patch(
                f"/api/v1/tasks/{card['id']}",
                json={"version": card["version"], "title": "Renamed"},
                headers=_auth(admin),
            )
            # The first event is the good change: the refused one published nothing.
            assert _event(ws)["task"]["title"] == "Renamed"
            assert good.json()["version"] == card["version"] + 1

    def test_a_comment_tells_open_windows_the_new_count(
        self, http: TestClient, admin: str
    ) -> None:
        card = _card(http, admin, _client(http, admin, "Live Client 4"))
        with _connect(http, admin) as ws:
            http.post(
                f"/api/v1/tasks/{card['id']}/comments",
                json={"body": "Looks good", "mentions": []},
                headers=_auth(admin),
            )
            assert _event(ws) == {"type": "comment.created", "task_id": card["id"], "count": 1}

    def test_a_removed_member_is_cut_off_at_once(
        self, http: TestClient, admin: str, tenant_id: UUID
    ) -> None:
        token, user_id = _member(tenant_id, "member")
        listing = http.get("/api/v1/members", headers=_auth(admin)).json()["items"]
        membership = next(m for m in listing if m["user_id"] == str(user_id))
        with _connect(http, token) as ws:
            http.delete(f"/api/v1/members/{membership['id']}", headers=_auth(admin))
            with pytest.raises(WebSocketDisconnect) as gone:
                while True:
                    ws.receive_json()
            assert gone.value.code == 4403


class TestLimits:
    def test_an_oversized_frame_closes_that_socket_only(
        self, http: TestClient, admin: str
    ) -> None:
        cid = _client(http, admin, "Live Client 5")
        with _connect(http, admin) as good:
            with _connect(http, admin) as bad:
                bad.send_text("x" * 5000)
                with pytest.raises(WebSocketDisconnect) as gone:
                    while True:
                        bad.receive_json()
                assert gone.value.code == 4408
            _card(http, admin, cid)
            assert _event(good)["type"] == "task.created"

    def test_a_flood_closes_that_socket(self, http: TestClient, admin: str) -> None:
        with _connect(http, admin) as ws:
            for _ in range(40):
                ws.send_text('{"type":"ping"}')
            with pytest.raises(WebSocketDisconnect) as gone:
                while True:
                    ws.receive_json()
            assert gone.value.code == 4408

    def test_unknown_frames_are_ignored_and_counted(self, http: TestClient, admin: str) -> None:
        before = hub_module.hub.unknown_frames
        with _connect(http, admin) as ws:
            ws.send_text('{"type":"nonsense"}')
            ws.send_text("not json")
            ws.send_text('{"type":"ping"}')
            while ws.receive_json()["type"] != "pong":
                pass
        assert hub_module.hub.unknown_frames == before + 2


class _FakeSocket:
    """Stands in for a WebSocket on a second hub, as if it were another API process."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_text(self, text_: str) -> None:
        self.sent.append(json.loads(text_))

    async def close(self, code: int = 1000) -> None:
        self.sent.append({"closed": code})


class TestFanOutAndPresence:
    def test_an_event_written_through_one_process_reaches_sockets_on_another(self) -> None:
        async def run() -> list[dict[str, Any]]:
            tenant, task = uuid4(), uuid4()
            second_process = Hub()
            fake = _FakeSocket()
            conn = Conn(ws=fake, user_id=uuid4(), tenant_id=tenant, name="x")  # type: ignore[arg-type]
            await second_process.register(conn)
            await asyncio.sleep(0.5)  # the subscription is up
            await events.task_deleted(tenant, task)
            await asyncio.sleep(0.5)
            await second_process.unregister(conn)
            await second_process.stop()
            return fake.sent

        sent = asyncio.run(run())
        assert {"type": "task.deleted"}.items() <= next(
            s for s in sent if s.get("type") == "task.deleted"
        ).items()

    def test_presence_lists_a_user_once_and_drops_them_after_a_minute(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = [1_000_000.0]
        monkeypatch.setattr(hub_module, "_now", lambda: clock[0])

        async def run() -> tuple[list[str], list[str], list[str]]:
            tenant, other_tenant, user = uuid4(), uuid4(), uuid4()
            h = Hub()
            two_tabs = [
                Conn(ws=_FakeSocket(), user_id=user, tenant_id=tenant, name="ann")  # type: ignore[arg-type]
                for _ in range(2)
            ]
            stranger = Conn(
                ws=_FakeSocket(), user_id=uuid4(), tenant_id=other_tenant, name="eve"  # type: ignore[arg-type]
            )
            for conn in (*two_tabs, stranger):
                await h.touch(conn)
            now = [u["name"] for u in await presence_list(tenant)]
            clock[0] += 59
            still = [u["name"] for u in await presence_list(tenant)]
            clock[0] += 2
            later = [u["name"] for u in await presence_list(tenant)]
            return now, still, later

        now, still, later = asyncio.run(run())
        assert now == ["ann"]  # once, with two tabs, and not the other tenant's eve
        assert still == ["ann"]
        assert later == []

    def test_a_burst_of_changes_is_one_presence_message_a_second(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sent: list[dict[str, Any]] = []

        async def fake_publish(tenant_id: UUID, event: dict[str, Any]) -> None:
            sent.append(event)

        monkeypatch.setattr(hub_module, "publish", fake_publish)

        async def run() -> None:
            h, tenant = Hub(), uuid4()
            for _ in range(5):
                h.request_broadcast(tenant)
            await asyncio.sleep(0.3)

        asyncio.run(run())
        assert [e["type"] for e in sent] == ["presence"]
