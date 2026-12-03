"""
Strategy slice (FR-RAG-05, FR-STR-01/04/07): generation through the AI gateway with
retrieved sources and cost. Provider HTTP is mocked at app.ai.providers._post_json;
retrieval/embeddings, the gateway, pricing and the database are real.
"""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.ai.gateway as gateway
import app.ai.providers as providers
import app.api.v1.knowledge as knowledge_api
import app.api.v1.strategies as strategies_api
import app.db.engine as db_engine
import app.jobs.progress as progress_module
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.main import app
from app.models.membership import Membership
from app.models.user import User
from app.rag.chunking import CHARS_PER_TOKEN
from app.rag.ingest import ingest_document
from tests.strategy_helpers import CALENDAR, TASKS, Generated, generate, run_queued, stage_reply

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {
    "email": "strat-admin@example.com",
    "password": "stratadmin1234",
    "tenant_name": "Strat Co",
}
_OTHER = {
    "email": "strat-other@example.com",
    "password": "stratother1234",
    "tenant_name": "Other Strat Co",
}

COFFEE = (
    "Our espresso blends are roasted in small batches and shipped within two days. "
    "Subscribers get fresh whole bean coffee every week with free delivery."
)

PLAN = {
    "summary": "Grow subscriptions through local SEO and email.",
    "objectives": [
        {"title": "More subscribers", "kpis": [{"name": "New subscribers", "target": "200"}]}
    ],
    "channels": [{"name": "Email", "rationale": "Highest retention."}],
    "risks": [{"risk": "Supply delays", "mitigation": "Buffer stock."}],
}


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
            email="strat-member@example.com", hashed_password=hash_password("x-irrelevant-1")
        )
        session.add(user)
        await session.flush()
        await set_rls_context(session, tenant_id=tenant_id, user_id=user.id)
        session.add(Membership(user_id=user.id, tenant_id=tenant_id, role="member"))
        await session.commit()
        return create_access_token(user.id, tenant_id, "member")


def _reply(content: str, tin: int = 1000, tout: int = 500) -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": tin, "completion_tokens": tout},
    }


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await session.execute(
                text("DELETE FROM tenants WHERE slug IN ('strat-co', 'other-strat-co')")
            )
            await session.execute(
                text(
                    "DELETE FROM users WHERE email IN ('strat-admin@example.com', "
                    "'strat-other@example.com', 'strat-member@example.com')"
                )
            )
            await session.commit()

    asyncio.run(_delete())


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway, "BACKOFF_SECONDS", 0)


@pytest.fixture(scope="module")
def admin_token() -> str:
    return str(_register(_ADMIN)["access_token"])


@pytest.fixture(scope="module")
def tenant_id(admin_token: str) -> UUID:
    return UUID(client.get("/api/v1/me", headers=_auth(admin_token)).json()["tenant_id"])


def _set_route(token: str, model: str = "gpt-4o-mini") -> None:
    r = client.post(
        "/api/v1/ai/connections",
        json={"provider": "openai", "label": "strat", "api_key": "sk-strategy-key-1234"},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    body = [{"task_type": "strategy", "connection_id": r.json()["id"], "model": model}]
    assert client.put("/api/v1/ai/routes", json=body, headers=_auth(token)).status_code == 200


@pytest.fixture(scope="module")
def routed(admin_token: str) -> None:
    _set_route(admin_token)


def _new_client(token: str, **extra: Any) -> str:
    body = {"name": "Brew Co", "industry": "Coffee", "goals": ["Grow subscriptions"]} | extra
    r = client.post("/api/v1/clients", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _index_doc(token: str, cid: str, title: str = "Coffee page", body: str = COFFEE) -> str:
    jobs: list[tuple[UUID, UUID]] = []
    mp = pytest.MonkeyPatch()
    mp.setattr(knowledge_api, "enqueue_ingest", lambda t, d, job_id=None: jobs.append((t, d)))
    try:
        r = client.post(
            f"/api/v1/clients/{cid}/documents",
            json={"title": title, "text": body},
            headers=_auth(token),
        )
        assert r.status_code == 202, r.text
    finally:
        mp.undo()

    async def _go() -> None:
        for tenant, doc in jobs:
            async with db_engine.AsyncSessionLocal() as session:
                await ingest_document(session, tenant, doc)

    asyncio.run(_go())
    return str(r.json()["id"])


@pytest.fixture(scope="module")
def ready_client(admin_token: str, routed: None) -> str:
    cid = _new_client(admin_token)
    client.put(
        f"/api/v1/clients/{cid}/brand-profile",
        json={
            "voice": "Warm and cheeky",
            "tone": "Friendly",
            "audience": "Home baristas",
            "keywords": ["espresso"],
            "do_rules": ["Mention free delivery"],
            "dont_rules": ["Never discount"],
            "sample_text": None,
        },
        headers=_auth(admin_token),
    )
    _index_doc(admin_token, cid)
    return cid


def _generate(token: str, cid: str, month: str = "2026-12", key: str | None = None) -> Generated:
    return generate(client, token, cid, month, key)


def _strategy(g: Generated) -> dict[str, Any]:
    assert g.strategy is not None, g.error
    return g.strategy


@pytest.fixture
def mock_model(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Returns a valid plan; the list collects every request body sent to the provider."""
    seen: list[dict[str, Any]] = []

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        seen.append(body)
        return _reply(stage_reply(body, PLAN), tin=1_000_000, tout=1_000_000)

    monkeypatch.setattr(providers, "_post_json", fake_post)
    return seen


# ---------- generation ----------


def test_generate_queues_a_job_then_stores_plan_sources_and_cost(
    admin_token: str, ready_client: str, tenant_id: UUID, mock_model: list[dict[str, Any]]
) -> None:
    g = _generate(admin_token, ready_client)
    assert g.post.status_code == 202, g.post.text
    assert g.post.json()["strategy_id"] is None  # nothing exists until the job has finished
    assert g.ok, g.error
    assert g.job is not None and g.job["type"] == "strategy" and g.job["progress"] == 100
    s = _strategy(g)
    assert g.job["result_ref"] == {"strategy_id": s["id"]}
    assert s["month"] == "2026-12" and s["version"] == 1 and s["status"] == "draft"
    assert s["plan"]["summary"] == PLAN["summary"]
    assert s["model_used"] == "gpt-4o-mini" and s["provider"] == "openai"
    # The stored tokens and cost are the whole run: three calls of 1M tokens each way.
    assert len(mock_model) == 3
    assert (s["tokens_in"], s["tokens_out"]) == (3_000_000, 3_000_000)
    assert Decimal(s["cost_usd"]) == Decimal("2.25")  # 3 x (0.15 in + 0.60 out per 1M tokens)
    assert s["sources"] and s["sources"][0]["document_title"] == "Coffee page"
    assert "espresso" in s["sources"][0]["excerpt"]
    assert asyncio.run(_usage_rows(tenant_id, ready_client)) >= 3  # a usage row per call
    detail = client.get(f"/api/v1/strategies/{s['id']}", headers=_auth(admin_token))
    assert detail.status_code == 200 and detail.json()["id"] == s["id"]


async def _usage_rows(tenant_id: UUID, cid: str) -> int:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        return int(
            await session.scalar(
                text(
                    "SELECT count(*) FROM usage_logs WHERE task_type = 'strategy' "
                    "AND client_id = CAST(:c AS uuid)"
                ),
                {"c": cid},
            )
            or 0
        )


def test_the_job_stays_queued_until_the_worker_runs_it(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    g = generate(client, admin_token, ready_client, "2027-12", run=False)
    assert g.post.status_code == 202 and g.job is not None
    assert g.job["status"] == "queued" and mock_model == []
    assert _versions(admin_token, ready_client, "2027-12") == []


def test_progress_rises_through_the_stages_and_ends_succeeded(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    seen: list[tuple[int, str]] = []
    original = progress_module.publish

    async def spy(job: Any) -> None:
        seen.append((job.progress, job.status))
        await original(job)

    mp = pytest.MonkeyPatch()
    mp.setattr(progress_module, "publish", spy)
    try:
        g = _generate(admin_token, ready_client, "2028-01")
    finally:
        mp.undo()
    assert g.ok, g.error
    percents = [p for p, _ in seen]
    assert percents == sorted(percents) and {5, 40, 70, 95, 100} <= set(percents)
    assert seen[-1] == (100, "succeeded")


def test_prompt_contains_brand_profile_goals_and_delimited_chunks(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    assert _generate(admin_token, ready_client, "2027-01").ok
    messages = mock_model[0]["messages"]  # the first stage writes the plan from these inputs
    assert messages[0]["role"] == "system"
    prompt = "\n".join(m["content"] for m in messages)
    assert "Warm and cheeky" in prompt and "Grow subscriptions" in prompt
    assert "Coffee" in prompt and "2027-01" in prompt
    assert "<source" in prompt and "espresso blends are roasted" in prompt


def test_zero_chunks_still_generates_with_empty_sources(
    admin_token: str, routed: None, mock_model: list[dict[str, Any]]
) -> None:
    cid = _new_client(admin_token, name="Empty Co")
    assert _strategy(_generate(admin_token, cid))["sources"] == []


def test_regenerating_same_month_creates_next_version(
    admin_token: str, routed: None, mock_model: list[dict[str, Any]]
) -> None:
    cid = _new_client(admin_token, name="Regen Co")
    assert _strategy(_generate(admin_token, cid))["version"] == 1
    assert _strategy(_generate(admin_token, cid))["version"] == 2
    assert _strategy(_generate(admin_token, cid, "2027-02"))["version"] == 1
    url = f"/api/v1/clients/{cid}/strategies"
    listing = client.get(url, headers=_auth(admin_token)).json()["items"]
    assert [(s["month"], s["version"]) for s in listing] == [
        ("2027-02", 1),
        ("2026-12", 2),
        ("2026-12", 1),
    ]


def test_strategy_list_is_paged_by_cursor(
    admin_token: str, routed: None, mock_model: list[dict[str, Any]]
) -> None:
    cid = _new_client(admin_token, name="Paged Co")
    for month in ("2026-11", "2026-12", "2027-01"):
        assert _generate(admin_token, cid, month).ok
    url = f"/api/v1/clients/{cid}/strategies"
    first = client.get(url, params={"limit": 2}, headers=_auth(admin_token)).json()
    assert [s["month"] for s in first["items"]] == ["2027-01", "2026-12"]
    assert first["next_cursor"]
    second = client.get(
        url, params={"limit": 2, "cursor": first["next_cursor"]}, headers=_auth(admin_token)
    ).json()
    assert [s["month"] for s in second["items"]] == ["2026-11"]
    assert second["next_cursor"] is None
    bad = client.get(url, params={"cursor": "nonsense"}, headers=_auth(admin_token))
    assert bad.status_code == 400


def test_concurrent_generations_get_distinct_versions(
    admin_token: str, routed: None, mock_model: list[dict[str, Any]]
) -> None:
    cid = _new_client(admin_token, name="Race Co")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _generate(admin_token, cid), range(2)))
    assert all(r.ok for r in results), [r.error for r in results]
    assert {_strategy(r)["version"] for r in results} == {1, 2}


# ---------- failures ----------


def test_invalid_model_output_fails_the_job_and_stores_nothing(
    admin_token: str, routed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def bad(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        return _reply("this is not json")

    monkeypatch.setattr(providers, "_post_json", bad)
    cid = _new_client(admin_token, name="Bad Output Co")
    g = _generate(admin_token, cid)
    assert g.job is not None and g.job["status"] == "failed"
    assert "schema" in g.error.lower()
    url = f"/api/v1/clients/{cid}/strategies"
    assert client.get(url, headers=_auth(admin_token)).json()["items"] == []


def test_no_route_is_refused_before_a_job_is_queued(mock_model: list[dict[str, Any]]) -> None:
    token = str(_register(_OTHER)["access_token"])  # a tenant with no routes
    cid = _new_client(token, name="No Route Co")
    g = _generate(token, cid)
    assert g.post.status_code == 409 and g.job is None
    assert "AI models" in g.error
    assert mock_model == []


def test_archived_client_returns_409(
    admin_token: str, routed: None, mock_model: list[dict[str, Any]]
) -> None:
    cid = _new_client(admin_token, name="Archived Co")
    assert client.delete(f"/api/v1/clients/{cid}", headers=_auth(admin_token)).status_code == 204
    assert _generate(admin_token, cid).post.status_code == 409


@pytest.mark.parametrize("month", ["2026-13", "abc", "2026-1", "2026-00", ""])
def test_bad_month_returns_422(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]], month: str
) -> None:
    assert _generate(admin_token, ready_client, month).post.status_code == 422


def test_unpriced_model_stores_null_cost(
    admin_token: str, mock_model: list[dict[str, Any]]
) -> None:
    other = str(_register(_OTHER)["access_token"])
    _set_route(other, model="mystery-model")
    cid = _new_client(other, name="Unpriced Co")
    assert _strategy(_generate(other, cid))["cost_usd"] is None


# ---------- cancellation ----------


def _queue_only(token: str, cid: str, month: str) -> tuple[str, list[tuple[UUID, UUID]]]:
    queued: list[tuple[UUID, UUID]] = []
    mp = pytest.MonkeyPatch()
    mp.setattr(strategies_api, "enqueue_strategy", lambda t, j: queued.append((t, j)))
    try:
        post = client.post(
            f"/api/v1/clients/{cid}/strategies", json={"month": month}, headers=_auth(token)
        )
    finally:
        mp.undo()
    assert post.status_code == 202, post.text
    return str(post.json()["job_id"]), queued


def test_cancelling_before_the_worker_starts_means_no_model_call(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    job_id, queued = _queue_only(admin_token, ready_client, "2028-02")
    cancelled = client.delete(f"/api/v1/jobs/{job_id}", headers=_auth(admin_token))
    assert cancelled.status_code < 300, cancelled.text
    run_queued(queued)
    job = client.get(f"/api/v1/jobs/{job_id}", headers=_auth(admin_token)).json()
    assert job["status"] == "cancelled" and mock_model == []
    assert _versions(admin_token, ready_client, "2028-02") == []


def test_cancelling_during_the_model_call_stores_no_strategy_but_keeps_the_usage(
    admin_token: str, ready_client: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id, queued = _queue_only(admin_token, ready_client, "2028-03")
    before = asyncio.run(_usage_rows(tenant_id, ready_client))

    async def cancel_midway(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        r = await asyncio.to_thread(
            client.delete, f"/api/v1/jobs/{job_id}", headers=_auth(admin_token)
        )
        assert r.status_code < 300, r.text
        return _reply(stage_reply(body, PLAN))

    monkeypatch.setattr(providers, "_post_json", cancel_midway)
    run_queued(queued)
    job = client.get(f"/api/v1/jobs/{job_id}", headers=_auth(admin_token)).json()
    assert job["status"] == "cancelled"
    assert _versions(admin_token, ready_client, "2028-03") == []
    assert asyncio.run(_usage_rows(tenant_id, ready_client)) == before + 1  # the paid call stays


# ---------- tasks and calendar: the second and third stages ----------


async def _plan_rows(tenant_id: UUID, table: str, **by: str) -> list[Any]:
    """Rows of strategy_tasks or calendar_items for a strategy_id or client_id, in order."""
    (column, value), = by.items()
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        result = await session.execute(
            text(f"SELECT * FROM {table} WHERE {column} = CAST(:v AS uuid) ORDER BY position"),
            {"v": value},
        )
        return list(result.mappings().all())


def _conversation(body: dict[str, Any]) -> str:
    return " ".join(m["content"] for m in body["messages"])


def _stage_of(body: dict[str, Any]) -> str:
    prompt = _conversation(body)
    if "Write 8 to 20 concrete tasks" in prompt:
        return "tasks"
    return "calendar" if "Write a content calendar" in prompt else "plan"


def test_a_strategy_comes_with_its_tasks_and_calendar_and_each_version_keeps_its_own(
    admin_token: str, ready_client: str, tenant_id: UUID, mock_model: list[dict[str, Any]]
) -> None:
    first = _strategy(_generate(admin_token, ready_client, "2028-05"))
    tasks = asyncio.run(_plan_rows(tenant_id, "strategy_tasks", strategy_id=first["id"]))
    items = asyncio.run(_plan_rows(tenant_id, "calendar_items", strategy_id=first["id"]))
    assert [t["title"] for t in tasks] == [TASKS["tasks"][0]["title"]]
    assert str(tasks[0]["due_date"]) == "2028-05-06"  # 5 days after the 1st
    assert str(items[0]["publish_date"]) == "2028-05-03"  # day 3
    assert items[0]["channel"] == "email" and items[0]["status"] == "planned"

    second = _strategy(_generate(admin_token, ready_client, "2028-05"))
    assert second["version"] == first["version"] + 1
    again = asyncio.run(_plan_rows(tenant_id, "strategy_tasks", strategy_id=first["id"]))
    assert [t["id"] for t in again] == [t["id"] for t in tasks]  # v1 untouched by v2
    own = asyncio.run(_plan_rows(tenant_id, "strategy_tasks", strategy_id=second["id"]))
    assert len(own) == 1 and own[0]["id"] != tasks[0]["id"]
    assert len(asyncio.run(_plan_rows(tenant_id, "calendar_items", strategy_id=second["id"]))) == 1


def test_each_stage_reads_the_plan_as_data_and_stays_within_the_estimate(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    assert _generate(admin_token, ready_client, "2028-06").ok
    plan_call, task_call, calendar_call = mock_model
    prompts = ["\n".join(m["content"] for m in c["messages"]) for c in mock_model]
    assert [_stage_of(c) for c in mock_model] == ["plan", "tasks", "calendar"]
    # Stage 2 and 3 get the earlier output in delimited blocks, never loose in the prompt.
    assert '<source id="plan"' in prompts[1] and '<source id="plan"' in prompts[2]
    assert '<source id="tasks"' in prompts[2] and TASKS["tasks"][0]["title"] in prompts[2]
    assert "Use only these channels: email" in prompts[2]
    assert "Warm and cheeky" not in prompts[1] + prompts[2]  # the brand profile is stage 1's
    # The pre-flight estimate assumes stage i reads at most the first prompt plus the earlier
    # outputs at the route's cap.
    cap_chars = 2048 * CHARS_PER_TOKEN
    assert len(prompts[1]) <= len(prompts[0]) + cap_chars
    assert len(prompts[2]) <= len(prompts[0]) + 2 * cap_chars
    assert plan_call["temperature"] == task_call["temperature"] == calendar_call["temperature"]


def test_a_task_depending_on_a_later_task_is_asked_again_with_the_reason(
    admin_token: str, ready_client: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    bodies: list[dict[str, Any]] = []
    forward = {"tasks": [{**TASKS["tasks"][0], "depends_on": [1]}, TASKS["tasks"][0]]}

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        bodies.append(body)
        asked_again = any("did not match" in m["content"] for m in body["messages"])
        if _stage_of(body) == "tasks" and not asked_again:
            return _reply(json.dumps(forward))
        return _reply(stage_reply(body, PLAN))

    monkeypatch.setattr(providers, "_post_json", fake_post)
    g = _generate(admin_token, ready_client, "2028-07")
    assert g.ok, g.error
    assert [_stage_of(b) for b in bodies] == ["plan", "tasks", "tasks", "calendar"]
    assert "not an earlier task" in _conversation(bodies[2])  # the model is told why


def test_a_calendar_channel_outside_the_plan_is_asked_again_with_the_reason(
    admin_token: str, ready_client: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    bodies: list[dict[str, Any]] = []
    wrong = {"items": [{**CALENDAR["items"][0], "channel": "instagram"}]}

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        bodies.append(body)
        asked_again = any("did not match" in m["content"] for m in body["messages"])
        if _stage_of(body) == "calendar" and not asked_again:
            return _reply(json.dumps(wrong))
        return _reply(stage_reply(body, PLAN))

    monkeypatch.setattr(providers, "_post_json", fake_post)
    g = _generate(admin_token, ready_client, "2028-08")
    assert g.ok, g.error
    assert "uses channel 'instagram'" in _conversation(bodies[-1])  # the model is told why


@pytest.mark.parametrize("failing", ["tasks", "calendar"])
def test_a_failure_in_a_later_stage_stores_no_strategy_tasks_or_calendar(
    admin_token: str, routed: None, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        if _stage_of(body) == failing:
            return _reply("this is not json")
        return _reply(stage_reply(body, PLAN))

    monkeypatch.setattr(providers, "_post_json", fake_post)
    cid = _new_client(admin_token, name=f"Failing {failing} Co")
    before = asyncio.run(_usage_rows(tenant_id, cid))
    g = _generate(admin_token, cid, "2028-09")
    assert g.job is not None and g.job["status"] == "failed", g.error
    assert client.get(f"/api/v1/clients/{cid}/strategies", headers=_auth(admin_token)).json()[
        "items"
    ] == []
    assert asyncio.run(_plan_rows(tenant_id, "strategy_tasks", client_id=cid)) == []
    assert asyncio.run(_plan_rows(tenant_id, "calendar_items", client_id=cid)) == []
    # The calls that were made, including the plan the user never gets, stay in the usage log.
    assert asyncio.run(_usage_rows(tenant_id, cid)) > before


def test_cancelling_between_stages_stops_the_run_and_keeps_only_the_calls_made(
    admin_token: str, ready_client: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id, queued = _queue_only(admin_token, ready_client, "2028-10")
    before = asyncio.run(_usage_rows(tenant_id, ready_client))
    stages: list[str] = []

    async def cancel_in_stage_two(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        stages.append(_stage_of(body))
        if _stage_of(body) == "tasks":
            r = await asyncio.to_thread(
                client.delete, f"/api/v1/jobs/{job_id}", headers=_auth(admin_token)
            )
            assert r.status_code < 300, r.text
        return _reply(stage_reply(body, PLAN))

    monkeypatch.setattr(providers, "_post_json", cancel_in_stage_two)
    run_queued(queued)
    job = client.get(f"/api/v1/jobs/{job_id}", headers=_auth(admin_token)).json()
    assert job["status"] == "cancelled"
    assert stages == ["plan", "tasks"]  # the calendar was never asked for, so never paid for
    assert _versions(admin_token, ready_client, "2028-10") == []
    assert asyncio.run(_usage_rows(tenant_id, ready_client)) == before + 2


# ---------- access control ----------


def test_member_can_read_but_not_generate(
    admin_token: str, ready_client: str, tenant_id: UUID, mock_model: list[dict[str, Any]]
) -> None:
    assert _generate(admin_token, ready_client, "2026-10").ok
    member = asyncio.run(_member_token(tenant_id))
    assert _generate(member, ready_client).post.status_code == 403
    listing = client.get(f"/api/v1/clients/{ready_client}/strategies", headers=_auth(member))
    assert listing.status_code == 200 and listing.json()["items"]


def test_other_tenant_gets_404(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    sid = _strategy(_generate(admin_token, ready_client, "2026-09"))["id"]
    other = str(_register(_OTHER)["access_token"])
    assert _generate(other, ready_client).post.status_code == 404
    listing = client.get(f"/api/v1/clients/{ready_client}/strategies", headers=_auth(other))
    assert listing.status_code == 404
    assert client.get(f"/api/v1/strategies/{sid}", headers=_auth(other)).status_code == 404


def test_sources_survive_document_deletion(
    admin_token: str, routed: None, mock_model: list[dict[str, Any]]
) -> None:
    cid = _new_client(admin_token, name="Delete Co")
    doc_id = _index_doc(admin_token, cid, title="Doomed doc")
    made = _strategy(_generate(admin_token, cid))
    assert made["sources"][0]["document_title"] == "Doomed doc"
    deleted = client.delete(f"/api/v1/documents/{doc_id}", headers=_auth(admin_token))
    assert deleted.status_code == 204
    again = client.get(f"/api/v1/strategies/{made['id']}", headers=_auth(admin_token)).json()
    assert again["sources"] == made["sources"]


# ---------- grounding (SRS §10.4) ----------


def test_invented_figures_are_flagged_as_warnings(
    admin_token: str, ready_client: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = {**PLAN, "summary": "Revenue grew 63% to $88,000 last quarter."}

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        return _reply(stage_reply(body, plan))

    monkeypatch.setattr(providers, "_post_json", fake_post)
    made = _strategy(_generate(admin_token, ready_client, month="2027-01"))
    warnings = made["warnings"]
    assert len(warnings) == 2
    assert "63%" in warnings[0] and "$88,000" in warnings[1]

    stored = client.get(f"/api/v1/strategies/{made['id']}", headers=_auth(admin_token))
    assert stored.json()["warnings"] == warnings


def test_clean_strategy_has_no_warnings(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    assert _strategy(_generate(admin_token, ready_client, month="2027-02"))["warnings"] == []


# ---------- Idempotency-Key: a retry must never call (and bill) the model again ----------


def _new_key() -> str:
    return f"test-{uuid4()}"  # a key is remembered with its job, so keys are unique per run


def _versions(token: str, cid: str, month: str) -> list[int]:
    rows = client.get(f"/api/v1/clients/{cid}/strategies", headers=_auth(token)).json()["items"]
    return sorted(s["version"] for s in rows if s["month"] == month)


def test_retry_with_the_same_key_returns_the_same_job_without_calling_the_model(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    key = _new_key()
    first = _generate(admin_token, ready_client, "2027-03", key)
    again = _generate(admin_token, ready_client, "2027-03", key)
    assert first.post.status_code == again.post.status_code == 202, again.post.text
    assert again.post.json()["job_id"] == first.post.json()["job_id"]
    assert again.post.json()["strategy_id"] == _strategy(first)["id"]  # a finished job opens
    assert len(mock_model) == 3  # one run of three stages, not two
    assert _versions(admin_token, ready_client, "2027-03") == [1]


def test_a_retry_while_the_job_is_still_queued_returns_that_job(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    key = _new_key()
    first = generate(client, admin_token, ready_client, "2027-12", key, run=False)
    again = generate(client, admin_token, ready_client, "2027-12", key, run=False)
    assert again.post.json()["job_id"] == first.post.json()["job_id"]
    assert again.post.json()["strategy_id"] is None


def test_a_new_key_or_no_key_still_makes_a_new_version(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    assert _generate(admin_token, ready_client, "2027-04", _new_key()).ok
    assert _generate(admin_token, ready_client, "2027-04", _new_key()).ok
    assert _generate(admin_token, ready_client, "2027-04").ok
    assert _versions(admin_token, ready_client, "2027-04") == [1, 2, 3]


def test_a_key_reused_for_another_month_is_refused(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    key = _new_key()
    assert _generate(admin_token, ready_client, "2027-05", key).ok
    r = _generate(admin_token, ready_client, "2027-06", key).post
    assert r.status_code == 422 and "Idempotency-Key" in r.json()["detail"]
    assert len(mock_model) == 3  # only the first request ran


def test_keys_are_private_to_their_tenant(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    key = _new_key()
    mine = _generate(admin_token, ready_client, "2027-09", key)
    assert mine.ok
    other = str(_register(_OTHER)["access_token"])
    _set_route(other)
    theirs = _generate(other, _new_client(other), "2027-09", key)
    assert theirs.ok, theirs.error
    assert theirs.post.json()["job_id"] != mine.post.json()["job_id"]


def test_a_malformed_key_is_rejected_before_the_model_is_called(
    admin_token: str, ready_client: str, mock_model: list[dict[str, Any]]
) -> None:
    assert _generate(admin_token, ready_client, "2027-10", "short").post.status_code == 422
    assert mock_model == []


def test_when_the_queue_is_down_the_job_fails_instead_of_the_request(
    admin_token: str,
    ready_client: str,
    mock_model: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down(t: UUID, j: UUID) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr(strategies_api, "enqueue_strategy", down)
    post = client.post(
        f"/api/v1/clients/{ready_client}/strategies",
        json={"month": "2028-04"},
        headers=_auth(admin_token),
    )
    assert post.status_code == 202, post.text
    job = client.get(f"/api/v1/jobs/{post.json()['job_id']}", headers=_auth(admin_token)).json()
    assert job["status"] == "failed" and "queue" in job["error"]
    assert mock_model == []
