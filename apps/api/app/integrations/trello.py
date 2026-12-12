"""Trello over its REST API (FR-INT-02), signed in with the agency's API key and token. This module
can prove them, list the boards and a board's lists, and create a card in a list; which cards to
send and what they say is the push step's business.

The key and token travel as query parameters over https to Trello's own host, which is fixed here
and never comes from a person. They are checked by the shared client before any request and are
never put in a reason: every status Trello answers with becomes a short reason in our own words
(see `_reason`). The log redacts `key` and `token` in case a library prints the address."""

import asyncio
import re
from dataclasses import dataclass
from typing import Any, ClassVar
from uuid import UUID

import httpx
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations import http, service
from app.integrations.service import PROVIDERS, NotConnected, ProviderError
from app.models.google import NEEDS_RECONNECT

API = "https://api.trello.com/1"
CARD_HOST = "https://trello.com/"
MAX_TEXT = 16384  # what Trello takes for a card's name and description
_ID = re.compile(r"^[A-Za-z0-9]{1,50}$")


class TrelloCredentials(BaseModel):
    api_key: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_\-]+$")
    token: str = Field(min_length=1, max_length=300, pattern=r"^[A-Za-z0-9_\-]+$")


@dataclass(frozen=True)
class Card:
    id: str
    url: str


def _reason(status: int, what: str) -> ProviderError:
    """The reason for a status Trello answered with; never anything from its body."""
    if status == 401:
        return ProviderError("Trello rejected the API key or token.")
    if status == 403:
        return ProviderError(f"Trello did not allow this token to {what}.", status=status)
    if status == 404:
        return ProviderError(
            "Trello could not find that board or list.", rejected=False, status=404
        )
    if status == 429:
        return ProviderError(
            "Trello is limiting requests. Try again in a minute.", rejected=False, status=429
        )
    if status >= 500:
        return ProviderError(f"Trello answered with an error ({status}).", rejected=False)
    return ProviderError(f"Trello refused to {what} ({status}).", rejected=False, status=status)


def _id(value: str) -> str:
    if not _ID.match(value):
        raise ProviderError("That is not a Trello board or list id.", rejected=False)
    return value


class TrelloClient:
    def __init__(
        self,
        credentials: TrelloCredentials,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        check: http.Check | None = None,
        sleep: http.Sleep = asyncio.sleep,
    ) -> None:
        self._auth = {"key": credentials.api_key, "token": credentials.token}
        self._transport, self._check, self._sleep = transport, check, sleep

    async def _call(
        self, method: str, path: str, what: str, *, params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> Any:
        status, data = await http.request_backing_off(
            method, f"{API}{path}", params={**(params or {}), **self._auth}, body=body,
            transport=self._transport, check=self._check, sleep=self._sleep,
        )
        if not 200 <= status < 300:
            raise _reason(status, what)
        return data

    async def me(self) -> str:
        """The account name, which proves the key and token."""
        data = await self._call("GET", "/members/me", "sign in", params={"fields": "username"})
        if not isinstance(data, dict) or not data.get("username"):
            raise ProviderError("The site did not answer like Trello.", rejected=False)
        return str(data["username"])

    async def boards(self) -> list[dict[str, str]]:
        data = await self._call(
            "GET", "/members/me/boards", "list the boards",
            params={"fields": "name", "filter": "open"},
        )
        return self._named(data)

    async def lists(self, board_id: str) -> list[dict[str, str]]:
        data = await self._call(
            "GET", f"/boards/{_id(board_id)}/lists", "list the lists",
            params={"fields": "name", "filter": "open"},
        )
        return self._named(data)

    @staticmethod
    def _named(data: Any) -> list[dict[str, str]]:
        if not isinstance(data, list):
            raise ProviderError("The site did not answer like Trello.", rejected=False)
        return [{"id": str(x["id"]), "name": str(x["name"])} for x in data if isinstance(x, dict)]

    async def create_card(
        self, list_id: str, *, name: str, description: str, due: str | None = None
    ) -> Card:
        body: dict[str, Any] = {
            "idList": _id(list_id), "name": name[:MAX_TEXT], "desc": description[:MAX_TEXT],
        }
        if due:
            body["due"] = due
        data = await self._call("POST", "/cards", "create the card", body=body)
        url = data.get("shortUrl") or data.get("url") if isinstance(data, dict) else None
        if not isinstance(url, str) or not url.startswith(CARD_HOST) or not data.get("id"):
            raise ProviderError("The site did not answer like Trello.", rejected=False)
        return Card(id=str(data["id"]), url=url)


class Trello:
    name: ClassVar[str] = "trello"
    credentials: ClassVar[type[BaseModel]] = TrelloCredentials

    def __init__(
        self, *, transport: httpx.AsyncBaseTransport | None = None, check: http.Check | None = None,
        sleep: http.Sleep = asyncio.sleep,
    ) -> None:
        self._transport, self._check, self._sleep = transport, check, sleep

    def client(self, credentials: TrelloCredentials) -> TrelloClient:
        return TrelloClient(
            credentials, transport=self._transport, check=self._check, sleep=self._sleep
        )

    async def check(self, credentials: Any) -> str:
        return await self.client(credentials).me()


PROVIDERS[Trello.name] = Trello()


async def connected_client(db: AsyncSession, tenant_id: UUID) -> TrelloClient:
    """A client for the agency's Trello account. Raises NotConnected when there is none to use."""
    row = await service.get(db, tenant_id, Trello.name)
    if row is None:
        raise NotConnected("Connect Trello in the integration settings first.")
    if row.status == NEEDS_RECONNECT:
        raise NotConnected("Trello needs to be connected again in the integration settings.")
    provider = PROVIDERS[Trello.name]
    assert isinstance(provider, Trello)
    return provider.client(TrelloCredentials.model_validate(service.credentials_of(row)))
