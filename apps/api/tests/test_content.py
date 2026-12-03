"""Content generation through the API and the job runner (FR-CON-01, FR-CON-06): the provider is
stubbed at app.ai.providers._post_json, everything else is real. Editing and the review workflow
have their own tests."""

import asyncio
import json
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.ai.providers as providers
import app.api.v1.content as content_api
import app.db.engine as db_engine
import app.jobs.progress as progress_module
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.content.runner import run_content_job
from app.db.rls import set_rls_context
from app.main import app
from app.models.calendar_item import CalendarItem
from app.models.membership import Membership
from app.models.strategy import Strategy
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "cont-admin@example.com", "password": "contpass12345", "tenant_name": "Cont Co"}
_OTHER = {"email": "cont-other@example.com", "password": "contother12345", "tenant_name": "Cont B"}
_THIRD = {"email": "cont-third@example.com", "password": "contthird12345", "tenant_name": "Cont C"}
SAMPLE = "We roast it slow, pour it kind, and never rush a morning."
OUTLINE = {
    "title": "Cold brew at home",
    "sections": [{"heading": f"Step {i}", "points": ["a point"]} for i in range(3)],
}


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
            slugs = "'cont-co', 'cont-b', 'cont-c'"
            await session.execute(text(f"DELETE FROM tenants WHERE slug IN ({slugs})"))
            await session.execute(
                text(
                    "DELETE FROM users WHERE email IN ('cont-admin@example.com', "
                    "'cont-other@example.com', 'cont-member@example.com', "
                    "'cont-third@example.com')"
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
def judged_token() -> str:
    """A tenant with a model for content and another for the voice judge (the analysis task)."""
    token = _register(_THIRD)
    conn = client.post(
        "/api/v1/ai/connections",
        json={"provider": "openai", "label": "judged", "api_key": "sk-judged-key-1234"},
        headers=_auth(token),
    )
    assert conn.status_code == 201, conn.text
    routes = [
        {"task_type": task, "connection_id": conn.json()["id"], "model": "gpt-4o-mini"}
        for task in ("content", "analysis")
    ]
    assert client.put("/api/v1/ai/routes", json=routes, headers=_auth(token)).status_code == 200
    return token


@pytest.fixture(scope="module")
def tenant_id(admin_token: str) -> UUID:
    return UUID(client.get("/api/v1/me", headers=_auth(admin_token)).json()["tenant_id"])


@pytest.fixture(scope="module")
def member_token(tenant_id: UUID) -> str:
    async def _make() -> str:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(email="cont-member@example.com", hashed_password=hash_password("x-pass-1"))
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role="member"))
            await s.commit()
            return create_access_token(user.id, tenant_id, "member")

    return asyncio.run(_make())


@pytest.fixture(scope="module")
def routed(admin_token: str) -> None:
    conn = client.post(
        "/api/v1/ai/connections",
        json={"provider": "openai", "label": "content", "api_key": "sk-content-key-1234"},
        headers=_auth(admin_token),
    )
    assert conn.status_code == 201, conn.text
    routes = [{"task_type": "content", "connection_id": conn.json()["id"], "model": "gpt-4o-mini"}]
    saved = client.put("/api/v1/ai/routes", json=routes, headers=_auth(admin_token))
    assert saved.status_code == 200


def _new_client(token: str, name: str = "Brew Co") -> str:
    r = client.post(
        "/api/v1/clients",
        json={"name": name, "industry": "Specialty coffee", "goals": ["Grow subscriptions"]},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    cid = str(r.json()["id"])
    profile = {"voice": "Warm and cheeky", "tone": "Friendly", "sample_text": SAMPLE}
    assert client.put(
        f"/api/v1/clients/{cid}/brand-profile", json=profile, headers=_auth(token)
    ).status_code == 200
    return cid


@pytest.fixture(scope="module")
def cid(admin_token: str, routed: None) -> str:
    return _new_client(admin_token)


# ---------- the stubbed provider ----------


class Model:
    """What the stub provider answers, and what it was asked."""

    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.blog_words = [1000]  # one entry per blog draft call, in order
        self.social_body = "Fresh beans today #coffee"
        self.garbage = False
        self.judgement: dict[str, Any] = {"score": 80, "strengths": ["Warm."], "issues": []}

    def prompt(self, i: int) -> str:
        return " ".join(m["content"] for m in self.bodies[i]["messages"])


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> Model:
    m = Model()

    async def fake_post(url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        m.bodies.append(body)
        prompt = " ".join(x["content"] for x in body["messages"])
        if m.garbage:
            content = "this is not json"
        elif "Score from 0 to 100 how well the draft matches" in prompt:
            content = json.dumps(m.judgement)
        elif "Write an outline for a blog post" in prompt:
            content = json.dumps(OUTLINE)
        elif "Write the blog post from the outline" in prompt:
            n = m.blog_words.pop(0) if len(m.blog_words) > 1 else m.blog_words[0]
            content = json.dumps({"title": "Cold brew at home", "body": " ".join(["word"] * n),
                                  "meta": {"meta_description": "How to make cold brew."},
                                  "keywords": ["cold brew"]})
        else:
            content = json.dumps({"title": "Launch post", "body": m.social_body,
                                  "meta": {"hashtags": ["#coffee"]}, "keywords": []})
        return {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
        }

    monkeypatch.setattr(providers, "_post_json", fake_post)
    return m


# ---------- generating through the API and the runner ----------


def _run(queued: list[tuple[UUID, UUID]]) -> None:
    async def _go() -> None:
        for tenant, job in queued:
            async with db_engine.AsyncSessionLocal() as session:
                await run_content_job(session, tenant, job)

    asyncio.run(_go())


def _post(token: str, client_id: str, body: dict[str, Any], key: str | None = None) -> Any:
    headers = _auth(token) | ({"Idempotency-Key": key} if key else {})
    return client.post(f"/api/v1/clients/{client_id}/content", json=body, headers=headers)


def _queue(
    token: str, client_id: str, body: dict[str, Any], key: str | None = None
) -> tuple[Any, list[tuple[UUID, UUID]]]:
    queued: list[tuple[UUID, UUID]] = []
    mp = pytest.MonkeyPatch()
    mp.setattr(content_api, "enqueue_content", lambda t, j: queued.append((t, j)))
    try:
        return _post(token, client_id, body, key), queued
    finally:
        mp.undo()


def _job(token: str, job_id: str) -> dict[str, Any]:
    return dict(client.get(f"/api/v1/jobs/{job_id}", headers=_auth(token)).json())


def _generate(
    token: str, client_id: str, body: dict[str, Any], key: str | None = None
) -> dict[str, Any]:
    """Queues, runs and returns the finished job."""
    r, queued = _queue(token, client_id, body, key)
    assert r.status_code == 202, r.text
    _run(queued)
    return _job(token, r.json()["job_id"])


def _piece(token: str, job: dict[str, Any]) -> dict[str, Any]:
    assert job["status"] == "succeeded", job
    r = client.get(f"/api/v1/content/{job['result_ref']['content_id']}", headers=_auth(token))
    assert r.status_code == 200, r.text
    return dict(r.json())


def _usage(tenant_id: UUID, client_id: str) -> int:
    async def _go() -> int:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            return int(
                await s.scalar(
                    text("SELECT count(*) FROM usage_logs WHERE task_type = 'content' "
                         "AND client_id = CAST(:c AS uuid)"),
                    {"c": client_id},
                )
                or 0
            )

    return asyncio.run(_go())


SOCIAL = {"type": "social", "platform": "x", "topic": "Launch day", "target_keyword": "coffee"}
BLOG = {"type": "blog", "topic": "Cold brew at home", "target_keyword": "cold brew"}


class TestSocial:
    def test_a_post_is_written_by_a_job_and_saved_with_its_first_variation(
        self, admin_token: str, tenant_id: UUID, cid: str, model: Model
    ) -> None:
        before = _usage(tenant_id, cid)
        r, queued = _queue(admin_token, cid, SOCIAL)
        assert r.status_code == 202 and r.json()["content_id"] is None
        assert _job(admin_token, r.json()["job_id"])["status"] == "queued"
        assert model.bodies == []  # nothing is written until the worker runs
        _run(queued)
        job = _job(admin_token, r.json()["job_id"])
        assert job["type"] == "content" and job["progress"] == 100
        piece = _piece(admin_token, job)
        assert (piece["type"], piece["platform"], piece["status"]) == ("social", "x", "draft")
        assert piece["target_keyword"] == "coffee" and piece["title"] == "Launch post"
        [variation] = piece["variations"]
        assert (variation["label"], variation["is_selected"]) == ("A", True)
        assert variation["body"] == "Fresh beans today #coffee"
        assert variation["meta"]["hashtags"] == ["#coffee"]
        assert (piece["tokens_in"], piece["tokens_out"]) == (1000, 500)
        assert Decimal(piece["cost_usd"]) == Decimal("0.00045")  # 0.15 in + 0.60 out per 1M
        assert (piece["provider"], piece["model_used"]) == ("openai", "gpt-4o-mini")
        assert _usage(tenant_id, cid) == before + 1  # the call is on the client's usage

    def test_the_brand_voice_sample_is_in_the_prompt_the_model_receives(
        self, admin_token: str, cid: str, model: Model
    ) -> None:
        _generate(admin_token, cid, SOCIAL)
        assert f"Sample text: {SAMPLE}" in model.prompt(0)

    def test_an_over_long_post_is_asked_again_and_the_short_one_is_kept(
        self, admin_token: str, tenant_id: UUID, cid: str, model: Model
    ) -> None:
        model.social_body = "a" * 400  # then 400 again: shortened, with a warning
        before = _usage(tenant_id, cid)
        piece = _piece(admin_token, _generate(admin_token, cid, SOCIAL))
        assert len(model.bodies) == 2 and _usage(tenant_id, cid) == before + 2
        assert len(piece["variations"][0]["body"]) <= 280
        assert any("shortened" in w for w in piece["warnings"])

    def test_the_whole_runs_progress_reaches_the_job(
        self, admin_token: str, cid: str, model: Model
    ) -> None:
        seen: list[tuple[int, str]] = []
        original = progress_module.publish

        async def spy(job: Any) -> None:
            seen.append((job.progress, job.status))
            await original(job)

        mp = pytest.MonkeyPatch()
        mp.setattr(progress_module, "publish", spy)
        try:
            job = _generate(admin_token, cid, SOCIAL)
        finally:
            mp.undo()
        assert job["status"] == "succeeded"
        percents = [p for p, _ in seen]
        assert percents == sorted(percents) and {5, 80, 100} <= set(percents)
        assert seen[-1] == (100, "succeeded")


class TestBlog:
    def test_an_outline_is_written_first_then_the_draft_and_both_are_on_the_clients_usage(
        self, admin_token: str, tenant_id: UUID, cid: str, model: Model
    ) -> None:
        before = _usage(tenant_id, cid)
        piece = _piece(admin_token, _generate(admin_token, cid, BLOG))
        assert len(model.bodies) == 2 and _usage(tenant_id, cid) == before + 2
        assert "Write an outline for a blog post" in model.prompt(0)
        assert "Write the blog post from the outline" in model.prompt(1)
        assert (piece["type"], piece["platform"]) == ("blog", None)
        assert piece["outline"] == OUTLINE
        assert len(piece["variations"][0]["body"].split()) == 1000
        assert piece["variations"][0]["meta"]["meta_description"] == "How to make cold brew."
        assert (piece["tokens_in"], piece["tokens_out"]) == (2000, 1000)
        for call in (0, 1):  # the outline and the draft both carry the voice
            assert f"Sample text: {SAMPLE}" in model.prompt(call)

    def test_a_draft_outside_800_to_2000_words_is_asked_again_with_its_word_count(
        self, admin_token: str, cid: str, model: Model
    ) -> None:
        model.blog_words = [300, 1200]
        piece = _piece(admin_token, _generate(admin_token, cid, BLOG))
        assert len(model.bodies) == 3
        assert "The draft has 300 words" in model.prompt(2)
        assert len(piece["variations"][0]["body"].split()) == 1200 and piece["warnings"] == []

    def test_progress_includes_the_outline_and_draft_steps(
        self, admin_token: str, cid: str, model: Model
    ) -> None:
        seen: list[int] = []
        original = progress_module.publish

        async def spy(job: Any) -> None:
            seen.append(job.progress)
            await original(job)

        mp = pytest.MonkeyPatch()
        mp.setattr(progress_module, "publish", spy)
        try:
            assert _generate(admin_token, cid, BLOG)["status"] == "succeeded"
        finally:
            mp.undo()
        assert {5, 40, 85, 100} <= set(seen)


# ---------- from a calendar item ----------


def _seed_items(tenant_id: UUID, client_id: str, month: str = "2028-04") -> dict[str, str]:
    """A strategy version with one calendar item per channel, returned by channel."""
    async def _go() -> dict[str, str]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            strategy = Strategy(
                tenant_id=tenant_id, client_id=UUID(client_id), month=month, version=1,
                plan={"channels": [{"name": "Email", "rationale": "Highest retention."},
                                   {"name": "Blog", "rationale": "Search traffic."}]},
                provider="openai", model_used="m", sources=[], tokens_in=1, tokens_out=1,
            )
            s.add(strategy)
            await s.flush()
            items = {
                channel: CalendarItem(
                    tenant_id=tenant_id, strategy_id=strategy.id, client_id=UUID(client_id),
                    position=i, publish_date=date(2028, 4, 3 + i), channel=channel, format="post",
                    topic=f"{channel} topic", target_keyword=f"{channel} kw",
                    call_to_action="Subscribe now", funnel_stage="consideration",
                )
                for i, channel in enumerate(["blog", "linkedin", "email"])
            }
            s.add_all(items.values())
            await s.commit()
            return {c: str(i.id) for c, i in items.items()}

    return asyncio.run(_go())


def _item_status(token: str, strategy_id: str, item_id: str) -> str:
    rows = client.get(f"/api/v1/strategies/{strategy_id}/calendar", headers=_auth(token)).json()
    return str(next(i["status"] for i in rows["items"] if i["id"] == item_id))


class TestFromACalendarItem:
    def test_a_social_item_makes_a_post_for_its_channel_and_is_marked_drafted(
        self, admin_token: str, tenant_id: UUID, model: Model
    ) -> None:
        cid = _new_client(admin_token, "Calendar Co")
        items = _seed_items(tenant_id, cid)
        job = _generate(admin_token, cid, {"calendar_item_id": items["linkedin"]})
        piece = _piece(admin_token, job)
        assert (piece["type"], piece["platform"]) == ("social", "linkedin")
        assert piece["calendar_item_id"] == items["linkedin"] and piece["strategy_id"]
        assert piece["target_keyword"] == "linkedin kw"
        prompt = model.prompt(0)
        for expected in (
            "linkedin topic", "Subscribe now", "consideration", "Email: Highest retention",
        ):
            assert expected in prompt
        assert _item_status(admin_token, piece["strategy_id"], items["linkedin"]) == "drafted"
        assert _item_status(admin_token, piece["strategy_id"], items["blog"]) == "planned"

    def test_a_blog_item_makes_a_blog_post(
        self, admin_token: str, tenant_id: UUID, model: Model
    ) -> None:
        cid = _new_client(admin_token, "Calendar Blog Co")
        items = _seed_items(tenant_id, cid)
        job = _generate(admin_token, cid, {"calendar_item_id": items["blog"]})
        piece = _piece(admin_token, job)
        assert (piece["type"], piece["platform"]) == ("blog", None) and len(model.bodies) == 2

    def test_an_item_that_was_already_published_is_not_set_back_to_drafted(
        self, admin_token: str, tenant_id: UUID, model: Model
    ) -> None:
        cid = _new_client(admin_token, "Calendar Published Co")
        items = _seed_items(tenant_id, cid)
        done = client.patch(
            f"/api/v1/calendar-items/{items['linkedin']}", json={"status": "published"},
            headers=_auth(admin_token),
        )
        assert done.status_code == 200, done.text
        job = _generate(admin_token, cid, {"calendar_item_id": items["linkedin"]})
        piece = _piece(admin_token, job)
        assert _item_status(admin_token, piece["strategy_id"], items["linkedin"]) == "published"

    def test_an_email_item_is_refused_before_a_job_is_queued(
        self, admin_token: str, tenant_id: UUID, model: Model
    ) -> None:
        cid = _new_client(admin_token, "Calendar Email Co")
        items = _seed_items(tenant_id, cid)
        r, queued = _queue(admin_token, cid, {"calendar_item_id": items["email"]})
        assert r.status_code == 422 and "email" in r.json()["detail"] and queued == []

    def test_an_item_of_another_client_or_tenant_is_not_found(
        self, admin_token: str, other_token: str, tenant_id: UUID, cid: str, model: Model
    ) -> None:
        mine = _new_client(admin_token, "Calendar Mine Co")
        items = _seed_items(tenant_id, mine)
        assert _queue(admin_token, cid, {"calendar_item_id": items["blog"]})[0].status_code == 404
        assert _queue(admin_token, mine, {"calendar_item_id": str(uuid4())})[0].status_code == 404
        assert _post(other_token, mine, {"calendar_item_id": items["blog"]}).status_code == 404


# ---------- refusals, failures and retries ----------


class TestRequests:
    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"type": "social", "topic": "t", "target_keyword": "k"},  # no platform
            {"type": "blog", "platform": "x", "topic": "t", "target_keyword": "k"},
            {"type": "blog", "topic": "t"},  # no keyword
            {"type": "social", "platform": "tiktok", "topic": "t", "target_keyword": "k"},
            {"type": "poem", "topic": "t", "target_keyword": "k"},
        ],
    )
    def test_an_incomplete_request_is_refused(
        self, admin_token: str, cid: str, model: Model, body: dict[str, Any]
    ) -> None:
        r, queued = _queue(admin_token, cid, body)
        assert r.status_code == 422 and queued == [] and model.bodies == []

    def test_every_role_can_generate(
        self, member_token: str, tenant_id: UUID, cid: str, model: Model
    ) -> None:
        job = _generate(member_token, cid, SOCIAL)
        assert _piece(member_token, job)["created_by"] is not None

    def test_a_missing_model_route_is_refused_before_a_job_is_queued(
        self, other_token: str, model: Model
    ) -> None:
        other = _new_client(other_token, "No Route Co")
        r, queued = _queue(other_token, other, SOCIAL)
        assert r.status_code == 409 and "content task" in r.json()["detail"] and queued == []

    def test_an_archived_client_cannot_generate(
        self, admin_token: str, routed: None, model: Model
    ) -> None:
        archived = _new_client(admin_token, "Archived Co")
        gone = client.delete(f"/api/v1/clients/{archived}", headers=_auth(admin_token))
        assert gone.status_code == 204
        assert _queue(admin_token, archived, SOCIAL)[0].status_code == 409

    def test_a_reply_the_model_cannot_fix_fails_the_job_and_stores_nothing(
        self, admin_token: str, routed: None, model: Model
    ) -> None:
        model.garbage = True
        failing = _new_client(admin_token, "Failing Co")
        job = _generate(admin_token, failing, SOCIAL)
        assert job["status"] == "failed" and "schema" in job["error"].lower()
        listing = client.get(f"/api/v1/clients/{failing}/content", headers=_auth(admin_token))
        assert listing.json()["items"] == []

    def test_cancelling_before_the_worker_starts_means_no_model_call(
        self, admin_token: str, cid: str, model: Model
    ) -> None:
        r, queued = _queue(admin_token, cid, SOCIAL)
        job_id = r.json()["job_id"]
        assert client.delete(f"/api/v1/jobs/{job_id}", headers=_auth(admin_token)).status_code < 300
        _run(queued)
        assert _job(admin_token, job_id)["status"] == "cancelled" and model.bodies == []

    def test_a_retry_with_the_same_key_returns_the_same_job_without_calling_the_model_again(
        self, admin_token: str, cid: str, model: Model
    ) -> None:
        key = uuid4().hex
        first = _generate(admin_token, cid, SOCIAL, key)
        calls = len(model.bodies)
        again, queued = _queue(admin_token, cid, SOCIAL, key)
        assert again.status_code == 202 and queued == []
        assert again.json()["job_id"] == first["job_id"]
        assert again.json()["content_id"] == first["result_ref"]["content_id"]  # opens the piece
        assert len(model.bodies) == calls

    def test_a_key_reused_for_another_request_is_refused(
        self, admin_token: str, cid: str, model: Model
    ) -> None:
        key = uuid4().hex
        assert _generate(admin_token, cid, SOCIAL, key)["status"] == "succeeded"
        r = _post(admin_token, cid, {**SOCIAL, "topic": "Something else"}, key)
        assert r.status_code == 422 and "Idempotency-Key" in r.json()["detail"]

    def test_a_broken_queue_fails_the_job_instead_of_the_request(
        self, admin_token: str, cid: str, model: Model, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def down(tenant: UUID, job: UUID) -> None:
            raise ConnectionError("broker is down")

        monkeypatch.setattr(content_api, "enqueue_content", down)
        r = _post(admin_token, cid, SOCIAL)
        assert r.status_code == 202
        job = _job(admin_token, r.json()["job_id"])
        assert job["status"] == "failed" and "queue is unavailable" in job["error"]


# ---------- reading ----------


class TestReading:
    def test_the_list_filters_by_type_status_and_month_and_pages(
        self, admin_token: str, routed: None, model: Model
    ) -> None:
        listing = _new_client(admin_token, "Listing Co")
        for body in (SOCIAL, SOCIAL, BLOG):
            assert _generate(admin_token, listing, body)["status"] == "succeeded"
        url = f"/api/v1/clients/{listing}/content"
        everything = client.get(url, headers=_auth(admin_token)).json()
        assert len(everything["items"]) == 3
        assert everything["items"][0]["type"] == "blog"  # newest first
        assert "variations" not in everything["items"][0]  # a list is light

        def count(**params: str) -> int:
            return len(client.get(url, params=params, headers=_auth(admin_token)).json()["items"])

        assert count(type="social") == 2 and count(type="blog") == 1
        assert count(status="draft") == 3 and count(status="approved") == 0
        this_month = date.today().strftime("%Y-%m")
        assert count(month=this_month) == 3 and count(month="2020-01") == 0

        first = client.get(url, params={"limit": "2"}, headers=_auth(admin_token)).json()
        assert len(first["items"]) == 2 and first["next_cursor"]
        rest = client.get(
            url, params={"limit": "2", "cursor": first["next_cursor"]}, headers=_auth(admin_token)
        ).json()
        assert len(rest["items"]) == 1 and rest["next_cursor"] is None
        ids = [i["id"] for i in first["items"] + rest["items"]]
        assert ids == [i["id"] for i in everything["items"]]

    @pytest.mark.parametrize(
        "params", [{"status": "done"}, {"type": "poem"}, {"month": "2026-13"}, {"cursor": "junk"}]
    )
    def test_a_bad_filter_is_refused(
        self, admin_token: str, cid: str, params: dict[str, str]
    ) -> None:
        r = client.get(f"/api/v1/clients/{cid}/content", params=params, headers=_auth(admin_token))
        assert r.status_code in (400, 422)

    def test_other_tenants_get_404_and_members_can_read(
        self, admin_token: str, other_token: str, member_token: str, cid: str, model: Model
    ) -> None:
        piece = _piece(admin_token, _generate(admin_token, cid, SOCIAL))
        detail = f"/api/v1/content/{piece['id']}"
        assert client.get(detail, headers=_auth(other_token)).status_code == 404
        assert client.get(detail, headers=_auth(member_token)).status_code == 200
        listing = f"/api/v1/clients/{cid}/content"
        assert client.get(listing, headers=_auth(other_token)).status_code == 404
        assert client.get(listing, headers=_auth(member_token)).status_code == 200
        unknown = f"/api/v1/content/{uuid4()}"
        assert client.get(unknown, headers=_auth(admin_token)).status_code == 404


# ---------- the voice score (FR-CON-02) ----------


def _usage_of(tenant_id: UUID, client_id: str, task: str) -> int:
    async def _go() -> int:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            return int(
                await s.scalar(
                    text("SELECT count(*) FROM usage_logs WHERE task_type = :t "
                         "AND client_id = CAST(:c AS uuid)"),
                    {"t": task, "c": client_id},
                )
                or 0
            )

    return asyncio.run(_go())


def _with_terms(token: str, client_id: str, **terms: list[str]) -> None:
    profile = {"voice": "Warm and cheeky", "tone": "Friendly", "sample_text": SAMPLE, **terms}
    r = client.put(
        f"/api/v1/clients/{client_id}/brand-profile", json=profile, headers=_auth(token)
    )
    assert r.status_code == 200, r.text


class TestVoiceScore:
    def test_without_a_judge_model_the_piece_keeps_the_rule_score_and_a_note(
        self, admin_token: str, tenant_id: UUID, routed: None, model: Model
    ) -> None:
        cid = _new_client(admin_token, "Rules Only Co")
        _with_terms(admin_token, cid, banned_terms=["fresh"])  # the stub's post says "Fresh"
        piece = _piece(admin_token, _generate(admin_token, cid, SOCIAL))
        assert piece["voice_score"] == 75  # one banned term found
        voice = piece["variations"][0]["meta"]["voice"]
        assert voice["score"] == 75 and voice["judge"] is None
        assert voice["rules"]["banned_found"][0]["term"] == "fresh"
        assert "no model is set up for the analysis task" in voice["note"]
        assert len(model.bodies) == 1  # the judge was never called
        assert _usage_of(tenant_id, cid, "analysis") == 0

    def test_with_a_judge_model_the_score_combines_the_rules_and_the_judge(
        self, judged_token: str, model: Model
    ) -> None:
        tenant = UUID(client.get("/api/v1/me", headers=_auth(judged_token)).json()["tenant_id"])
        cid = _new_client(judged_token, "Judged Co")
        _with_terms(judged_token, cid, banned_terms=["fresh"])
        model.judgement = {"score": 80, "strengths": ["Warm."], "issues": ["One stiff line."]}
        piece = _piece(judged_token, _generate(judged_token, cid, SOCIAL))
        assert piece["voice_score"] == 77  # rules 75, judge 80, 60 to 40
        voice = piece["variations"][0]["meta"]["voice"]
        assert voice["note"] is None
        assert voice["judge"] == {
            "score": 80, "strengths": ["Warm."], "issues": ["One stiff line."]
        }
        # The judge saw the brand's sample and the draft, as the analysis task, on this client.
        assert len(model.bodies) == 2
        judge_prompt = model.prompt(1)
        assert f"Sample text: {SAMPLE}" in judge_prompt and "Fresh beans today" in judge_prompt
        assert _usage_of(tenant, cid, "analysis") == 1 and _usage_of(tenant, cid, "content") == 1
        # The piece's usage is the whole run: the post, and the judge.
        assert (piece["tokens_in"], piece["tokens_out"]) == (2000, 1000)

    def test_a_banned_term_lowers_the_score_and_a_clean_post_scores_higher(
        self, judged_token: str, model: Model
    ) -> None:
        cid = _new_client(judged_token, "Judged Compare Co")
        _with_terms(judged_token, cid, banned_terms=["fresh"])
        dirty = _piece(judged_token, _generate(judged_token, cid, SOCIAL))
        _with_terms(judged_token, cid, banned_terms=["stale"])  # not in the post any more
        clean = _piece(judged_token, _generate(judged_token, cid, SOCIAL))
        assert clean["voice_score"] > dirty["voice_score"]
        assert (dirty["voice_score"], clean["voice_score"]) == (77, 92)

    def test_a_judge_reply_the_model_cannot_fix_does_not_fail_the_piece(
        self, judged_token: str, model: Model
    ) -> None:
        cid = _new_client(judged_token, "Bad Judge Co")
        _with_terms(judged_token, cid, banned_terms=["fresh"])
        model.judgement = {"score": 500}  # outside 0 to 100, every time
        job = _generate(judged_token, cid, SOCIAL)
        piece = _piece(judged_token, job)
        assert piece["voice_score"] == 75
        assert "not available" in piece["variations"][0]["meta"]["voice"]["note"]

    def test_a_client_without_a_brand_profile_has_no_score_and_no_judge_call(
        self, judged_token: str, model: Model
    ) -> None:
        created = client.post(
            "/api/v1/clients", json={"name": "No Profile Co"}, headers=_auth(judged_token)
        )
        cid = str(created.json()["id"])
        piece = _piece(judged_token, _generate(judged_token, cid, SOCIAL))
        assert piece["voice_score"] is None
        assert piece["variations"][0]["meta"]["voice"]["note"] == (
            "This client has no brand profile to score against."
        )
        assert len(model.bodies) == 1

    def test_the_score_shows_in_the_list(
        self, judged_token: str, model: Model
    ) -> None:
        cid = _new_client(judged_token, "Listed Score Co")
        _generate(judged_token, cid, SOCIAL)
        listing = client.get(f"/api/v1/clients/{cid}/content", headers=_auth(judged_token))
        items = listing.json()["items"]
        assert items[0]["voice_score"] == 80  # no terms on this profile: the judge alone
