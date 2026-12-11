"""One JSON request to a third party the agency chose (a WordPress site), made safely: the
destination is checked before the request (SSRF guard), redirects are never followed (so the
credentials cannot be sent to another host and a redirect to a private address goes nowhere), the
wait is 10 seconds, and the answer is capped at 2 MB. A failure is a ProviderError with a short
reason of our own wording; a response body is never put in it, since a site can echo anything,
including what was sent to it."""

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.config import settings
from app.core.ssrf import UnsafeDestination, check_destination
from app.integrations.service import ProviderError

TIMEOUT_SECONDS = 10.0
MAX_BYTES = 2 * 1024 * 1024
USER_AGENT = "MarketPilotBot/1.0 (+publishing)"

Check = Callable[[str], Awaitable[None]]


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


async def request_json(
    method: str,
    url: str,
    *,
    auth: tuple[str, str],
    params: dict[str, Any] | None = None,
    body: Any = None,
    transport: httpx.AsyncBaseTransport | None = None,
    check: Check | None = None,
) -> tuple[int, Any]:
    """The status and the parsed JSON of a 2xx answer (None for any other status, whose body is
    never read). Raises ProviderError when the request cannot be made or answered."""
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
                return resp.status_code, None
            return resp.status_code, await _read(resp)
    except httpx.TimeoutException:
        raise ProviderError("The site did not answer in time.", rejected=False) from None
    except httpx.HTTPError:
        raise ProviderError("Could not reach the site.", rejected=False) from None
