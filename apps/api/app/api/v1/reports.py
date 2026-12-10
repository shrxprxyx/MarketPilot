"""Monthly reports (FR-REP-01, SRS §8). Admins and managers generate and delete; every role
reads. A report is built by a background job: `202` with a job id and the report's id, progress
over the job's SSE stream, and the snapshot on `GET /reports/{id}` once it is ready. Building
needs no model, so there is no usage row and no cost."""

import hashlib
import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.auth.dependencies import CurrentUser, get_current_user, require_role
from app.config import settings
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.pagination import decode_cursor, encode_cursor
from app.core.rate_limit import rate_limit
from app.core.request import client_ip
from app.db.rls import set_rls_context
from app.db.session import get_db
from app.jobs.progress import update_job
from app.jobs.service import create_job, replay_or_none, validate_idempotency_key
from app.models.client import Client
from app.models.report import Report
from app.reports.compare import is_future, month_bounds
from app.reports.queue import enqueue_report
from app.reports.runner import REPORT_JOB
from app.reports.share import new_token
from app.reports.snapshot import SECTION_NAMES

logger = logging.getLogger(__name__)
router = APIRouter(tags=["reports"])

DB = Annotated[AsyncSession, Depends(get_db)]
READER = Depends(get_current_user)
WRITER = require_role("admin", "manager")


class ReportIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    sections: list[str] = Field(default_factory=lambda: list(SECTION_NAMES), min_length=1)

    @field_validator("sections")
    @classmethod
    def _known(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - set(SECTION_NAMES))
        if unknown:
            raise ValueError(f"Unknown section: {', '.join(unknown)}.")
        return [n for n in SECTION_NAMES if n in value]  # snapshot order, no repeats


class ReportStartedOut(BaseModel):
    job_id: UUID
    report_id: UUID


class ReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    client_id: UUID
    period_start: str
    period_end: str
    status: str
    sections: list[str]
    job_id: UUID | None
    created_by: UUID | None
    created_at: datetime

    @field_validator("period_start", "period_end", mode="before")
    @classmethod
    def _iso(cls, value: Any) -> Any:
        return value.isoformat() if hasattr(value, "isoformat") else value


class ReportDetailOut(ReportOut):
    data: dict[str, Any]
    insights: dict[str, Any] | None
    pdf_size: int | None
    share_expires_at: datetime | None


class ShareIn(BaseModel):
    expires_in_days: int = Field(default=14, ge=1, le=90)


class ShareOut(BaseModel):
    url: str  # shown once: only a hash of the token is stored
    expires_at: datetime


class ReportListOut(BaseModel):
    items: list[ReportOut]
    next_cursor: str | None


async def _client_or_404(db: AsyncSession, current: CurrentUser, client_id: UUID) -> Client:
    client = await db.scalar(
        select(Client).where(Client.id == client_id, Client.tenant_id == current.tenant_id)
    )
    if client is None:
        raise ProblemException(404, "Not Found", "Client not found.")
    return client


async def _report_or_404(db: AsyncSession, current: CurrentUser, report_id: UUID) -> Report:
    report = await db.scalar(
        select(Report).where(Report.id == report_id, Report.tenant_id == current.tenant_id)
    )
    if report is None:
        raise ProblemException(404, "Not Found", "Report not found.")
    return report


@router.post(
    "/clients/{client_id}/reports",
    response_model=ReportStartedOut,
    status_code=202,
    dependencies=[rate_limit("reports.generate", user=10, tenant=30)],
)
async def create_report(
    client_id: UUID,
    body: ReportIn,
    request: Request,
    current: Annotated[CurrentUser, WRITER],
    db: DB,
) -> ReportStartedOut:
    """Queue a report for a month that has begun. Regenerating a month makes a new report and
    leaves the old one. With an `Idempotency-Key` header a retry returns the first job."""
    client = await _client_or_404(db, current, client_id)
    if client.status == "archived":
        raise ProblemException(409, "Conflict", "Restore this client before generating.")
    start, end = month_bounds(body.month)
    if is_future(start, datetime.now(UTC).date()):
        raise ProblemException(422, "Unprocessable Entity", "That month has not begun yet.")
    key = validate_idempotency_key(request.headers.get("Idempotency-Key"))
    request_hash = hashlib.sha256(
        f"report|{client_id}|{body.month}|{','.join(body.sections)}".encode()
    ).hexdigest()
    replay = await replay_or_none(
        db, current.tenant_id, key, job_type=REPORT_JOB, request_hash=request_hash
    )
    if replay is not None:
        return ReportStartedOut(job_id=replay.id, report_id=UUID(replay.payload["report_id"]))

    report = Report(
        tenant_id=current.tenant_id, client_id=client_id, period_start=start, period_end=end,
        sections=body.sections, created_by=current.user.id,
    )
    db.add(report)
    await db.flush()
    job = await create_job(
        db,
        tenant_id=current.tenant_id,
        job_type=REPORT_JOB,
        created_by=current.user.id,
        payload={
            "client_id": str(client_id), "report_id": str(report.id),
            "request_hash": request_hash,
        },
        idempotency_key=key,
    )
    report.job_id = job.id
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="report.generated",
        entity="report",
        entity_id=report.id,
        meta={"client_id": str(client_id), "month": body.month, "sections": body.sections,
              "job_id": str(job.id)},
        ip=client_ip(request),
    )
    await db.commit()
    out = ReportStartedOut(job_id=job.id, report_id=report.id)
    try:
        enqueue_report(current.tenant_id, job.id)
    except Exception:
        logger.exception("Could not queue the report")
        # A broken queue must not turn a saved job into a 500; the job shows as failed.
        await update_job(
            db, current.tenant_id, job.id, status="failed",
            error="The report queue is unavailable. Try again.",
            message="Could not start the report",
        )
        await set_rls_context(db, tenant_id=current.tenant_id)  # the commit ended the transaction
        failed = await db.scalar(select(Report).where(Report.id == out.report_id))
        if failed is not None:
            failed.status = "failed"
            await db.commit()
    return out


@router.get("/clients/{client_id}/reports", response_model=ReportListOut)
async def list_reports(
    client_id: UUID,
    current: Annotated[CurrentUser, READER],
    db: DB,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
) -> ReportListOut:
    """Newest first, without the snapshots: open one to read it."""
    await _client_or_404(db, current, client_id)
    stmt = (
        select(Report)
        .where(Report.client_id == client_id, Report.tenant_id == current.tenant_id)
        .order_by(Report.created_at.desc(), Report.id.desc())
        .limit(limit + 1)
    )
    if cursor:
        try:
            created_at, last_id = decode_cursor(cursor)
        except ValueError as exc:
            raise ProblemException(400, "Bad Request", "Invalid cursor.") from exc
        stmt = stmt.where(tuple_(Report.created_at, Report.id) < (created_at, last_id))
    rows = list(await db.scalars(stmt))
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
    return ReportListOut(items=[ReportOut.model_validate(r) for r in page], next_cursor=next_cursor)


@router.get("/reports/{report_id}", response_model=ReportDetailOut)
async def get_report(
    report_id: UUID, current: Annotated[CurrentUser, READER], db: DB
) -> ReportDetailOut:
    return ReportDetailOut.model_validate(await _report_or_404(db, current, report_id))


@router.get("/reports/{report_id}/pdf")
async def download_report_pdf(
    report_id: UUID, current: Annotated[CurrentUser, READER], db: DB
) -> Response:
    # The PDF is deferred (up to 5 MB), so only this route asks for it.
    report = await db.scalar(
        select(Report)
        .options(undefer(Report.pdf))
        .where(Report.id == report_id, Report.tenant_id == current.tenant_id)
    )
    if report is None:
        raise ProblemException(404, "Not Found", "Report not found.")
    if not report.pdf:
        raise ProblemException(404, "Not Found", "This report has no PDF.")
    return Response(
        report.pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="report-{report.period_start:%Y-%m}.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/reports/{report_id}/share", response_model=ShareOut)
async def share_report(
    report_id: UUID,
    request: Request,
    current: Annotated[CurrentUser, WRITER],
    db: DB,
    body: ShareIn | None = None,
) -> ShareOut:
    days = (body or ShareIn()).expires_in_days
    report = await _report_or_404(db, current, report_id)
    if report.status != "ready":
        raise ProblemException(409, "Conflict", "Only a finished report can be shared.")
    token, token_hash = new_token()  # a second call replaces the first link
    report.share_token_hash = token_hash
    report.share_expires_at = datetime.now(UTC) + timedelta(days=days)
    report.shared_by = current.user.id
    out = ShareOut(
        url=f"{settings.web_base_url.rstrip('/')}/r/{token}", expires_at=report.share_expires_at
    )
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="report.shared",
        entity="report",
        entity_id=report.id,
        meta={"expires_in_days": days},  # never the token
        ip=client_ip(request),
    )
    await db.commit()
    return out


@router.delete("/reports/{report_id}/share", status_code=204)
async def revoke_report_share(
    report_id: UUID, request: Request, current: Annotated[CurrentUser, WRITER], db: DB
) -> Response:
    report = await _report_or_404(db, current, report_id)
    if report.share_token_hash is not None:
        report.share_token_hash = report.share_expires_at = None
        log_audit(
            db,
            tenant_id=current.tenant_id,
            actor_id=current.user.id,
            action="report.share_revoked",
            entity="report",
            entity_id=report.id,
            meta={},
            ip=client_ip(request),
        )
    await db.commit()
    return Response(status_code=204)


@router.delete("/reports/{report_id}", status_code=204)
async def delete_report(
    report_id: UUID, request: Request, current: Annotated[CurrentUser, WRITER], db: DB
) -> Response:
    report = await _report_or_404(db, current, report_id)
    log_audit(
        db,
        tenant_id=current.tenant_id,
        actor_id=current.user.id,
        action="report.deleted",
        entity="report",
        entity_id=report.id,
        meta={"client_id": str(report.client_id), "period_start": report.period_start.isoformat()},
        ip=client_ip(request),
    )
    await db.delete(report)
    await db.commit()
    return Response(status_code=204)
