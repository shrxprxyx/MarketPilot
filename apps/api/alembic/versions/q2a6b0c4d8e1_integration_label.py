"""A display label for an integration (FR-INT-05)

Revision ID: q2a6b0c4d8e1
Revises: p1f5a9b3c7d0
Create Date: 2026-12-12 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "q2a6b0c4d8e1"
down_revision: str | Sequence[str] | None = "p1f5a9b3c7d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What the list shows for a connection without opening its secrets: the site host for
    # WordPress, the account name for Trello. Google keeps using `email`.
    op.add_column("integrations", sa.Column("label", sa.String(length=320), nullable=True))


def downgrade() -> None:
    op.drop_column("integrations", "label")
