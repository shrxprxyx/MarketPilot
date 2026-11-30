"""strategy approval: approver columns and one approved version per client and month

Revision ID: h3d7e1f5a9b2
Revises: g2c6d0e4f8a1
Create Date: 2026-11-30 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "h3d7e1f5a9b2"
down_revision: str | Sequence[str] | None = "g2c6d0e4f8a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("strategies", sa.Column("approved_by", sa.UUID(), nullable=True))
    op.add_column("strategies", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_strategies_approved_by_users",
        "strategies",
        "users",
        ["approved_by"],
        ["id"],
        ondelete="SET NULL",
    )
    # The database, not only the code, guarantees one approved version (FR-STR-06).
    op.create_index(
        "uq_strategy_one_approved",
        "strategies",
        ["client_id", "month"],
        unique=True,
        postgresql_where=sa.text("status = 'approved'"),
    )


def downgrade() -> None:
    op.drop_index("uq_strategy_one_approved", table_name="strategies")
    op.drop_constraint("fk_strategies_approved_by_users", "strategies", type_="foreignkey")
    op.drop_column("strategies", "approved_at")
    op.drop_column("strategies", "approved_by")
