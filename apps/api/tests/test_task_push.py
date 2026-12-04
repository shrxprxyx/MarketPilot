"""FR-STR-05: pushing a strategy's tasks to the board is idempotent, linked both ways, and
safe against a double click. The strategy rows are inserted directly."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.main import app
from app.models.membership import Membership
from app.models.strategy import Strategy
from app.models.strategy_task import StrategyTask
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "push-admin@example.com", "password": "pushpass12345", "tenant_name": "Push Co"}
_OTHER = {"email": "push-other@example.com", "password": "pushother12345", "tenant_name": "Push B"}
MONTH = "2028-05"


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
            await session.execute(text("DELETE FROM tenants WHERE slug IN ('push-co', 'push-b')"))
            await session.execute(
                text(
                    "DELETE FROM users WHERE email IN ('push-admin@example.com', "
                    "'push-other@example.com', 'push-member@example.com')"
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


@pytest.fixture(scope="module")
def member_token(tenant_id: UUID) -> str:
    async def _make() -> str:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(
                email="push-member@example.com", hashed_password=hash_password("x-pass-1234")
            )
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role="member"))
            await s.commit()
            return create_access_token(user.id, tenant_id, "member")

    return asyncio.run(_make())


@pytest.fixture(scope="module")
def client_id(admin_token: str) -> str:
    r = client.post("/api/v1/clients", json={"name": "Push Client"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _seed(tenant_id: UUID, client_id: str, *, status: str, version: int) -> UUID:
    """A strategy of three tasks: the second waits for the first, the third for both."""

    async def _go() -> UUID:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            strategy = Strategy(
                tenant_id=tenant_id, client_id=UUID(client_id), month=MONTH, version=version,
                status=status, plan={}, provider="openai", model_used="m", sources=[],
                tokens_in=1, tokens_out=1,
            )
            s.add(strategy)
            await s.flush()
            for i, deps in enumerate([[], [0], [0, 1]]):
                s.add(
                    StrategyTask(
                        tenant_id=tenant_id, strategy_id=strategy.id, client_id=UUID(client_id),
                        position=i, title=f"Step {i}", description=f"Do step {i}.",
                        priority="p2", effort_hours=Decimal("2.5"), suggested_role="member",
                        due_date=date(2028, 5, 10 + i), depends_on=deps,
                    )
                )
            await s.commit()
            return strategy.id

    return asyncio.run(_go())


def _push(token: str, strategy_id: UUID) -> Any:
    return client.post(f"/api/v1/strategies/{strategy_id}/push-tasks", headers=_auth(token))


def _cards(token: str, strategy_id: UUID) -> list[dict[str, Any]]:
    r = client.get("/api/v1/tasks", params={"strategy_id": str(strategy_id)}, headers=_auth(token))
    return list(r.json()["items"])


def _links(tenant_id: UUID, strategy_id: UUID) -> list[tuple[UUID, UUID | None]]:
    async def _go() -> list[tuple[UUID, UUID | None]]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            rows = await s.execute(
                select(StrategyTask.id, StrategyTask.task_id)
                .where(StrategyTask.strategy_id == strategy_id)
                .order_by(StrategyTask.position)
            )
            return [(a, b) for a, b in rows.all()]

    return asyncio.run(_go())


def test_pushing_creates_a_card_per_task_linked_both_ways(
    admin_token: str, tenant_id: UUID, client_id: str
) -> None:
    sid = _seed(tenant_id, client_id, status="draft", version=1)
    r = _push(admin_token, sid)
    assert r.status_code == 200 and r.json() == {"created": 3, "skipped": 0}
    cards = _cards(admin_token, sid)
    assert [c["title"] for c in cards] == ["Step 0", "Step 1", "Step 2"]
    assert all(c["status"] == "todo" and c["strategy_id"] == str(sid) for c in cards)
    assert all(c["priority"] == "p2" and c["effort_hours"] == 2.5 for c in cards)
    assert cards[2]["due_date"] == "2028-05-12" and cards[0]["assignee_id"] is None
    links = _links(tenant_id, sid)
    assert [str(task_id) for _, task_id in links] == [c["id"] for c in cards]
    assert [str(c["strategy_task_id"]) for c in cards] == [str(a) for a, _ in links]


def test_the_role_and_the_dependencies_go_into_the_description(
    admin_token: str, tenant_id: UUID, client_id: str
) -> None:
    sid = _seed(tenant_id, client_id, status="approved", version=2)
    assert _push(admin_token, sid).status_code == 200
    cards = _cards(admin_token, sid)
    assert "Do step 0." in cards[0]["description"]
    assert "Suggested role: member" in cards[0]["description"]
    assert "Do after" not in cards[0]["description"]
    assert "Do after: Step 0; Step 1" in cards[2]["description"]


def test_pushing_again_creates_nothing(
    admin_token: str, tenant_id: UUID, client_id: str
) -> None:
    sid = _seed(tenant_id, client_id, status="draft", version=3)
    _push(admin_token, sid)
    again = _push(admin_token, sid)
    assert again.json() == {"created": 0, "skipped": 3}
    assert len(_cards(admin_token, sid)) == 3


def test_a_deleted_card_is_made_again_on_the_next_push(
    admin_token: str, tenant_id: UUID, client_id: str
) -> None:
    sid = _seed(tenant_id, client_id, status="draft", version=4)
    _push(admin_token, sid)
    gone = _cards(admin_token, sid)[1]
    deleted = client.delete(f"/api/v1/tasks/{gone['id']}", headers=_auth(admin_token))
    assert deleted.status_code == 204
    assert [task_id is None for _, task_id in _links(tenant_id, sid)] == [False, True, False]
    assert _push(admin_token, sid).json() == {"created": 1, "skipped": 2}
    assert len(_cards(admin_token, sid)) == 3


def test_two_pushes_at_once_make_one_set_of_cards(
    admin_token: str, tenant_id: UUID, client_id: str
) -> None:
    sid = _seed(tenant_id, client_id, status="draft", version=5)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _push(admin_token, sid), range(2)))
    assert [r.status_code for r in results] == [200, 200]
    assert sorted(r.json()["created"] for r in results) == [0, 3]
    assert len(_cards(admin_token, sid)) == 3


def test_a_superseded_version_is_refused(
    admin_token: str, tenant_id: UUID, client_id: str
) -> None:
    sid = _seed(tenant_id, client_id, status="superseded", version=6)
    assert _push(admin_token, sid).status_code == 409
    assert _cards(admin_token, sid) == []


def test_a_member_gets_403_and_another_tenant_404(
    admin_token: str, member_token: str, other_token: str, tenant_id: UUID, client_id: str
) -> None:
    sid = _seed(tenant_id, client_id, status="draft", version=7)
    assert _push(member_token, sid).status_code == 403
    assert _push(other_token, sid).status_code == 404
    assert _cards(admin_token, sid) == []


def test_the_push_is_audited_with_its_counts(
    admin_token: str, tenant_id: UUID, client_id: str
) -> None:
    sid = _seed(tenant_id, client_id, status="draft", version=8)
    _push(admin_token, sid)
    log = client.get("/api/v1/audit-log?action=strategy.tasks_pushed", headers=_auth(admin_token))
    row = next(r for r in log.json()["items"] if r["entity_id"] == str(sid))
    assert row["meta"] == {"created": 3, "skipped": 0}
