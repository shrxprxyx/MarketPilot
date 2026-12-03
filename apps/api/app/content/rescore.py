"""Re-scoring a piece after its text changed (FR-CON-02, FR-CON-03), so the scores on a piece
are always those of the text it has now: the SEO score in code, and the voice score from the
brand's rules and the model judge (see app.content.judge).

The judge is a model call, so it runs with no lock held, and its result is kept only if the text
is still the one it judged. The call never fails the change that caused it: with no judge the
piece keeps the rule score alone, as when it was first written."""
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser
from app.content import seo_analysis, workflow
from app.content.judge import VoiceOutcome, score_voice, voice_context
from app.core.errors import ProblemException
from app.db.rls import set_rls_context
from app.models.brand_profile import BrandProfile
from app.models.client import Client
from app.models.content import ContentPiece


async def rescore(
    db: AsyncSession, current: CurrentUser, user_id: UUID, content_id: UUID, *, voice: bool
) -> ContentPiece:
    """Score the selected text again, SEO always and voice when asked. Returns the piece, locked
    and changed but not committed: the caller builds its answer and commits. Call it after a
    commit, with `user_id` read before it (the commit expires `current.user`)."""
    tenant_id = current.tenant_id
    await set_rls_context(db, tenant_id=tenant_id)
    piece = await db.scalar(
        select(ContentPiece).where(
            ContentPiece.id == content_id, ContentPiece.tenant_id == tenant_id
        )
    )
    if not piece:
        raise ProblemException(404, "Not Found", "Content not found.")
    client = await db.get(Client, piece.client_id)
    assert client is not None  # the piece's foreign key
    host = seo_analysis.site_host(client.website_url)
    outcome: VoiceOutcome | None = None
    judged = ""
    if voice:
        judged = (await workflow.selected_variation(db, piece)).body
        profile = await db.scalar(select(BrandProfile).where(BrandProfile.client_id == client.id))
        outcome = await score_voice(
            db, tenant_id=tenant_id, user_id=user_id, client_id=client.id,
            context=voice_context(profile), body=judged,
        )
        await db.commit()  # keep the judge's usage; the lock below is taken after it
        await set_rls_context(db, tenant_id=tenant_id)

    piece = await workflow.load_piece(db, current, content_id)
    variation = await workflow.selected_variation(db, piece)
    report = seo_analysis.score_piece(piece, variation, host)
    meta = {
        **variation.meta,
        "seo": {**(variation.meta.get("seo") or {}), **report.as_dict()},
    }
    piece.seo_score = report.score
    if outcome is not None and variation.body == judged:
        meta["voice"] = outcome.report
        piece.voice_score = outcome.score
    variation.meta = meta
    await db.flush()
    return piece
