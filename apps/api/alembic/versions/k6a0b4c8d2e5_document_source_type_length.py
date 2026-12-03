"""room for a content piece's index document type (FR-RAG-02)

Revision ID: k6a0b4c8d2e5
Revises: j5f9a3b7c1d4
Create Date: 2026-12-03 23:00:00.000000

Approved content is indexed as one document per piece, typed "content:<piece id>", which is
44 characters; the column held 30.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "k6a0b4c8d2e5"
down_revision: str | Sequence[str] | None = "j5f9a3b7c1d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "documents", "source_type",
        existing_type=sa.String(length=30), type_=sa.String(length=60), existing_nullable=False,
    )


def downgrade() -> None:
    # Those documents are made again when their piece is approved again.
    op.execute("DELETE FROM documents WHERE length(source_type) > 30")
    op.alter_column(
        "documents", "source_type",
        existing_type=sa.String(length=60), type_=sa.String(length=30), existing_nullable=False,
    )
