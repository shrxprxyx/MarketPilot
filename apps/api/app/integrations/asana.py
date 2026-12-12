"""Asana over its REST API (FR-INT-03), signed in with the agency's personal access token. This
module can prove the token, list the projects to choose from and create a task in one; which
cards to send and what they say is the push step's business.

The token travels as the user name of a basic sign-in (Asana's own form for it), over https to
Asana's host, which is fixed here and never comes from a person. It is never put in a reason:
every status Asana answers with becomes a short reason in our own words (see `_reason`)."""

import asyncio
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, ClassVar
from uuid import UUID

import httpx
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations import http, service
from app.integrations.service import PROVIDERS, ProviderError

API = "https://app.asana.com/api/1.0"
TASK_HOST = "https://app.asana.com/"
MAX_NAME = 1024
MAX_NOTES = 65535
MAX_WORKSPACES = 5  # whose projects are listed, so one call to us is a handful to Asana
MAX_PROJECTS = 100  # per workspace: one page, which is plenty to choose from
_GID = re.compile(r"^[0-9]{1,30}$")


class AsanaCredentials(BaseModel):
    personal_access_token: str = Field(
        min_length=1, max_length=300, pattern=r"^[A-Za-z0-9/:_.\-]+$"
    )


@dataclass(frozen=True)
class AsanaTask:
    id: str
    url: str


def _reason(status: int, what: str) -> ProviderError:
    """The reason for a status Asana answered with; never anything from its body."""
    if status == 401:
        return ProviderError("Asana rejected the personal access token.")
    if status == 403:
        return ProviderError(f"Asana did not allow this token to {what}.", status=status)
    if status == 404:
        return ProviderError("Asana could not find that project.", rejected=False, status=404)
    if status == 429:
        return ProviderError(
            "Asana is limiting requests. Try again in a minute.", rejected=False, status=429
        )
    if status >= 500:
        return ProviderError(f"Asana answered with an error ({status}).", rejected=False)
    return ProviderError(f"Asana refused to {what} ({status}).", rejected=False, status=status)


def _gid(value: str) -> str:
    if not _GID.match(value):
        raise ProviderError("That is not an Asana project id.", rejected=False)
    return value


def _not_asana() -> ProviderError:
    return ProviderError("The site did not answer like Asana.", rejected=False)


class AsanaClient:
    def __init__(
        self,
        credentials: AsanaCredentials,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        check: http.Check | None = None,
        sleep: http.Sleep = asyncio.sleep,
    ) -> None:
        self._auth = (credentials.personal_access_token, "")
        self._transport, self._check, self._sleep = transport, check, sleep

    async def _call(
        self, method: str, path: str, what: str, *, params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> Any:
        status, data = await http.request_backing_off(
            method, f"{API}{path}", auth=self._auth, params=params, body=body,
            transport=self._transport, check=self._check, sleep=self._sleep,
        )
        if not 200 <= status < 300:
            raise _reason(status, what)
        if not isinstance(data, dict) or "data" not in data:
            raise _not_asana()
        return data["data"]

    async def _me(self) -> dict[str, Any]:
        me = await self._call(
            "GET", "/users/me", "sign in", params={"opt_fields": "name,workspaces.name"}
        )
        if not isinstance(me, dict) or not me.get("name"):
            raise _not_asana()
        return me

    async def me(self) -> str:
        """The account name, which proves the token."""
        return str((await self._me())["name"])

    async def projects(self) -> list[dict[str, str]]:
        """The open projects of the account's workspaces, named with their workspace."""
        workspaces = (await self._me()).get("workspaces") or []
        found: list[dict[str, str]] = []
        for workspace in workspaces[:MAX_WORKSPACES]:
            data = await self._call(
                "GET", "/projects", "list the projects",
                params={
                    "workspace": _gid(str(workspace["gid"])), "archived": "false",
                    "opt_fields": "name", "limit": MAX_PROJECTS,
                },
            )
            if not isinstance(data, list):
                raise _not_asana()
            found += [
                {"id": str(p["gid"]), "name": f"{workspace.get('name', '')} / {p['name']}"}
                for p in data if isinstance(p, dict)
            ]
        return found

    async def create_task(
        self, project_id: str, *, name: str, notes: str, due_on: date | None = None
    ) -> AsanaTask:
        task: dict[str, Any] = {
            "name": name[:MAX_NAME], "notes": notes[:MAX_NOTES], "projects": [_gid(project_id)],
        }
        if due_on:
            task["due_on"] = due_on.isoformat()
        data = await self._call("POST", "/tasks", "create the task", body={"data": task})
        url = data.get("permalink_url") if isinstance(data, dict) else None
        if not isinstance(url, str) or not url.startswith(TASK_HOST) or not data.get("gid"):
            raise _not_asana()
        return AsanaTask(id=str(data["gid"]), url=url)


class Asana:
    name: ClassVar[str] = "asana"
    credentials: ClassVar[type[BaseModel]] = AsanaCredentials

    def __init__(
        self, *, transport: httpx.AsyncBaseTransport | None = None, check: http.Check | None = None,
        sleep: http.Sleep = asyncio.sleep,
    ) -> None:
        self._transport, self._check, self._sleep = transport, check, sleep

    def client(self, credentials: AsanaCredentials) -> AsanaClient:
        return AsanaClient(
            credentials, transport=self._transport, check=self._check, sleep=self._sleep
        )

    async def check(self, credentials: Any) -> str:
        return await self.client(credentials).me()


PROVIDERS[Asana.name] = Asana()


async def connected_client(db: AsyncSession, tenant_id: UUID) -> AsanaClient:
    """A client for the agency's Asana account. Raises NotConnected when there is none to use."""
    stored = await service.connected_credentials(db, tenant_id, Asana.name, "Asana")
    provider = PROVIDERS[Asana.name]
    assert isinstance(provider, Asana)
    return provider.client(AsanaCredentials.model_validate(stored))
