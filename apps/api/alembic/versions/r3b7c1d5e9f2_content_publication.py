"""Where a piece was sent when it was published to WordPress (FR-CON-07)

Revision ID: r3b7c1d5e9f2
Revises: q2a6b0c4d8e1
Create Date: 2026-12-13 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "r3b7c1d5e9f2"
down_revision: str | Sequence[str] | None = "q2a6b0c4d8e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What the destination answered: the post's id, its address, its edit address and its status.
    # A draft leaves the piece approved, so this is where its edit address is kept.
    op.add_column("content_pieces", sa.Column("publication", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("content_pieces", "publication")
