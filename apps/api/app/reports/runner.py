"""Builds one monthly report as a background job (FR-REP-01, SRS §3.5): reports progress to the
job row so the page can follow it over SSE, stops at the next checkpoint when the job is
cancelled, and stores the snapshot only when every section finished. A report that failed or
was cancelled keeps no body, so nothing half-built is ever shown."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.rls import set_rls_context
from app.jobs.progress import is_cancelled, update_job
from app.models.client import Client
from app.models.job import Job
from app.models.report import Report
from app.models.tenant import Tenant
from app.reports.insights import generate_report_insights
from app.reports.logo import fetch_logo
from app.reports.pdf import Branding, build_pdf
from app.reports.sections import Period
from app.reports.snapshot import build_snapshot

logger = logging.getLogger(__name__)

REPORT_JOB = "report"
INSIGHTS_UNAVAILABLE = "AI insights are unavailable, so this report shows the plain summary only."
PDF_UNAVAILABLE = "The PDF could not be made for this report."


class _Cancelled(Exception):
    pass


async def _close(db: AsyncSession, tenant_id: UUID, report_id: UUID, status: str) -> None:
    """Ends a report that will not be built: failed, with no body."""
    await db.rollback()
    await set_rls_context(db, tenant_id=tenant_id)
    report = await db.scalar(select(Report).where(Report.id == report_id))
    if report is not None:
        report.status, report.data = status, {}
        await db.commit()


async def run_report_job(db: AsyncSession, tenant_id: UUID, job_id: UUID) -> None:
    await set_rls_context(db, tenant_id=tenant_id)
    job = await db.scalar(select(Job).where(Job.id == job_id, Job.tenant_id == tenant_id))
    if job is None:
        return
    payload: dict[str, Any] = dict(job.payload)
    report_id = UUID(payload["report_id"])
    if job.status != "queued":  # cancelled before it started, or redelivered
        if job.status == "cancelled":
            await _close(db, tenant_id, report_id, "failed")
        return
    report = await db.scalar(select(Report).where(Report.id == report_id))
    client = None
    if report is not None:
        client = await db.scalar(select(Client).where(Client.id == report.client_id))
        created_by, client_id = report.created_by, report.client_id  # read before the commits
    if report is None or client is None:
        await update_job(
            db, tenant_id, job_id, status="failed", error="The client no longer exists.",
            message="Report failed",
        )
        return

    await update_job(db, tenant_id, job_id, status="running", progress=1, message="Starting")
    await set_rls_context(db, tenant_id=tenant_id)  # the commit ended the transaction
    report.status = "building"
    await db.commit()

    async def step(percent: int, message: str) -> None:
        await db.commit()
        if await is_cancelled(db, tenant_id, job_id):
            raise _Cancelled
        await update_job(db, tenant_id, job_id, progress=percent, message=message)
        await set_rls_context(db, tenant_id=tenant_id)

    try:
        await set_rls_context(db, tenant_id=tenant_id)
        now = datetime.now(UTC)
        snapshot = await build_snapshot(
            db, tenant_id=tenant_id, client=client,
            period=Period.for_month(report.period_start.strftime("%Y-%m")),
            selected=list(report.sections), today=now.date(), now=now, step=step,
        )
        await step(92, "Writing insights")
        insights = None
        try:
            insights = await generate_report_insights(
                db, tenant_id=tenant_id, user_id=created_by, client_id=client_id,
                snapshot=snapshot,
            )
        except Exception:  # the model is an add-on (R-05): the report is still worth having
            logger.exception("Report insights failed", extra={"report_id": str(report_id)})
            await db.rollback()
            await set_rls_context(db, tenant_id=tenant_id)
            snapshot["warnings"].append(INSIGHTS_UNAVAILABLE)
        await step(96, "Making the PDF")
        tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one()
        name, color, footer, logo_url = (
            tenant.name, tenant.primary_color, tenant.report_footer, tenant.logo_url,
        )
        logo, logo_warning = await fetch_logo(logo_url)
        if logo_warning:
            snapshot["warnings"].append(logo_warning)
        pdf = None
        try:  # last, so it holds the final warnings; the PDF is an add-on like the insights
            pdf = await asyncio.to_thread(
                build_pdf, snapshot, insights, Branding(name, color, footer, logo)
            )
        except Exception:
            logger.exception("Report PDF failed", extra={"report_id": str(report_id)})
            snapshot["warnings"].append(PDF_UNAVAILABLE)
        await set_rls_context(db, tenant_id=tenant_id)
        report = await db.scalar(select(Report).where(Report.id == report_id))
        if report is None:  # deleted while it was being built
            return
        report.data, report.insights, report.status = snapshot, insights, "ready"
        report.pdf, report.pdf_size = pdf, len(pdf) if pdf else None
        await db.commit()
    except _Cancelled:
        await _close(db, tenant_id, report_id, "failed")  # the job row already says cancelled
        return
    except Exception:
        logger.exception("Report build failed", extra={"report_id": str(report_id)})
        await _close(db, tenant_id, report_id, "failed")
        await update_job(
            db, tenant_id, job_id, status="failed",
            error="The report failed unexpectedly. Try again.", message="Report failed",
        )
        return

    await update_job(
        db, tenant_id, job_id, status="succeeded", message="Report ready",
        result_ref={"report_id": str(report_id)},
    )
