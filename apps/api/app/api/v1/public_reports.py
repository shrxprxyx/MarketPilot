"""The public report link (FR-REP-05, SRS §8 and §11). No login: the token in the address is the
only credential. It is hashed and set as the one RLS variable this route uses, so the database can
show it exactly one report and nothing else, and refuses every write. An unknown, expired or
revoked link gets the same 404, so the route cannot be used to test which tokens existed. Nothing
here is cached or indexed, and the response carries no usage, cost, member or other-report data."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.errors import ProblemException
from app.core.rate_limit import ip_rate_limit
from app.db.rls import set_rls_context
from app.db.session import get_db
from app.models.report import Report
from app.models.tenant import Tenant
from app.reports.share import hash_token, is_live, public_data, public_insights

router = APIRouter(prefix="/public", tags=["public"])

DB = Annotated[AsyncSession, Depends(get_db)]
PRIVATE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}


class BrandingOut(BaseModel):
    name: str
    logo_url: str | None
    primary_color: str | None
    report_footer: str | None


class PublicReportOut(BaseModel):
    period_start: str
    period_end: str
    data: dict[str, Any]
    insights: dict[str, Any] | None
    branding: BrandingOut


async def _live_report(db: AsyncSession, token: str, *, with_pdf: bool = False) -> Report:
    token_hash = hash_token(token)
    await set_rls_context(db, report_token_hash=token_hash)
    query = select(Report).where(Report.share_token_hash == token_hash)
    report = await db.scalar(query.options(undefer(Report.pdf)) if with_pdf else query)
    if report is None or not is_live(report, datetime.now(UTC)):
        raise ProblemException(404, "Not Found", "This link is not valid.", headers=PRIVATE)
    return report


@router.get(
    "/reports/{token}",
    response_model=PublicReportOut,
    dependencies=[ip_rate_limit("reports.public", limit=30)],
)
async def public_report(token: str, response: Response, db: DB) -> PublicReportOut:
    report = await _live_report(db, token)
    tenant = (await db.execute(select(Tenant).where(Tenant.id == report.tenant_id))).scalar_one()
    response.headers.update(PRIVATE)
    return PublicReportOut(
        period_start=report.period_start.isoformat(),
        period_end=report.period_end.isoformat(),
        data=public_data(report.data),
        insights=public_insights(report.insights),
        branding=BrandingOut(
            name=tenant.name,
            logo_url=tenant.logo_url,
            primary_color=tenant.primary_color,
            report_footer=tenant.report_footer,
        ),
    )


@router.get(
    "/reports/{token}/pdf", dependencies=[ip_rate_limit("reports.public_pdf", limit=10)]
)
async def public_report_pdf(token: str, db: DB) -> Response:
    report = await _live_report(db, token, with_pdf=True)
    if not report.pdf:
        raise ProblemException(404, "Not Found", "This report has no PDF.", headers=PRIVATE)
    return Response(
        report.pdf,
        media_type="application/pdf",
        headers={
            **PRIVATE,
            "Content-Disposition": f'attachment; filename="report-{report.period_start:%Y-%m}.pdf"',
            "X-Content-Type-Options": "nosniff",
        },
    )
