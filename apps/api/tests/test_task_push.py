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

import app.api.v1.task_push as push_api
import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.integrations import push_job, service
from app.integrations.asana import Asana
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
        self.attempts = 0
        self.fail_at: dict[int, int] = {}  # the n-th card made (from 1) is answered with a status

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
            self.attempts += 1
            if self.attempts in self.fail_at:
                return httpx.Response(self.fail_at[self.attempts], text=SECRET)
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
    [{"provider": "jira", "target": "l1"}, {"provider": "trello", "target": "l1/../x"},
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


# ---------- a batch ----------


def _batch(token: str, tasks: list[str], target: str = "l1", **over: Any) -> Any:
    return client.post(
        "/api/v1/tasks/push", json={"provider": "trello", "target": target, "task_ids": tasks,
                                    **over},
        headers=_auth(token),
    )


def _statuses(r: Any) -> list[str]:
    return [x["status"] for x in r.json()["results"]]


def test_a_small_batch_is_sent_while_the_request_waits_and_audited_once(
    connected: TrelloStub, admin: str, client_id: str, tenant_id: UUID
) -> None:
    tasks = [_card(admin, client_id, title=f"Card {i}") for i in range(3)]
    r = _batch(admin, tasks)
    assert r.status_code == 200 and r.json()["job_id"] is None
    assert _statuses(r) == ["pushed"] * 3
    assert [c["name"] for c in connected.cards] == ["Card 0", "Card 1", "Card 2"]
    audit = _sql(
        tenant_id, "SELECT metadata FROM audit_log WHERE action = 'task.pushed' "
        "AND metadata->>'cards' = '3'",
    )
    assert audit[0][0] == {"provider": "trello", "pushed": 3, "already": 0, "failed": 0, "cards": 3}


def test_a_card_that_fails_does_not_stop_the_others_and_a_rerun_sends_only_it(
    connected: TrelloStub, admin: str, client_id: str
) -> None:
    tasks = [_card(admin, client_id, title=f"Card {i}") for i in range(3)]
    connected.fail_at = {3: 500}
    first = _batch(admin, tasks)
    assert _statuses(first) == ["pushed", "pushed", "failed"]
    assert "answered with an error (500)" in first.json()["results"][2]["error"]
    assert SECRET not in first.text and KEY not in first.text and TOKEN not in first.text
    again = _batch(admin, tasks)
    assert _statuses(again) == ["already", "already", "pushed"]
    assert len(connected.cards) == 3  # three cards on Trello, not four or five


def test_a_sign_in_trello_refuses_stops_the_batch_after_the_first_card(
    connected: TrelloStub, admin: str, client_id: str
) -> None:
    tasks = [_card(admin, client_id, title=f"Card {i}") for i in range(3)]
    connected.fail_at = {1: 401}
    r = _batch(admin, tasks)
    assert _statuses(r) == ["failed"] * 3
    assert {x["error"] for x in r.json()["results"]} == {"Trello rejected the API key or token."}
    assert sum(q.url.path == "/1/cards" for q in connected.requests) == 1


def test_a_card_listed_twice_is_sent_once_and_an_unknown_card_is_reported(
    connected: TrelloStub, admin: str, client_id: str
) -> None:
    mine = _card(admin, client_id)
    ghost = "00000000-0000-0000-0000-000000000000"
    r = _batch(admin, [mine, mine, ghost])
    assert [(x["status"], x["error"]) for x in r.json()["results"]] == [
        ("pushed", None), ("failed", "Task not found."),
    ]
    assert len(connected.cards) == 1


def test_another_agencys_card_is_not_sent_even_with_its_own_trello_connected(
    connected: TrelloStub, admin: str, other: str, client_id: str
) -> None:
    other_tenant = UUID(client.get("/api/v1/me", headers=_auth(other)).json()["tenant_id"])
    _sql(other_tenant, "DELETE FROM integrations")
    try:
        assert client.post(
            "/api/v1/integrations/trello", json=TRELLO, headers=_auth(other)
        ).status_code == 201
        r = _batch(other, [_card(admin, client_id)])
        assert [(x["status"], x["error"]) for x in r.json()["results"]] == [
            ("failed", "Task not found.")
        ]
        assert connected.cards == []
    finally:
        _sql(other_tenant, "DELETE FROM integrations")


@pytest.mark.parametrize("count", [0, 51])
def test_a_batch_is_between_one_and_fifty_cards(
    connected: TrelloStub, admin: str, count: int
) -> None:
    ids = [f"00000000-0000-0000-0000-{i:012d}" for i in range(count)]
    assert _batch(admin, ids).status_code == 422 and connected.requests == []


def test_a_member_may_not_send_a_batch(
    connected: TrelloStub, admin: str, member: str, client_id: str
) -> None:
    task = _card(admin, client_id)
    assert _batch(member, [task]).status_code == 403
    assert connected.cards == []


def test_a_batch_without_trello_connected_is_a_clear_409_and_makes_no_job(
    trello: TrelloStub, admin: str, client_id: str, tenant_id: UUID
) -> None:
    tasks = [_card(admin, client_id, title=f"Card {i}") for i in range(7)]
    r = _batch(admin, tasks)
    assert r.status_code == 409 and "Connect Trello" in r.text
    assert _sql(tenant_id, "SELECT count(*) FROM jobs WHERE type = 'task_push'")[0][0] == 0


# ---------- a batch sent by a job ----------


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[UUID, UUID]]:
    seen: list[tuple[UUID, UUID]] = []
    monkeypatch.setattr(push_api, "enqueue_push", lambda t, j: seen.append((t, j)))
    return seen


def _run_job(tenant_id: UUID, job_id: UUID) -> None:
    async def _go() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await push_job.run_push_job(s, tenant_id, job_id)

    asyncio.run(_go())


def _job(admin: str, job_id: str) -> Any:
    return client.get(f"/api/v1/jobs/{job_id}", headers=_auth(admin)).json()


def _seven(admin: str, client_id: str) -> list[str]:
    return [_card(admin, client_id, title=f"Card {i}") for i in range(7)]


def test_more_than_five_cards_go_by_a_job_that_is_queued_and_sends_nothing_yet(
    connected: TrelloStub, queued: list[tuple[UUID, UUID]], admin: str, client_id: str,
    tenant_id: UUID,
) -> None:
    r = _batch(admin, _seven(admin, client_id))
    assert r.status_code == 202 and r.json()["results"] is None
    job_id = r.json()["job_id"]
    assert queued == [(tenant_id, UUID(job_id))] and connected.cards == []
    assert _job(admin, job_id)["status"] == "queued"


def test_the_job_sends_every_card_and_keeps_each_result(
    connected: TrelloStub, queued: list[tuple[UUID, UUID]], admin: str, client_id: str,
    tenant_id: UUID,
) -> None:
    tasks = _seven(admin, client_id)
    connected.fail_at = {3: 500}
    job_id = _batch(admin, tasks).json()["job_id"]
    _run_job(tenant_id, UUID(job_id))
    job = _job(admin, job_id)
    assert (job["status"], job["progress"]) == ("succeeded", 100)
    assert job["message"] == "6 sent, 1 failed"
    results = job["result_ref"]["results"]
    assert [x["status"] for x in results] == ["pushed", "pushed", "failed"] + ["pushed"] * 4
    assert [x["task_id"] for x in results] == tasks
    assert len(connected.cards) == 6
    # Sending the same batch again only sends the card that failed.
    again = _batch(admin, tasks).json()["job_id"]
    _run_job(tenant_id, UUID(again))
    statuses = [x["status"] for x in _job(admin, again)["result_ref"]["results"]]
    assert statuses == ["already", "already", "pushed"] + ["already"] * 4
    assert len(connected.cards) == 7
    audit = _sql(
        tenant_id, "SELECT count(*) FROM audit_log WHERE action = 'task.pushed' "
        "AND metadata->>'cards' = '7'",
    )
    assert audit[0][0] == 2


def test_a_job_cancelled_before_it_starts_sends_nothing(
    connected: TrelloStub, queued: list[tuple[UUID, UUID]], admin: str, client_id: str,
    tenant_id: UUID,
) -> None:
    job_id = _batch(admin, _seven(admin, client_id)).json()["job_id"]
    assert client.delete(f"/api/v1/jobs/{job_id}", headers=_auth(admin)).status_code == 200
    _run_job(tenant_id, UUID(job_id))
    assert connected.cards == [] and _job(admin, job_id)["status"] == "cancelled"


def test_a_broken_queue_leaves_a_failed_job_not_a_server_error(
    connected: TrelloStub, monkeypatch: pytest.MonkeyPatch, admin: str, client_id: str
) -> None:
    def down(tenant_id: UUID, job_id: UUID) -> None:
        raise RuntimeError("redis is down")

    monkeypatch.setattr(push_api, "enqueue_push", down)
    r = _batch(admin, _seven(admin, client_id))
    assert r.status_code == 202
    job = _job(admin, r.json()["job_id"])
    assert job["status"] == "failed" and "queue is unavailable" in job["error"]


# ---------- Asana ----------


ASANA = {"personal_access_token": "1/1203:abcdef0123456789"}


class AsanaStub:
    """A stub Asana that keeps its tasks."""

    def __init__(self) -> None:
        self.tasks: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        route = (request.method, request.url.path)
        if route == ("GET", "/api/1.0/users/me"):
            return httpx.Response(200, json={"data": {
                "gid": "1", "name": "Agency", "workspaces": [{"gid": "10", "name": "Acme"}],
            }})
        if route == ("GET", "/api/1.0/projects"):
            return httpx.Response(200, json={"data": [{"gid": "9", "name": "Launch"}]})
        if route == ("POST", "/api/1.0/tasks"):
            self.tasks.append(json.loads(request.content)["data"])
            gid = 50 + len(self.tasks)
            return httpx.Response(
                201, json={"data": {
                    "gid": str(gid), "permalink_url": f"https://app.asana.com/0/9/{gid}",
                }},
            )
        return httpx.Response(404, text=SECRET)


@pytest.fixture
def asana_connected(
    monkeypatch: pytest.MonkeyPatch, connected: TrelloStub, admin: str
) -> AsanaStub:
    stub = AsanaStub()
    monkeypatch.setitem(
        service.PROVIDERS, "asana", Asana(transport=httpx.MockTransport(stub), check=_allow)
    )
    r = client.post("/api/v1/integrations/asana", json=ASANA, headers=_auth(admin))
    assert r.status_code == 201, r.text
    stub.requests.clear()
    return stub


def test_asana_projects_are_offered_to_choose_from(
    asana_connected: AsanaStub, admin: str, member: str
) -> None:
    r = client.get("/api/v1/integrations/asana/projects", headers=_auth(admin))
    assert r.json() == [{"id": "9", "name": "Acme / Launch"}]
    denied = client.get("/api/v1/integrations/asana/projects", headers=_auth(member))
    assert denied.status_code == 403


def test_pushing_a_card_to_asana_makes_one_task_and_keeps_the_link(
    asana_connected: AsanaStub, admin: str, client_id: str, tenant_id: UUID
) -> None:
    task = _card(admin, client_id)
    r = _push(admin, task, target="9", provider="asana")
    assert r.status_code == 200, r.text
    assert r.json() == {
        "status": "pushed", "provider": "asana", "external_url": "https://app.asana.com/0/9/51"
    }
    (made,) = asana_connected.tasks
    assert made["name"] == "Write the launch post" and made["projects"] == ["9"]
    assert made["due_on"] == "2026-12-20"
    assert made["notes"].startswith("P1\n\nDo after: 2\n\nOpen in MarketPilot: ")
    again = _push(admin, task, target="9", provider="asana")
    assert again.json()["status"] == "already" and len(asana_connected.tasks) == 1
    rows = _sql(tenant_id, "SELECT provider, external_id, target FROM task_external_links")
    assert [tuple(x) for x in rows] == [("asana", "51", "9")]


def test_a_card_can_go_to_both_tools_once_each(
    asana_connected: AsanaStub, connected: TrelloStub, admin: str, client_id: str,
    tenant_id: UUID,
) -> None:
    task = _card(admin, client_id)
    assert _push(admin, task, provider="trello").json()["status"] == "pushed"
    assert _push(admin, task, target="9", provider="asana").json()["status"] == "pushed"
    assert _push(admin, task, provider="trello").json()["status"] == "already"
    assert _push(admin, task, target="9", provider="asana").json()["status"] == "already"
    assert len(connected.cards) == 1 and len(asana_connected.tasks) == 1
    assert _sql(tenant_id, "SELECT count(*) FROM task_external_links")[0][0] == 2


def test_a_batch_goes_to_asana_and_needs_it_connected(
    asana_connected: AsanaStub, admin: str, client_id: str
) -> None:
    tasks = [_card(admin, client_id, title=f"Card {i}") for i in range(3)]
    r = _batch(admin, tasks, target="9", provider="asana")
    assert _statuses(r) == ["pushed"] * 3 and len(asana_connected.tasks) == 3


def test_a_batch_to_asana_without_asana_connected_is_a_clear_409(
    connected: TrelloStub, admin: str, client_id: str
) -> None:
    r = _batch(admin, [_card(admin, client_id)], target="9", provider="asana")
    assert r.status_code == 409 and "Connect Asana" in r.text


# ---------- a card knows where it was sent ----------


def _listed(token: str, client_id: str) -> dict[str, Any]:
    r = client.get(f"/api/v1/tasks?client_id={client_id}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return {x["id"]: x for x in r.json()["items"]}


def test_a_new_card_has_no_links_and_a_sent_card_lists_where_it_went(
    asana_connected: AsanaStub, connected: TrelloStub, admin: str, client_id: str
) -> None:
    sent, unsent = _card(admin, client_id), _card(admin, client_id, title="Not sent")
    created = client.get(f"/api/v1/tasks?client_id={client_id}", headers=_auth(admin))
    assert all(x["links"] == [] for x in created.json()["items"])
    _push(admin, sent, provider="trello")
    _push(admin, sent, target="9", provider="asana")
    cards = _listed(admin, client_id)
    assert cards[sent]["links"] == [
        {"provider": "asana", "external_url": "https://app.asana.com/0/9/51"},
        {"provider": "trello", "external_url": f"{CARD_URL}1"},
    ]
    assert cards[unsent]["links"] == []


def test_moving_a_sent_card_keeps_its_links_in_the_answer(
    connected: TrelloStub, admin: str, client_id: str
) -> None:
    task = _card(admin, client_id)
    _push(admin, task)
    version = _listed(admin, client_id)[task]["version"]
    r = client.patch(
        f"/api/v1/tasks/{task}", json={"version": version, "status": "doing"},
        headers=_auth(admin),
    )
    assert r.status_code == 200 and r.json()["links"] == [
        {"provider": "trello", "external_url": f"{CARD_URL}1"}
    ]
    stale = client.patch(
        f"/api/v1/tasks/{task}", json={"version": version, "status": "done"},
        headers=_auth(admin),
    )
    assert stale.status_code == 409 and stale.json()["current"]["links"] == r.json()["links"]


def test_another_agency_does_not_see_the_links_of_a_card_it_cannot_see(
    connected: TrelloStub, admin: str, other: str, client_id: str
) -> None:
    _push(admin, _card(admin, client_id))
    r = client.get("/api/v1/tasks", headers=_auth(other))
    assert r.status_code == 200 and all(x["links"] == [] for x in r.json()["items"])
