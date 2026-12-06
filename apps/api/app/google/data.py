"""Reads from Google Analytics 4 and Search Console (FR-AUD-12): the properties and sites a
connected account can see, and the last 28 days of metrics for one client."""
from datetime import date, timedelta
from typing import Any
from urllib.parse import quote

import httpx

from app.google.oauth import GoogleError, ReconnectNeeded, error_reason, http

ADMIN_URL = "https://analyticsadmin.googleapis.com/v1beta/accountSummaries"
DATA_URL = "https://analyticsdata.googleapis.com/v1beta/{property}:batchRunReports"
SITES_URL = "https://www.googleapis.com/webmasters/v3/sites"
QUERY_URL = "https://www.googleapis.com/webmasters/v3/sites/{site}/searchAnalytics/query"
DAYS = 28
ROWS = 10
GSC_DELAY_DAYS = 3  # Search Console data is a couple of days behind


async def _call(
    method: str, url: str, token: str, *, json: dict[str, Any] | None = None
) -> dict[str, Any]:
    try:
        async with http() as client:
            resp = await client.request(
                method, url, json=json, headers={"Authorization": f"Bearer {token}"}
            )
    except httpx.HTTPError:
        raise GoogleError("Google could not be reached. Try again in a moment.") from None
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code == 401:
        raise ReconnectNeeded("Google no longer accepts this connection. Connect Google again.")
    if resp.status_code != 200 or not isinstance(body, dict):
        detail = error_reason(body)
        raise GoogleError(
            f"Google refused the request ({resp.status_code}): {detail}"
            if detail else f"Google refused the request ({resp.status_code})."
        )
    return body


async def list_ga4_properties(token: str) -> list[dict[str, str]]:
    body = await _call("GET", ADMIN_URL + "?pageSize=200", token)
    return [
        {"id": p["property"], "name": f"{p.get('displayName', p['property'])} ({account})"}
        for a in body.get("accountSummaries", [])
        for account in [a.get("displayName", "")]
        for p in a.get("propertySummaries", [])
    ]


async def list_search_console_sites(token: str) -> list[dict[str, str]]:
    body = await _call("GET", SITES_URL, token)
    return [
        {"url": s["siteUrl"], "permission": s.get("permissionLevel", "")}
        for s in body.get("siteEntry", [])
        if s.get("permissionLevel") != "siteUnverifiedUser"
    ]


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _count(value: Any) -> int:
    return round(_number(value))


def _dim(row: dict[str, Any]) -> str:
    return str(row["dimensionValues"][0]["value"])


def _metric(row: dict[str, Any]) -> int:
    return _count(row["metricValues"][0]["value"])


async def ga4_metrics(
    token: str, property_id: str, *, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """Sessions, users and key events, sessions by channel, and the top pages. With no dates it
    is the last 28 days; the monthly report passes the month it needs (decision D9)."""
    ranges = [
        {"startDate": start.isoformat(), "endDate": end.isoformat()}
        if start and end
        else {"startDate": f"{DAYS}daysAgo", "endDate": "yesterday"}
    ]
    body = await _call("POST", DATA_URL.format(property=property_id), token, json={"requests": [
        {"dateRanges": ranges, "metrics": [
            {"name": "sessions"}, {"name": "totalUsers"}, {"name": "keyEvents"},
        ]},
        {"dateRanges": ranges, "dimensions": [{"name": "sessionDefaultChannelGroup"}],
         "metrics": [{"name": "sessions"}], "limit": ROWS,
         "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}]},
        {"dateRanges": ranges, "dimensions": [{"name": "pagePath"}],
         "metrics": [{"name": "screenPageViews"}], "limit": ROWS,
         "orderBys": [{"metric": {"metricName": "screenPageViews"}, "desc": True}]},
    ]})
    totals, channels, pages = (body.get("reports", []) + [{}, {}, {}])[:3]
    total_row = ((totals.get("rows") or [{}])[0].get("metricValues") or [{}, {}, {}])
    return {
        "totals": {
            "sessions": _count(total_row[0].get("value")),
            "users": _count(total_row[1].get("value")),
            "conversions": _count(total_row[2].get("value")),
        },
        "channels": [
            {"channel": _dim(r), "sessions": _metric(r)} for r in channels.get("rows", [])
        ],
        "top_pages": [{"path": _dim(r), "views": _metric(r)} for r in pages.get("rows", [])],
    }


async def search_console_metrics(
    token: str, site: str, today: date, *, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """Clicks, impressions, CTR and average position, with the top queries and pages. With no
    dates it is the last 28 days that Search Console has; the monthly report passes a month."""
    if start and end:
        window = {"startDate": start.isoformat(), "endDate": end.isoformat()}
    else:
        last = today - timedelta(days=GSC_DELAY_DAYS)
        window = {
            "startDate": (last - timedelta(days=DAYS - 1)).isoformat(),
            "endDate": last.isoformat(),
        }
    url = QUERY_URL.format(site=quote(site, safe=""))

    def row(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "clicks": _count(r.get("clicks")),
            "impressions": _count(r.get("impressions")),
            "ctr": round(_number(r.get("ctr")) * 100, 2),
            "position": round(_number(r.get("position")), 1),
        }

    def by(dimension: str) -> dict[str, Any]:
        return {**window, "dimensions": [dimension], "rowLimit": ROWS}

    totals = await _call("POST", url, token, json=window)
    queries = await _call("POST", url, token, json=by("query"))
    pages = await _call("POST", url, token, json=by("page"))
    return {
        "totals": row((totals.get("rows") or [{}])[0]),
        "queries": [{"query": r["keys"][0], **row(r)} for r in queries.get("rows", [])],
        "pages": [{"page": r["keys"][0], **row(r)} for r in pages.get("rows", [])],
    }
