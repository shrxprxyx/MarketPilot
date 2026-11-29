"""Loads a social account's rows and computes its metrics (FR-AUD-10). Shared by the metrics
endpoint, the AI insights and the audit summary written into the RAG index."""
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.social import SocialAccount, SocialDaily, SocialPost
from app.social.importer import POST_COUNTS
from app.social.metrics import compute_metrics


async def load_metrics(db: AsyncSession, tenant_id: UUID, account: SocialAccount) -> dict[str, Any]:
    cols = (*POST_COUNTS, "ref", "posted_at", "title", "format")
    posts = [
        {c: getattr(p, c) for c in cols}
        for p in await db.scalars(
            select(SocialPost).where(
                SocialPost.account_id == account.id, SocialPost.tenant_id == tenant_id
            )
        )
    ]
    daily = [
        {c: getattr(d, c) for c in ("day", "followers", "reach", "impressions")}
        for d in await db.scalars(
            select(SocialDaily).where(
                SocialDaily.account_id == account.id, SocialDaily.tenant_id == tenant_id
            )
        )
    ]
    return {"platform": account.platform, "handle": account.handle, **compute_metrics(posts, daily)}
