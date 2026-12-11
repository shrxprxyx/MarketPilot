"""Sending an approved blog post to WordPress (FR-CON-07, FR-INT-01). The post goes out under a slug
made from the piece (its title and a few characters of its id), so asking again, after an answer
was lost or to turn a draft into a live post, finds the same post and rewrites it instead of
making a second. Nothing here marks the piece published: the caller does that only when WordPress
says the post is live, so the piece never claims a publication that did not happen."""

import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.content.workflow import selected_variation
from app.core.errors import ProblemException
from app.integrations.service import NotConnected, ProviderError
from app.integrations.wordpress import Post, connected_client
from app.models.content import ContentPiece

SLUG_WORDS = 60


def post_slug(piece: ContentPiece) -> str:
    """Stable for a piece, and readable in the post's address: `cold-brew-at-home-3f2a9c1d`."""
    words = re.sub(r"[^a-z0-9]+", "-", piece.title.lower()).strip("-")[:SLUG_WORDS].strip("-")
    return f"{words or 'post'}-{piece.id.hex[:8]}"


async def to_wordpress(
    db: AsyncSession, piece: ContentPiece, *, mode: str, category_ids: list[int]
) -> tuple[Post, list[str]]:
    """Creates or rewrites the post. A refusal is a 409 (nothing to send to) or a 502 (the site
    said no), with a reason in our words and nothing changed here, so it is safe to try again."""
    if piece.type != "blog":
        raise ProblemException(409, "Conflict", "Only a blog post can be sent to WordPress.")
    variation = await selected_variation(db, piece)
    meta: dict[str, Any] = variation.meta
    try:
        wordpress = await connected_client(db, piece.tenant_id)
        return await wordpress.publish_post(
            title=piece.title,
            body=variation.body,
            description=str(meta.get("meta_description") or ""),
            status="publish" if mode == "publish" else "draft",
            slug=post_slug(piece),
            category_ids=category_ids or None,
        )
    except NotConnected as exc:
        raise ProblemException(409, "Conflict", exc.message) from None
    except ProviderError as exc:
        raise ProblemException(502, "Bad Gateway", exc.reason) from None
