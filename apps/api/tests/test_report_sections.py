"""The report sections (Part 4c) on two seeded months: exact numbers and deltas, and a section
left out with a warning, never zeros, when its source has nothing."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import app.db.engine as db_engine
from app.analytics.queries import completed_cards
from app.db.rls import set_rls_context
from app.main import app
from app.models.audit import Audit
from app.models.calendar_item import CalendarItem
from app.models.content import ContentPiece
from app.models.social import SocialAccount, SocialDaily, SocialPost
from app.models.strategy import Strategy
from app.models.task import Task
from app.reports import sections
from app.reports.sections import Period

client = TestClient(app, raise_server_exceptions=False)
_CREDS = {"email": "rs-admin@example.com", "password": "rspass123456789", "tenant_name": "Rs Co"}
MARCH = Period.for_month("2026-03")


def _at(month: int, day: int, hour: int = 12) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=UTC)


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await s.execute(text("DELETE FROM tenants WHERE slug = 'rs-co'"))
            await s.execute(text("DELETE FROM users WHERE email = 'rs-admin@example.com'"))
            await s.commit()

    asyncio.run(_delete())


@pytest.fixture(scope="module")
def world() -> tuple[UUID, UUID, UUID]:
    """(tenant, the client with data, a client with none)."""
    client.post("/api/v1/auth/register", json=_CREDS)
    token = client.post(
        "/api/v1/auth/login", json={"email": _CREDS["email"], "password": _CREDS["password"]}
    ).json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    tenant = UUID(client.get("/api/v1/me", headers=h).json()["tenant_id"])
    full = UUID(client.post("/api/v1/clients", json={"name": "Full"}, headers=h).json()["id"])
    empty = UUID(client.post("/api/v1/clients", json={"name": "Empty"}, headers=h).json()["id"])

    async def _seed() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant, user_id=None)
            t = {"tenant_id": tenant, "client_id": full}
            for status, score, when in (
                ("succeeded", 70, _at(1, 10)), ("succeeded", 80, _at(2, 10)),
                ("succeeded", 90, _at(3, 12)), ("failed", None, _at(3, 20)),
                ("succeeded", 95, _at(4, 2)),
            ):
                s.add(Audit(**t, type="website", url="https://x.test", status=status,
                            score=score, finished_at=when))
            account = SocialAccount(**t, platform="instagram", handle="@full")
            s.add(account)
            s.add(SocialAccount(**t, platform="x", handle="@quiet"))
            await s.flush()
            for ref, when, imp, likes, comments in (
                ("a", _at(3, 5), 100, 8, 2), ("b", _at(3, 9), 100, 5, 0),
                ("c", _at(2, 9), 100, 5, 0),
            ):
                s.add(SocialPost(tenant_id=tenant, account_id=account.id, ref=ref, posted_at=when,
                                 impressions=imp, likes=likes, comments=comments))
            for day, followers in ((date(2026, 2, 28), 1000), (date(2026, 3, 5), 1100),
                                   (date(2026, 3, 31), 1200)):
                s.add(SocialDaily(tenant_id=tenant, account_id=account.id, day=day,
                                  followers=followers))
            base: dict[str, Any] = {
                **t, "target_keyword": "k", "sources": [], "provider": "x", "model_used": "x",
                "tokens_in": 0, "tokens_out": 0,
            }
            s.add(ContentPiece(**base, type="blog", title="Big post", status="published",
                               created_at=_at(3, 2), approved_at=_at(3, 20),
                               published_at=_at(3, 25), seo_score=80, voice_score=90))
            s.add(ContentPiece(**base, type="blog", title="Small post", status="draft",
                               created_at=_at(3, 3), seo_score=40))
            s.add(ContentPiece(**base, type="social", platform="x", title="Old", status="draft",
                               created_at=_at(2, 3)))
            for i, (status, due, done, priority) in enumerate((
                ("done", date(2026, 3, 10), _at(3, 10, 8), "p1"),
                ("done", date(2026, 3, 10), _at(3, 11, 8), "p2"),
                ("done", None, _at(2, 15), "p1"),
                ("doing", None, None, "p3"),
            )):
                s.add(Task(**t, title=f"t{i}", status=status, due_date=due, completed_at=done,
                           started_at=_at(3, 1) if done else None, priority=priority,
                           position=float(i)))
            plan = {"summary": "Grow reach", "objectives": [{"title": "More leads", "kpis": []}]}
            strategy = Strategy(
                **t, month="2026-04", version=1, status="approved", plan=plan, provider="x",
                model_used="x", sources=[], tokens_in=0, tokens_out=0,
            )
            s.add(strategy)
            await s.flush()
            for position, day in enumerate((9, 2)):
                s.add(CalendarItem(
                    **t, strategy_id=strategy.id, position=position,
                    publish_date=date(2026, 4, day), channel="blog", format="post",
                    topic=f"Topic {day}", target_keyword="k", call_to_action="Buy",
                    funnel_stage="awareness",
                ))
            await s.commit()

    asyncio.run(_seed())
    return tenant, full, empty


def _run(
    world: tuple[UUID, UUID, UUID], fn: Callable[[AsyncSession], Awaitable[Any]]
) -> Any:
    async def _go() -> Any:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=world[0], user_id=None)
            return await fn(s)

    return asyncio.run(_go())


def test_audit_trend_latest_and_the_month_before(world: tuple[UUID, UUID, UUID]) -> None:
    built = _run(world, lambda s: sections.audit_section(s, world[1], MARCH))
    data = built.data
    assert [(p["month"], p["score"]) for p in data["trend"]] == [
        ("2026-01", 70), ("2026-02", 80), ("2026-03", 90),
    ]  # the failed audit and the April one are left out
    assert (data["latest"], data["previous"]) == (90, 80)
    assert (data["delta"]["delta"], data["delta"]["delta_pct"]) == (10, 12.5)


def test_social_totals_rates_and_followers_against_the_month_before(
    world: tuple[UUID, UUID, UUID],
) -> None:
    built = _run(world, lambda s: sections.social_section(s, world[1], MARCH))
    [account] = built.data["by_platform"]  # the account with no rows is not listed
    m = account["metrics"]
    assert account["platform"] == "instagram"
    assert (m["posts"]["current"], m["posts"]["previous"], m["posts"]["delta"]) == (2, 1, 1)
    assert m["engagement_rate"]["current"] == 7.5  # (8 likes + 2 comments + 5 likes) / 200
    assert m["engagement_rate"]["previous"] == 5.0
    assert (m["followers"]["current"], m["followers"]["delta"]) == (1200, 200)
    assert m["followers"]["delta_pct"] == 20.0


def test_content_counts_by_type_and_top_pieces(world: tuple[UUID, UUID, UUID]) -> None:
    data = _run(world, lambda s: sections.content_section(s, world[1], MARCH)).data
    assert data["counts"]["created"]["current"] == 2 and data["counts"]["created"]["previous"] == 1
    assert data["counts"]["published"]["delta_pct"] is None  # none the month before
    assert data["counts"]["approved"]["current"] == 1
    assert data["by_type"] == {"blog": 2}
    assert [p["title"] for p in data["top_pieces"]] == ["Big post", "Small post"]


def test_tasks_section_equals_the_analytics_numbers(world: tuple[UUID, UUID, UUID]) -> None:
    data = _run(world, lambda s: sections.tasks_section(s, world[1], MARCH)).data
    assert data["completed"] == {"current": 2, "previous": 1, "delta": 1, "delta_pct": 100.0}
    assert data["on_time_rate"]["current"] == 0.5 and data["on_time_rate"]["previous"] is None
    assert data["by_priority"] == {"p1": 1, "p2": 1, "p3": 0, "p4": 0}
    shared = _run(world, lambda s: completed_cards(s, MARCH.start, MARCH.end))
    assert len(shared) == data["completed"]["current"]  # one shared reader


def test_next_month_uses_the_approved_strategy_and_orders_the_calendar(
    world: tuple[UUID, UUID, UUID],
) -> None:
    built = _run(world, lambda s: sections.next_month_section(s, world[1], MARCH))
    assert built.warnings == []
    assert built.data["month"] == "2026-04" and built.data["objectives"] == ["More leads"]
    assert [i["date"] for i in built.data["upcoming_calendar_items"]] == [
        "2026-04-02", "2026-04-09",
    ]


@pytest.mark.parametrize(
    "section",
    ["audit_section", "social_section", "content_section", "tasks_section",
     "next_month_section"],
)
def test_a_client_with_nothing_gets_no_section_and_a_warning(
    world: tuple[UUID, UUID, UUID], section: str
) -> None:
    built = _run(world, lambda s: getattr(sections, section)(s, world[2], MARCH))
    assert built.data is None
    assert len(built.warnings) == 1 and "omitted" in built.warnings[0]
