"""WordPress over its REST API (FR-INT-01), signed in with an application password. The credentials
are the site's address (its origin), a username and the application password. This module can prove
them, list the categories, find a post by its slug and create one; what to publish and the SEO
fields are the publish step's business (6d, 6e).

Every status the site answers with becomes a short reason in our own words (see `_reason`)."""

import re
from dataclasses import dataclass
from typing import Any, ClassVar
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.content.export import render_fragment
from app.integrations import http, service
from app.integrations.service import NotConnected, ProviderError
from app.models.google import NEEDS_RECONNECT

API = "/wp-json/wp/v2"
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
MAX_EXCERPT = 1000

# Core WordPress takes no SEO fields over REST unless a plugin registers them, so these are tried
# and may be refused. Each plugin is (title field, description field).
SEO_PLUGINS = {
    "Yoast SEO": ("_yoast_wpseo_title", "_yoast_wpseo_metadesc"),
    "Rank Math": ("rank_math_title", "rank_math_description"),
}
SEO_WARNING = (
    "SEO plugin fields ({names}) were not accepted by this site. They are set only if your "
    "plugin exposes them to the REST API (ignore a plugin you do not use). The meta description "
    "was sent as the post excerpt."
)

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
    kept_meta: frozenset[str] | None = None  # meta keys the site says it saved, if it says


def _reason(status: int, what: str) -> ProviderError:
    """The reason for a status the site answered with; never anything from its body."""
    if status == 401:
        return ProviderError("WordPress rejected the username or application password.")
    if status == 403:  # signed in, but this user may not do it (a Contributor publishing)
        return ProviderError(f"WordPress did not allow this user to {what}.")
    if status == 404:
        return ProviderError("No WordPress REST API was found at this address.")
    if status >= 500:
        return ProviderError(f"WordPress answered with an error ({status}).", rejected=False)
    return ProviderError(
        f"WordPress refused to {what} ({status}).", rejected=False, status=status
    )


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
        # A site that has registered no meta answers `[]`; one that says nothing is not judged.
        saved = data.get("meta")
        kept = None if saved is None else frozenset(saved if isinstance(saved, dict) else ())
        return Post(
            id=post_id, link=str(data.get("link", "")), status=str(data.get("status", "")),
            edit_url=f"{self._origin}/wp-admin/post.php?post={post_id}&action=edit",
            kept_meta=kept,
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

    async def publish_post(
        self, *, title: str, body: str, description: str, status: str, slug: str,
        category_ids: list[int] | None = None,
    ) -> tuple[Post, list[str]]:
        """Creates the post from a piece of content: its text as sanitised HTML (the export's
        sanitiser; generated text is untrusted), the meta description as the excerpt, and the
        title and description in each SEO plugin's fields. A site that refuses SEO fields gets
        them dropped, plugin by plugin, and the post still goes out with a warning. Only a 400
        is retried: WordPress checks the fields before it makes anything, so a refusal made no
        post, and any other failure ends here.

        The post is looked up by `slug` first and rewritten if it is there, so asking again after
        an answer was lost never makes a second one. A post that is already live stays live."""
        existing = await self.find_post(slug)
        if existing is not None and existing.status == "publish":
            status = "publish"
        title = _CONTROL.sub(" ", title).strip()
        description = _CONTROL.sub(" ", description).strip()
        fields = {
            name: {
                key: value for key, value in zip(keys, (title, description), strict=True) if value
            }
            for name, keys in SEO_PLUGINS.items()
        }
        # Everything first, then one plugin at a time, then none; an attempt that repeats an
        # earlier one (a field left empty) is dropped.
        tries: list[tuple[list[str], dict[str, str]]] = []
        for plugins in [list(fields), *([name] for name in fields), []]:
            meta = {k: v for name in plugins for k, v in fields[name].items()}
            if all(meta != earlier for _, earlier in tries):
                tries.append((plugins, meta))
        refused: ProviderError | None = None
        for plugins, meta in tries:
            try:
                post = await self.create_post(
                    title=title, content=render_fragment(body), status=status, slug=slug,
                    excerpt=description[:MAX_EXCERPT] or None, category_ids=category_ids,
                    meta=meta or None, post_id=existing.id if existing else None,
                )
            except ProviderError as exc:
                if exc.status != 400:
                    raise
                refused = exc
                continue
            # A site may also take the request and quietly keep none of the fields, so what it
            # says it saved counts, not only what it did not refuse.
            lost = [
                name for name in fields
                if name not in plugins
                or (post.kept_meta is not None and not post.kept_meta.issuperset(fields[name]))
            ]
            return post, [SEO_WARNING.format(names=", ".join(lost))] if lost else []
        assert refused is not None
        raise refused

    async def create_post(
        self, *, title: str, content: str, status: str, slug: str, excerpt: str | None = None,
        category_ids: list[int] | None = None, meta: dict[str, str] | None = None,
        post_id: int | None = None,
    ) -> Post:
        """Makes the post, or with `post_id` rewrites that one (WordPress updates with a POST)."""
        body: dict[str, Any] = {"title": title, "content": content, "status": status, "slug": slug}
        if excerpt:
            body["excerpt"] = excerpt
        if category_ids:
            body["categories"] = category_ids
        if meta:
            body["meta"] = meta
        path, what = ("/posts", "create the post") if post_id is None else (
            f"/posts/{post_id}", "update the post"
        )
        return self._post(await self._call("POST", path, what, body=body))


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


async def connected_client(db: AsyncSession, tenant_id: UUID) -> WordPressClient:
    """A client for the agency's WordPress site. Raises NotConnected when there is none to use."""
    row = await service.get(db, tenant_id, WordPress.name)
    if row is None:
        raise NotConnected("Connect WordPress in the integration settings first.")
    if row.status == NEEDS_RECONNECT:
        raise NotConnected("WordPress needs to be connected again in the integration settings.")
    provider = service.PROVIDERS[WordPress.name]
    assert isinstance(provider, WordPress)
    return provider.client(WordPressCredentials.model_validate(service.credentials_of(row)))
