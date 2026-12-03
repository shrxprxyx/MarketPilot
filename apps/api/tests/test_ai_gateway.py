"""
Per-task routing, the AI gateway and usage tracking (FR-BYOM-03, 04, 07).

Provider HTTP is mocked at app.ai.providers._post_json; the gateway, routing,
pricing and usage rows all run against the real database.
"""
import asyncio
import time
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import text

import app.ai.gateway as gateway
import app.ai.providers as providers
import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.main import app
from app.models.membership import Membership
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {
    "email": "aigw-admin@example.com",
    "password": "aigwadmin1234",
    "tenant_name": "AiGw Co",
}
_OTHER = {
    "email": "aigw-other@example.com",
    "password": "aigwother1234",
    "tenant_name": "Other AiGw Co",
}


class Plan(BaseModel):
    title: str
    steps: list[str]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(creds: dict[str, str]) -> dict[str, Any]:
    client.post("/api/v1/auth/register", json=creds)
    r = client.post(
        "/api/v1/auth/login", json={"email": creds["email"], "password": creds["password"]}
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _member_token(tenant_id: UUID) -> str:
    async with db_engine.AsyncSessionLocal() as session:
        user = User(
            email="aigw-member@example.com", hashed_password=hash_password("x-irrelevant-1")
        )
        session.add(user)
        await session.flush()
        await set_rls_context(session, tenant_id=tenant_id, user_id=user.id)
        session.add(Membership(user_id=user.id, tenant_id=tenant_id, role="member"))
        await session.commit()
        return create_access_token(user.id, tenant_id, "member")


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await session.execute(
                text("DELETE FROM tenants WHERE slug IN ('aigw-co', 'other-aigw-co')")
            )
            await session.execute(
                text(
                    "DELETE FROM users WHERE email IN ('aigw-admin@example.com', "
                    "'aigw-other@example.com', 'aigw-member@example.com')"
                )
            )
            await session.commit()

    asyncio.run(_delete())


@pytest.fixture(scope="module")
def admin_token() -> str:
    return str(_register(_ADMIN)["access_token"])


@pytest.fixture(scope="module")
def tenant_id(admin_token: str) -> UUID:
    return UUID(client.get("/api/v1/me", headers=_auth(admin_token)).json()["tenant_id"])


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway, "BACKOFF_SECONDS", 0)


def _conn(token: str, **overrides: Any) -> str:
    body = {"provider": "openai", "label": "gw", "api_key": "sk-gateway-key-1234"} | overrides
    r = client.post("/api/v1/ai/connections", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _route(token: str, conn_id: str, task: str = "strategy", **extra: Any) -> Any:
    body = [{"task_type": task, "connection_id": conn_id, "model": "gpt-4o-mini"} | extra]
    return client.put("/api/v1/ai/routes", json=body, headers=_auth(token))


def _run_gateway(tenant_id: UUID, **kwargs: Any) -> Any:
    async def _go() -> Any:
        async with db_engine.AsyncSessionLocal() as session:
            await set_rls_context(session, tenant_id=tenant_id)
            result = await gateway.complete(session, tenant_id=tenant_id, user_id=None, **kwargs)
            await session.commit()
            return result

    return asyncio.run(_go())


def _openai_reply(content: str, tin: int = 1000, tout: int = 500) -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": tin, "completion_tokens": tout},
    }


# ---------- routes API ----------


def test_routes_upsert_and_list(admin_token: str) -> None:
    conn_id = _conn(admin_token)
    r = _route(admin_token, conn_id, temperature=0.2, max_tokens=900)
    assert r.status_code == 200, r.text
    assert r.json()[0]["temperature"] == 0.2

    again = _route(admin_token, conn_id, model="gpt-4o")  # upsert, not duplicate
    assert again.status_code == 200
    listing = client.get("/api/v1/ai/routes", headers=_auth(admin_token)).json()
    strategy = [x for x in listing if x["task_type"] == "strategy"]
    assert len(strategy) == 1 and strategy[0]["model"] == "gpt-4o"


def test_routes_validation(admin_token: str) -> None:
    conn_id = _conn(admin_token)
    assert _route(admin_token, conn_id, task="nonsense").status_code == 422
    assert _route(admin_token, conn_id, fallback_model="x").status_code == 422  # half a pair
    missing = _route(admin_token, "00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404


def test_routes_rbac_and_cross_tenant(admin_token: str, tenant_id: UUID) -> None:
    member = asyncio.run(_member_token(tenant_id))
    conn_id = _conn(admin_token)
    assert _route(member, conn_id).status_code == 403
    assert client.get("/api/v1/ai/routes", headers=_auth(member)).status_code == 403
    assert client.get("/api/v1/ai/usage", headers=_auth(member)).status_code == 403

    other = str(_register(_OTHER)["access_token"])
    assert _route(other, conn_id).status_code == 404  # another tenant's connection


# ---------- gateway ----------


def test_gateway_without_route_fails_cleanly(tenant_id: UUID, admin_token: str) -> None:
    with pytest.raises(gateway.GatewayError, match="No model route"):
        _run_gateway(tenant_id, task="analysis", messages=[{"role": "user", "content": "hi"}])


def test_gateway_records_usage_with_cost(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    assert _route(admin_token, conn_id, task="content", model="gpt-4o-mini").status_code == 200
    seen: dict[str, Any] = {}

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        seen.update(url=url, headers=headers, body=body)
        return _openai_reply("hello world", tin=1_000_000, tout=1_000_000)

    monkeypatch.setattr(providers, "_post_json", fake_post)
    result = _run_gateway(
        tenant_id, task="content", messages=[{"role": "user", "content": "hi"}]
    )
    assert result.text == "hello world"
    assert seen["headers"]["Authorization"] == "Bearer sk-gateway-key-1234"
    assert seen["body"]["model"] == "gpt-4o-mini"
    assert result.cost_usd == Decimal("0.75")  # 0.15 in + 0.60 out per 1M tokens

    usage = client.get(
        "/api/v1/ai/usage", params={"group_by": "task"}, headers=_auth(admin_token)
    ).json()
    row = next(u for u in usage if u["key"] == "content")
    assert row["calls"] >= 1 and row["tokens_in"] >= 1_000_000
    assert Decimal(str(row["cost_usd"])) >= Decimal("0.75")


def test_gateway_unpriced_model_has_null_cost(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    _route(admin_token, conn_id, task="analysis", model="mystery-model")

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        return _openai_reply("ok")

    monkeypatch.setattr(providers, "_post_json", fake_post)
    result = _run_gateway(tenant_id, task="analysis", messages=[{"role": "user", "content": "x"}])
    assert result.cost_usd is None
    usage = client.get(
        "/api/v1/ai/usage", params={"group_by": "model"}, headers=_auth(admin_token)
    ).json()
    assert next(u for u in usage if u["key"] == "mystery-model")["unpriced_calls"] >= 1


def test_gateway_ollama_is_priced_at_zero(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token, provider="ollama", api_key=None, base_url="http://localhost:11434")
    _route(admin_token, conn_id, task="embedding_summary", model="llama3")

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        assert url.endswith("/api/chat")
        return {"message": {"content": "local"}, "prompt_eval_count": 10, "eval_count": 5}

    monkeypatch.setattr(providers, "_post_json", fake_post)
    result = _run_gateway(
        tenant_id, task="embedding_summary", messages=[{"role": "user", "content": "x"}]
    )
    assert result.cost_usd == Decimal(0) and result.tokens_in == 10


def test_gateway_retries_transient_errors(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    _route(admin_token, conn_id, task="strategy")
    calls = {"n": 0}

    async def flaky(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        calls["n"] += 1
        if calls["n"] < 3:
            raise providers.TransientProviderError("HTTP 503")
        return _openai_reply("finally")

    monkeypatch.setattr(providers, "_post_json", flaky)
    result = _run_gateway(tenant_id, task="strategy", messages=[{"role": "user", "content": "x"}])
    assert result.text == "finally" and calls["n"] == 3


def test_gateway_falls_back_to_second_connection(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = _conn(admin_token, label="primary", api_key="sk-primary-key-0001")
    backup = _conn(admin_token, label="backup", api_key="sk-backup-key-0002")
    _route(
        admin_token,
        primary,
        task="strategy",
        fallback_connection_id=backup,
        fallback_model="gpt-4o",
    )

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        if headers["Authorization"].endswith("0001"):
            raise providers.ProviderError("The provider rejected the credentials.")
        return _openai_reply("from backup")

    monkeypatch.setattr(providers, "_post_json", fake_post)
    result = _run_gateway(tenant_id, task="strategy", messages=[{"role": "user", "content": "x"}])
    assert result.text == "from backup" and result.model == "gpt-4o"


def test_gateway_validates_structured_output(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    _route(admin_token, conn_id, task="strategy")
    replies = iter(['{"title": 1}', '{"title": "Q1", "steps": ["a", "b"]}'])
    bodies: list[dict[str, Any]] = []

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        bodies.append(body)
        return _openai_reply(next(replies))

    monkeypatch.setattr(providers, "_post_json", fake_post)
    result = _run_gateway(
        tenant_id, task="strategy", messages=[{"role": "user", "content": "x"}], schema=Plan
    )
    assert isinstance(result.parsed, Plan) and result.parsed.steps == ["a", "b"]
    assert bodies[0]["response_format"] == {"type": "json_object"}


def test_gateway_rejects_persistently_invalid_output(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    _route(admin_token, conn_id, task="strategy")

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        return _openai_reply("not json at all")

    monkeypatch.setattr(providers, "_post_json", fake_post)
    with pytest.raises(gateway.GatewayError, match="does not match the schema"):
        _run_gateway(
            tenant_id, task="strategy", messages=[{"role": "user", "content": "x"}], schema=Plan
        )


def _usage_totals(tenant_id: UUID) -> tuple[int, int, int]:
    async def _go() -> tuple[int, int, int]:
        async with db_engine.AsyncSessionLocal() as session:
            await set_rls_context(session, tenant_id=tenant_id)
            row = (
                await session.execute(
                    text(
                        "SELECT count(*), coalesce(sum(tokens_in), 0), coalesce(sum(tokens_out), 0)"
                        " FROM usage_logs"
                    )
                )
            ).one()
            return int(row[0]), int(row[1]), int(row[2])

    return asyncio.run(_go())


def test_gateway_repairs_invalid_output_with_feedback_and_sums_tokens(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    _route(admin_token, conn_id, task="strategy")
    replies = iter(["not json", '{"title": 1}', '{"title": "Q1", "steps": ["a"]}'])  # 2 repairs
    bodies: list[dict[str, Any]] = []

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        bodies.append(body)
        return _openai_reply(next(replies), tin=100, tout=10)

    monkeypatch.setattr(providers, "_post_json", fake_post)
    rows, tin, tout = _usage_totals(tenant_id)
    result = _run_gateway(
        tenant_id, task="strategy", messages=[{"role": "user", "content": "x"}], schema=Plan
    )
    assert isinstance(result.parsed, Plan) and len(bodies) == 3
    # The retry tells the model what was wrong and shows it its own invalid reply.
    retry_messages = bodies[1]["messages"]
    assert {"role": "assistant", "content": "not json"} in retry_messages
    feedback = next(m["content"] for m in retry_messages if "did not match" in m["content"])
    assert "valid JSON" in feedback
    # Usage counts every attempt, in one row.
    assert (result.tokens_in, result.tokens_out) == (300, 30)
    assert _usage_totals(tenant_id) == (rows + 1, tin + 300, tout + 30)


def test_gateway_records_tokens_spent_on_persistently_invalid_output(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    _route(admin_token, conn_id, task="strategy")
    calls: list[int] = []

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        calls.append(1)
        return _openai_reply("still not json", tin=100, tout=10)

    monkeypatch.setattr(providers, "_post_json", fake_post)
    rows, tin, tout = _usage_totals(tenant_id)
    with pytest.raises(gateway.GatewayError, match="does not match the schema"):
        _run_gateway(
            tenant_id, task="strategy", messages=[{"role": "user", "content": "x"}], schema=Plan
        )
    assert len(calls) == 3  # first try + 2 repair retries, then give up
    # The failed request is not committed by the caller, but its spend is still recorded.
    assert _usage_totals(tenant_id) == (rows + 1, tin + 300, tout + 30)


def test_gateway_retries_a_transient_error_that_follows_a_repair(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    _route(admin_token, conn_id, task="strategy")
    steps: list[Any] = [
        "not json",
        "still not json",
        providers.TransientProviderError("HTTP 503"),
        '{"title": "Q1", "steps": ["a"]}',
    ]
    calls: list[int] = []

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        calls.append(1)
        step = steps[len(calls) - 1]
        if isinstance(step, Exception):
            raise step
        return _openai_reply(step, tin=100, tout=10)

    monkeypatch.setattr(providers, "_post_json", fake_post)
    monkeypatch.setattr(gateway, "BACKOFF_SECONDS", 0)
    result = _run_gateway(
        tenant_id, task="strategy", messages=[{"role": "user", "content": "x"}], schema=Plan
    )
    assert isinstance(result.parsed, Plan) and len(calls) == 4
    assert (result.tokens_in, result.tokens_out) == (300, 30)


def test_gateway_records_tokens_spent_before_a_provider_failure(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    _route(admin_token, conn_id, task="strategy")
    calls: list[int] = []

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        calls.append(1)
        if len(calls) == 1:
            return _openai_reply("not json", tin=100, tout=10)
        raise providers.ProviderError("The provider rejected the credentials.")

    monkeypatch.setattr(providers, "_post_json", fake_post)
    rows, tin, tout = _usage_totals(tenant_id)
    with pytest.raises(gateway.GatewayError, match="rejected the credentials"):
        _run_gateway(
            tenant_id, task="strategy", messages=[{"role": "user", "content": "x"}], schema=Plan
        )
    assert _usage_totals(tenant_id) == (rows + 1, tin + 100, tout + 10)


def test_gateway_gives_up_after_the_overall_deadline(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    _route(admin_token, conn_id, task="strategy")

    async def slow_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        await asyncio.sleep(30)  # a provider that never answers
        return _openai_reply("late")

    monkeypatch.setattr(providers, "_post_json", slow_post)
    monkeypatch.setattr(gateway, "GATEWAY_DEADLINE_SECONDS", 0.3)
    rows = _usage_totals(tenant_id)
    started = time.monotonic()
    with pytest.raises(gateway.GatewayError, match="did not answer in time"):
        _run_gateway(tenant_id, task="strategy", messages=[{"role": "user", "content": "x"}])
    assert time.monotonic() - started < 5  # returned at the deadline, not after 30 seconds
    assert _usage_totals(tenant_id) == rows  # nothing was billed or recorded


def test_anthropic_adapter_uses_forced_tool_call(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        seen.update(url=url, headers=headers, body=body)
        return {
            "content": [{"type": "tool_use", "input": {"title": "T", "steps": []}}],
            "usage": {"input_tokens": 7, "output_tokens": 3},
        }

    monkeypatch.setattr(providers, "_post_json", fake_post)
    out = asyncio.run(
        providers.AnthropicAdapter().complete(
            base_url=None,
            api_key="k",
            model="m",
            messages=[
                {"role": "system", "content": "be brief"},
                {"role": "user", "content": "hi"},
            ],
            temperature=0.1,
            max_tokens=50,
            json_schema=Plan.model_json_schema(),
        )
    )
    assert seen["body"]["system"].startswith("be brief")
    assert "`respond` tool" in seen["body"]["system"]
    assert seen["body"]["tool_choice"] == {"type": "auto"}  # forced tool_choice 400s on new models
    assert all(m["role"] != "system" for m in seen["body"]["messages"])
    assert Plan.model_validate_json(out.text).title == "T"
    assert (out.tokens_in, out.tokens_out) == (7, 3)


def _anthropic_body(model: str, temperature: float, monkeypatch: pytest.MonkeyPatch) -> Any:
    seen: dict[str, Any] = {}

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        seen.update(body)
        return {"content": [{"type": "text", "text": "ok"}], "usage": {}}

    monkeypatch.setattr(providers, "_post_json", fake_post)
    asyncio.run(
        providers.AnthropicAdapter().complete(
            base_url=None,
            api_key="k",
            model=model,
            messages=[{"role": "user", "content": "hi"}],
            temperature=temperature,
            max_tokens=50,
            json_schema=None,
        )
    )
    return seen


def test_anthropic_temperature_is_clamped_to_its_range(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _anthropic_body("claude-sonnet-4-6", 1.8, monkeypatch)["temperature"] == 1.0
    assert _anthropic_body("claude-sonnet-4-6", 0.3, monkeypatch)["temperature"] == 0.3


@pytest.mark.parametrize(
    "model",
    [
        "claude-fable-5-2",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-opus-4-8",
        "claude-sonnet-5-5",
        "claude-sonnet-5",
        "claude-haiku-5-5",
    ],
)
def test_anthropic_omits_temperature_for_models_that_reject_it(
    model: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "temperature" not in _anthropic_body(model, 0.7, monkeypatch)


def test_anthropic_plain_text_reply_is_returned_for_schema_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        return {
            "content": [{"type": "text", "text": '{"title": "T", "steps": []}'}],
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }

    monkeypatch.setattr(providers, "_post_json", fake_post)
    out = asyncio.run(
        providers.AnthropicAdapter().complete(
            base_url=None,
            api_key="k",
            model="claude-opus-5-5",
            messages=[{"role": "user", "content": "hi"}],
            temperature=0.7,
            max_tokens=50,
            json_schema=Plan.model_json_schema(),
        )
    )
    assert Plan.model_validate_json(out.text).title == "T"  # no tool_use block, no crash


def test_usage_is_tenant_scoped(admin_token: str) -> None:
    other = str(_register(_OTHER)["access_token"])
    rows = client.get("/api/v1/ai/usage", params={"group_by": "task"}, headers=_auth(other)).json()
    assert rows == []


def test_routes_default_temperature_depends_on_the_task(admin_token: str) -> None:
    conn_id = _conn(admin_token)
    body = [
        {"task_type": "analysis", "connection_id": conn_id, "model": "gpt-4o-mini"},
        {"task_type": "content", "connection_id": conn_id, "model": "gpt-4o-mini"},
    ]
    r = client.put("/api/v1/ai/routes", json=body, headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    by_task = {x["task_type"]: x["temperature"] for x in r.json()}
    assert by_task == {"analysis": 0.3, "content": 0.7}


def test_deleting_a_routed_connection_is_refused_and_keeps_the_route(admin_token: str) -> None:
    primary = _conn(admin_token, label="primary")
    fallback = _conn(admin_token, label="fallback")
    r = _route(
        admin_token, primary, fallback_connection_id=fallback, fallback_model="gpt-4o-mini"
    )
    assert r.status_code == 200, r.text
    for conn_id in (primary, fallback):
        d = client.delete(f"/api/v1/ai/connections/{conn_id}", headers=_auth(admin_token))
        assert d.status_code == 409
        assert "strategy" in d.json()["detail"]
    routes = client.get("/api/v1/ai/routes", headers=_auth(admin_token)).json()
    assert any(x["task_type"] == "strategy" and x["connection_id"] == primary for x in routes)


# ---------- 24 hour response cache (SRS §10.4) ----------

def _count_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        calls.append(body)
        return _openai_reply("insight text")

    monkeypatch.setattr(providers, "_post_json", fake_post)
    return calls


def test_an_identical_analysis_prompt_is_answered_from_the_cache_and_costs_nothing(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    _route(admin_token, _conn(admin_token), task="analysis")
    calls = _count_calls(monkeypatch)
    messages = [{"role": "user", "content": "same facts"}]
    first = _run_gateway(tenant_id, task="analysis", messages=messages)
    rows_after_first = _usage_totals(tenant_id)[0]
    second = _run_gateway(tenant_id, task="analysis", messages=messages)
    assert len(calls) == 1
    assert second.text == first.text and second.model == first.model
    assert second.tokens_in == 0 and second.cost_usd == Decimal(0)
    assert _usage_totals(tenant_id)[0] == rows_after_first


def test_another_prompt_or_task_is_not_served_from_the_cache(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_id = _conn(admin_token)
    _route(admin_token, conn_id, task="analysis")
    _route(admin_token, conn_id, task="content")
    calls = _count_calls(monkeypatch)
    _run_gateway(tenant_id, task="analysis", messages=[{"role": "user", "content": "a"}])
    _run_gateway(tenant_id, task="analysis", messages=[{"role": "user", "content": "b"}])
    for _ in range(2):
        _run_gateway(tenant_id, task="content", messages=[{"role": "user", "content": "a"}])
    assert len(calls) == 4


def test_an_unreachable_cache_is_a_miss_not_an_error(
    admin_token: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    from redis.exceptions import ConnectionError as RedisDown

    def down() -> Any:
        raise RedisDown("redis is down")

    monkeypatch.setattr("app.core.cache.get_redis", down)
    _route(admin_token, _conn(admin_token), task="analysis")
    calls = _count_calls(monkeypatch)
    result = _run_gateway(
        tenant_id, task="analysis", messages=[{"role": "user", "content": "x"}]
    )
    assert result.text == "insight text" and len(calls) == 1
