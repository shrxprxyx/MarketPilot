"""The traffic and search sections (Part 4, decision D9): Google is asked for the report month
and the month before it at build time, so a report never leans on the single 28-day pull the
client page caches. A client without Google, or with a connection that needs renewing, gets no
traffic or search section and a warning, never zeros."""

from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.google import data, service
from app.google.oauth import GoogleError, ReconnectNeeded
from app.models.google import GoogleLink
from app.reports.compare import (
    GA4_LAG_DAYS,
    SEARCH_CONSOLE_LAG_DAYS,
    compare_all,
    is_partial,
)
from app.reports.sections import Built, Period

TRAFFIC, SEARCH = "traffic", "search"
_TITLES = {TRAFFIC: "Traffic", SEARCH: "Search performance"}


def _omitted(name: str, why: str) -> Built:
    return Built(None, [f"{why}: the {name} section is omitted."])


def _partial_note(name: str, period: Period, today: date, lag_days: int) -> list[str]:
    if not is_partial(period.end, today, lag_days):
        return []
    return [f"{_TITLES[name]} for {period.label} is partial: the month is not over or Google "
            "has not caught up yet."]


async def google_sections(
    db: AsyncSession, tenant_id: UUID, client_id: UUID, period: Period, today: date
) -> dict[str, Built]:
    link = await db.scalar(select(GoogleLink).where(GoogleLink.client_id == client_id))
    wanted = {TRAFFIC: link.ga4_property if link else None,
              SEARCH: link.gsc_site if link else None}
    out = {name: _omitted(name, "Google is not linked to this client")
           for name, value in wanted.items() if not value}
    if not any(wanted.values()):
        return out

    def fail(why: str) -> None:
        for name, value in wanted.items():
            if value and name not in out:
                out[name] = _omitted(name, why)

    integration = await service.get_integration(db, tenant_id)
    if integration is None:
        fail("Google is not connected")
        return out
    try:
        token = await service.access_token(db, integration)
    except GoogleError as exc:
        fail(str(exc).rstrip("."))
        return out

    for name, value in wanted.items():
        if not value or name in out:
            continue
        try:
            if name == TRAFFIC:
                now = await data.ga4_metrics(token, value, start=period.start, end=period.end)
                before = await data.ga4_metrics(
                    token, value, start=period.previous_start, end=period.previous_end
                )
                out[name] = _traffic(now, before, period, today)
            else:
                now = await data.search_console_metrics(
                    token, value, today, start=period.start, end=period.end
                )
                before = await data.search_console_metrics(
                    token, value, today, start=period.previous_start, end=period.previous_end
                )
                out[name] = _search(now, before, period, today)
        except ReconnectNeeded as exc:
            await service.mark_reconnect(db, integration, str(exc))
            fail(str(exc).rstrip("."))
            break
        except GoogleError as exc:
            out[name] = _omitted(name, str(exc).rstrip("."))
    return out


def _traffic(now: dict[str, Any], before: dict[str, Any], period: Period, today: date) -> Built:
    return Built({
        "current": now["totals"],
        "previous": before["totals"],
        "deltas": compare_all(now["totals"], before["totals"]),
        "channels": now["channels"],
        "top_pages": now["top_pages"],
        "partial": is_partial(period.end, today, GA4_LAG_DAYS),
    }, _partial_note(TRAFFIC, period, today, GA4_LAG_DAYS))


def _search(now: dict[str, Any], before: dict[str, Any], period: Period, today: date) -> Built:
    return Built({
        "current": now["totals"],
        "previous": before["totals"],
        "deltas": compare_all(now["totals"], before["totals"]),
        "top_queries": now["queries"],
        "top_pages": now["pages"],
        "partial": is_partial(period.end, today, SEARCH_CONSOLE_LAG_DAYS),
    }, _partial_note(SEARCH, period, today, SEARCH_CONSOLE_LAG_DAYS))
