"""Report insights, PDF and share link columns (FR-REP-03, 04, 05)

Revision ID: p1f5a9b3c7d0
Revises: o0e4f8a2b6c9
Create Date: 2026-12-08 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "p1f5a9b3c7d0"
down_revision: str | Sequence[str] | None = "o0e4f8a2b6c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("reports", sa.Column("insights", postgresql.JSONB(), nullable=True))
    op.add_column("reports", sa.Column("pdf", sa.LargeBinary(), nullable=True))
    op.add_column("reports", sa.Column("pdf_size", sa.Integer(), nullable=True))
    op.add_column("reports", sa.Column("share_token_hash", sa.Text(), nullable=True))
    op.add_column(
        "reports", sa.Column("share_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("reports", sa.Column("shared_by", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_reports_shared_by_users", "reports", "users", ["shared_by"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_reports_share_token_hash", "reports", ["share_token_hash"], unique=True)

    # A second, SELECT-only policy: a caller that proves it holds the share token can read that one
    # row and nothing else. Policies of one command are OR-ed, so tenant_isolation is untouched. No
    # write policy mentions the token, so the public route cannot change anything. NULLIF for the
    # pooled-connection reason in app/db/rls.py; a report with no link has a NULL hash, which
    # never equals anything.
    op.execute(
        """
        CREATE POLICY report_share_select ON reports
          FOR SELECT
          USING (share_token_hash = NULLIF(current_setting('app.report_token_hash', true), ''))
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS report_share_select ON reports")
    op.drop_index("ix_reports_share_token_hash", table_name="reports")
    op.drop_constraint("fk_reports_shared_by_users", "reports", type_="foreignkey")
    op.drop_column("reports", "shared_by")
    op.drop_column("reports", "share_expires_at")
    op.drop_column("reports", "share_token_hash")
    op.drop_column("reports", "pdf_size")
    op.drop_column("reports", "pdf")
    op.drop_column("reports", "insights")
