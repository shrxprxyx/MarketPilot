"""Competitors and their analyses (FR-AUD-11). Admins and managers change data (§2.2); every role
can read it. The analysis itself runs in the worker and reports through a job."""
import logging
from datetime import datetime
from typing import Annotated, Any
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.clients import _http_url
from app.audit.crawler import normalize
from app.audit.queue import enqueue_competitor_analysis
from app.auth.dependencies import CurrentUser, get_current_user, require_role
from app.competitors.analysis import brief
from app.competitors.service import GapNotReady, load_gap
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.rate_limit import rate_limit
from app.core.request import client_ip
from app.db.rls import set_rls_context
from app.db.session import get_db
from app.insights.service import InsightOut, create_insight, latest_insight
from app.jobs.progress import update_job
from app.jobs.service import create_job
from app.models.client import Client
from app.models.competitor import MAX_COMPETITORS, Competitor, CompetitorAnalysis
from app.models.job import Job

logger = logging.getLogger(__name__)
router = APIRouter(tags=["competitors"])
ANALYSIS_JOB = "competitor.analysis"
ACTIVE = ("queued", "running")

DB = Annotated[AsyncSession, Depends(get_db)]
WRITER = require_role("admin", "manager")


class CompetitorIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=500)

    _check_url = field_validator("url")(_http_url)

    @field_validator("url")
    @classmethod
    def _canonical(cls, v: str) -> str:
        """The address as the crawler reads it, so spellings of one site cannot be added twice."""
        if not urlsplit(v).hostname:
            raise ValueError("Enter a full website address, such as https://competitor.com")
        return normalize(v)


class AnalysisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: str
    summary: dict[str, Any] | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None
    job_id: UUID | None = None


class CompetitorOut(BaseModel):
    id: UUID
    client_id: UUID
    name: str
    url: str
    created_at: datetime
    latest: AnalysisOut | None = None


async def _client_or_404(db: AsyncSession, current: CurrentUser, client_id: UUID) -> Client:
    client = await db.scalar(
        select(Client).where(Client.id == client_id, Client.tenant_id == current.tenant_id)
    )
    if client is None:
        raise ProblemException(404, "Not Found", "Client not found.")
    return client


async def _competitor_or_404(
    db: AsyncSession, current: CurrentUser, competitor_id: UUID
) -> Competitor:
    competitor = await db.scalar(
        select(Competitor).where(
            Competitor.id == competitor_id, Competitor.tenant_id == current.tenant_id
        )
    )
    if competitor is None:
        raise ProblemException(404, "Not Found", "Competitor not found.")
    return competitor


@router.post("/clients/{client_id}/competitors", response_model=CompetitorOut, status_code=201)
async def add_competitor(
    client_id: UUID,
    body: CompetitorIn,
    request: Request,
    current: Annotated[CurrentUser, WRITER],
    db: DB,
) -> CompetitorOut:
    client = await _client_or_404(db, current, client_id)
    if client.status == "archived":
        raise ProblemException(409, "Conflict", "Restore this client first.")
    # Adds for one client run one after another, so two at once cannot both pass the limit.
    # NO KEY UPDATE does not block the foreign-key checks of other writers.
    await db.scalar(
        select(Client.id).where(Client.id == client_id).with_for_update(key_share=True)
    )
    count = await db.scalar(
        select(func.count()).select_from(Competitor).where(Competitor.client_id == client_id)
    )
    if (count or 0) >= MAX_COMPETITORS:
        raise ProblemException(
            409, "Conflict", f"A client can have at most {MAX_COMPETITORS} competitors."
        )
    competitor = Competitor(
        tenant_id=current.tenant_id,
        client_id=client_id,
        name=body.name.strip(),
        url=body.url.strip(),
    )
    db.add(competitor)
    try:
        await db.flush()
    except IntegrityError:
        raise ProblemException(
            409, "Conflict", "This competitor is already added for the client."
        ) from None
    log_audit(
        db, tenant_id=current.tenant_id, actor_id=current.user.id,
        action="competitor.added", entity="competitor", entity_id=competitor.id,
        meta={"client_id": str(client_id), "url": competitor.url}, ip=client_ip(request),
    )
    await db.commit()
    return CompetitorOut(
        id=competitor.id, client_id=client_id, name=competitor.name, url=competitor.url,
        created_at=competitor.created_at,
    )


@router.get("/clients/{client_id}/competitors", response_model=list[CompetitorOut])
async def list_competitors(
    client_id: UUID, current: Annotated[CurrentUser, Depends(get_current_user)], db: DB
) -> list[CompetitorOut]:
    await _client_or_404(db, current, client_id)
    competitors = list(
        await db.scalars(
            select(Competitor)
            .where(Competitor.client_id == client_id, Competitor.tenant_id == current.tenant_id)
            .order_by(Competitor.created_at, Competitor.id)
        )
    )
    ids = [c.id for c in competitors]
    latest = {
        a.competitor_id: a
        for a in await db.scalars(
            select(CompetitorAnalysis)
            .where(
                CompetitorAnalysis.competitor_id.in_(ids),
                CompetitorAnalysis.tenant_id == current.tenant_id,
            )
            .distinct(CompetitorAnalysis.competitor_id)
            .order_by(
                CompetitorAnalysis.competitor_id,
                CompetitorAnalysis.created_at.desc(),
                CompetitorAnalysis.id.desc(),
            )
        )
    } if ids else {}
    active = await _active_jobs(
        db, current.tenant_id, [a.id for a in latest.values() if a.status in ACTIVE]
    )
    out = []
    for c in competitors:
        a = latest.get(c.id)
        out.append(
            CompetitorOut(
                id=c.id, client_id=c.client_id, name=c.name, url=c.url, created_at=c.created_at,
                latest=AnalysisOut.model_validate(a).model_copy(update={"job_id": active.get(a.id)})
                if a else None,
            )
        )
    return out


async def _active_jobs(
    db: AsyncSession, tenant_id: UUID, analysis_ids: list[UUID]
) -> dict[UUID, UUID]:
    """analysis id -> its newest queued or running job, so a reloaded page can follow progress."""
    if not analysis_ids:
        return {}
    ref = Job.payload["analysis_id"].astext
    rows = await db.execute(
        select(ref, Job.id)
        .where(
            Job.tenant_id == tenant_id,
            Job.type == ANALYSIS_JOB,
            Job.status.in_(ACTIVE),
            ref.in_([str(i) for i in analysis_ids]),
        )
        .order_by(Job.created_at, Job.id)
    )
    return {UUID(analysis): job_id for analysis, job_id in rows.all()}


@router.delete("/competitors/{competitor_id}", status_code=204)
async def delete_competitor(
    competitor_id: UUID, request: Request, current: Annotated[CurrentUser, WRITER], db: DB
) -> None:
    competitor = await _competitor_or_404(db, current, competitor_id)
    log_audit(
        db, tenant_id=current.tenant_id, actor_id=current.user.id,
        action="competitor.deleted", entity="competitor", entity_id=competitor.id,
        meta={"client_id": str(competitor.client_id), "url": competitor.url},
        ip=client_ip(request),
    )
    await db.delete(competitor)  # its analyses go with it (ON DELETE CASCADE)
    await db.commit()


@router.post(
    "/competitors/{competitor_id}/analyses",
    response_model=AnalysisOut,
    status_code=202,
    dependencies=[rate_limit("competitors.analyze", user=10, tenant=30)],
)
async def start_analysis(
    competitor_id: UUID, request: Request, current: Annotated[CurrentUser, WRITER], db: DB
) -> AnalysisOut:
    competitor = await _competitor_or_404(db, current, competitor_id)
    running = await db.scalar(
        select(CompetitorAnalysis.id)
        .where(
            CompetitorAnalysis.competitor_id == competitor_id,
            CompetitorAnalysis.status.in_(ACTIVE),
        )
        .limit(1)
    )
    if running is not None:  # crawling a site is not free for its owner either
        raise ProblemException(
            409, "Conflict", "An analysis is already running for this competitor."
        )

    analysis = CompetitorAnalysis(
        tenant_id=current.tenant_id,
        competitor_id=competitor_id,
        url=competitor.url,
        created_by=current.user.id,
    )
    db.add(analysis)
    await db.flush()
    job = await create_job(
        db, tenant_id=current.tenant_id, job_type=ANALYSIS_JOB, created_by=current.user.id,
        payload={"analysis_id": str(analysis.id), "competitor_id": str(competitor_id)},
    )
    log_audit(
        db, tenant_id=current.tenant_id, actor_id=current.user.id,
        action="competitor.analysis_started", entity="competitor", entity_id=competitor_id,
        meta={"url": competitor.url}, ip=client_ip(request),
    )
    await db.commit()
    try:
        enqueue_competitor_analysis(current.tenant_id, analysis.id, job.id)
    except Exception:
        logger.exception("Could not queue the competitor analysis")
        await set_rls_context(db, tenant_id=current.tenant_id)  # the commit ended the transaction
        analysis.status, analysis.error = "failed", "The queue is unavailable. Try again."
        await db.commit()
        await update_job(
            db, current.tenant_id, job.id, status="failed", error="The queue is unavailable.",
            message="Could not start the analysis",
        )
    return AnalysisOut.model_validate(analysis).model_copy(update={"job_id": job.id})


@router.get("/clients/{client_id}/competitors/gap")
async def gap(
    client_id: UUID, current: Annotated[CurrentUser, Depends(get_current_user)], db: DB
) -> dict[str, Any]:
    """Topics the competitors cover and the client does not, from the client's latest website
    audit and each competitor's latest finished analysis."""
    await _client_or_404(db, current, client_id)
    try:
        return (await load_gap(db, current.tenant_id, client_id)).gap
    except GapNotReady as exc:
        raise ProblemException(409, "Conflict", str(exc)) from exc


@router.post(
    "/clients/{client_id}/competitors/insights",
    response_model=InsightOut,
    status_code=201,
    dependencies=[rate_limit("insights.generate", user=10, tenant=30)],
)
async def generate_competitor_insights(
    client_id: UUID, request: Request, current: Annotated[CurrentUser, WRITER], db: DB
) -> InsightOut:
    await _client_or_404(db, current, client_id)
    try:
        data = await load_gap(db, current.tenant_id, client_id)
    except GapNotReady as exc:
        raise ProblemException(409, "Conflict", str(exc)) from exc
    facts = {"gap": data.gap, "competitors": [brief(n, s) for n, s in data.analysed]}
    return await create_insight(
        db, request, current, client_id=client_id, kind="competitors", subject_id=None,
        facts=facts,
    )


@router.get("/clients/{client_id}/competitors/insights", response_model=InsightOut | None)
async def latest_competitor_insights(
    client_id: UUID, current: Annotated[CurrentUser, Depends(get_current_user)], db: DB
) -> InsightOut | None:
    await _client_or_404(db, current, client_id)
    return await latest_insight(db, current.tenant_id, client_id, "competitors", None)
