"""Runs one competitor analysis as a background job (FR-AUD-11): a small crawl of the competitor's
site, its page speed, then the deterministic analysis. Progress goes to the job row."""
import logging
from datetime import date, datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.checks import ok_page
from app.audit.crawler import crawl
from app.audit.fetcher import SafeFetcher
from app.audit.pagespeed import collect_pagespeed
from app.competitors.analysis import analyse_site
from app.config import settings
from app.db.rls import set_rls_context
from app.jobs.progress import is_cancelled, job_status, update_job
from app.models.competitor import Competitor, CompetitorAnalysis
from app.rag.audit_docs import refresh_audit_document

logger = logging.getLogger(__name__)
MAX_PAGES = 25  # a competitor's site is sampled, not audited
MAX_DEPTH = 2
CRAWL_SHARE = (5, 80)
PAGESPEED_SHARE = (80, 95)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _set(db: AsyncSession, tenant_id: UUID, analysis_id: UUID, **values: object) -> bool:
    """Returns False when the analysis no longer exists (its competitor was removed meanwhile)."""
    await set_rls_context(db, tenant_id=tenant_id)
    row = await db.scalar(select(CompetitorAnalysis).where(CompetitorAnalysis.id == analysis_id))
    if row is None:
        return False
    for key, value in values.items():
        setattr(row, key, value)
    await db.commit()
    return True


async def run_competitor_analysis(
    db: AsyncSession,
    tenant_id: UUID,
    analysis_id: UUID,
    job_id: UUID,
    *,
    fetcher: SafeFetcher | None = None,
) -> None:
    await set_rls_context(db, tenant_id=tenant_id)
    row = await db.scalar(
        select(CompetitorAnalysis).where(
            CompetitorAnalysis.id == analysis_id, CompetitorAnalysis.tenant_id == tenant_id
        )
    )
    if row is None:
        await update_job(
            db, tenant_id, job_id, status="cancelled",
            message="The competitor was removed before the analysis ran.",
        )
        return
    url = row.url
    client_id = await db.scalar(
        select(Competitor.client_id).where(Competitor.id == row.competitor_id)
    )
    await db.rollback()  # no transaction held open while the site is being crawled

    state = await job_status(db, tenant_id, job_id)
    if state in ("succeeded", "failed"):
        return
    if state == "cancelled":
        await _set(
            db, tenant_id, analysis_id, status="cancelled", finished_at=_now(),
            error="Cancelled before it started.",
        )
        return

    await update_job(db, tenant_id, job_id, status="running", progress=5, message="Starting")
    await _set(db, tenant_id, analysis_id, status="running", started_at=_now())

    async def should_stop() -> bool:
        return await is_cancelled(db, tenant_id, job_id)

    async def crawl_progress(done: int, total: int, message: str) -> None:
        low, high = CRAWL_SHARE
        await update_job(
            db, tenant_id, job_id, progress=low + int((high - low) * done / max(total, 1)),
            message=message,
        )

    async def speed_progress(done: int, total: int) -> None:
        low, high = PAGESPEED_SHARE
        await update_job(
            db, tenant_id, job_id, progress=low + int((high - low) * done / max(total, 1)),
            message="Measuring page speed",
        )

    async def cancelled() -> None:
        await _set(db, tenant_id, analysis_id, status="cancelled", finished_at=_now(),
                   error="Cancelled.")

    own = fetcher is None
    fetcher = fetcher or SafeFetcher()
    try:
        result = await crawl(
            url, fetcher, max_pages=MAX_PAGES, max_depth=MAX_DEPTH,
            on_progress=crawl_progress, should_stop=should_stop,
        )
        if result.cancelled:
            return await cancelled()
        if not any(ok_page(r) for r in result.pages.values()):
            await _set(
                db, tenant_id, analysis_id, status="failed", finished_at=_now(),
                error="Could not read the competitor's website.",
            )
            await update_job(db, tenant_id, job_id, status="failed",
                             error="Could not read the competitor's website.",
                             message="Analysis failed")
            return

        # Home page only: the competitor's other pages are not worth the API quota.
        pagespeed, _ = await collect_pagespeed(
            result, settings.pagespeed_api_key, top_pages=0,
            on_progress=speed_progress, should_stop=should_stop,
        )
        if await should_stop():
            return await cancelled()

        await update_job(db, tenant_id, job_id, progress=97, message="Analysing")
        summary = {**analyse_site(result, date.today()), "pagespeed": pagespeed}
        if not await _set(
            db, tenant_id, analysis_id, status="succeeded", finished_at=_now(), summary=summary
        ):
            return
        await update_job(
            db, tenant_id, job_id, status="succeeded", message="Analysis complete",
            result_ref={"analysis_id": str(analysis_id)},
        )
        if client_id is not None:
            await refresh_audit_document(db, tenant_id, client_id)  # FR-AUD-14
    except Exception:
        logger.exception("Competitor analysis failed", extra={"analysis_id": str(analysis_id)})
        await db.rollback()
        await _set(
            db, tenant_id, analysis_id, status="failed", finished_at=_now(),
            error="The analysis failed unexpectedly. Try running it again.",
        )
        await update_job(db, tenant_id, job_id, status="failed", error="The analysis failed.",
                         message="Analysis failed")
    finally:
        if own:
            await fetcher.aclose()
