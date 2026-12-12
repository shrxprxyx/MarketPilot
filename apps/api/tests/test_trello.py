"""The Trello client (Part 7b) against a stub Trello: what it sends, what it makes of each answer,
how it waits out a rate limit, and that the key and token never reach a reason or a log line. No
database and no network."""

import json
import logging
from collections import deque
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.core.logging import redact
from app.integrations import service
from app.integrations.service import ProviderError
from app.integrations.trello import Trello, TrelloClient, TrelloCredentials

KEY, TOKEN, SECRET = "k3yk3yk3y", "t0k3nt0k3n", "echoed-body-secret"
CREDS = TrelloCredentials(api_key=KEY, token=TOKEN)
CARD = {"id": "c1", "shortUrl": "https://trello.com/c/AbCd1234"}


class Stub:
    """A stub Trello: routes by method and path, and keeps every request it was sent. A route may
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


def client(stub: Stub, slept: list[float] | None = None) -> TrelloClient:
    async def sleep(seconds: float) -> None:
        if slept is not None:
            slept.append(seconds)

    return TrelloClient(CREDS, transport=httpx.MockTransport(stub), check=_allow, sleep=sleep)


ME = ("GET", "/1/members/me")
CARDS = ("POST", "/1/cards")


def test_the_credentials_are_a_key_and_a_token_without_anything_that_could_change_a_url() -> None:
    for bad in ("", "a b", "a&token=x", "a/../b"):
        with pytest.raises(ValidationError):
            TrelloCredentials(api_key=bad, token=TOKEN)
    TrelloCredentials(api_key=KEY, token="ATTA" + "0" * 60)


async def test_checking_signs_in_and_returns_the_account_name() -> None:
    stub = Stub({ME: {"username": "agency"}})
    assert await Trello(transport=httpx.MockTransport(stub), check=_allow).check(CREDS) == "agency"
    (request,) = stub.requests
    assert request.url.host == "api.trello.com" and request.url.scheme == "https"
    assert request.url.params["key"] == KEY and request.url.params["token"] == TOKEN
    assert "authorization" not in request.headers


async def test_trello_is_a_provider_the_service_can_connect() -> None:
    assert isinstance(service.PROVIDERS["trello"], Trello)


async def test_boards_and_lists_come_back_as_ids_and_names() -> None:
    stub = Stub({
        ("GET", "/1/members/me/boards"): [{"id": "b1", "name": "Launch", "extra": 1}],
        ("GET", "/1/boards/b1/lists"): [{"id": "l1", "name": "To do"}],
    })
    assert await client(stub).boards() == [{"id": "b1", "name": "Launch"}]
    assert await client(stub).lists("b1") == [{"id": "l1", "name": "To do"}]
    assert stub.requests[0].url.params["filter"] == "open"


@pytest.mark.parametrize("bad", ["", "b1/../x", "b1?x=1", "a" * 51])
async def test_a_board_or_list_id_that_could_change_the_path_is_refused_before_any_request(
    bad: str,
) -> None:
    stub = Stub({})
    with pytest.raises(ProviderError):
        await client(stub).lists(bad)
    with pytest.raises(ProviderError):
        await client(stub).create_card(bad, name="n", description="d")
    assert stub.requests == []


async def test_a_card_is_made_in_the_list_with_name_description_and_due_date() -> None:
    stub = Stub({CARDS: CARD})
    card = await client(stub).create_card(
        "l1", name="Write post", description="P1\nDo after: 2", due="2026-12-20T00:00:00Z"
    )
    assert (card.id, card.url) == ("c1", "https://trello.com/c/AbCd1234")
    body = json.loads(stub.requests[0].content)
    assert body == {
        "idList": "l1", "name": "Write post", "desc": "P1\nDo after: 2",
        "due": "2026-12-20T00:00:00Z",
    }


async def test_a_card_without_a_due_date_sends_none() -> None:
    stub = Stub({CARDS: CARD})
    await client(stub).create_card("l1", name="n", description="d")
    assert "due" not in json.loads(stub.requests[0].content)


@pytest.mark.parametrize(
    "answer",
    [{"id": "c1"}, {"id": "c1", "shortUrl": "javascript:alert(1)"},
     {"id": "c1", "shortUrl": "https://evil.example/c/1"}, ["not", "a", "card"]],
)
async def test_an_answer_that_is_not_a_card_on_trello_is_not_taken_for_one(answer: Any) -> None:
    with pytest.raises(ProviderError, match="did not answer like Trello"):
        await client(Stub({CARDS: answer})).create_card("l1", name="n", description="d")


@pytest.mark.parametrize(
    ("status", "reason", "rejected"),
    [
        (401, "rejected the API key or token", True),
        (403, "did not allow this token to create the card", True),
        (404, "could not find that board or list", False),
        (500, "answered with an error (500)", False),
        (400, "refused to create the card (400)", False),
    ],
)
async def test_each_answer_becomes_a_short_reason_that_never_holds_the_body(
    status: int, reason: str, rejected: bool
) -> None:
    stub = Stub({CARDS: httpx.Response(status, text=f"{SECRET} {KEY} {TOKEN}")})
    with pytest.raises(ProviderError) as caught:
        await client(stub).create_card("l1", name="n", description="d")
    assert reason in caught.value.reason and caught.value.rejected is rejected
    assert all(s not in caught.value.reason for s in (SECRET, KEY, TOKEN))


async def test_a_429_is_waited_out_as_long_as_trello_asks_and_then_succeeds() -> None:
    stub = Stub({CARDS: deque([httpx.Response(429, headers={"Retry-After": "3"}), CARD])})
    slept: list[float] = []
    card = await client(stub, slept).create_card("l1", name="n", description="d")
    assert card.id == "c1" and slept == [3.0] and len(stub.requests) == 2


async def test_a_429_without_a_wait_is_tried_again_after_one_second() -> None:
    stub = Stub({CARDS: deque([httpx.Response(429), CARD])})
    slept: list[float] = []
    await client(stub, slept).create_card("l1", name="n", description="d")
    assert slept == [1.0]


async def test_a_wait_longer_than_the_cap_is_shortened() -> None:
    stub = Stub({CARDS: deque([httpx.Response(429, headers={"Retry-After": "600"}), CARD])})
    slept: list[float] = []
    await client(stub, slept).create_card("l1", name="n", description="d")
    assert slept == [10.0]


async def test_a_429_that_does_not_stop_gives_up_with_a_reason() -> None:
    stub = Stub({CARDS: deque([httpx.Response(429)] * 3)})
    slept: list[float] = []
    with pytest.raises(ProviderError, match="limiting requests") as caught:
        await client(stub, slept).create_card("l1", name="n", description="d")
    assert len(stub.requests) == 3 and len(slept) == 2 and not caught.value.rejected


async def test_a_redirect_is_never_followed() -> None:
    stub = Stub({ME: httpx.Response(302, headers={"location": "http://169.254.169.254/x"})})
    with pytest.raises(ProviderError, match="redirected"):
        await client(stub).me()
    assert len(stub.requests) == 1


async def test_a_private_address_is_refused_by_the_shared_check() -> None:
    from app.core.ssrf import UnsafeDestination

    async def refuse(url: str) -> None:
        raise UnsafeDestination(url)

    stub = Stub({ME: {"username": "x"}})
    trello = TrelloClient(CREDS, transport=httpx.MockTransport(stub), check=refuse)
    with pytest.raises(ProviderError, match="not allowed"):
        await trello.me()
    assert stub.requests == []


def test_the_key_and_token_are_redacted_from_a_logged_address() -> None:
    line = f"HTTP Request: GET https://api.trello.com/1/members/me?key={KEY}&token={TOKEN} OK"
    assert KEY not in redact(line) and TOKEN not in redact(line)


async def test_nothing_the_client_logs_holds_the_key_or_token(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    stub = Stub({CARDS: httpx.Response(500, text=SECRET)})
    with pytest.raises(ProviderError):
        await client(stub).create_card("l1", name="n", description="d")
    assert all(s not in redact(caplog.text) for s in (KEY, TOKEN))
