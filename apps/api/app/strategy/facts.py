"""The computed facts a strategy is written from (FR-STR-01): the latest audit and its
scores, Google numbers, social metrics, competitor gaps and AI insights. The model explains
and prioritises these numbers (SRS 10.2); a source with no data says so, so the model is
never tempted to invent it. The block is also the grounding input of the post-check."""
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.rag.audit_docs import audit_sections


async def collect_facts(db: AsyncSession, tenant_id: UUID, client_id: UUID) -> str:
    sections = await audit_sections(db, tenant_id, client_id)
    return "\n\n".join(text or f"{name}: no data." for name, text in sections.items())
