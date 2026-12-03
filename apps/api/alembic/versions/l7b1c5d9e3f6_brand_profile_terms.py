"""banned and required terms on the brand profile (FR-CON-02)

Revision ID: l7b1c5d9e3f6
Revises: k6a0b4c8d2e5
Create Date: 2026-12-04 09:00:00.000000

The voice score checks content against hard rules, which free-text "do" and "don't" rules
cannot give: words and phrases that must never appear, and ones that should.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "l7b1c5d9e3f6"
down_revision: str | Sequence[str] | None = "k6a0b4c8d2e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for column in ("banned_terms", "required_terms"):
        op.add_column(
            "brand_profiles",
            sa.Column(column, postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )


def downgrade() -> None:
    for column in ("required_terms", "banned_terms"):
        op.drop_column("brand_profiles", column)
