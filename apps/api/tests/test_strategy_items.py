"""Tasks and calendar of a strategy version (FR-STR-02, FR-STR-03): read by every role, edited
by admins and managers, never on a superseded version, always inside the strategy's month.
The rows are inserted directly; generating them is covered in test_strategies.py."""

import asyncio
from datetime import date
from decimal import Decimal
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
from app.models.calendar_item import CalendarItem
from app.models.membership import Membership
from app.models.strategy import Strategy
from app.models.strategy_task import StrategyTask
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {
    "email": "items-admin@example.com", "password": "itemspass12345", "tenant_name": "Items Co"
}
_OTHER = {
    "email": "items-other@example.com", "password": "itemsother12345", "tenant_name": "Items B"
}
MONTH = "2028-04"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _patch(token: str, kind: str, row_id: str, body: dict[str, Any]) -> Any:
    return client.patch(f"/api/v1/{kind}/{row_id}", json=body, headers=_auth(token))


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
            await session.execute(text("DELETE FROM tenants WHERE slug IN ('items-co', 'items-b')"))
            await session.execute(
                text(
                    "DELETE FROM users WHERE email IN ('items-admin@example.com', "
                    "'items-other@example.com', 'items-member@example.com', "
                    "'items-manager@example.com')"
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


@pytest.fixture(scope="module")
def tenant_id(admin_token: str) -> UUID:
    return UUID(client.get("/api/v1/me", headers=_auth(admin_token)).json()["tenant_id"])


def _role_token(tenant_id: UUID, role: str) -> str:
    async def _make() -> str:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(
                email=f"items-{role}@example.com", hashed_password=hash_password("x-pass-1234")
            )
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role=role))
            await s.commit()
            return create_access_token(user.id, tenant_id, role)

    return asyncio.run(_make())


@pytest.fixture(scope="module")
def member_token(tenant_id: UUID) -> str:
    return _role_token(tenant_id, "member")


@pytest.fixture(scope="module")
def manager_token(tenant_id: UUID) -> str:
    return _role_token(tenant_id, "manager")


@pytest.fixture(scope="module")
def client_id(admin_token: str) -> str:
    r = client.post("/api/v1/clients", json={"name": "Items Client"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


class Plan:
    """One seeded strategy version with three tasks and two calendar items."""

    def __init__(self, strategy: str, tasks: list[str], items: list[str]) -> None:
        self.strategy, self.tasks, self.items = strategy, tasks, items


def _seed(tenant_id: UUID, client_id: str, *, status: str, version: int) -> Plan:
    async def _go() -> Plan:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            strategy = Strategy(
                tenant_id=tenant_id, client_id=UUID(client_id), month=MONTH, version=version,
                status=status, plan={}, provider="openai", model_used="m", sources=[],
                tokens_in=1, tokens_out=1,
            )
            s.add(strategy)
            await s.flush()
            tasks = [
                StrategyTask(
                    tenant_id=tenant_id, strategy_id=strategy.id, client_id=UUID(client_id),
                    position=i, title=f"Task {i}", description="d", priority="p2",
                    effort_hours=Decimal("2.0"), suggested_role="member",
                    due_date=date(2028, 4, 10 + i), depends_on=deps,
                )
                for i, deps in enumerate([[], [0], [0, 1]])
            ]
            items = [
                CalendarItem(
                    tenant_id=tenant_id, strategy_id=strategy.id, client_id=UUID(client_id),
                    position=i, publish_date=date(2028, 4, day), channel="blog", format="post",
                    topic=f"Topic {i}", target_keyword="k", call_to_action="c",
                    funnel_stage="awareness",
                )
                for i, day in enumerate([20, 5])
            ]
            s.add_all([*tasks, *items])
            await s.commit()
            return Plan(str(strategy.id), [str(t.id) for t in tasks], [str(i.id) for i in items])

    return asyncio.run(_go())


@pytest.fixture(scope="module")
def draft(tenant_id: UUID, client_id: str) -> Plan:
    return _seed(tenant_id, client_id, status="draft", version=1)


@pytest.fixture(scope="module")
def approved(tenant_id: UUID, client_id: str) -> Plan:
    return _seed(tenant_id, client_id, status="approved", version=2)


@pytest.fixture(scope="module")
def superseded(tenant_id: UUID, client_id: str) -> Plan:
    return _seed(tenant_id, client_id, status="superseded", version=3)


def _audit(tenant_id: UUID, entity_id: str) -> list[Any]:
    async def _go() -> list[Any]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            rows = await s.execute(
                text("SELECT action, metadata FROM audit_log WHERE entity_id = CAST(:e AS uuid)"),
                {"e": entity_id},
            )
            return list(rows.all())

    return asyncio.run(_go())


# ---------- reading ----------


def test_tasks_are_listed_in_order_with_dependencies_as_task_ids(
    admin_token: str, draft: Plan
) -> None:
    r = client.get(f"/api/v1/strategies/{draft.strategy}/tasks", headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    tasks = r.json()["items"]
    assert [t["title"] for t in tasks] == ["Task 0", "Task 1", "Task 2"]
    assert tasks[0]["depends_on"] == []
    assert tasks[1]["depends_on"] == [draft.tasks[0]]
    assert tasks[2]["depends_on"] == [draft.tasks[0], draft.tasks[1]]
    assert tasks[0]["effort_hours"] == 2.0 and tasks[0]["due_date"] == "2028-04-10"


def test_the_calendar_is_listed_in_date_order(admin_token: str, draft: Plan) -> None:
    r = client.get(f"/api/v1/strategies/{draft.strategy}/calendar", headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    assert [i["publish_date"] for i in r.json()["items"]] == ["2028-04-05", "2028-04-20"]


def test_a_member_can_read_but_another_tenant_and_unknown_ids_get_404(
    admin_token: str, member_token: str, other_token: str, draft: Plan
) -> None:
    for path in ("tasks", "calendar"):
        url = f"/api/v1/strategies/{draft.strategy}/{path}"
        assert client.get(url, headers=_auth(member_token)).status_code == 200
        assert client.get(url, headers=_auth(other_token)).status_code == 404
        unknown = f"/api/v1/strategies/{uuid4()}/{path}"
        assert client.get(unknown, headers=_auth(admin_token)).status_code == 404


# ---------- editing tasks ----------


def test_a_manager_fixes_a_task_and_it_is_audited(
    manager_token: str, tenant_id: UUID, draft: Plan
) -> None:
    body = {
        "title": "Rewrite the launch email", "priority": "p1", "effort_hours": 2.26,
        "suggested_role": "manager", "due_date": "2028-04-30",
    }
    r = client.patch(
        f"/api/v1/strategy-tasks/{draft.tasks[0]}", json=body, headers=_auth(manager_token)
    )
    assert r.status_code == 200, r.text
    task = r.json()
    assert task["title"] == "Rewrite the launch email" and task["priority"] == "p1"
    assert task["effort_hours"] == 2.3 and task["suggested_role"] == "manager"
    assert task["due_date"] == "2028-04-30" and task["depends_on"] == []
    action, meta = _audit(tenant_id, draft.tasks[0])[0]
    assert action == "strategy_task.updated"
    assert meta["fields"] == ["due_date", "effort_hours", "priority", "suggested_role", "title"]


def test_only_the_fields_sent_change(admin_token: str, draft: Plan) -> None:
    r = client.patch(
        f"/api/v1/strategy-tasks/{draft.tasks[2]}", json={"priority": "p4"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200 and r.json()["priority"] == "p4"
    assert r.json()["title"] == "Task 2" and r.json()["depends_on"] == [
        draft.tasks[0], draft.tasks[1]
    ]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"due_date": "2028-05-01"},  # outside the strategy's month
        {"due_date": "2028-03-31"},
        {"priority": "p9"},
        {"effort_hours": 100},
        {"title": ""},
        {"suggested_role": "intern"},
    ],
)
def test_a_bad_task_edit_is_refused(admin_token: str, draft: Plan, body: dict[str, Any]) -> None:
    r = client.patch(
        f"/api/v1/strategy-tasks/{draft.tasks[1]}", json=body, headers=_auth(admin_token)
    )
    assert r.status_code == 422, r.text


def test_task_edit_access_and_version_rules(
    admin_token: str, member_token: str, other_token: str, draft: Plan, approved: Plan,
    superseded: Plan,
) -> None:
    change = {"title": "Changed"}
    kind = "strategy-tasks"
    assert _patch(member_token, kind, draft.tasks[0], change).status_code == 403
    assert _patch(other_token, kind, draft.tasks[0], change).status_code == 404
    assert _patch(admin_token, kind, str(uuid4()), change).status_code == 404
    assert _patch(admin_token, kind, approved.tasks[0], change).status_code == 200
    r = _patch(admin_token, kind, superseded.tasks[0], change)
    assert r.status_code == 409 and "superseded" in r.json()["detail"]


# ---------- moving calendar items ----------


def test_a_manager_moves_an_item_and_the_move_is_audited(
    manager_token: str, tenant_id: UUID, draft: Plan
) -> None:
    r = client.patch(
        f"/api/v1/calendar-items/{draft.items[0]}", json={"publish_date": "2028-04-30"},
        headers=_auth(manager_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["publish_date"] == "2028-04-30"
    action, meta = _audit(tenant_id, draft.items[0])[0]
    assert action == "calendar.moved"
    assert (meta["from"], meta["to"]) == ("2028-04-20", "2028-04-30")


def test_other_edits_change_the_item_without_counting_as_a_move(
    admin_token: str, tenant_id: UUID, draft: Plan
) -> None:
    r = client.patch(
        f"/api/v1/calendar-items/{draft.items[1]}",
        json={"channel": "email", "topic": "Spring offer", "status": "drafted"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    item = r.json()
    assert (item["channel"], item["topic"], item["status"]) == ("email", "Spring offer", "drafted")
    assert item["publish_date"] == "2028-04-05"
    assert _audit(tenant_id, draft.items[1])[0][0] == "calendar.updated"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"publish_date": "2028-05-01"},
        {"publish_date": "2028-03-31"},
        {"channel": "tiktok"},
        {"status": "done"},
        {"topic": ""},
    ],
)
def test_a_bad_calendar_edit_is_refused(
    admin_token: str, draft: Plan, body: dict[str, Any]
) -> None:
    r = client.patch(
        f"/api/v1/calendar-items/{draft.items[0]}", json=body, headers=_auth(admin_token)
    )
    assert r.status_code == 422, r.text


def test_calendar_edit_access_and_version_rules(
    admin_token: str, member_token: str, other_token: str, draft: Plan, approved: Plan,
    superseded: Plan,
) -> None:
    move = {"publish_date": "2028-04-12"}
    kind = "calendar-items"
    assert _patch(member_token, kind, draft.items[0], move).status_code == 403
    assert _patch(other_token, kind, draft.items[0], move).status_code == 404
    assert _patch(admin_token, kind, str(uuid4()), move).status_code == 404
    assert _patch(admin_token, kind, approved.items[0], move).status_code == 200
    r = _patch(admin_token, kind, superseded.items[0], move)
    assert r.status_code == 409 and "superseded" in r.json()["detail"]
    # a superseded version's rows stay readable
    read = client.get(
        f"/api/v1/strategies/{superseded.strategy}/calendar", headers=_auth(admin_token)
    )
    assert read.status_code == 200 and len(read.json()["items"]) == 2
