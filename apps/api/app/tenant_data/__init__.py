"""Tenant data export and deletion (NFR-10, FR-TEN-06).

Export is a plain JSON document of what the agency owns. Deletion removes the tenant row and
lets the database cascade to everything under it (every tenant-owned table references
`tenants.id` with ON DELETE CASCADE), then removes accounts that belonged to no other agency.
"""
import logging
from typing import Any
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from sqlalchemy import delete, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.rls import set_rls_context
from app.models.ai_connection import AIConnection
from app.models.audit import Audit, AuditFinding
from app.models.audit_log import AuditLog
from app.models.brand_profile import BrandProfile
from app.models.client import Client
from app.models.competitor import Competitor, CompetitorAnalysis
from app.models.document import Document
from app.models.google import GoogleLink, Integration
from app.models.insight import AiInsight
from app.models.membership import Membership
from app.models.social import SocialAccount, SocialDaily, SocialPost
from app.models.strategy import Strategy
from app.models.task_model_route import TaskModelRoute
from app.models.tenant import Tenant
from app.models.usage_log import UsageLog
from app.models.user import User

logger = logging.getLogger(__name__)

# Exported as the agency's own data. Row order inside each list is by creation time.
EXPORTED = (
    Client,
    BrandProfile,
    Audit,
    AuditFinding,
    Competitor,
    CompetitorAnalysis,
    SocialAccount,
    SocialPost,
    SocialDaily,
    Document,
    AiInsight,
    Strategy,
    AIConnection,
    TaskModelRoute,
    Integration,
    GoogleLink,
    UsageLog,
    AuditLog,
)

# Secrets and bulk vectors never leave the system. The key and Google token columns are
# encrypted at rest and only ever shown as their last four characters or a connection status.
SKIPPED_COLUMNS = {"api_key_enc", "config_enc", "embedding"}


def _rows(model: Any, rows: list[Any]) -> list[dict[str, Any]]:
    columns: list[str] = [
        attr.key for attr in inspect(model).mapper.column_attrs if attr.key not in SKIPPED_COLUMNS
    ]
    return [{c: getattr(r, c) for c in columns} for r in rows]


async def build_export(db: AsyncSession, tenant: Tenant) -> dict[str, Any]:
    """Everything the current tenant owns, as JSON-ready data. Runs under the caller's RLS
    context, so another agency's rows cannot appear."""
    data: dict[str, Any] = {
        "tenant": {
            "id": tenant.id,
            "name": tenant.name,
            "slug": tenant.slug,
            "plan": tenant.plan,
            "logo_url": tenant.logo_url,
            "primary_color": tenant.primary_color,
            "report_footer": tenant.report_footer,
        }
    }
    members = await db.execute(
        select(User.email, Membership.role, Membership.status)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.tenant_id == tenant.id)
        .order_by(User.email)
    )
    data["members"] = [{"email": e, "role": r, "status": s} for e, r, s in members.all()]
    for model in EXPORTED:
        rows = (
            await db.scalars(
                select(model).where(model.tenant_id == tenant.id).order_by(model.created_at)
            )
        ).all()
        data[model.__tablename__] = _rows(model, list(rows))
    encoded: dict[str, Any] = jsonable_encoder(data)
    return encoded


async def delete_tenant(db: AsyncSession, tenant_id: UUID) -> int:
    """Deletes the tenant and everything under it. Returns how many accounts were removed.

    An account that also belongs to another agency is kept: only people with no membership
    left anywhere are deleted. The check runs per person under their own RLS context,
    because memberships are only visible by tenant or by the user they belong to."""
    member_ids = (
        await db.scalars(select(Membership.user_id).where(Membership.tenant_id == tenant_id))
    ).all()
    await db.execute(delete(Tenant).where(Tenant.id == tenant_id))

    removed = 0
    for user_id in member_ids:
        await set_rls_context(db, user_id=user_id)
        still_member = await db.scalar(
            select(Membership.id).where(Membership.user_id == user_id).limit(1)
        )
        if still_member is None:
            await db.execute(delete(User).where(User.id == user_id))
            removed += 1
    return removed
