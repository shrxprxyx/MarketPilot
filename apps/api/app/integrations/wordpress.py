"""WordPress over its REST API (FR-INT-01), signed in with an application password. The credentials
are the site's address (its origin), a username and the application password. This module can prove
them, list the categories, find a post by its slug and create one; what to publish and the SEO
fields are the publish step's business (6d, 6e).

Every status the site answers with becomes a short reason in our own words (see `_reason`)."""

from dataclasses import dataclass
from typing import Any, ClassVar
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field, field_validator

from app.config import settings
from app.integrations import http, service
from app.integrations.service import ProviderError

API = "/wp-json/wp/v2"


class WordPressCredentials(BaseModel):
    site_url: str = Field(max_length=500)
    username: str = Field(min_length=1, max_length=200)
    application_password: str = Field(min_length=1, max_length=200)

    @field_validator("site_url")
    @classmethod
    def _origin(cls, value: str) -> str:
        """The site's origin: https (plain http only where private addresses are allowed, which is
        a local setup), no sign-in details in the address, anything after the host dropped."""
        parts = urlsplit(value.strip())
        allowed = ("https", "http") if settings.allow_private_base_urls else ("https",)
        try:
            port = parts.port
        except ValueError:
            raise ValueError("The site address is not valid.") from None
        if parts.scheme not in allowed or not parts.hostname or parts.username or parts.password:
            raise ValueError("Use the site's https address, such as https://example.com.")
        host = parts.hostname.lower()
        host = f"[{host}]" if ":" in host else host
        return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


@dataclass(frozen=True)
class Post:
    id: int
    link: str
    status: str
    edit_url: str


def _reason(status: int, what: str) -> ProviderError:
    """The reason for a status the site answered with; never anything from its body."""
    if status in (401, 403):
        return ProviderError("WordPress rejected the username or application password.")
    if status == 404:
        return ProviderError("No WordPress REST API was found at this address.")
    if status >= 500:
        return ProviderError(f"WordPress answered with an error ({status}).", rejected=False)
    return ProviderError(f"WordPress refused to {what} ({status}).", rejected=False)


class WordPressClient:
    def __init__(
        self,
        credentials: WordPressCredentials,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        check: http.Check | None = None,
    ) -> None:
        self._origin = credentials.site_url
        self._auth = (credentials.username, credentials.application_password)
        self._transport, self._check = transport, check

    async def _call(
        self, method: str, path: str, what: str, *, params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> Any:
        status, data = await http.request_json(
            method, f"{self._origin}{API}{path}", auth=self._auth, params=params, body=body,
            transport=self._transport, check=self._check,
        )
        if not 200 <= status < 300:
            raise _reason(status, what)
        return data

    async def me(self) -> dict[str, Any]:
        """The signed-in user, who must be able to write posts."""
        user = await self._call("GET", "/users/me", "sign in", params={"context": "edit"})
        if not isinstance(user, dict):
            raise ProviderError("The site did not answer like WordPress.", rejected=False)
        if not user.get("capabilities", {}).get("edit_posts", True):
            raise ProviderError("That WordPress user is not allowed to create posts.")
        return user

    async def categories(self) -> list[dict[str, Any]]:
        data = await self._call(
            "GET", "/categories", "list the categories",
            params={"per_page": 100, "hide_empty": "false", "_fields": "id,name"},
        )
        if not isinstance(data, list):
            raise ProviderError("The site did not answer like WordPress.", rejected=False)
        return [{"id": int(c["id"]), "name": str(c["name"])} for c in data]

    def _post(self, data: Any) -> Post:
        if not isinstance(data, dict) or "id" not in data:
            raise ProviderError("The site did not answer like WordPress.", rejected=False)
        post_id = int(data["id"])
        return Post(
            id=post_id, link=str(data.get("link", "")), status=str(data.get("status", "")),
            edit_url=f"{self._origin}/wp-admin/post.php?post={post_id}&action=edit",
        )

    async def find_post(self, slug: str) -> Post | None:
        """A post (a draft too) with this slug, so a retry after an unknown outcome does not
        create a second one."""
        data = await self._call(
            "GET", "/posts", "look up the post",
            params={"slug": slug, "status": "any", "_fields": "id,link,status"},
        )
        if not isinstance(data, list):
            raise ProviderError("The site did not answer like WordPress.", rejected=False)
        return self._post(data[0]) if data else None

    async def create_post(
        self, *, title: str, content: str, status: str, slug: str, excerpt: str | None = None,
        category_ids: list[int] | None = None, meta: dict[str, str] | None = None,
    ) -> Post:
        body: dict[str, Any] = {"title": title, "content": content, "status": status, "slug": slug}
        if excerpt:
            body["excerpt"] = excerpt
        if category_ids:
            body["categories"] = category_ids
        if meta:
            body["meta"] = meta
        return self._post(await self._call("POST", "/posts", "create the post", body=body))


class WordPress:
    name: ClassVar[str] = "wordpress"
    credentials: ClassVar[type[BaseModel]] = WordPressCredentials

    def __init__(
        self, *, transport: httpx.AsyncBaseTransport | None = None, check: http.Check | None = None
    ) -> None:
        self._transport, self._check = transport, check

    def client(self, credentials: WordPressCredentials) -> WordPressClient:
        return WordPressClient(credentials, transport=self._transport, check=self._check)

    async def check(self, credentials: Any) -> str:
        await self.client(credentials).me()
        return str(urlsplit(credentials.site_url).netloc)


service.PROVIDERS[WordPress.name] = WordPress()
