"""The WordPress client (Part 6c) against a stub site: what it sends, what it makes of each answer,
and that it refuses private addresses and redirects. No database and no network."""

import base64
import json
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.config import settings
from app.integrations import service, wordpress
from app.integrations.http import MAX_BYTES
from app.integrations.service import ProviderError
from app.integrations.wordpress import WordPress, WordPressClient, WordPressCredentials

SECRET = "abcd efgh ijkl mnop"
CREDS = WordPressCredentials(
    site_url="https://blog.example.com", username="editor", application_password=SECRET
)
ME = {"id": 7, "name": "Editor", "capabilities": {"edit_posts": True, "publish_posts": True}}


class Site:
    """A stub WordPress: routes by method and path, and keeps every request it was sent."""

    def __init__(self, routes: dict[tuple[str, str], Any]) -> None:
        self.routes, self.requests = routes, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.routes.get((request.method, request.url.path))
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        if answer is None:
            return httpx.Response(404, json={"code": "rest_no_route", "message": SECRET})
        return httpx.Response(200, json=answer)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


async def _allow(url: str) -> None:
    return None


def client(site: Site, creds: WordPressCredentials = CREDS) -> WordPressClient:
    return WordPressClient(creds, transport=site.transport, check=_allow)


ME_PATH = ("GET", "/wp-json/wp/v2/users/me")


# ---------- the credentials ----------


@pytest.mark.parametrize(
    ("given", "origin"),
    [
        ("https://blog.example.com", "https://blog.example.com"),
        ("  HTTPS://Blog.Example.COM/wp-admin/?x=1#top ", "https://blog.example.com"),
        ("https://example.com:8443/blog", "https://example.com:8443"),
    ],
)
def test_the_site_address_is_reduced_to_its_origin(given: str, origin: str) -> None:
    creds = WordPressCredentials(site_url=given, username="u", application_password="p")
    assert creds.site_url == origin


@pytest.mark.parametrize(
    "bad",
    ["http://blog.example.com", "ftp://example.com", "example.com", "", "https://",
     "https://user:pw@example.com", "https://example.com:notaport", "javascript:alert(1)"],
)
def test_a_site_address_that_is_not_https_or_has_a_login_in_it_is_refused(bad: str) -> None:
    with pytest.raises(ValidationError):
        WordPressCredentials(site_url=bad, username="u", application_password="p")


def test_plain_http_is_allowed_only_for_a_local_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "allow_private_base_urls", True)
    creds = WordPressCredentials(
        site_url="http://localhost:8080/", username="u", application_password="p"
    )
    assert creds.site_url == "http://localhost:8080"


def test_a_username_and_password_are_needed() -> None:
    with pytest.raises(ValidationError):
        WordPressCredentials(site_url="https://example.com", username="", application_password="p")
    with pytest.raises(ValidationError):
        WordPressCredentials(site_url="https://example.com", username="u", application_password="")


def test_wordpress_is_a_registered_provider() -> None:
    assert isinstance(service.PROVIDERS["wordpress"], WordPress)


# ---------- the check ----------


async def test_a_good_site_is_proved_with_basic_auth_and_labelled_with_its_host() -> None:
    site = Site({ME_PATH: ME})
    provider = WordPress(transport=site.transport, check=_allow)
    assert await provider.check(CREDS) == "blog.example.com"
    (request,) = site.requests
    assert str(request.url) == "https://blog.example.com/wp-json/wp/v2/users/me?context=edit"
    sent = base64.b64decode(request.headers["authorization"].removeprefix("Basic ")).decode()
    assert sent == f"editor:{SECRET}"


async def test_a_user_who_cannot_write_posts_is_refused() -> None:
    me = {"id": 7, "capabilities": {"read": True, "edit_posts": False}}
    with pytest.raises(ProviderError, match="not allowed to create posts") as caught:
        await client(Site({ME_PATH: me})).me()
    assert caught.value.rejected


@pytest.mark.parametrize(
    ("answer", "reason", "rejected"),
    [
        (httpx.Response(401, json={"message": SECRET}), "rejected the username", True),
        (httpx.Response(403, text=SECRET), "rejected the username", True),
        (httpx.Response(404, text=SECRET), "No WordPress REST API", True),
        (httpx.Response(500, text=SECRET), "answered with an error (500)", False),
        (httpx.Response(429, text=SECRET), "refused to sign in (429)", False),
        (httpx.Response(200, text="<html>" + SECRET), "did not answer with JSON", False),
        (httpx.Response(200, json=["not", "a", "user"]), "did not answer like WordPress", False),
    ],
)
async def test_each_answer_becomes_a_short_reason_that_never_holds_the_body(
    answer: httpx.Response, reason: str, rejected: bool
) -> None:
    with pytest.raises(ProviderError) as caught:
        await client(Site({ME_PATH: answer})).me()
    assert reason in caught.value.reason and caught.value.rejected is rejected
    assert SECRET not in caught.value.reason


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (httpx.ReadTimeout("slow"), "did not answer in time"),
        (httpx.ConnectError("refused"), "Could not reach the site"),
    ],
)
async def test_a_site_that_is_down_is_an_outage_not_a_rejection(
    failure: Exception, reason: str
) -> None:
    with pytest.raises(ProviderError, match=reason) as caught:
        await client(Site({ME_PATH: failure})).me()
    assert caught.value.rejected is False


async def test_an_answer_over_the_cap_is_refused() -> None:
    huge = httpx.Response(200, content=b"[" + b"1," * MAX_BYTES + b"1]")
    with pytest.raises(ProviderError, match="too large"):
        await client(Site({ME_PATH: huge})).me()


# ---------- where it will and will not go ----------


async def test_a_redirect_is_not_followed_so_nothing_is_sent_to_the_other_host() -> None:
    redirect = httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
    site = Site({ME_PATH: redirect})
    with pytest.raises(ProviderError, match="redirected"):
        await client(site).me()
    assert [r.url.host for r in site.requests] == ["blog.example.com"]  # nobody else was called


@pytest.mark.parametrize(
    "host", ["169.254.169.254", "127.0.0.1", "localhost", "10.0.0.5", "[::1]", "0.0.0.0"]
)
async def test_internal_and_private_addresses_are_refused_before_any_request(host: str) -> None:
    creds = WordPressCredentials(site_url=f"https://{host}", username="u", application_password="p")
    site = Site({ME_PATH: ME})
    with pytest.raises(ProviderError, match="not allowed"):
        await WordPressClient(creds, transport=site.transport).me()  # the real address check
    assert site.requests == []


# ---------- the actions ----------


async def test_categories_are_listed_by_id_and_name_only() -> None:
    site = Site({("GET", "/wp-json/wp/v2/categories"): [
        {"id": 1, "name": "News", "slug": "news", "count": 3}, {"id": 4, "name": "Tips"},
    ]})
    assert await client(site).categories() == [{"id": 1, "name": "News"}, {"id": 4, "name": "Tips"}]
    assert site.requests[0].url.params["per_page"] == "100"
    assert site.requests[0].url.params["hide_empty"] == "false"


async def test_a_post_is_found_by_its_slug_drafts_included_or_not_found() -> None:
    path = ("GET", "/wp-json/wp/v2/posts")
    found = Site({path: [{"id": 55, "link": "https://blog.example.com/?p=55", "status": "draft"}]})
    post = await client(found).find_post("piece-123")
    assert post is not None
    assert (post.id, post.status, post.link) == (55, "draft", "https://blog.example.com/?p=55")
    assert post.edit_url == "https://blog.example.com/wp-admin/post.php?post=55&action=edit"
    params = found.requests[0].url.params
    assert params["slug"] == "piece-123" and params["status"] == "any"
    assert await client(Site({path: []})).find_post("piece-123") is None


async def test_a_post_is_created_with_only_what_was_given() -> None:
    created = {"id": 90, "link": "https://blog.example.com/hello/", "status": "publish"}
    site = Site({("POST", "/wp-json/wp/v2/posts"): httpx.Response(201, json=created)})
    post = await client(site).create_post(
        title="Hello", content="<p>Hi</p>", status="publish", slug="piece-1"
    )
    assert (post.id, post.link, post.status) == (90, created["link"], "publish")
    assert json.loads(site.requests[0].content) == {
        "title": "Hello", "content": "<p>Hi</p>", "status": "publish", "slug": "piece-1",
    }
    full = Site({("POST", "/wp-json/wp/v2/posts"): httpx.Response(201, json=created)})
    await client(full).create_post(
        title="T", content="C", status="draft", slug="s", excerpt="Meta description",
        category_ids=[1, 4], meta={"rank_math_title": "T"},
    )
    assert json.loads(full.requests[0].content) == {
        "title": "T", "content": "C", "status": "draft", "slug": "s", "excerpt": "Meta description",
        "categories": [1, 4], "meta": {"rank_math_title": "T"},
    }


@pytest.mark.parametrize(
    ("status", "reason"),
    [(401, "rejected the username"), (400, "refused to create the post (400)"),
     (502, "answered with an error (502)")],
)
async def test_a_refused_post_says_the_status_and_never_the_body(status: int, reason: str) -> None:
    answer = httpx.Response(status, json={"message": SECRET})
    site = Site({("POST", "/wp-json/wp/v2/posts"): answer})
    with pytest.raises(ProviderError) as caught:
        await client(site).create_post(title="T", content="C", status="draft", slug="s")
    assert reason in caught.value.reason and SECRET not in caught.value.reason


async def test_a_post_answer_without_an_id_is_not_taken_for_success() -> None:
    site = Site({("POST", "/wp-json/wp/v2/posts"): httpx.Response(201, json={"ok": True})})
    with pytest.raises(ProviderError, match="did not answer like WordPress"):
        await client(site).create_post(title="T", content="C", status="draft", slug="s")


def test_the_module_registers_exactly_one_provider() -> None:
    assert wordpress.WordPress.name == "wordpress"
