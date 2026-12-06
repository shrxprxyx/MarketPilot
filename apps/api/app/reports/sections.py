"""The report sections built from our own data (Part 4). Each builder reads one source for the
report month and the month before it and returns plain JSON-safe numbers in the shape the
snapshot expects. A source with nothing to say returns no section and a warning, never zeros
(FR-REP-02). Nothing here writes, and nothing calls a model."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import metrics
from app.analytics.queries import completed_cards
from app.models.audit import Audit
from app.models.calendar_item import CalendarItem
from app.models.content import ContentPiece
from app.models.social import SocialAccount, SocialDaily, SocialPost
from app.models.strategy import Strategy
from app.models.task import Task
from app.reports.compare import compare, compare_all, month_bounds, previous_bounds
from app.social.metrics import engagements

AUDIT_TREND_MONTHS = 6
TOP_PIECES = 5
UPCOMING_ITEMS = 10


@dataclass(frozen=True)
class Period:
    """The report month and the month before it, as inclusive dates."""

    start: date
    end: date
    previous_start: date
    previous_end: date

    @classmethod
    def for_month(cls, month: str) -> "Period":
        start, end = month_bounds(month)
        return cls(start, end, *previous_bounds(start))

    @property
    def label(self) -> str:
        return self.start.strftime("%Y-%m")


@dataclass
class Built:
    """A section's numbers, or None with the reasons it could not be built."""

    data: dict[str, Any] | None
    warnings: list[str] = field(default_factory=list)


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    return (
        datetime.combine(start, time.min, tzinfo=UTC),
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=UTC),
    )


def _in(day: date | datetime | None, start: date, end: date) -> bool:
    if day is None:
        return False
    d = day.astimezone(UTC).date() if isinstance(day, datetime) else day
    return start <= d <= end


async def audit_section(db: AsyncSession, client_id: UUID, period: Period) -> Built:
    """Score trend over the last months and the latest score against the month before."""
    _, until = _bounds(period.start, period.end)
    rows = (
        await db.execute(
            select(Audit.score, Audit.finished_at)
            .where(
                Audit.client_id == client_id,
                Audit.type == "website",
                Audit.status == "succeeded",
                Audit.score.is_not(None),
                Audit.finished_at < until,
            )
            .order_by(Audit.finished_at.desc())
        )
    ).all()
    if not rows:
        return Built(None, ["No finished website audit: the audit section is omitted."])
    since = period.start.replace(day=1)
    for _ in range(AUDIT_TREND_MONTHS - 1):
        since = (since - timedelta(days=1)).replace(day=1)
    by_month: dict[str, int] = {}
    for score, finished in rows:  # newest first, so the first seen is the month's latest
        by_month.setdefault(finished.astimezone(UTC).strftime("%Y-%m"), score)
    latest = rows[0][0]
    before = next((s for s, f in rows if f.astimezone(UTC).date() < period.start), None)
    return Built({
        "trend": [
            {"month": m, "score": s}
            for m, s in sorted(by_month.items())
            if m >= since.strftime("%Y-%m")
        ],
        "latest": latest,
        "previous": before,
        "delta": compare(latest, before),
    })


def social_period(
    posts: list[SocialPost], daily: list[SocialDaily], start: date, end: date
) -> dict[str, float | None]:
    """One account's month: post totals, engagement rate, and the last follower count."""
    mine = [p for p in posts if _in(p.posted_at, start, end)]
    impressions = sum(p.impressions for p in mine)
    engaged = sum(
        engagements({"likes": p.likes, "comments": p.comments, "shares": p.shares,
                     "clicks": p.clicks})
        for p in mine
    )
    followers = [d for d in daily if _in(d.day, start, end) and d.followers is not None]
    return {
        "posts": len(mine),
        "impressions": impressions,
        "reach": sum(p.reach for p in mine),
        "engagements": engaged,
        "engagement_rate": round(engaged / impressions * 100, 2) if impressions else None,
        "followers": max(followers, key=lambda d: d.day).followers if followers else None,
    }


async def social_section(db: AsyncSession, client_id: UUID, period: Period) -> Built:
    accounts = list(
        await db.scalars(
            select(SocialAccount)
            .where(SocialAccount.client_id == client_id)
            .order_by(SocialAccount.platform, SocialAccount.handle)
        )
    )
    platforms = []
    for account in accounts:
        posts = list(
            await db.scalars(select(SocialPost).where(SocialPost.account_id == account.id))
        )
        daily = list(
            await db.scalars(select(SocialDaily).where(SocialDaily.account_id == account.id))
        )
        now = social_period(posts, daily, period.start, period.end)
        before = social_period(posts, daily, period.previous_start, period.previous_end)
        if not now["posts"] and not before["posts"] and now["followers"] is None \
                and before["followers"] is None:
            continue  # nothing imported for either month
        platforms.append({
            "platform": account.platform,
            "handle": account.handle,
            "metrics": compare_all(now, before),
        })
    if not platforms:
        return Built(None, ["No social data for this month: the social section is omitted."])
    return Built({"by_platform": platforms})


async def content_section(db: AsyncSession, client_id: UUID, period: Period) -> Built:
    low, _ = _bounds(period.previous_start, period.previous_end)
    _, high = _bounds(period.start, period.end)
    stamps = (ContentPiece.created_at, ContentPiece.approved_at, ContentPiece.published_at)
    pieces = list(
        await db.scalars(
            select(ContentPiece).where(
                ContentPiece.client_id == client_id,
                or_(*(and_(s >= low, s < high) for s in stamps)),
            )
        )
    )
    if not pieces:
        return Built(None, ["No content activity this month: the content section is omitted."])

    def counts(start: date, end: date) -> dict[str, float | None]:
        return {
            "created": sum(_in(p.created_at, start, end) for p in pieces),
            "approved": sum(_in(p.approved_at, start, end) for p in pieces),
            "published": sum(_in(p.published_at, start, end) for p in pieces),
        }

    made = [p for p in pieces if _in(p.created_at, period.start, period.end)]
    by_type: dict[str, int] = {}
    for p in made:
        by_type[p.type] = by_type.get(p.type, 0) + 1
    ranked = sorted(
        (p for p in pieces if _in(p.created_at, period.start, period.end)
         or _in(p.published_at, period.start, period.end)),
        key=lambda p: (-((p.seo_score or 0) + (p.voice_score or 0)), p.title, str(p.id)),
    )
    return Built({
        "counts": compare_all(
            counts(period.start, period.end),
            counts(period.previous_start, period.previous_end),
        ),
        "by_type": by_type,
        "top_pieces": [
            {"title": p.title, "type": p.type, "status": p.status,
             "seo_score": p.seo_score, "voice_score": p.voice_score}
            for p in ranked[:TOP_PIECES]
        ],
    })


async def tasks_section(db: AsyncSession, client_id: UUID, period: Period) -> Built:
    """The same cards and the same functions as the analytics page (Part 3)."""
    has_cards = await db.scalar(select(func.count()).select_from(Task).where(
        Task.client_id == client_id))
    if not has_cards:
        return Built(None, ["No cards on the board: the tasks section is omitted."])
    scope = Task.client_id == client_id
    now = await completed_cards(db, period.start, period.end, scope)
    before = await completed_cards(db, period.previous_start, period.previous_end, scope)
    a, b = metrics.performance(now), metrics.performance(before)
    return Built({
        "completed": compare(a.completed, b.completed),
        "on_time_rate": compare(a.on_time_rate, b.on_time_rate),
        "median_cycle_hours": compare(a.median_cycle_hours, b.median_cycle_hours),
        "by_priority": {
            p: sum(1 for c in now if c.priority == p) for p in ("p1", "p2", "p3", "p4")
        },
    })


async def next_month_section(db: AsyncSession, client_id: UUID, period: Period) -> Built:
    """The approved strategy for the month after the report, else the newest draft."""
    month = (period.end + timedelta(days=1)).strftime("%Y-%m")
    strategies = list(
        await db.scalars(
            select(Strategy)
            .where(
                Strategy.client_id == client_id,
                Strategy.month == month,
                Strategy.status.in_(("approved", "draft")),
            )
            .order_by(Strategy.created_at.desc())
        )
    )
    strategy = next((s for s in strategies if s.status == "approved"), None) or (
        strategies[0] if strategies else None
    )
    if strategy is None:
        return Built(None, [f"No strategy for {month}: the next month section is omitted."])
    items = await db.scalars(
        select(CalendarItem)
        .where(CalendarItem.strategy_id == strategy.id)
        .order_by(CalendarItem.publish_date, CalendarItem.position)
        .limit(UPCOMING_ITEMS)
    )
    plan = strategy.plan or {}
    return Built({
        "month": month,
        "strategy_status": strategy.status,
        "summary": plan.get("summary", ""),
        "objectives": [o.get("title", "") for o in plan.get("objectives", [])],
        "upcoming_calendar_items": [
            {"date": i.publish_date.isoformat(), "channel": i.channel, "topic": i.topic}
            for i in items
        ],
    }, [] if strategy.status == "approved" else [f"The {month} strategy is still a draft."])
