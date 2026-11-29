"""Loads what the gap analysis needs from the database (FR-AUD-11). Shared by the gap endpoint,
the AI insights and the audit summary written into the RAG index."""
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.competitors.analysis import client_docs, gap_analysis
from app.models.audit import Audit
from app.models.competitor import Competitor, CompetitorAnalysis


class GapNotReady(Exception):
    """The gap cannot be computed yet; the message says what to do first."""


@dataclass
class GapData:
    gap: dict[str, Any]
    analysed: list[tuple[str, dict[str, Any]]]  # competitor name, summary of its latest analysis


async def latest_audit(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> Audit | None:
    audit: Audit | None = await db.scalar(
        select(Audit)
        .where(
            Audit.client_id == client_id, Audit.tenant_id == tenant_id,
            Audit.type == "website", Audit.status == "succeeded",
        )
        .order_by(Audit.created_at.desc(), Audit.id.desc())
        .limit(1)
    )
    return audit


async def analysed_competitors(
    db: AsyncSession, tenant_id: UUID, client_id: UUID
) -> list[tuple[str, dict[str, Any]]]:
    competitors = await db.scalars(
        select(Competitor)
        .where(Competitor.client_id == client_id, Competitor.tenant_id == tenant_id)
        .order_by(Competitor.created_at, Competitor.id)
    )
    analysed: list[tuple[str, dict[str, Any]]] = []
    for c in competitors:
        summary = await db.scalar(
            select(CompetitorAnalysis.summary)
            .where(
                CompetitorAnalysis.competitor_id == c.id,
                CompetitorAnalysis.tenant_id == tenant_id,
                CompetitorAnalysis.status == "succeeded",
            )
            .order_by(CompetitorAnalysis.created_at.desc(), CompetitorAnalysis.id.desc())
            .limit(1)
        )
        if summary:
            analysed.append((c.name, summary))
    return analysed


async def load_gap(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> GapData:
    audit = await latest_audit(db, tenant_id, client_id)
    if audit is None:
        raise GapNotReady("Run a website audit for this client first.")
    analysed = await analysed_competitors(db, tenant_id, client_id)
    if not analysed:
        raise GapNotReady("Analyse at least one competitor first.")
    docs = client_docs(audit.raw)
    if not docs:
        raise GapNotReady("Run a new website audit: the last one has no page text to compare.")
    return GapData(gap=gap_analysis(docs, analysed), analysed=analysed)
