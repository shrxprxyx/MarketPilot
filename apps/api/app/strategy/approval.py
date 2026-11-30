"""Approving a strategy version (FR-STR-06) and indexing it for retrieval (FR-RAG-02)."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.client import Client
from app.models.strategy import Strategy
from app.rag.auto_docs import field_line, strategy_source_type, sync_auto_document


def render_plan(plan: dict[str, Any], month: str) -> str:
    """The plan as plain text for the knowledge index."""
    lines = [f"Approved strategy for {month}\n", field_line("Summary", plan.get("summary"))]
    for obj in plan.get("objectives", []):
        kpis = "; ".join(f"{k['name']}: {k['target']}" for k in obj.get("kpis", []))
        lines.append(f"Objective: {obj['title']}\n")
        lines.append(field_line("KPIs", kpis))
    for ch in plan.get("channels", []):
        lines.append(f"Channel {ch['name']}: {ch['rationale']}\n")
    for r in plan.get("risks", []):
        lines.append(f"Risk: {r['risk']}. Mitigation: {r['mitigation']}\n")
    return "".join(lines).rstrip()


async def approve_strategy(
    db: AsyncSession, *, tenant_id: UUID, user_id: UUID, strategy: Strategy
) -> UUID | None:
    """Make `strategy` the one approved version of its client and month; the previous
    approved one becomes `superseded`. Returns the knowledge document id to index, or None
    when nothing changed (already approved). The caller commits, then enqueues the id.

    The client row lock serialises approvals for one client; the partial unique index is
    the backstop."""
    await db.scalar(
        select(Client.id).where(Client.id == strategy.client_id).with_for_update(key_share=True)
    )
    await db.refresh(strategy)  # a concurrent approval may have changed it while we waited
    if strategy.status == "approved":
        return None
    await db.execute(
        update(Strategy)
        .where(
            Strategy.client_id == strategy.client_id,
            Strategy.month == strategy.month,
            Strategy.status == "approved",
        )
        .values(status="superseded")
    )
    strategy.status = "approved"
    strategy.approved_by = user_id
    strategy.approved_at = datetime.now(UTC)
    await db.flush()
    return await sync_auto_document(
        db,
        tenant_id=tenant_id,
        client_id=strategy.client_id,
        source_type=strategy_source_type(strategy.month),
        title=f"Approved strategy {strategy.month}",
        text=render_plan(strategy.plan, strategy.month),
    )
