"""FR-BYOM-08: the optional shared demo model. Off by default; an agency's own route wins; each
agency has a small daily allowance. Provider HTTP is mocked at app.ai.providers._post_json."""
import asyncio
import secrets
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

import app.ai.gateway as gateway
import app.ai.providers as providers
import app.db.engine as db_engine
from app.config import settings
from app.core.redis import get_redis
from app.db.rls import set_rls_context
from app.main import app

client = TestClient(app, raise_server_exceptions=False)
API = "/api/v1"
MESSAGES: list[Any] = [{"role": "user", "content": "hi"}]


@pytest.fixture
def tenant() -> Iterator[dict[str, Any]]:
    tag = secrets.token_hex(4)
    r = client.post(
        f"{API}/auth/register",
        json={
            "email": f"demo-ai-{tag}@example.com",
            "password": "demoaipass1",
            "tenant_name": f"Demo AI {tag}",
        },
    )
    assert r.status_code == 201, r.text
    token = r.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    tenant_id = UUID(client.get(f"{API}/me", headers=headers).json()["tenant_id"])
    yield {"id": tenant_id, "headers": headers}

    engine = create_engine(settings.database_url_direct)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM tenants WHERE name = :n"), {"n": f"Demo AI {tag}"})
        email = f"demo-ai-{tag}@example.com"
        conn.execute(text("DELETE FROM users WHERE email = :e"), {"e": email})
    engine.dispose()


@pytest.fixture
def demo_on(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(settings, "demo_ai_enabled", True)
    monkeypatch.setattr(settings, "demo_ai_provider", "openai")
    monkeypatch.setattr(settings, "demo_ai_api_key", "sk-shared-demo-key")
    monkeypatch.setattr(settings, "demo_ai_model", "gpt-4o-mini")
    monkeypatch.setattr(settings, "demo_ai_daily_calls", 2)
    seen: dict[str, Any] = {"calls": 0}

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        seen.update(calls=seen["calls"] + 1, headers=headers, body=body)
        return {
            "choices": [{"message": {"content": "demo reply"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }

    monkeypatch.setattr(providers, "_post_json", fake_post)
    return seen


def _run(tenant_id: UUID, task: str = "strategy") -> Any:
    async def _go() -> Any:
        async with db_engine.AsyncSessionLocal() as session:
            await set_rls_context(session, tenant_id=tenant_id)
            result = await gateway.complete(
                session, tenant_id=tenant_id, user_id=None, task=task, messages=MESSAGES
            )
            await session.commit()
            return result

    return asyncio.run(_go())


def _reset_allowance(tenant_id: UUID) -> int:
    """Clears today's shared-demo counter; returns how many counters there were."""

    async def _go() -> int:
        r = get_redis()
        keys = await r.keys(f"demo_ai:{tenant_id}:*")
        for key in keys:
            await r.delete(key)
        return len(keys)

    return asyncio.run(_go())


def test_demo_is_off_by_default(tenant: dict[str, Any]) -> None:
    with pytest.raises(gateway.GatewayError, match="No model route"):
        _run(tenant["id"])


def test_demo_answers_when_the_agency_has_no_route(
    tenant: dict[str, Any], demo_on: dict[str, Any]
) -> None:
    _reset_allowance(tenant["id"])
    result = _run(tenant["id"])
    assert result.text == "demo reply"
    assert demo_on["headers"]["Authorization"] == "Bearer sk-shared-demo-key"
    assert demo_on["body"]["model"] == "gpt-4o-mini"

    usage = client.get(f"{API}/ai/usage", params={"group_by": "task"}, headers=tenant["headers"])
    assert [u["calls"] for u in usage.json() if u["key"] == "strategy"] == [1]
    # nothing was saved as a connection or a route
    assert client.get(f"{API}/ai/connections", headers=tenant["headers"]).json() == []


def test_demo_stops_at_the_daily_allowance(tenant: dict[str, Any], demo_on: dict[str, Any]) -> None:
    _reset_allowance(tenant["id"])
    _run(tenant["id"])
    _run(tenant["id"])
    with pytest.raises(gateway.GatewayError, match="allowance"):
        _run(tenant["id"])
    assert demo_on["calls"] == 2


def test_an_agencys_own_route_wins_over_the_demo(
    tenant: dict[str, Any], demo_on: dict[str, Any]
) -> None:
    _reset_allowance(tenant["id"])
    conn = client.post(
        f"{API}/ai/connections",
        json={"provider": "openai", "label": "Mine", "api_key": "sk-their-own-key-1"},
        headers=tenant["headers"],
    )
    assert conn.status_code == 201, conn.text
    route = client.put(
        f"{API}/ai/routes",
        json=[{"task_type": "strategy", "connection_id": conn.json()["id"], "model": "gpt-4o"}],
        headers=tenant["headers"],
    )
    assert route.status_code == 200, route.text

    _run(tenant["id"])
    assert demo_on["headers"]["Authorization"] == "Bearer sk-their-own-key-1"
    assert demo_on["body"]["model"] == "gpt-4o"
    # and it did not use up any of the shared allowance
    assert _reset_allowance(tenant["id"]) == 0
