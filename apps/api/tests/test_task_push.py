"""Sending one card to Trello (Part 7c): who may, what the card says, that asking again never makes
a second card, and what is shown and kept when Trello says no. Trello is a stub; the database is
real, so the link, the audit row and the tenant checks are the real ones."""

import asyncio
import json
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.integrations import service
from app.integrations.trello import Trello
from app.main import app
from app.models.membership import Membership
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "tp-admin@example.com", "password": "tppass12345678", "tenant_name": "TP Co"}
_OTHER = {"email": "tp-other@example.com", "password": "tpother12345678", "tenant_name": "TP B"}
EMAILS = ("tp-admin", "tp-other", "tp-manager", "tp-member")
KEY, TOKEN, SECRET = "k3yk3yk3y", "t0k3nt0k3n", "echoed-body-secret"
TRELLO = {"api_key": KEY, "token": TOKEN}
CARD_URL = "https://trello.com/c/AbCd1234"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(creds: dict[str, str]) -> str:
    client.post("/api/v1/auth/register", json=creds)
    r = client.post(
        "/api/v1/auth/login", json={"email": creds["email"], "password": creds["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


def _user(tenant_id: UUID, name: str, role: str) -> str:
    async def _make() -> str:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(email=f"{name}@example.com", hashed_password=hash_password("x-pass-1234"))
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role=role))
            await s.commit()
            return create_access_token(user.id, tenant_id, role)

    return asyncio.run(_make())


def _sql(tenant_id: UUID, statement: str, **params: Any) -> list[Any]:
    async def _go() -> list[Any]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            result = await s.execute(text(statement), params)
            rows = list(result.all()) if result.returns_rows else []
            await s.commit()
            return rows

    return asyncio.run(_go())


@pytest.fixture(scope="module")
def _cleanup() -> Iterator[None]:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await session.execute(text("DELETE FROM tenants WHERE name IN ('TP Co', 'TP B')"))
            emails = ", ".join(f"'{e}@example.com'" for e in EMAILS)
            await session.execute(text(f"DELETE FROM users WHERE email IN ({emails})"))
            await session.commit()

    asyncio.run(_delete())
    yield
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


@pytest.fixture(scope="module")
def manager(tenant_id: UUID) -> str:
    return _user(tenant_id, "tp-manager", "manager")


@pytest.fixture(scope="module")
def member(tenant_id: UUID) -> str:
    return _user(tenant_id, "tp-member", "member")


@pytest.fixture(scope="module")
def client_id(admin: str) -> str:
    r = client.post("/api/v1/clients", json={"name": "TP Client"}, headers=_auth(admin))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


class TrelloStub:
    """A stub Trello that keeps its cards, and can be told to answer the next card with a status."""

    def __init__(self) -> None:
        self.cards: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []
        self.fail_next: int | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        route = (request.method, request.url.path)
        if route == ("GET", "/1/members/me"):
            return httpx.Response(200, json={"username": "agency"})
        if route == ("GET", "/1/members/me/boards"):
            return httpx.Response(200, json=[{"id": "b1", "name": "Launch"}])
        if route == ("GET", "/1/boards/b1/lists"):
            return httpx.Response(200, json=[{"id": "l1", "name": "To do"}])
        if route == ("POST", "/1/cards"):
            if self.fail_next:
                status, self.fail_next = self.fail_next, None
                return httpx.Response(status, text=SECRET)
            card = json.loads(request.content)
            self.cards.append(card)
            return httpx.Response(
                200, json={"id": f"c{len(self.cards)}", "shortUrl": f"{CARD_URL}{len(self.cards)}"}
            )
        return httpx.Response(404, text=SECRET)


async def _allow(url: str) -> None:
    return None


@pytest.fixture
def trello(monkeypatch: pytest.MonkeyPatch) -> TrelloStub:
    stub = TrelloStub()
    monkeypatch.setitem(
        service.PROVIDERS, "trello", Trello(transport=httpx.MockTransport(stub), check=_allow)
    )
    return stub


@pytest.fixture(autouse=True)
def _clean_state(tenant_id: UUID) -> Iterator[None]:
    for statement in ("DELETE FROM integrations", "DELETE FROM tasks"):
        _sql(tenant_id, statement)
    yield
    for statement in ("DELETE FROM integrations", "DELETE FROM tasks"):
        _sql(tenant_id, statement)


@pytest.fixture
def connected(trello: TrelloStub, admin: str) -> TrelloStub:
    r = client.post("/api/v1/integrations/trello", json=TRELLO, headers=_auth(admin))
    assert r.status_code == 201, r.text
    trello.requests.clear()
    return trello


def _card(token: str, client_id: str, **over: Any) -> str:
    body = {"client_id": client_id, "title": "Write the launch post", "priority": "p1",
            "description": "Do after: 2", "due_date": "2026-12-20", **over}
    r = client.post("/api/v1/tasks", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _push(token: str, task: str, target: str = "l1", provider: str = "trello") -> Any:
    return client.post(
        f"/api/v1/tasks/{task}/push", json={"provider": provider, "target": target},
        headers=_auth(token),
    )


# ---------- the pickers ----------


def test_the_boards_and_a_boards_lists_are_offered_to_choose_from(
    connected: TrelloStub, admin: str
) -> None:
    boards = client.get("/api/v1/integrations/trello/boards", headers=_auth(admin))
    assert boards.json() == [{"id": "b1", "name": "Launch"}]
    lists = client.get("/api/v1/integrations/trello/boards/b1/lists", headers=_auth(admin))
    assert lists.json() == [{"id": "l1", "name": "To do"}]


def test_a_board_id_that_is_not_an_id_is_never_sent_to_trello(
    connected: TrelloStub, admin: str
) -> None:
    r = client.get("/api/v1/integrations/trello/boards/b1%3Fx=1/lists", headers=_auth(admin))
    assert r.status_code == 502 and connected.requests == []


# ---------- one card ----------


def test_pushing_a_card_makes_one_trello_card_and_keeps_the_link(
    connected: TrelloStub, admin: str, client_id: str, tenant_id: UUID
) -> None:
    task = _card(admin, client_id)
    r = _push(admin, task)
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "pushed", "provider": "trello", "external_url": f"{CARD_URL}1"}
    (card,) = connected.cards
    assert card["idList"] == "l1" and card["name"] == "Write the launch post"
    assert card["due"] == "2026-12-20T12:00:00.000Z"
    assert card["desc"].startswith("P1\n\nDo after: 2\n\nOpen in MarketPilot: ")
    assert f"/board?client_id={client_id}" in card["desc"]
    rows = _sql(tenant_id, "SELECT provider, external_id, target FROM task_external_links")
    assert [tuple(x) for x in rows] == [("trello", "c1", "l1")]
    audit = _sql(
        tenant_id, "SELECT metadata FROM audit_log WHERE action = 'task.pushed' AND entity_id = :t",
        t=UUID(task),
    )
    assert audit[0][0] == {"provider": "trello", "pushed": 1, "already": 0, "failed": 0}


def test_a_card_without_a_due_date_sends_none(
    connected: TrelloStub, admin: str, client_id: str
) -> None:
    _push(admin, _card(admin, client_id, due_date=None))
    assert "due" not in connected.cards[0]


def test_pushing_again_reports_the_link_and_makes_no_second_card(
    connected: TrelloStub, admin: str, client_id: str, tenant_id: UUID
) -> None:
    task = _card(admin, client_id)
    _push(admin, task)
    again = _push(admin, task, target="other")
    assert again.json() == {
        "status": "already", "provider": "trello", "external_url": f"{CARD_URL}1"
    }
    assert len(connected.cards) == 1
    assert _sql(tenant_id, "SELECT count(*) FROM task_external_links")[0][0] == 1
    pushes = _sql(
        tenant_id, "SELECT count(*) FROM audit_log WHERE action = 'task.pushed' AND entity_id = :t",
        t=UUID(task),
    )
    assert pushes[0][0] == 1


def test_a_card_trello_refuses_leaves_no_link_and_can_be_sent_again(
    connected: TrelloStub, admin: str, client_id: str, tenant_id: UUID
) -> None:
    task = _card(admin, client_id)
    connected.fail_next = 500
    r = _push(admin, task)
    assert r.status_code == 502 and "answered with an error (500)" in r.text
    assert SECRET not in r.text and KEY not in r.text and TOKEN not in r.text
    assert _sql(tenant_id, "SELECT count(*) FROM task_external_links")[0][0] == 0
    assert _push(admin, task).json()["status"] == "pushed"
    assert len(connected.cards) == 1


def test_a_list_trello_cannot_find_is_a_422_not_a_server_error(
    connected: TrelloStub, admin: str, client_id: str
) -> None:
    connected.fail_next = 404
    r = _push(admin, _card(admin, client_id))
    assert r.status_code == 422 and "could not find that board or list" in r.text


# ---------- who and what ----------


def test_pushing_without_trello_connected_is_a_clear_409(
    trello: TrelloStub, admin: str, client_id: str
) -> None:
    r = _push(admin, _card(admin, client_id))
    assert r.status_code == 409 and "Connect Trello" in r.text and trello.requests == []


def test_a_manager_may_push_and_a_member_may_not(
    connected: TrelloStub, admin: str, manager: str, member: str, client_id: str
) -> None:
    task = _card(admin, client_id)
    assert _push(member, task).status_code == 403
    assert connected.cards == []
    assert _push(manager, task).status_code == 200
    boards = client.get("/api/v1/integrations/trello/boards", headers=_auth(member))
    assert boards.status_code == 403


@pytest.mark.parametrize(
    "body",
    [{"provider": "asana", "target": "l1"}, {"provider": "trello", "target": "l1/../x"},
     {"provider": "trello", "target": ""}, {"provider": "trello"}],
)
def test_a_provider_or_target_that_is_not_valid_is_a_422(
    connected: TrelloStub, admin: str, client_id: str, body: dict[str, str]
) -> None:
    task = _card(admin, client_id)
    r = client.post(f"/api/v1/tasks/{task}/push", json=body, headers=_auth(admin))
    assert r.status_code == 422 and connected.requests == []


def test_another_tenant_cannot_push_a_card_it_does_not_own(
    connected: TrelloStub, admin: str, other: str, client_id: str
) -> None:
    task = _card(admin, client_id)
    assert _push(other, task).status_code == 404
    assert connected.cards == []


def test_an_unknown_card_is_a_404(connected: TrelloStub, admin: str) -> None:
    assert _push(admin, "00000000-0000-0000-0000-000000000000").status_code == 404
