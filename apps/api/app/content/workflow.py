"""The review workflow of a piece of content (FR-CON-05, FR-RAG-02):

    draft --submit--> review --approve--> approved --publish--> published
      ^                  | request changes
      +------------------+

Anyone can create, edit and submit their own drafts; only admins and managers approve, ask for
changes, publish, or edit a piece after it was submitted. Editing an approved piece sends it back
to review, because the approval no longer matches the text. Approved text is in the client's
knowledge index; a piece that leaves approval is taken out of it until it is approved again.

Each function changes the piece and returns the knowledge document to index, if there is one;
the caller writes the audit row and commits, then queues the indexing."""
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser
from app.core.errors import ProblemException
from app.models.content import ContentPiece, ContentVariation
from app.rag.auto_docs import content_source_type, sync_auto_document

MANAGER_ROLES = ("admin", "manager")


def is_manager(current: CurrentUser) -> bool:
    return current.role in MANAGER_ROLES


def _author(piece: ContentPiece, current: CurrentUser) -> bool:
    return piece.created_by == current.user.id


async def load_piece(db: AsyncSession, current: CurrentUser, content_id: UUID) -> ContentPiece:
    """The piece, locked, so two people moving it through the workflow take turns."""
    piece = await db.scalar(
        select(ContentPiece)
        .where(ContentPiece.id == content_id, ContentPiece.tenant_id == current.tenant_id)
        .with_for_update()
    )
    if not piece:
        raise ProblemException(404, "Not Found", "Content not found.")
    return piece


async def selected_variation(db: AsyncSession, piece: ContentPiece) -> ContentVariation:
    variation = await db.scalar(
        select(ContentVariation)
        .where(ContentVariation.content_piece_id == piece.id)
        .order_by(ContentVariation.is_selected.desc(), ContentVariation.label)
        .limit(1)
    )
    if variation is None:  # a piece is always saved with variation A
        raise ProblemException(409, "Conflict", "This piece has no text.")
    return variation


def _wrong_state(action: str, piece: ContentPiece, needs: str) -> ProblemException:
    return ProblemException(
        409, "Conflict", f"Only {needs} can be {action}; this piece is {piece.status}."
    )


async def _sync_index(db: AsyncSession, piece: ContentPiece, *, indexed: bool) -> UUID | None:
    """Put the piece's text in the knowledge index, or take it out (an empty text removes it)."""
    text = ""
    if indexed:
        text = f"{piece.title}\n\n{(await selected_variation(db, piece)).body}"
    return await sync_auto_document(
        db,
        tenant_id=piece.tenant_id,
        client_id=piece.client_id,
        source_type=content_source_type(piece.id),
        title=f"Approved content: {piece.title}"[:300],
        text=text,
    )


def can_edit(piece: ContentPiece, current: CurrentUser) -> None:
    if piece.status == "published":
        raise ProblemException(409, "Conflict", "A published piece cannot be edited.")
    if is_manager(current):
        return
    if not _author(piece, current):
        raise ProblemException(403, "Forbidden", "You can only edit your own drafts.")
    if piece.status != "draft":
        raise ProblemException(
            403, "Forbidden", "Only a manager can edit a piece after it was submitted."
        )


async def edit(
    db: AsyncSession,
    current: CurrentUser,
    piece: ContentPiece,
    *,
    title: str | None,
    body: str | None,
    target_keyword: str | None,
    meta_description: str | None = None,
) -> UUID | None:
    can_edit(piece, current)
    if title is not None:
        piece.title = title.strip()
    if target_keyword is not None:
        piece.target_keyword = target_keyword.strip()
    if body is not None:
        (await selected_variation(db, piece)).body = body.strip()
    if meta_description is not None:
        variation = await selected_variation(db, piece)
        variation.meta = {**variation.meta, "meta_description": meta_description.strip()}
    return await _reopen(db, piece)


async def _reopen(db: AsyncSession, piece: ContentPiece) -> UUID | None:
    """An approved piece whose text changed goes back to review, out of the index."""
    if piece.status == "approved":
        piece.status = "review"
        piece.approved_by = piece.approved_at = None
        return await _sync_index(db, piece, indexed=False)
    return None


async def select_winner(
    db: AsyncSession, current: CurrentUser, piece: ContentPiece, label: str
) -> UUID | None:
    """Make one variation the piece's text (FR-CON-04). The piece is locked by the caller, so
    two people choosing at once take turns, and the one flush leaves exactly one selected. The
    scores on the piece were of the old text: they become the new text's, or none if it has
    not been scored."""
    can_edit(piece, current)
    variations = list(
        await db.scalars(
            select(ContentVariation).where(ContentVariation.content_piece_id == piece.id)
        )
    )
    chosen = next((v for v in variations if v.label == label), None)
    if chosen is None:
        raise ProblemException(404, "Not Found", "Variation not found.")
    for v in variations:
        v.is_selected = v is chosen
    piece.voice_score = (chosen.meta.get("voice") or {}).get("score")
    piece.seo_score = (chosen.meta.get("seo") or {}).get("score")
    return await _reopen(db, piece)


def can_record_results(piece: ContentPiece, current: CurrentUser) -> None:
    """Results come in after publishing, so unlike editing this is open to a published piece."""
    if not is_manager(current) and not _author(piece, current):
        raise ProblemException(
            403, "Forbidden", "Only the author or a manager can record results."
        )


def submit(piece: ContentPiece, current: CurrentUser) -> None:
    if not is_manager(current) and not _author(piece, current):
        raise ProblemException(403, "Forbidden", "Only the author or a manager can submit this.")
    if piece.status != "draft":
        raise _wrong_state("submitted for review", piece, "a draft")
    piece.status = "review"


def request_changes(piece: ContentPiece) -> None:
    if piece.status != "review":
        raise _wrong_state("sent back for changes", piece, "a piece in review")
    piece.status = "draft"


async def approve(db: AsyncSession, current: CurrentUser, piece: ContentPiece) -> UUID | None:
    if piece.status != "review":
        raise _wrong_state("approved", piece, "a piece in review")
    piece.status = "approved"
    piece.approved_by = current.user.id
    piece.approved_at = datetime.now(UTC)
    await db.flush()
    return await _sync_index(db, piece, indexed=True)


def ensure_publishable(piece: ContentPiece) -> None:
    if piece.status != "approved":
        raise _wrong_state("published", piece, "an approved piece")


def publish(piece: ContentPiece, url: str | None) -> None:
    ensure_publishable(piece)
    piece.status = "published"
    piece.published_url = url
    piece.published_at = datetime.now(UTC)
