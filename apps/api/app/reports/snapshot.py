"""Assembles the report snapshot (Part 4): the one JSON document the job stores and nothing
recomputes, so the page, the share link and the PDF can never disagree. Sections arrive in the
fixed order below whatever order they were asked for; a section with no data is left out and
named in `warnings`."""

from collections.abc import Awaitable, Callable
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client import Client
from app.reports import sections as own
from app.reports.compare import Delta
from app.reports.google_sections import google_sections
from app.reports.sections import Built, Period

# Request names, in snapshot order. The names are also the keys of the snapshot.
SECTION_NAMES = (
    "summary", "audit", "traffic", "search", "social", "content", "tasks", "next_month",
)
_OWN = {
    "audit": own.audit_section,
    "social": own.social_section,
    "content": own.content_section,
    "tasks": own.tasks_section,
    "next_month": own.next_month_section,
}

Step = Callable[[int, str], Awaitable[None]]


def _words(d: Delta, label: str, unit: str = "") -> str | None:
    """One plain sentence for a metric that moved. None when either month is missing."""
    cur, prev, pct = d["current"], d["previous"], d["delta_pct"]
    if cur is None or prev is None:
        return None
    was = f"{prev:,.0f}" if float(prev).is_integer() else f"{prev:,.1f}"
    now = f"{cur:,.0f}" if float(cur).is_integer() else f"{cur:,.1f}"
    if cur == prev:
        return f"{label} was unchanged at {now}{unit}."
    if pct is None:
        return f"{label} is {now}{unit}, from {was}{unit}."
    way = "up" if cur > prev else "down"
    return f"{label} {way} {abs(pct):g}% to {now}{unit} (was {was}{unit})."


def summary_sentences(data: dict[str, Any]) -> list[str]:
    """Deterministic sentences from the deltas in the sections that were built (Part 5 may
    replace them with a written summary). No number appears that is not in the snapshot."""
    picks: list[tuple[str, Delta | None]] = []
    if audit := data.get("audit"):
        picks.append(("Website audit score", audit["delta"]))
    for key, label, field in (
        ("traffic", "Sessions", "sessions"), ("traffic", "Users", "users"),
        ("search", "Search clicks", "clicks"), ("search", "Search impressions", "impressions"),
    ):
        if section := data.get(key):
            picks.append((label, section["deltas"].get(field)))
    for account in (data.get("social") or {}).get("by_platform", []):
        picks.append((f"{account['platform'].title()} followers",
                      account["metrics"].get("followers")))
    if content := data.get("content"):
        picks += [("Content created", content["counts"].get("created")),
                  ("Content published", content["counts"].get("published"))]
    if tasks := data.get("tasks"):
        picks.append(("Tasks completed", tasks["completed"]))
    return [s for label, d in picks if d and (s := _words(d, label))]


async def build_snapshot(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    client: Client,
    period: Period,
    selected: list[str],
    today: date,
    now: datetime,
    step: Step | None = None,
) -> dict[str, Any]:
    wanted = [n for n in SECTION_NAMES if n in selected]
    client_id = client.id  # read now: the job commits between sections, which expires the row
    data: dict[str, Any] = {
        "client": {"name": client.name, "website": client.website_url},
        "period": {
            "start": period.start.isoformat(), "end": period.end.isoformat(),
            "previous_start": period.previous_start.isoformat(),
            "previous_end": period.previous_end.isoformat(),
        },
        "generated_at": now.isoformat(),
    }
    warnings: list[str] = []
    google: dict[str, Built] | None = None
    built = [n for n in wanted if n != "summary"]
    for i, name in enumerate(built):
        if step:
            await step(5 + 85 * i // max(len(built), 1), f"Building {name.replace('_', ' ')}")
        if name in ("traffic", "search"):
            if google is None:
                google = await google_sections(db, tenant_id, client_id, period, today)
            result = google[name]
        else:
            result = await _OWN[name](db, client_id, period)
        warnings += result.warnings
        if result.data is not None:
            data[name] = result.data
    if "summary" in wanted:
        data["summary"] = {"sentences": summary_sentences(data)}
    data["sections"] = [n for n in SECTION_NAMES if n in data]
    data["warnings"] = warnings
    return data
