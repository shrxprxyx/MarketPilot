"""Publishing a piece to WordPress (Part 6e): who may, what it needs, what the piece looks like
after a draft, a live post and a failure, and that asking again never makes a second post. The site
is a small stateful stub that behaves like WordPress: a lookup by slug, create, rewrite, and a
refusal of SEO fields on request."""

import asyncio
import json
import re
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text

import app.db.engine as db_engine
from app.db.rls import set_rls_context
from app.integrations import service
from app.integrations.wordpress import WordPress
from tests.test_content_workflow import (  # the fixtures and helpers of the workflow tests
    _audit as _audit,
)
from tests.test_content_workflow import (
    _auth as _auth,
)
from tests.test_content_workflow import (
    _cleanup as _cleanup,
)
from tests.test_content_workflow import (
    _make as _make,
)
from tests.test_content_workflow import (
    _post as _post,
)
from tests.test_content_workflow import (
    admin_token as admin_token,
)
from tests.test_content_workflow import (
    author as author,
)
from tests.test_content_workflow import (
    client as client,
)
from tests.test_content_workflow import (
    client_id as client_id,
)
from tests.test_content_workflow import (
    indexing as indexing,
)
from tests.test_content_workflow import (
    manager as manager,
)
from tests.test_content_workflow import (
    other_token as other_token,
)
from tests.test_content_workflow import (
    tenant_id as tenant_id,
)

SECRET = "xxxx yyyy zzzz-app-password"
ME = {"id": 1, "capabilities": {"edit_posts": True, "publish_posts": True}}
WP = {
    "site_url": "https://blog.example.com", "username": "editor", "application_password": SECRET,
}
META = {"meta_description": "Steep it twelve hours."}
SLUG = re.compile(r"^cold-brew-at-home-[0-9a-f]{8}$")


class WpSite:
    """WordPress, as far as publishing goes. Posts live in `posts`; `fail_next` makes the next write
    answer with that status; `reject_meta` refuses SEO fields; `live_status` is what a post asked to
    be live ends up as (a site where the user may not publish keeps it `pending`)."""

    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []
        self.fail_next: int | None = None
        self.reject_meta = False
        self.live_status = "publish"
        self.categories = [{"id": 1, "name": "News", "slug": "news"}, {"id": 4, "name": "Tips"}]

    def writes(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == "POST"]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        if (method, path) == ("GET", "/wp-json/wp/v2/users/me"):
            return httpx.Response(200, json=ME)
        if (method, path) == ("GET", "/wp-json/wp/v2/categories"):
            return httpx.Response(200, json=self.categories)
        if (method, path) == ("GET", "/wp-json/wp/v2/posts"):
            slug = request.url.params["slug"]
            return httpx.Response(200, json=[p for p in self.posts if p["slug"] == slug])
        written = re.fullmatch(r"/wp-json/wp/v2/posts(?:/(\d+))?", path)
        if method == "POST" and written:
            if self.fail_next:
                status, self.fail_next = self.fail_next, None
                return httpx.Response(status, json={"message": SECRET})
            body = json.loads(request.content)
            if body.get("meta") and self.reject_meta:
                return httpx.Response(400, json={"code": "rest_invalid_param"})
            status = self.live_status if body["status"] == "publish" else body["status"]
            if written.group(1):
                post = next(p for p in self.posts if p["id"] == int(written.group(1)))
                post.update(body, status=status)
            else:
                post = {"id": 100 + len(self.posts), **body, "status": status}
                post["link"] = f"https://blog.example.com/{body['slug']}/"
                self.posts.append(post)
            return httpx.Response(201, json=post)
        return httpx.Response(404)


async def _allow(url: str) -> None:
    return None


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> WpSite:
    stub = WpSite()
    monkeypatch.setitem(
        service.PROVIDERS, "wordpress", WordPress(transport=httpx.MockTransport(stub), check=_allow)
    )
    return stub


def _sql(tenant_id: UUID, statement: str, **params: Any) -> list[Any]:
    async def _go() -> list[Any]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            result = await s.execute(text(statement), params)
            rows = list(result.all()) if result.returns_rows else []
            await s.commit()
            return rows

    return asyncio.run(_go())


@pytest.fixture(autouse=True)
def _no_connection_left(tenant_id: UUID) -> Any:
    _sql(tenant_id, "DELETE FROM integrations")
    yield
    _sql(tenant_id, "DELETE FROM integrations")


@pytest.fixture
def connected(site: WpSite, admin_token: str) -> WpSite:
    r = client.post("/api/v1/integrations/wordpress", json=WP, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    site.requests.clear()
    return site


def _blog(tenant_id: UUID, client_id: str, status: str = "approved") -> str:
    return _make(tenant_id, client_id, None, status, kind="blog", meta=dict(META))


def _publish(token: str, piece: str, **body: Any) -> Any:
    return _post(token, piece, "publish", destination="wordpress", **body)


def _row(tenant_id: UUID, piece: str) -> Any:
    rows = _sql(
        tenant_id,
        "SELECT status, published_url, publication FROM content_pieces WHERE id = CAST(:i AS uuid)",
        i=piece,
    )
    return rows[0]


class TestGoingLive:
    def test_an_approved_post_goes_live_and_the_piece_records_it(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _blog(tenant_id, client_id)
        r = _publish(manager, piece)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "published" and body["published_at"]
        (post,) = connected.posts
        assert body["published_url"] == post["link"]
        assert body["publication"]["post_id"] == post["id"]
        assert body["publication"]["status"] == "publish" and body["publication"]["warnings"] == []
        assert body["publication"]["edit_url"].endswith(f"post={post['id']}&action=edit")
        assert SLUG.match(post["slug"]) and post["excerpt"] == META["meta_description"]
        actions = dict(_audit(tenant_id, piece))
        assert actions["content.published"]["destination"] == "wordpress"
        assert actions["content.published"]["post_id"] == post["id"]
        assert SECRET not in json.dumps(actions)

    def test_the_chosen_categories_go_with_the_post(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _blog(tenant_id, client_id)
        assert _publish(manager, piece, category_ids=[1, 4]).status_code == 200
        assert connected.posts[0]["categories"] == [1, 4]

    def test_a_site_that_refuses_seo_fields_still_publishes_with_a_warning(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        connected.reject_meta = True
        piece = _blog(tenant_id, client_id)
        body = _publish(manager, piece).json()
        assert body["status"] == "published"
        (warning,) = body["publication"]["warnings"]
        assert "SEO plugin fields" in warning and "exposes them to the REST API" in warning
        assert "meta" not in connected.posts[0]

    def test_a_site_that_keeps_the_post_pending_does_not_make_the_piece_published(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        connected.live_status = "pending"
        piece = _blog(tenant_id, client_id)
        body = _publish(manager, piece).json()
        assert body["status"] == "approved" and body["published_url"] is None
        assert body["publication"]["status"] == "pending"
        assert "saved the post as pending, not live" in body["publication"]["warnings"][-1]


class TestDrafts:
    def test_a_draft_leaves_the_piece_approved_with_the_edit_address_saved(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _blog(tenant_id, client_id)
        r = _publish(manager, piece, mode="draft")
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["status"], body["published_url"], body["published_at"]) == (
            "approved", None, None,
        )
        assert body["publication"]["mode"] == "draft" and body["publication"]["status"] == "draft"
        assert "wp-admin/post.php?post=" in body["publication"]["edit_url"]
        actions = dict(_audit(tenant_id, piece))
        assert "content.sent_to_wordpress" in actions and "content.published" not in actions

    def test_the_draft_is_turned_into_the_live_post_not_a_second_one(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _blog(tenant_id, client_id)
        _publish(manager, piece, mode="draft")
        body = _publish(manager, piece, mode="publish").json()
        assert body["status"] == "published"
        assert len(connected.posts) == 1 and connected.posts[0]["status"] == "publish"
        wrote = [r.url.path.rsplit("/", 1)[-1].isdigit() for r in connected.writes()]
        assert wrote == [False, True]  # created once, then the same post rewritten


class TestFailuresAreSafeToRetry:
    @pytest.mark.parametrize("status", [500, 502, 429, 401])
    def test_a_site_that_refuses_changes_nothing_and_the_retry_makes_one_post(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str, status: int
    ) -> None:
        piece = _blog(tenant_id, client_id)
        connected.fail_next = status
        r = _publish(manager, piece)
        assert r.status_code == 502 and SECRET not in r.text
        assert _row(tenant_id, piece) == ("approved", None, None)
        assert connected.posts == [] and "content.published" not in dict(_audit(tenant_id, piece))
        assert _publish(manager, piece).status_code == 200
        assert len(connected.posts) == 1

    def test_a_double_click_makes_one_post(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _blog(tenant_id, client_id)
        first, second = _publish(manager, piece), _publish(manager, piece)
        assert first.status_code == 200
        assert second.status_code == 409  # it is published now; the first one did the work
        assert len(connected.posts) == 1


class TestWhoAndWhat:
    def test_without_a_connection_it_says_to_connect_and_sends_nothing(
        self, site: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        r = _publish(manager, _blog(tenant_id, client_id))
        assert r.status_code == 409 and "Connect WordPress" in r.json()["detail"]
        assert site.requests == []

    def test_a_connection_that_needs_renewing_says_so(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        _sql(tenant_id, "UPDATE integrations SET status = 'needs_reconnect'")
        r = _publish(manager, _blog(tenant_id, client_id))
        assert r.status_code == 409 and "connected again" in r.json()["detail"]
        assert connected.writes() == []

    @pytest.mark.parametrize("status", ["draft", "review", "published"])
    def test_only_an_approved_piece_can_be_sent(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str, status: str
    ) -> None:
        r = _publish(manager, _blog(tenant_id, client_id, status))
        assert r.status_code == 409 and "approved" in r.json()["detail"]
        assert connected.requests == []

    def test_a_social_post_is_not_sent_to_a_blog(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, "approved", kind="social")
        r = _publish(manager, piece)
        assert r.status_code == 409 and "blog post" in r.json()["detail"]
        assert connected.requests == []

    def test_a_member_cannot_publish_and_another_agency_cannot_see_the_piece(
        self, connected: WpSite, author: tuple[str, UUID], other_token: str, tenant_id: UUID,
        client_id: str,
    ) -> None:
        piece = _blog(tenant_id, client_id)
        assert _publish(author[0], piece).status_code == 403
        assert _publish(other_token, piece).status_code == 404
        assert connected.requests == []

    def test_the_request_must_fit_its_destination(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _blog(tenant_id, client_id)
        url = "https://blog.example.com/a"
        assert _publish(manager, piece, published_url=url).status_code == 422
        assert _post(manager, piece, "publish", mode="draft").status_code == 422
        assert _post(manager, piece, "publish", category_ids=[1]).status_code == 422
        assert _publish(manager, piece, mode="sideways").status_code == 422
        assert connected.requests == []

    def test_a_manual_publish_still_records_the_address_a_person_gives(
        self, connected: WpSite, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _blog(tenant_id, client_id)
        r = _post(manager, piece, "publish", published_url="https://blog.example.com/by-hand")
        assert r.status_code == 200 and r.json()["published_url"].endswith("by-hand")
        assert r.json()["publication"] is None
        assert connected.requests == []


class TestCategories:
    def test_the_categories_of_the_site_are_listed_by_id_and_name(
        self, connected: WpSite, manager: str
    ) -> None:
        r = client.get("/api/v1/integrations/wordpress/categories", headers=_auth(manager))
        assert r.status_code == 200
        assert r.json() == [{"id": 1, "name": "News"}, {"id": 4, "name": "Tips"}]

    def test_not_connected_is_409_a_member_is_403_and_a_down_site_is_502(
        self, site: WpSite, author: tuple[str, UUID], manager: str, admin_token: str
    ) -> None:
        url = "/api/v1/integrations/wordpress/categories"
        assert client.get(url, headers=_auth(manager)).status_code == 409
        client.post("/api/v1/integrations/wordpress", json=WP, headers=_auth(admin_token))
        assert client.get(url, headers=_auth(author[0])).status_code == 403
        site.categories = None  # type: ignore[assignment]  # answers with something not a list
        assert client.get(url, headers=_auth(manager)).status_code == 502
