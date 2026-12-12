"""One JSON request to a third party the agency chose (a WordPress site), made safely: the
destination is checked before the request (SSRF guard), redirects are never followed (so the
credentials cannot be sent to another host and a redirect to a private address goes nowhere), the
wait is 10 seconds, and the answer is capped at 2 MB. A failure is a ProviderError with a short
reason of our own wording; a response body is never put in it, since a site can echo anything,
including what was sent to it."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any, NamedTuple

import httpx

from app.config import settings
from app.core.ssrf import UnsafeDestination, check_destination
from app.integrations.service import ProviderError

TIMEOUT_SECONDS = 10.0
MAX_BYTES = 2 * 1024 * 1024
USER_AGENT = "MarketPilotBot/1.0 (+publishing)"

Check = Callable[[str], Awaitable[None]]
Sleep = Callable[[float], Awaitable[None]]
MAX_WAIT_SECONDS = 10.0  # the longest we wait on one "slow down" before giving up
RETRIES = 2


class Reply(NamedTuple):
    status: int
    data: Any
    retry_after: float | None  # seconds, from a Retry-After header in whole seconds


async def _default_check(url: str) -> None:
    await check_destination(url, allow_private=settings.allow_private_base_urls)


async def _read(resp: httpx.Response) -> Any:
    declared = resp.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BYTES:
        raise ProviderError("The site's answer was too large.", rejected=False)
    data = bytearray()
    async for chunk in resp.aiter_bytes():
        data.extend(chunk)
        if len(data) > MAX_BYTES:
            raise ProviderError("The site's answer was too large.", rejected=False)
    if not data:
        return None
    try:
        return json.loads(bytes(data))
    except ValueError:
        raise ProviderError("The site did not answer with JSON.", rejected=False) from None


async def request(
    method: str,
    url: str,
    *,
    auth: tuple[str, str] | None = None,
    params: dict[str, Any] | None = None,
    body: Any = None,
    transport: httpx.AsyncBaseTransport | None = None,
    check: Check | None = None,
) -> Reply:
    """The status and the parsed JSON of a 2xx answer (None for any other status, whose body is
    never read), and how long a "slow down" asked us to wait. Raises ProviderError when the
    request cannot be made or answered."""
    try:
        await (check or _default_check)(url)
    except UnsafeDestination:
        raise ProviderError(
            "That address is not allowed: it is private, internal or cannot be found."
        ) from None
    try:
        async with httpx.AsyncClient(
            transport=transport, timeout=TIMEOUT_SECONDS, follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        ) as http, http.stream(method, url, params=params, json=body, auth=auth) as resp:
            if resp.is_redirect:
                raise ProviderError("The site redirected the request. Use its final address.")
            if not 200 <= resp.status_code < 300:
                wait = resp.headers.get("retry-after", "")
                return Reply(resp.status_code, None, float(wait) if wait.isdigit() else None)
            return Reply(resp.status_code, await _read(resp), None)
    except httpx.TimeoutException:
        raise ProviderError("The site did not answer in time.", rejected=False) from None
    except httpx.HTTPError:
        raise ProviderError("Could not reach the site.", rejected=False) from None


async def request_json(method: str, url: str, **kwargs: Any) -> tuple[int, Any]:
    """`request` without the wait: the status and the data."""
    reply = await request(method, url, **kwargs)
    return reply.status, reply.data


async def request_backing_off(
    method: str, url: str, *, sleep: Sleep = asyncio.sleep, **kwargs: Any
) -> tuple[int, Any]:
    """`request_json`, but a 429 is waited out (as long as the service asks, 1 second if it does
    not say, never more than MAX_WAIT_SECONDS) and tried again, twice at most."""
    for attempt in range(RETRIES + 1):
        reply = await request(method, url, **kwargs)
        if reply.status != 429 or attempt == RETRIES:
            return reply.status, reply.data
        wait = 1.0 if reply.retry_after is None else reply.retry_after
        await sleep(min(wait, MAX_WAIT_SECONDS))
    raise AssertionError("unreachable")
