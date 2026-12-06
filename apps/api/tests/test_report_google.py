"""The traffic and search report sections (Part 4d, decision D9). Google is a mock transport:
what is checked is the date ranges we ask for, the deltas we compute and the warnings."""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import app.db.engine as db_engine
from app.db.rls import set_rls_context
from app.google import data, oauth, service
from app.main import app
from app.models.google import CONNECTED, GOOGLE, NEEDS_RECONNECT, GoogleLink, Integration
from app.reports.google_sections import google_sections
from app.reports.sections import Period

client = TestClient(app, raise_server_exceptions=False)
_CREDS = {"email": "rg-admin@example.com", "password": "rgpass123456789", "tenant_name": "Rg Co"}
MARCH = Period.for_month("2026-03")
AFTER = date(2026, 4, 20)  # March is over and both sources have caught up

GA4 = {"2026-03-01": (1820, 900, 40), "2026-02-01": (1620, 800, 0)}
GSC = {"2026-03-01": (100, 5000, 0.02, 12.34), "2026-02-01": (80, 4000, 0.02, 14.0)}


class Google:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.requests.append((request.url.path, body))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "nope"}})
        if "analyticsdata" in str(request.url):
            start = body["requests"][0]["dateRanges"][0]["startDate"]
            sessions, users, events = GA4.get(start, (0, 0, 0))
            row = {"metricValues": [{"value": str(v)} for v in (sessions, users, events)]}
            dim = {"dimensionValues": [{"value": "Organic"}], "metricValues": [{"value": "9"}]}
            return httpx.Response(200, json={"reports": [{"rows": [row]}, {"rows": [dim]}, {}]})
        clicks, imps, ctr, pos = GSC.get(body["startDate"], (0, 0, 0, 0))
        row = {"clicks": clicks, "impressions": imps, "ctr": ctr, "position": pos}
        rows = [{"keys": ["shoes"], **row}] if "dimensions" in body else [row]
        return httpx.Response(200, json={"rows": rows})


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Google:
    g = Google()
    monkeypatch.setattr(oauth, "TRANSPORT", httpx.MockTransport(g))
    return g


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await s.execute(text("DELETE FROM tenants WHERE slug = 'rg-co'"))
            await s.execute(text("DELETE FROM users WHERE email = 'rg-admin@example.com'"))
            await s.commit()

    asyncio.run(_delete())


@pytest.fixture(scope="module")
def world() -> dict[str, UUID]:
    client.post("/api/v1/auth/register", json=_CREDS)
    token = client.post(
        "/api/v1/auth/login", json={"email": _CREDS["email"], "password": _CREDS["password"]}
    ).json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    ids = {"tenant": UUID(client.get("/api/v1/me", headers=h).json()["tenant_id"])}
    for name in ("both", "ga4only", "unlinked"):
        r = client.post("/api/v1/clients", json={"name": name}, headers=h)
        ids[name] = UUID(r.json()["id"])

    async def _seed() -> None:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=ids["tenant"], user_id=None)
            config = {
                "access_token": "tok", "refresh_token": "ref",
                "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            }
            s.add(Integration(
                tenant_id=ids["tenant"], provider=GOOGLE, scopes="x", status=CONNECTED,
                config_enc=service._seal(config), connected_at=datetime.now(UTC),
            ))
            for name, site in (("both", "https://x.test/"), ("ga4only", None)):
                s.add(GoogleLink(tenant_id=ids["tenant"], client_id=ids[name],
                                 ga4_property="properties/1", gsc_site=site))
            await s.commit()

    asyncio.run(_seed())
    return ids


def _run(world: dict[str, UUID], client_name: str, today: date) -> dict[str, Any]:
    async def _go() -> dict[str, Any]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=world["tenant"], user_id=None)
            return await google_sections(s, world["tenant"], world[client_name], MARCH, today)

    return asyncio.run(_go())


def test_both_months_are_asked_for_and_compared(world: dict[str, UUID], google: Google) -> None:
    out = _run(world, "both", AFTER)
    starts = [b.get("startDate") or b["requests"][0]["dateRanges"][0]["startDate"]
              for _, b in google.requests]
    assert sorted(set(starts)) == ["2026-02-01", "2026-03-01"]
    traffic, search = out["traffic"].data, out["search"].data
    assert traffic["deltas"]["sessions"] == {
        "current": 1820, "previous": 1620, "delta": 200, "delta_pct": 12.3,
    }
    assert traffic["deltas"]["conversions"]["delta_pct"] is None  # none the month before
    assert traffic["channels"] == [{"channel": "Organic", "sessions": 9}]
    assert search["deltas"]["clicks"]["delta"] == 20
    assert search["current"]["position"] == 12.3
    assert search["top_queries"][0]["query"] == "shoes"
    assert not traffic["partial"] and not search["partial"]
    assert out["traffic"].warnings == [] and out["search"].warnings == []


def test_a_month_that_is_not_over_is_flagged_partial(
    world: dict[str, UUID], google: Google
) -> None:
    out = _run(world, "both", date(2026, 3, 10))
    assert out["traffic"].data["partial"] and out["search"].data["partial"]
    assert "partial" in out["traffic"].warnings[0]


def test_search_console_lags_three_days_so_it_can_be_partial_when_traffic_is_not(
    world: dict[str, UUID], google: Google
) -> None:
    out = _run(world, "both", date(2026, 4, 2))
    assert not out["traffic"].data["partial"] and out["search"].data["partial"]


def test_a_source_not_linked_is_left_out_with_a_warning_not_zeros(
    world: dict[str, UUID], google: Google
) -> None:
    out = _run(world, "ga4only", AFTER)
    assert out["traffic"].data is not None
    assert out["search"].data is None and "not linked" in out["search"].warnings[0]
    asked = len(google.requests)
    out = _run(world, "unlinked", AFTER)
    assert out["traffic"].data is None and out["search"].data is None
    assert len(google.requests) == asked  # nothing linked, so Google is not called


def test_google_refusing_the_token_omits_both_and_marks_the_connection(
    world: dict[str, UUID], google: Google
) -> None:
    google.status = 401
    out = _run(world, "both", AFTER)
    assert out["traffic"].data is None and out["search"].data is None
    assert all("omitted" in b.warnings[0] for b in out.values())

    async def _status() -> str:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=world["tenant"], user_id=None)
            row = await s.scalar(select(Integration).where(Integration.provider == GOOGLE))
            assert row is not None
            status = row.status
            row.status = CONNECTED  # leave the shared fixture as it was
            await s.commit()
            return str(status)

    assert asyncio.run(_status()) == NEEDS_RECONNECT


def test_the_old_28_day_call_is_unchanged(google: Google) -> None:
    asyncio.run(data.ga4_metrics("tok", "properties/1"))
    ranges = google.requests[0][1]["requests"][0]["dateRanges"][0]
    assert ranges == {"startDate": "28daysAgo", "endDate": "yesterday"}
    asyncio.run(data.search_console_metrics("tok", "https://x.test/", date(2026, 4, 20)))
    assert google.requests[-1][1]["endDate"] == "2026-04-17"  # three days behind
