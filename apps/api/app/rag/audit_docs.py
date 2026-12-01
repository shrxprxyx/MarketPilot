"""The client's audit results as one auto-managed knowledge document (FR-AUD-14), so strategies
and content are grounded in them. It is rebuilt from the current data every time an audit, a
competitor analysis, a social import or an AI insight completes."""
import logging
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.competitors.analysis import brief
from app.competitors.service import GapNotReady, analysed_competitors, latest_audit, load_gap
from app.db.rls import set_rls_context
from app.models.audit import AuditFinding
from app.models.google import GoogleLink
from app.models.insight import AiInsight
from app.models.social import SocialAccount
from app.rag.auto_docs import AUDIT_SUMMARY_TYPE, sync_auto_document
from app.rag.queue import enqueue_ingest
from app.social.service import load_metrics

logger = logging.getLogger(__name__)
TITLE = "Audit summary"
TOP_ISSUES = 10
GOOGLE_ROWS = 5
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _pct(value: Any) -> str:
    return "n/a" if value is None else f"{value}%"


async def _website_section(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> str:
    audit = await latest_audit(db, tenant_id, client_id)
    if audit is None:
        return ""
    summary = audit.summary or {}
    when = audit.finished_at.date().isoformat() if audit.finished_at else "undated"
    lines = [f"Website audit of {audit.url} ({when}): score {audit.score}/100."]
    if summary.get("categories"):
        lines.append(
            "Category scores: "
            + ", ".join(
                f"{k.replace('_', '-')} {v}" for k, v in sorted(summary["categories"].items())
            )
            + "."
        )
    if summary.get("severity_counts"):
        counts = summary["severity_counts"]
        lines.append(
            "Issues: "
            + ", ".join(f"{counts[s]} {s}" for s in SEVERITY_ORDER if counts.get(s))
            + f". {summary.get('pages_crawled', 0)} pages crawled."
        )
    home = audit.url.rstrip("/")
    speed = [
        r for r in (summary.get("pagespeed") or {}).get("results", [])
        if r.get("score") is not None and r["url"].rstrip("/") == home
    ]
    if speed:
        scores = ", ".join(f"{r['strategy']} {r['score']}/100" for r in speed)
        lines.append(f"Home page speed: {scores}.")

    # Grouped by rule in the database, so the counts are exact however many findings there are.
    rank = case(SEVERITY_ORDER, value=AuditFinding.severity, else_=9)
    worst = func.min(rank)
    rows = await db.execute(
        select(
            AuditFinding.code, worst, func.count(), func.min(AuditFinding.title),
            func.min(AuditFinding.recommendation),
        )
        .where(AuditFinding.audit_id == audit.id, AuditFinding.tenant_id == tenant_id)
        .group_by(AuditFinding.code)
        .order_by(worst, AuditFinding.code)
        .limit(TOP_ISSUES)
    )
    severities = sorted(SEVERITY_ORDER, key=SEVERITY_ORDER.__getitem__)
    issues = []
    for _code, level, count, title, recommendation in rows.all():
        where = f" ({count} pages)" if count > 1 else ""
        issues.append(f"- [{severities[level]}] {title}{where}. Fix: {recommendation}")
    if issues:
        lines.append("Top issues:\n" + "\n".join(issues))
    return "\n".join(lines)


async def _google_section(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> str:
    """From the numbers saved at the last successful pull, never a live call to Google."""
    link = await db.scalar(
        select(GoogleLink).where(
            GoogleLink.client_id == client_id, GoogleLink.tenant_id == tenant_id
        )
    )
    if link is None or not link.metrics or link.fetched_at is None:
        return ""
    lines = [f"Google data, last 28 days (saved {link.fetched_at.date().isoformat()}):"]
    ga4, gsc = link.metrics.get("ga4"), link.metrics.get("gsc")
    if ga4:
        t = ga4["totals"]
        parts = [
            f"{t['sessions']:,} sessions, {t['users']:,} users, {t['conversions']:,} conversions"
        ]
        if ga4["channels"]:
            parts.append("channels: " + ", ".join(
                f"{c['channel']} {c['sessions']:,}" for c in ga4["channels"][:GOOGLE_ROWS]))
        if ga4["top_pages"]:
            parts.append("top pages: " + ", ".join(
                f"{p['path']} ({p['views']:,} views)" for p in ga4["top_pages"][:GOOGLE_ROWS]))
        lines.append("- Analytics: " + "; ".join(parts) + ".")
    if gsc:
        t = gsc["totals"]
        parts = [f"{t['clicks']:,} clicks, {t['impressions']:,} impressions, "
                 f"CTR {t['ctr']}%, average position {t['position']}"]
        if gsc["queries"]:
            parts.append("top queries: " + ", ".join(
                f"{q['query']} ({q['clicks']:,} clicks)" for q in gsc["queries"][:GOOGLE_ROWS]))
        if gsc["pages"]:
            parts.append("top pages: " + ", ".join(
                f"{p['page']} ({p['clicks']:,} clicks)" for p in gsc["pages"][:GOOGLE_ROWS]))
        lines.append("- Search Console: " + "; ".join(parts) + ".")
    return "\n".join(lines) if len(lines) > 1 else ""


async def _social_section(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> str:
    accounts = await db.scalars(
        select(SocialAccount)
        .where(SocialAccount.client_id == client_id, SocialAccount.tenant_id == tenant_id)
        .order_by(SocialAccount.platform, SocialAccount.handle)
    )
    lines = []
    for account in accounts:
        m = await load_metrics(db, tenant_id, account)
        if m["posts"] == 0 and m["followers"] is None:
            continue
        parts = [f"{m['posts']} posts imported", f"engagement rate {_pct(m['engagement_rate'])}"]
        if m["cadence"]["per_week"] is not None:
            parts.append(f"{m['cadence']['per_week']} posts per week")
        if m["followers"]:
            f = m["followers"]
            parts.append(f"followers {f['start']} to {f['end']} ({f['growth']:+d})")
        if m["best_days"]:
            parts.append(f"best day {m['best_days'][0]['key']}")
        if m["best_formats"]:
            parts.append(f"best format {m['best_formats'][0]['key']}")
        lines.append(f"- {account.platform} @{account.handle}: " + ", ".join(parts) + ".")
    return "Social media:\n" + "\n".join(lines) if lines else ""


async def _competitor_section(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> str:
    analysed = await analysed_competitors(db, tenant_id, client_id)
    if not analysed:
        return ""
    lines = []
    for name, summary in analysed:
        b = brief(name, summary, terms=6)
        parts = [f"{b['sitemap_urls']} sitemap URLs"]
        if b["changes_per_month"] is not None:
            parts.append(f"{b['changes_per_month']} page changes per month")
        if b["page_speed"]:
            parts.append(
                "home page speed " + ", ".join(f"{k} {v}" for k, v in b["page_speed"].items())
            )
        parts.append("keywords: " + ", ".join(b["keywords"]) if b["keywords"] else "no keywords")
        if b["topics"]:
            parts.append("topics: " + ", ".join(b["topics"]))
        lines.append(f"- {name}: " + "; ".join(parts) + ".")
    text = "Competitors:\n" + "\n".join(lines)
    try:
        gap = (await load_gap(db, tenant_id, client_id)).gap
    except GapNotReady:
        return text
    if gap["shared_keywords"]:
        text += "\nKeywords competitors use that the client's site does not: " + ", ".join(
            g["term"] for g in gap["shared_keywords"]
        ) + "."
    if gap["shared_topics"]:
        text += "\nTopics competitors cover that the client's site does not: " + ", ".join(
            g["term"] for g in gap["shared_topics"]
        ) + "."
    return text


async def _insight_section(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> str:
    rows = (
        await db.scalars(
            select(AiInsight)
            .where(AiInsight.client_id == client_id, AiInsight.tenant_id == tenant_id)
            .order_by(AiInsight.created_at.desc(), AiInsight.id.desc())
        )
    ).all()
    newest: dict[tuple[str, UUID | None], AiInsight] = {}
    for r in rows:
        newest.setdefault((r.kind, r.subject_id), r)
    lines = [f"- {r.kind}: {r.content['summary']}" for r in newest.values()]
    return "AI insights:\n" + "\n".join(lines) if lines else ""


async def audit_sections(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> dict[str, str]:
    """Each source of results as text, named; "" for one the client has no data for."""
    return {
        "Website audit": await _website_section(db, tenant_id, client_id),
        "Google data": await _google_section(db, tenant_id, client_id),
        "Social media": await _social_section(db, tenant_id, client_id),
        "Competitors": await _competitor_section(db, tenant_id, client_id),
        "AI insights": await _insight_section(db, tenant_id, client_id),
    }


async def render_audit_document(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> str:
    """"" when the client has no audit results at all (the document is then removed)."""
    sections = (await audit_sections(db, tenant_id, client_id)).values()
    body = "\n\n".join(s for s in sections if s)
    return f"{TITLE}\n{body}" if body else ""


async def refresh_audit_document(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> None:
    """Rebuilds and re-indexes the client's audit summary. Never raises: a finished audit,
    import or insight must not fail because the index could not be updated; the next
    completion (or a Re-index) retries it."""
    try:
        await set_rls_context(db, tenant_id=tenant_id)
        # One refresh per client at a time, held until the commit below: a second one waits,
        # then reads the newest data and updates the document instead of adding another.
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"audit_summary:{client_id}"},
        )
        doc_id = await sync_auto_document(
            db, tenant_id=tenant_id, client_id=client_id, source_type=AUDIT_SUMMARY_TYPE,
            title=TITLE, text=await render_audit_document(db, tenant_id, client_id),
        )
        await db.commit()
        if doc_id is not None:
            enqueue_ingest(tenant_id, doc_id)
    except Exception:
        logger.exception("Could not update the audit summary document")
        await db.rollback()
