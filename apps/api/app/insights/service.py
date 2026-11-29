"""Shared by the insight endpoints of social accounts and competitors: the gateway's errors as
HTTP problems, the audit log, and reading the newest insight."""
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.gateway import BudgetExceededError, GatewayError, NoRouteError, UnpricedModelError
from app.auth.dependencies import CurrentUser
from app.core.audit import log_audit
from app.core.errors import ProblemException
from app.core.request import client_ip
from app.insights.generate import InsightPlan, generate_insight
from app.models.insight import AiInsight
from app.rag.audit_docs import refresh_audit_document


class InsightOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    subject_id: UUID | None
    content: InsightPlan
    model: str
    created_at: datetime


async def latest_insight(
    db: AsyncSession, tenant_id: UUID, client_id: UUID, kind: str, subject_id: UUID | None
) -> InsightOut | None:
    subject = (
        AiInsight.subject_id.is_(None) if subject_id is None else AiInsight.subject_id == subject_id
    )
    row = await db.scalar(
        select(AiInsight)
        .where(
            AiInsight.tenant_id == tenant_id, AiInsight.client_id == client_id,
            AiInsight.kind == kind, subject,
        )
        .order_by(AiInsight.created_at.desc(), AiInsight.id.desc())
        .limit(1)
    )
    return InsightOut.model_validate(row) if row else None


async def create_insight(
    db: AsyncSession,
    request: Request,
    current: CurrentUser,
    *,
    client_id: UUID,
    kind: str,
    subject_id: UUID | None,
    facts: dict[str, Any],
) -> InsightOut:
    try:
        insight = await generate_insight(
            db, tenant_id=current.tenant_id, user_id=current.user.id, client_id=client_id,
            kind=kind, subject_id=subject_id, facts=facts,
        )
    except BudgetExceededError as exc:
        raise ProblemException(402, "Payment Required", str(exc)) from exc
    except UnpricedModelError as exc:
        raise ProblemException(409, "Conflict", str(exc)) from exc
    except NoRouteError as exc:
        raise ProblemException(
            409, "Conflict", "Set up a model for the analysis task in AI models."
        ) from exc
    except GatewayError as exc:
        raise ProblemException(502, "Bad Gateway", str(exc)) from exc
    log_audit(
        db, tenant_id=current.tenant_id, actor_id=current.user.id,
        action="insight.generated", entity="client", entity_id=client_id,
        meta={"kind": kind, "model": insight.model}, ip=client_ip(request),
    )
    await db.commit()
    out = InsightOut.model_validate(insight)
    await refresh_audit_document(db, current.tenant_id, client_id)  # the insight joins the index
    return out
