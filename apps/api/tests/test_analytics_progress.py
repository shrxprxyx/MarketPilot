"""FR-COL-05: completion percent and burndown, as plain functions and through the endpoint."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.db.engine as db_engine
from app.analytics import progress
from app.analytics.progress import StrategyCard
from app.db.rls import set_rls_context
from app.main import app
from app.models.strategy import Strategy
from app.models.task import Task

client = TestClient(app, raise_server_exceptions=False)


def _card(
    status: str, created: int, done: int | None = None, hours: str | None = None
) -> StrategyCard:
    return StrategyCard(
        status,
        Decimal(hours) if hours else None,
        datetime(2026, 3, created, 9, tzinfo=UTC),
        datetime(2026, 3, done, 9, tzinfo=UTC) if done else None,
    )


class TestCompletion:
    def test_no_cards_is_none_not_zero(self) -> None:
        assert progress.completion([]) == progress.Completion(None, None)

    def test_percent_on_cards_and_on_hours_where_hours_exist(self) -> None:
        cards = [_card("done", 1, 2, "3"), _card("todo", 1, hours="1"), _card("done", 1, 3)]
        done = progress.completion(cards)
        assert done.percent == pytest.approx(2 / 3)
        assert done.hours_percent == 0.75

    def test_no_hours_anywhere_gives_no_hours_percent(self) -> None:
        assert progress.completion([_card("done", 1, 2)]).hours_percent is None


class TestBurndown:
    @pytest.mark.parametrize(("month", "days"), [("2026-02", 28), ("2026-04", 30), ("2026-03", 31)])
    def test_one_point_per_day_of_the_month(self, month: str, days: int) -> None:
        points = progress.burndown([], month)
        assert len(points) == days
        assert all(p.remaining_cards == 0 for p in points)

    def test_remaining_falls_as_cards_finish_and_ends_at_the_true_count(self) -> None:
        cards = [_card("done", 1, 5, "2"), _card("done", 2, 10), _card("doing", 3, hours="4")]
        points = {p.day.day: p for p in progress.burndown(cards, "2026-03")}
        assert points[1].remaining_cards == 1
        assert points[3].remaining_cards == 3
        assert points[5].remaining_cards == 2 and points[5].remaining_hours == 4.0
        assert points[31].remaining_cards == 1

    def test_ideal_runs_from_all_cards_to_none(self) -> None:
        points = progress.burndown([_card("todo", 1)] * 4, "2026-03")
        assert points[0].ideal_cards == 4 and points[-1].ideal_cards == 0


_EMAIL = "pg-admin@example.com"
_URL = "/api/v1/analytics/progress"


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await s.execute(text("DELETE FROM tenants WHERE slug IN ('pg-co', 'pg-b')"))
            await s.execute(text("DELETE FROM users WHERE email = ANY(:e)"),
                            {"e": [_EMAIL, "pg-other@example.com"]})
            await s.commit()

    asyncio.run(_delete())


def _token(email: str, tenant: str) -> str:
    creds = {"email": email, "password": "pgpass123456789", "tenant_name": tenant}
    client.post("/api/v1/auth/register", json=creds)
    r = client.post("/api/v1/auth/login", json={"email": email, "password": creds["password"]})
    return str(r.json()["access_token"])


@pytest.fixture(scope="module")
def admin() -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(_EMAIL, 'Pg Co')}"}


@pytest.fixture(scope="module")
def other() -> dict[str, str]:
    return {"Authorization": f"Bearer {_token('pg-other@example.com', 'Pg B')}"}


@pytest.fixture(scope="module")
def seeded(admin: dict[str, str]) -> tuple[UUID, UUID]:
    """An approved strategy for 2026-03 with two pushed cards (one done), and a client
    with no strategy at all."""
    tenant_id = UUID(client.get("/api/v1/me", headers=admin).json()["tenant_id"])
    cid = UUID(client.post("/api/v1/clients", json={"name": "Pg"}, headers=admin).json()["id"])
    empty = UUID(client.post("/api/v1/clients", json={"name": "Pg2"}, headers=admin).json()["id"])

    async def _add() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id, user_id=None)
            strategy = Strategy(
                tenant_id=tenant_id, client_id=cid, month="2026-03", version=1,
                status="approved", plan={}, provider="x", model_used="x", sources=[],
                tokens_in=0, tokens_out=0,
            )
            s.add(strategy)
            await s.flush()
            for status, done in (("done", 4), ("todo", None)):
                s.add(Task(
                    tenant_id=tenant_id, client_id=cid, strategy_id=strategy.id, title=status,
                    status=status, position=1.0, created_at=datetime(2026, 3, 2, tzinfo=UTC),
                    completed_at=datetime(2026, 3, done, tzinfo=UTC) if done else None,
                ))
            await s.commit()

    asyncio.run(_add())
    return cid, empty


def test_progress_for_an_approved_strategy(
    admin: dict[str, str], seeded: tuple[UUID, UUID]
) -> None:
    params = {"client_id": str(seeded[0]), "month": "2026-03"}
    r = client.get(_URL, params=params, headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["cards"], body["completion_percent"]) == (2, 0.5)
    assert body["by_status"]["done"] == 1 and len(body["burndown"]) == 31
    assert body["burndown"][-1]["remaining_cards"] == 1


def test_no_strategy_is_404_and_a_bad_month_is_422(
    admin: dict[str, str], seeded: tuple[UUID, UUID]
) -> None:
    ok = {"client_id": str(seeded[1]), "month": "2026-03"}
    assert client.get(_URL, params=ok, headers=admin).status_code == 404
    bad = {"client_id": str(seeded[0]), "month": "2026-13"}
    assert client.get(_URL, params=bad, headers=admin).status_code == 422


def test_another_tenant_gets_404(other: dict[str, str], seeded: tuple[UUID, UUID]) -> None:
    r = client.get(_URL, params={"client_id": str(seeded[0]), "month": "2026-03"}, headers=other)
    assert r.status_code == 404
