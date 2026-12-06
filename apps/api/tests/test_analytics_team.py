"""GET /analytics/team (FR-COL-04): exact numbers for seeded cards, the period cap, member
scoping and tenant isolation."""

import asyncio
from datetime import UTC, date, datetime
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

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "an-admin@example.com", "password": "anpass12345678", "tenant_name": "An Co"}
_OTHER = {"email": "an-other@example.com", "password": "another12345678", "tenant_name": "An B"}
_EMAILS = ("an-admin@example.com", "an-other@example.com", "an-member@example.com")
_URL = "/api/v1/analytics/team"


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
            await session.execute(text("DELETE FROM tenants WHERE slug IN ('an-co', 'an-b')"))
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


@pytest.fixture(scope="module")
def member(tenant_id: UUID) -> tuple[str, UUID]:
    async def _make() -> tuple[str, UUID]:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(email="an-member@example.com", hashed_password=hash_password("x-pass-1234"))
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role="member", status="active"))
            await s.commit()
            return create_access_token(user.id, tenant_id, "member"), user.id

    return asyncio.run(_make())


@pytest.fixture(scope="module")
def client_id(admin_token: str) -> str:
    r = client.post("/api/v1/clients", json={"name": "An Client"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


@pytest.fixture(scope="module")
def seeded(tenant_id: UUID, client_id: str, member: tuple[str, UUID]) -> None:
    """Member: two done cards (on time, late) and one open. Unassigned: one done, one open."""
    cid = UUID(client_id)

    def _t(title: str, status: str, who: UUID | None, **kw: object) -> Task:
        return Task(
            tenant_id=tenant_id, client_id=cid, title=title, status=status, assignee_id=who,
            position=1.0, **kw,
        )

    cards = [
        _t("on time", "done", member[1], started_at=datetime(2026, 2, 3, 0, tzinfo=UTC),
           completed_at=datetime(2026, 2, 3, 23, 59, tzinfo=UTC), due_date=date(2026, 2, 3)),
        _t("late", "done", member[1], started_at=datetime(2026, 2, 3, 0, tzinfo=UTC),
           completed_at=datetime(2026, 2, 4, 0, 1, tzinfo=UTC), due_date=date(2026, 2, 3)),
        _t("open", "doing", member[1], effort_hours=2),
        _t("nobody done", "done", None, started_at=datetime(2026, 2, 5, tzinfo=UTC),
           completed_at=datetime(2026, 2, 5, 6, tzinfo=UTC)),
        _t("nobody open", "todo", None, effort_hours=1.5),
    ]

    async def _add() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id, user_id=member[1])
            s.add_all(cards)
            await s.commit()

    asyncio.run(_add())


_FEB = {"from": "2026-02-01", "to": "2026-02-28"}


def test_a_manager_view_has_the_exact_numbers(admin_token: str, seeded: None) -> None:
    r = client.get(_URL, params=_FEB, headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    rows = {m["email"]: m for m in r.json()["members"]}
    mine = rows["an-member@example.com"]
    assert (mine["completed"], mine["on_time_rate"]) == (2, 0.5)
    assert mine["median_cycle_hours"] == pytest.approx(24.0, abs=0.01)
    assert mine["workload"] == {"cards": 1, "hours": 2.0, "todo": 0, "doing": 1, "review": 0}
    nobody = rows[None]
    assert (nobody["completed"], nobody["on_time_rate"]) == (1, None)
    assert nobody["median_cycle_hours"] == 6.0
    assert nobody["workload"]["hours"] == 1.5
    client_row = r.json()["clients"][0]
    assert (client_row["name"], client_row["completed"], client_row["open"]) == ("An Client", 3, 2)


def test_a_period_with_nothing_completed_still_shows_workload(
    admin_token: str, seeded: None
) -> None:
    quiet = {"from": "2025-01-01", "to": "2025-01-31"}
    r = client.get(_URL, params=quiet, headers=_auth(admin_token))
    assert r.status_code == 200
    assert all(m["completed"] == 0 and m["on_time_rate"] is None for m in r.json()["members"])
    assert sum(m["workload"]["cards"] for m in r.json()["members"]) == 2


def test_a_member_sees_only_their_own_row(member: tuple[str, UUID], seeded: None) -> None:
    r = client.get(_URL, params=_FEB, headers=_auth(member[0]))
    assert r.status_code == 200
    assert [m["email"] for m in r.json()["members"]] == ["an-member@example.com"]
    assert r.json()["clients"][0]["completed"] == 2


def test_a_period_over_366_days_or_backwards_is_422(admin_token: str) -> None:
    long = {"from": "2025-01-01", "to": "2026-01-02"}
    assert client.get(_URL, params=long, headers=_auth(admin_token)).status_code == 422
    ok = {"from": "2025-01-01", "to": "2026-01-01"}
    assert client.get(_URL, params=ok, headers=_auth(admin_token)).status_code == 200
    back = {"from": "2026-02-02", "to": "2026-02-01"}
    assert client.get(_URL, params=back, headers=_auth(admin_token)).status_code == 422


def test_another_tenant_sees_none_of_it(other_token: str, seeded: None) -> None:
    r = client.get(_URL, params=_FEB, headers=_auth(other_token))
    assert r.status_code == 200
    assert r.json()["members"] == [] and r.json()["clients"] == []


def test_it_needs_a_login() -> None:
    assert client.get(_URL).status_code == 401
