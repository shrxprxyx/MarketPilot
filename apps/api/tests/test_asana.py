"""The Asana client (Part 7d) against a stub Asana: what it sends, what it makes of each answer,
how it waits out a rate limit, and that the token never reaches a reason. No database and no
network."""

import base64
import json
from collections import deque
from datetime import date
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.integrations import service
from app.integrations.asana import Asana, AsanaClient, AsanaCredentials
from app.integrations.service import ProviderError

TOKEN, SECRET = "1/1203:abcdef0123456789", "echoed-body-secret"
CREDS = AsanaCredentials(personal_access_token=TOKEN)
TASK = {"data": {"gid": "55", "permalink_url": "https://app.asana.com/0/9/55"}}
ME = ("GET", "/api/1.0/users/me")
PROJECTS = ("GET", "/api/1.0/projects")
TASKS = ("POST", "/api/1.0/tasks")
ME_BODY = {"data": {
    "gid": "1", "name": "Agency Admin", "workspaces": [{"gid": "10", "name": "Acme"}],
}}


class Stub:
    """A stub Asana: routes by method and path, and keeps every request it was sent. A route may
    be a deque, answered one item per request (to model a 429 and then success)."""

    def __init__(self, routes: dict[tuple[str, str], Any]) -> None:
        self.routes, self.requests = routes, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.routes.get((request.method, request.url.path))
        if isinstance(answer, deque):
            answer = answer.popleft()
        if isinstance(answer, httpx.Response):
            return answer
        if answer is None:
            return httpx.Response(404, text=SECRET)
        return httpx.Response(200, json=answer)


async def _allow(url: str) -> None:
    return None


def client(stub: Stub, slept: list[float] | None = None) -> AsanaClient:
    async def sleep(seconds: float) -> None:
        if slept is not None:
            slept.append(seconds)

    return AsanaClient(CREDS, transport=httpx.MockTransport(stub), check=_allow, sleep=sleep)


def test_the_token_is_a_token_and_nothing_else() -> None:
    for bad in ("", "a b", "a\nb", "a&b=c"):
        with pytest.raises(ValidationError):
            AsanaCredentials(personal_access_token=bad)


async def test_checking_signs_in_with_the_token_and_returns_the_account_name() -> None:
    stub = Stub({ME: ME_BODY})
    assert await Asana(transport=httpx.MockTransport(stub), check=_allow).check(CREDS) == (
        "Agency Admin"
    )
    (request,) = stub.requests
    assert request.url.host == "app.asana.com" and request.url.scheme == "https"
    assert TOKEN not in str(request.url)
    sent = base64.b64decode(request.headers["authorization"].removeprefix("Basic ")).decode()
    assert sent == f"{TOKEN}:"


async def test_asana_is_a_provider_the_service_can_connect() -> None:
    assert isinstance(service.PROVIDERS["asana"], Asana)


async def test_projects_come_from_the_workspaces_named_with_their_workspace() -> None:
    stub = Stub({
        ME: ME_BODY,
        PROJECTS: {"data": [{"gid": "9", "name": "Launch", "extra": 1}]},
    })
    assert await client(stub).projects() == [{"id": "9", "name": "Acme / Launch"}]
    params = stub.requests[1].url.params
    assert params["workspace"] == "10" and params["archived"] == "false"


async def test_an_account_with_no_workspace_has_no_projects() -> None:
    stub = Stub({ME: {"data": {"gid": "1", "name": "A", "workspaces": []}}})
    assert await client(stub).projects() == []


@pytest.mark.parametrize("bad", ["", "9/../x", "9?x=1", "abc", "9" * 31])
async def test_a_project_id_that_is_not_an_id_is_refused_before_any_request(bad: str) -> None:
    stub = Stub({})
    with pytest.raises(ProviderError):
        await client(stub).create_task(bad, name="n", notes="d")
    assert stub.requests == []


async def test_a_task_is_made_in_the_project_with_name_notes_and_due_date() -> None:
    stub = Stub({TASKS: TASK})
    made = await client(stub).create_task(
        "9", name="Write post", notes="P1\n\nDo after: 2", due_on=date(2026, 12, 20)
    )
    assert (made.id, made.url) == ("55", "https://app.asana.com/0/9/55")
    assert json.loads(stub.requests[0].content) == {"data": {
        "name": "Write post", "notes": "P1\n\nDo after: 2", "projects": ["9"],
        "due_on": "2026-12-20",
    }}


async def test_a_task_without_a_due_date_sends_none() -> None:
    stub = Stub({TASKS: TASK})
    await client(stub).create_task("9", name="n", notes="d")
    assert "due_on" not in json.loads(stub.requests[0].content)["data"]


@pytest.mark.parametrize(
    "answer",
    [{"data": {"gid": "55"}}, {"data": {"gid": "55", "permalink_url": "javascript:alert(1)"}},
     {"data": {"gid": "55", "permalink_url": "https://evil.example/0/9/55"}},
     {"nodata": 1}, ["not", "a", "task"]],
)
async def test_an_answer_that_is_not_a_task_on_asana_is_not_taken_for_one(answer: Any) -> None:
    with pytest.raises(ProviderError, match="did not answer like Asana"):
        await client(Stub({TASKS: answer})).create_task("9", name="n", notes="d")


@pytest.mark.parametrize(
    ("status", "reason", "rejected"),
    [
        (401, "rejected the personal access token", True),
        (403, "did not allow this token to create the task", True),
        (404, "could not find that project", False),
        (500, "answered with an error (500)", False),
        (400, "refused to create the task (400)", False),
    ],
)
async def test_each_answer_becomes_a_short_reason_that_never_holds_the_body(
    status: int, reason: str, rejected: bool
) -> None:
    stub = Stub({TASKS: httpx.Response(status, text=f"{SECRET} {TOKEN}")})
    with pytest.raises(ProviderError) as caught:
        await client(stub).create_task("9", name="n", notes="d")
    assert reason in caught.value.reason and caught.value.rejected is rejected
    assert SECRET not in caught.value.reason and TOKEN not in caught.value.reason


async def test_a_429_is_waited_out_as_long_as_asana_asks_and_then_succeeds() -> None:
    stub = Stub({TASKS: deque([httpx.Response(429, headers={"Retry-After": "7"}), TASK])})
    slept: list[float] = []
    made = await client(stub, slept).create_task("9", name="n", notes="d")
    assert made.id == "55" and slept == [7.0] and len(stub.requests) == 2


async def test_a_429_that_does_not_stop_gives_up_with_a_reason() -> None:
    stub = Stub({TASKS: deque([httpx.Response(429)] * 3)})
    with pytest.raises(ProviderError, match="limiting requests") as caught:
        await client(stub, []).create_task("9", name="n", notes="d")
    assert len(stub.requests) == 3 and not caught.value.rejected


async def test_a_redirect_is_never_followed() -> None:
    stub = Stub({ME: httpx.Response(302, headers={"location": "http://169.254.169.254/x"})})
    with pytest.raises(ProviderError, match="redirected"):
        await client(stub).me()
    assert len(stub.requests) == 1
