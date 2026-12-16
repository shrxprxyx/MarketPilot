# ruff: noqa: E501
"""Phase 6 part 2: the artifacts the app normally makes with a model call, written as fixed
sample data so the demo needs no model key. Called by seed_demo.py after the board is seeded.

These rows are inserted directly (there is no endpoint that accepts a finished strategy), inside
the agency's own RLS context, using the same models the app uses."""

import asyncio
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

import app.db.base_imports  # noqa: E402, F401 - registers every model
import app.db.engine as db_engine  # noqa: E402
from app.db.rls import set_rls_context  # noqa: E402
from app.models.audit import Audit, AuditFinding
from app.models.calendar_item import CalendarItem  # noqa: E402
from app.models.content import ContentPiece, ContentVariation
from app.models.document import Document, DocumentChunk  # noqa: E402
from app.models.strategy import Strategy  # noqa: E402
from app.models.strategy_task import StrategyTask
from app.models.usage_log import UsageLog  # noqa: E402

PLAN: dict[str, Any] = {
    "summary": (
        "Grow subscription sign-ups by turning Juniper's sourcing stories into a weekly rhythm: "
        "one search-focused blog post, two Instagram posts and one newsletter every week."
    ),
    "objectives": [
        {
            "title": "Grow online subscriptions",
            "kpis": [
                {"name": "New subscriptions", "target": "40 in the month"},
                {"name": "Newsletter sign-ups", "target": "250 in the month"},
            ],
        },
        {
            "title": "Rank for single origin coffee",
            "kpis": [{"name": "Pages in the top 20 for the target keyword", "target": "3"}],
        },
    ],
    "channels": [
        {"name": "Blog", "rationale": "Brewing guides capture search traffic that converts."},
        {
            "name": "Instagram",
            "rationale": "Roast-day photos fit the brand and drive repeat visits.",
        },
        {"name": "Email", "rationale": "Subscribers are the highest-value audience."},
    ],
    "risks": [
        {
            "risk": "Harvest delays change the lots on offer",
            "mitigation": "Keep two backup lots and plan posts around the origin, not the lot.",
        }
    ],
}

# (title, description, priority, effort hours, role, due in days, depends on positions)
TASKS: list[tuple[str, str, str, float, str, int, list[int]]] = [
    (
        "Audit product page titles",
        "List pages missing origin or roast level.",
        "p1",
        2,
        "member",
        3,
        [],
    ),
    (
        "Write the brewing guide post",
        "1,200 words on pour over, one tip per section.",
        "p1",
        5,
        "member",
        8,
        [0],
    ),
    (
        "Photograph this week's roast",
        "Six frames for the feed and the newsletter.",
        "p2",
        3,
        "member",
        5,
        [],
    ),
    (
        "Set up the weekly newsletter template",
        "Header, lot of the week, one call to action.",
        "p2",
        2.5,
        "manager",
        4,
        [],
    ),
    (
        "Review drafts against the brand profile",
        "Check tone and banned terms before publishing.",
        "p3",
        1.5,
        "manager",
        12,
        [1, 3],
    ),
    (
        "Report subscription results",
        "Pull sign-ups and sessions for the month-end report.",
        "p3",
        2,
        "manager",
        28,
        [4],
    ),
]

# (day, channel, format, topic, keyword, call to action, funnel stage)
CALENDAR: list[tuple[int, str, str, str, str, str, str]] = [
    (
        2,
        "email",
        "newsletter",
        "Meet this month's lot",
        "single origin coffee",
        "Order the lot",
        "consideration",
    ),
    (
        4,
        "instagram",
        "photo post",
        "Roast day behind the scenes",
        "fresh roasted coffee",
        "Visit the shop",
        "awareness",
    ),
    (
        7,
        "blog",
        "how-to guide",
        "How to brew a better pour over",
        "pour over coffee",
        "Start a subscription",
        "consideration",
    ),
    (
        9,
        "email",
        "newsletter",
        "Three ways to taste the difference",
        "single origin coffee",
        "Order the lot",
        "consideration",
    ),
    (
        11,
        "instagram",
        "carousel",
        "From farm to cup: Huila",
        "single origin coffee",
        "Read the story",
        "awareness",
    ),
    (
        14,
        "linkedin",
        "article",
        "Why we pay farms before harvest",
        "ethical coffee sourcing",
        "Read more",
        "awareness",
    ),
    (
        16,
        "email",
        "newsletter",
        "Subscriber-only brewing tips",
        "coffee subscription",
        "Manage your plan",
        "retention",
    ),
    (
        18,
        "blog",
        "listicle",
        "Five beans to try this season",
        "best coffee beans",
        "Shop the range",
        "conversion",
    ),
    (
        21,
        "instagram",
        "reel",
        "Grind size in 30 seconds",
        "coffee grind size",
        "Save for later",
        "awareness",
    ),
    (
        25,
        "email",
        "newsletter",
        "Last call for this month's lot",
        "coffee subscription",
        "Subscribe today",
        "conversion",
    ),
]

BLOG_BODY = """## Why pour over rewards patience

Pour over lets you taste what a single origin coffee is really doing. Juniper's Huila lot gives red apple and brown sugar when the water is just off the boil.

## What you need

- 18 g of fresh roasted coffee, ground medium
- 300 g of water at 94 degrees
- A scale and a gooseneck kettle

## Brew it

1. Wet the filter and the grounds, then wait 30 seconds.
2. Pour in slow circles up to 300 g.
3. Aim to finish in about three minutes. Too fast, grind finer.

## Make it a habit

Fresh roasted beans make the biggest difference. A Juniper subscription ships on the day we roast.
"""
BLOG_ALT = "Pour over is the simplest way to taste a single origin coffee. Here is the recipe we use at Juniper, step by step, with one tip for every stage."
SOCIAL_BODY = "Roast day at Juniper. Today: the Huila lot, red apple and brown sugar. Shipped fresh on Wednesday. #singleorigin #freshroasted"


# (code, category, severity, title, detail, recommendation, metric)
FINDINGS: list[tuple[str, str, str, str, str, str, dict[str, Any]]] = [
    (
        "broken_internal_link",
        "links",
        "high",
        "3 internal links return 404",
        "The pages /blog/old-roast-guide, /shop/archive and /about-us/team no longer exist.",
        "Redirect each address to its replacement or remove the links.",
        {"count": 3},
    ),
    (
        "title_missing",
        "on_page",
        "high",
        "2 pages have no title",
        "The cart and the gift card page have no <title> element.",
        "Add a unique title of 50 to 60 characters to each page.",
        {"count": 2},
    ),
    (
        "meta_description_missing",
        "on_page",
        "medium",
        "9 pages have no meta description",
        "Search results will show whatever text the engine picks.",
        "Write a 140 to 160 character description for each page.",
        {"count": 9},
    ),
    (
        "image_alt_missing",
        "on_page",
        "medium",
        "14 images have no alt text",
        "Most are product photos on the shop page.",
        "Describe each product photo in a short phrase.",
        {"count": 14},
    ),
    (
        "sitemap_missing",
        "technical",
        "medium",
        "No sitemap found",
        "Neither /sitemap.xml nor robots.txt points to one.",
        "Publish a sitemap and reference it in robots.txt.",
        {},
    ),
    (
        "page_too_large",
        "mobile",
        "low",
        "The home page is 3.2 MB",
        "The hero image is not compressed.",
        "Serve the hero image as WebP at a smaller size.",
        {"bytes": 3355443},
    ),
]


# (task type, tokens in, tokens out, cost in USD, latency in ms): what the sample pieces "cost"
USAGE = [
    ("strategy", 5200, 1800, "0.041000", 14800),
    ("content", 3100, 1500, "0.028000", 9600),
    ("content", 900, 200, "0.004000", 2100),
    ("analysis", 2400, 600, "0.012000", 5200),
]


async def _snapshot(db: Any, client_id: UUID) -> list[dict[str, str]]:
    """The first chunk of each indexed document, in the shape strategies and content store."""
    rows = await db.execute(
        select(DocumentChunk, Document)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(DocumentChunk.client_id == client_id, DocumentChunk.chunk_index == 0)
        .order_by(Document.title)
    )
    return [
        {
            "chunk_id": str(chunk.id),
            "document_id": str(doc.id),
            "document_title": doc.title,
            "source_type": doc.source_type,
            "excerpt": chunk.text[:240],
        }
        for chunk, doc in rows.all()
    ]


async def seed_generated(
    tenant_id: UUID, client_id: UUID, admin_id: UUID, manager_id: UUID | None, today: date
) -> None:
    month = today.strftime("%Y-%m")
    first = today.replace(day=1)
    async with db_engine.AsyncSessionLocal() as db, db.begin():
        await set_rls_context(db, tenant_id=tenant_id, user_id=admin_id)
        existing = await db.scalar(
            select(func.count()).select_from(Strategy).where(Strategy.client_id == client_id)
        )
        if existing:
            return
        common = {"tenant_id": tenant_id, "client_id": client_id}
        sources = await _snapshot(db, client_id)
        now = datetime.now(UTC)
        audit = Audit(
            **common, type="website", url="https://juniper-coffee.example.com", status="succeeded",
            score=71, created_by=admin_id, started_at=now - timedelta(minutes=2), finished_at=now,
            summary={
                "categories": {"technical": 80, "on_page": 58, "links": 70, "mobile": 88},
                "severity_counts": {"high": 2, "medium": 3, "low": 1},
                "pages_crawled": 38, "external_links_checked": 21, "truncated": False,
                "skipped_by_robots": 0, "robots_present": True, "sitemap_present": False,
                "sitemap_urls": [], "pagespeed": {"status": "skipped"},
            },
            raw={"pages": []},
        )  # fmt: skip
        earlier = now - timedelta(days=35)  # last month's audit, so the report has a trend
        db.add(Audit(
            **common, type="website", url="https://juniper-coffee.example.com", status="succeeded",
            score=64, created_by=admin_id, started_at=earlier - timedelta(minutes=2),
            finished_at=earlier, summary={"categories": {}, "severity_counts": {}}, raw={"pages": []},
        ))  # fmt: skip
        db.add(audit)
        await db.flush()
        for code, category, severity, title, detail, fix, metric in FINDINGS:
            db.add(AuditFinding(
                tenant_id=tenant_id, audit_id=audit.id, code=code, category=category,
                severity=severity, title=title, detail=detail, recommendation=fix, metric=metric,
            ))  # fmt: skip
        strategy = Strategy(
            **common, month=month, version=1, status="draft", plan=PLAN,
            provider="sample", model_used="sample-data", sources=sources, warnings=[],
            tokens_in=5200, tokens_out=1800, cost_usd="0.041", created_by=admin_id,
        )  # fmt: skip
        db.add(strategy)
        await db.flush()
        for position, (title, text, prio, hours, role, due, deps) in enumerate(TASKS):
            db.add(StrategyTask(
                **common, strategy_id=strategy.id, position=position, title=title,
                description=text, priority=prio, effort_hours=hours, suggested_role=role,
                due_date=first + timedelta(days=due), depends_on=deps,
            ))  # fmt: skip
        items = []
        for position, (day, channel, fmt, topic, keyword, cta, stage) in enumerate(CALENDAR):
            item = CalendarItem(
                **common, strategy_id=strategy.id, position=position,
                publish_date=first + timedelta(days=day - 1), channel=channel, format=fmt,
                topic=topic, target_keyword=keyword, call_to_action=cta, funnel_stage=stage,
            )  # fmt: skip
            db.add(item)
            items.append(item)
        await db.flush()
        for task_type, tin, tout, cost, ms in USAGE:
            db.add(UsageLog(
                tenant_id=tenant_id, client_id=client_id, provider="sample", task_type=task_type,
                model="sample-data", tokens_in=tin, tokens_out=tout, cost_usd=cost,
                latency_ms=ms, created_by=admin_id,
            ))  # fmt: skip
        blog = ContentPiece(
            **common, strategy_id=strategy.id, calendar_item_id=items[2].id, type="blog",
            title="How to brew a better pour over", status="approved",
            target_keyword="pour over coffee", seo_score=82, voice_score=88,
            outline={"title": "How to brew a better pour over", "sections": [
                {"heading": "Why pour over rewards patience", "points": ["Taste the origin"]},
                {"heading": "What you need", "points": ["Beans", "Water", "Scale"]},
                {"heading": "Brew it", "points": ["Bloom", "Pour", "Time it"]},
                {"heading": "Make it a habit", "points": ["Fresh roasted", "Subscription"]},
            ]},
            approved_by=manager_id or admin_id, sources=sources, provider="sample",
            model_used="sample-data", tokens_in=3100, tokens_out=1500, cost_usd="0.028", created_by=admin_id,
        )  # fmt: skip
        social = ContentPiece(
            **common, strategy_id=strategy.id, calendar_item_id=items[1].id, type="social",
            platform="instagram", title="Roast day at Juniper", status="draft",
            target_keyword="fresh roasted coffee", seo_score=74, voice_score=91, sources=sources,
            provider="sample", model_used="sample-data", tokens_in=900, tokens_out=200,
            cost_usd="0.004",
            created_by=admin_id,
        )  # fmt: skip
        older = ContentPiece(
            **common, strategy_id=strategy.id, type="social", platform="instagram",
            title="Cold brew season is here", status="published", target_keyword="cold brew coffee",
            seo_score=69, voice_score=86, sources=sources, provider="sample",
            model_used="sample-data", tokens_in=900, tokens_out=200, cost_usd="0.004",
            created_by=admin_id, created_at=now - timedelta(days=35),
            approved_at=now - timedelta(days=34), published_at=now - timedelta(days=33),
        )  # fmt: skip
        db.add_all([blog, social, older])
        await db.flush()
        t = tenant_id
        db.add_all([
            ContentVariation(tenant_id=t, content_piece_id=blog.id, label="A", body=BLOG_BODY,
                meta={"meta_description": "Brew a better pour over with a simple recipe and one tip per step.", "angle": "Step by step"},
                is_selected=True),
            ContentVariation(tenant_id=t, content_piece_id=blog.id, label="B", body=BLOG_ALT,
                meta={"meta_description": "The Juniper pour over recipe, step by step.", "angle": "Short intro"}),
            ContentVariation(tenant_id=t, content_piece_id=social.id, label="A", body=SOCIAL_BODY,
                meta={"hashtags": ["#singleorigin", "#freshroasted"]}, is_selected=True),
        ])  # fmt: skip
    print(
        f"added strategy {month} v1 with an audit, {len(TASKS)} tasks, {len(CALENDAR)} calendar items, 3 content pieces, {len(sources)} sources, {len(USAGE)} usage rows"
    )


def run(tenant_id: str, client_id: str, admin_id: str, manager_id: str | None) -> None:
    async def go() -> None:
        try:
            await seed_generated(
                UUID(tenant_id), UUID(client_id), UUID(admin_id),
                UUID(manager_id) if manager_id else None, date.today(),
            )  # fmt: skip
        finally:
            await db_engine.engine.dispose()

    asyncio.run(go())
